from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from pathlib import Path

from loguru import logger

from .config import Settings
from .db import AgentDatabase
from .downloader import AsyncDownloader, DownloadProgress
from .errors import DownloadError
from .models import DownloadStatus, DownloadTask, VideoDetails
from .utils import ensure_unique_path, safe_filename


class DownloadTaskManager:
    def __init__(self, settings: Settings, db: AgentDatabase):
        self.settings = settings
        self.db = db
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self._workers: list[asyncio.Task] = []
        self._running = False
        self._cancel_events: dict[str, asyncio.Event] = {}

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._rehydrate_queue()
        for index in range(self.settings.max_concurrent_downloads):
            self._workers.append(asyncio.create_task(self._worker(index), name=f"download-worker-{index}"))
        logger.info(f"Started {len(self._workers)} download workers")

    async def stop(self) -> None:
        self._running = False
        for task in self._workers:
            task.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    def _rehydrate_queue(self) -> None:
        for task in self.db.list_downloads(limit=500):
            if task.status in {DownloadStatus.QUEUED, DownloadStatus.RESOLVING, DownloadStatus.DOWNLOADING} or self._has_recoverable_part(
                task
            ):
                self.db.update_download(task.id, status=DownloadStatus.QUEUED, speed_mbps=0.0, error_message="")
                self.queue.put_nowait(task.id)

    async def enqueue(self, details: VideoDetails, resolution: str | None = None, title: str | None = None) -> DownloadTask:
        selected_resolution = resolution or details.selected_resolution or self.settings.preferred_resolution
        video_url = details.resolutions.get(selected_resolution)
        if not video_url:
            selected_resolution = details.selected_resolution
            video_url = details.selected_video_url
        if not video_url:
            raise DownloadError(f"No downloadable video source found for {details.page_url}")

        clean_title = safe_filename(title or details.title, default=details.id)
        video_dir = self.settings.downloads_dir / clean_title
        filename = f"{clean_title}_{selected_resolution or 'video'}.mp4"
        save_path = ensure_unique_path(video_dir / filename)

        task = DownloadTask(
            id=str(uuid.uuid4()),
            video_id=details.id,
            title=details.title,
            page_url=details.page_url,
            video_url=video_url,
            resolution=selected_resolution,
            status=DownloadStatus.QUEUED,
            save_path=str(save_path),
        )
        self.db.create_download(task)
        self._cancel_events[task.id] = asyncio.Event()
        await self.queue.put(task.id)
        return task

    def list_tasks(self, status: DownloadStatus | None = None, limit: int = 100) -> list[DownloadTask]:
        return self.db.list_downloads(status=status, limit=limit)

    def get_task(self, task_id: str) -> DownloadTask | None:
        return self.db.get_download(task_id)

    async def cancel(self, task_id: str) -> DownloadTask | None:
        event = self._cancel_events.get(task_id)
        if event:
            event.set()
        return self.db.update_download(task_id, status=DownloadStatus.CANCELLED, speed_mbps=0.0)

    @staticmethod
    def _has_recoverable_part(task: DownloadTask) -> bool:
        if task.status == DownloadStatus.CANCELLED:
            return False
        save_path = Path(task.save_path)
        part_path = save_path.with_name(save_path.name + ".part")
        return not save_path.exists() and part_path.exists() and part_path.stat().st_size > 0

    async def _worker(self, worker_id: int) -> None:
        downloader = AsyncDownloader(self.settings)
        while self._running:
            try:
                task_id = await asyncio.wait_for(self.queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            try:
                task = self.db.get_download(task_id)
                if not task or task.status == DownloadStatus.CANCELLED:
                    continue
                await self._run_task(worker_id, downloader, task)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception(f"Worker {worker_id} failed task {task_id}: {exc}")
                self.db.update_download(task_id, status=DownloadStatus.FAILED, error_message=str(exc), speed_mbps=0.0)
            finally:
                self.queue.task_done()

    async def _run_task(self, worker_id: int, downloader: AsyncDownloader, task: DownloadTask) -> None:
        logger.info(f"Worker {worker_id} downloading {task.title}")
        cancel_event = self._cancel_events.setdefault(task.id, asyncio.Event())
        self.db.update_download(task.id, status=DownloadStatus.DOWNLOADING, error_message="")

        async def progress_callback(progress: DownloadProgress) -> None:
            self.db.update_download(
                task.id,
                progress=progress.percentage,
                downloaded_bytes=progress.downloaded_bytes,
                total_bytes=progress.total_bytes,
                speed_mbps=progress.speed_mbps,
            )

        try:
            path = await downloader.download(
                task.video_url,
                Path(task.save_path),
                referer=task.page_url,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
        except asyncio.CancelledError:
            self.db.update_download(task.id, status=DownloadStatus.CANCELLED, speed_mbps=0.0)
            logger.info(f"Download cancelled: {task.id}")
            return

        self.db.update_download(
            task.id,
            status=DownloadStatus.COMPLETED,
            save_path=str(path),
            progress=100.0,
            downloaded_bytes=path.stat().st_size,
            total_bytes=path.stat().st_size,
            speed_mbps=0.0,
            completed_at=datetime.utcnow(),
        )
        self._cancel_events.pop(task.id, None)
        logger.info(f"Download completed: {path}")
