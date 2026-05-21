from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

import aiofiles
import httpx

from .config import Settings
from .errors import DownloadError


ProgressCallback = Callable[["DownloadProgress"], Awaitable[None] | None]


@dataclass
class DownloadProgress:
    total_bytes: int
    downloaded_bytes: int
    speed_mbps: float

    @property
    def percentage(self) -> float:
        if self.total_bytes <= 0:
            return 0.0
        return min(100.0, self.downloaded_bytes * 100 / self.total_bytes)


class AsyncDownloader:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def download(
        self,
        url: str,
        save_path: Path,
        referer: str,
        progress_callback: ProgressCallback | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> Path:
        save_path = Path(save_path)
        save_path.parent.mkdir(parents=True, exist_ok=True)
        part_path = save_path.with_name(save_path.name + ".part")

        if save_path.exists() and save_path.stat().st_size > 0:
            size = save_path.stat().st_size
            await self._emit_progress(progress_callback, DownloadProgress(size, size, 0.0))
            return save_path

        existing_bytes = part_path.stat().st_size if part_path.exists() else 0
        headers = self._headers(referer)
        if existing_bytes > 0:
            headers["Range"] = f"bytes={existing_bytes}-"

        total_bytes = 0
        downloaded_bytes = existing_bytes

        kwargs = {
            "timeout": httpx.Timeout(self.settings.request_timeout, read=None),
            "follow_redirects": True,
            "headers": headers,
        }
        if self.settings.proxy:
            kwargs["proxy"] = self.settings.proxy

        try:
            async with httpx.AsyncClient(**kwargs) as client:
                async with client.stream("GET", url) as response:
                    if response.status_code == 416:
                        remote_total = self._total_from_content_range(response.headers.get("content-range", ""))
                        if self._part_is_complete(part_path, remote_total):
                            final_path = await self._finalize_part(part_path, save_path)
                            size = final_path.stat().st_size
                            await self._emit_progress(progress_callback, DownloadProgress(size, size, 0.0))
                            return final_path
                        raise DownloadError(
                            "Server rejected resume range and local partial file is not complete.",
                            {"path": str(part_path), "remote_total": remote_total, "local_bytes": existing_bytes},
                        )

                    response.raise_for_status()

                    if existing_bytes and response.status_code != 206:
                        existing_bytes = 0
                        downloaded_bytes = 0
                        mode = "wb"
                    else:
                        mode = "ab" if existing_bytes else "wb"

                    content_length = int(response.headers.get("content-length") or 0)
                    range_total = self._total_from_content_range(response.headers.get("content-range", ""))
                    if range_total:
                        total_bytes = range_total
                    elif content_length:
                        total_bytes = existing_bytes + content_length if response.status_code == 206 else content_length

                    last_tick = time.perf_counter()
                    last_bytes = downloaded_bytes

                    async with aiofiles.open(part_path, mode) as file:
                        async for chunk in response.aiter_bytes(chunk_size=1024 * 1024):
                            if cancel_event and cancel_event.is_set():
                                raise asyncio.CancelledError()
                            if not chunk:
                                continue
                            await file.write(chunk)
                            downloaded_bytes += len(chunk)

                            now = time.perf_counter()
                            if now - last_tick >= 0.5:
                                delta_bytes = downloaded_bytes - last_bytes
                                speed_mbps = delta_bytes / max(now - last_tick, 0.001) / (1024 * 1024)
                                await self._emit_progress(
                                    progress_callback,
                                    DownloadProgress(total_bytes, downloaded_bytes, speed_mbps),
                                )
                                last_tick = now
                                last_bytes = downloaded_bytes
        except (httpx.RemoteProtocolError, httpx.ReadError, httpx.ReadTimeout) as exc:
            if self._part_is_complete(part_path, total_bytes):
                final_path = await self._finalize_part(part_path, save_path)
                size = final_path.stat().st_size
                await self._emit_progress(progress_callback, DownloadProgress(size, size, 0.0))
                return final_path
            raise DownloadError(
                "Download stream ended before a complete file could be verified.",
                {
                    "path": str(part_path),
                    "expected_bytes": total_bytes,
                    "local_bytes": part_path.stat().st_size if part_path.exists() else 0,
                    "reason": str(exc),
                },
            ) from exc

        actual_bytes = part_path.stat().st_size if part_path.exists() else 0
        if total_bytes and actual_bytes < total_bytes:
            raise DownloadError(
                "Downloaded partial file is smaller than the expected response size.",
                {"path": str(part_path), "expected_bytes": total_bytes, "local_bytes": actual_bytes},
            )

        final_path = await self._finalize_part(part_path, save_path)
        final_size = final_path.stat().st_size
        await self._emit_progress(progress_callback, DownloadProgress(total_bytes or final_size, final_size, 0.0))
        return final_path

    def _headers(self, referer: str) -> dict[str, str]:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
            "Accept": "*/*",
            "Accept-Encoding": "identity",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,ja;q=0.7",
            "Referer": referer,
        }
        if self.settings.cookie:
            headers["Cookie"] = self.settings.cookie
        return headers

    @staticmethod
    async def _emit_progress(callback: ProgressCallback | None, progress: DownloadProgress) -> None:
        if not callback:
            return
        result = callback(progress)
        if result is not None:
            await result

    @staticmethod
    def _total_from_content_range(value: str) -> int:
        match = re.search(r"/(\d+)\s*$", value or "")
        return int(match.group(1)) if match else 0

    @staticmethod
    def _part_is_complete(part_path: Path, expected_bytes: int) -> bool:
        if not expected_bytes or not part_path.exists():
            return False
        return part_path.stat().st_size >= expected_bytes

    @staticmethod
    async def _finalize_part(part_path: Path, save_path: Path) -> Path:
        if not part_path.exists():
            raise DownloadError("Partial download file is missing at finalize time.", {"path": str(part_path)})
        if part_path.stat().st_size <= 0:
            raise DownloadError("Partial download file is empty at finalize time.", {"path": str(part_path)})
        os.replace(part_path, save_path)
        return save_path
