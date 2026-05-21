from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest

from hanime_agent.config import get_settings
from hanime_agent.downloader import AsyncDownloader
from hanime_agent.errors import DownloadError


@pytest.mark.asyncio
async def test_downloader_finalizes_part_file(tmp_path):
    body = b"video-bytes" * 1024
    async with _http_server(_ok_response(body)) as url:
        downloader = AsyncDownloader(replace(get_settings(), request_timeout=5, proxy=None))
        save_path = tmp_path / "movie.mp4"

        result = await downloader.download(url, save_path, referer="https://hanime1.me/watch?v=1")

    assert result == save_path
    assert save_path.read_bytes() == body
    assert not save_path.with_name(save_path.name + ".part").exists()


@pytest.mark.asyncio
async def test_downloader_finalizes_completed_part_on_416(tmp_path):
    body = b"already-complete" * 1024
    save_path = tmp_path / "movie.mp4"
    part_path = save_path.with_name(save_path.name + ".part")
    part_path.write_bytes(body)

    async with _http_server(_range_not_satisfiable_response(len(body))) as url:
        downloader = AsyncDownloader(replace(get_settings(), request_timeout=5, proxy=None))
        result = await downloader.download(url, save_path, referer="https://hanime1.me/watch?v=1")

    assert result == save_path
    assert save_path.read_bytes() == body
    assert not part_path.exists()


@pytest.mark.asyncio
async def test_downloader_keeps_incomplete_part_when_size_mismatch(tmp_path):
    body = b"incomplete"
    async with _http_server(_ok_response(body, declared_length=len(body) + 100)) as url:
        downloader = AsyncDownloader(replace(get_settings(), request_timeout=5, proxy=None))
        save_path = tmp_path / "movie.mp4"

        with pytest.raises(DownloadError):
            await downloader.download(url, save_path, referer="https://hanime1.me/watch?v=1")

    assert not save_path.exists()
    assert save_path.with_name(save_path.name + ".part").exists()


def _ok_response(body: bytes, declared_length: int | None = None) -> bytes:
    content_length = len(body) if declared_length is None else declared_length
    return (
        f"HTTP/1.1 200 OK\r\nContent-Length: {content_length}\r\nConnection: close\r\n\r\n".encode("ascii")
        + body
    )


def _range_not_satisfiable_response(size: int) -> bytes:
    return f"HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */{size}\r\nConnection: close\r\n\r\n".encode(
        "ascii"
    )


@asynccontextmanager
async def _http_server(response: bytes):
    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(response)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    host, port = server.sockets[0].getsockname()[:2]
    try:
        yield f"http://{host}:{port}/video.mp4"
    finally:
        server.close()
        await server.wait_closed()
