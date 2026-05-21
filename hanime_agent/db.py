from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from .models import DownloadStatus, DownloadTask, VideoItem


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _json_loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def _utc_now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


class AgentDatabase:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.migrate()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def migrate(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode = WAL;
                PRAGMA foreign_keys = ON;

                CREATE TABLE IF NOT EXISTS videos (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    page_url TEXT NOT NULL UNIQUE,
                    thumbnail_url TEXT NOT NULL DEFAULT '',
                    creator TEXT NOT NULL DEFAULT '',
                    duration TEXT NOT NULL DEFAULT '',
                    views_text TEXT NOT NULL DEFAULT '',
                    like_rate_text TEXT NOT NULL DEFAULT '',
                    released_at_text TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'hanime1',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    resolutions_json TEXT NOT NULL DEFAULT '{}',
                    raw_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS downloads (
                    id TEXT PRIMARY KEY,
                    video_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    page_url TEXT NOT NULL,
                    video_url TEXT NOT NULL DEFAULT '',
                    resolution TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    save_path TEXT NOT NULL DEFAULT '',
                    progress REAL NOT NULL DEFAULT 0,
                    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
                    total_bytes INTEGER NOT NULL DEFAULT 0,
                    speed_mbps REAL NOT NULL DEFAULT 0,
                    error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS agent_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    query TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS agent_sessions (
                    id TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT '',
                    pending_action TEXT NOT NULL DEFAULT '',
                    query TEXT NOT NULL DEFAULT '',
                    candidates_json TEXT NOT NULL DEFAULT '[]',
                    context_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_videos_title ON videos(title);
                CREATE INDEX IF NOT EXISTS idx_videos_creator ON videos(creator);
                CREATE INDEX IF NOT EXISTS idx_downloads_status ON downloads(status);
                CREATE INDEX IF NOT EXISTS idx_agent_events_type ON agent_events(event_type);
                """
            )
            self._conn.commit()

    def upsert_video(self, video: VideoItem) -> VideoItem:
        now = _utc_now()
        with self._lock:
            existing = self._conn.execute("SELECT created_at FROM videos WHERE id = ?", (video.id,)).fetchone()
            created_at = existing["created_at"] if existing else now
            self._conn.execute(
                """
                INSERT INTO videos (
                    id, title, page_url, thumbnail_url, creator, duration, views_text,
                    like_rate_text, released_at_text, source, tags_json, resolutions_json,
                    raw_json, created_at, updated_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    page_url = excluded.page_url,
                    thumbnail_url = excluded.thumbnail_url,
                    creator = excluded.creator,
                    duration = excluded.duration,
                    views_text = excluded.views_text,
                    like_rate_text = excluded.like_rate_text,
                    released_at_text = excluded.released_at_text,
                    source = excluded.source,
                    tags_json = excluded.tags_json,
                    resolutions_json = excluded.resolutions_json,
                    raw_json = excluded.raw_json,
                    updated_at = excluded.updated_at,
                    last_seen_at = excluded.last_seen_at
                """,
                (
                    video.id,
                    video.title,
                    video.page_url,
                    video.thumbnail_url,
                    video.creator,
                    video.duration,
                    video.views_text,
                    video.like_rate_text,
                    video.released_at_text,
                    video.source,
                    _json_dumps(video.tags),
                    _json_dumps(video.resolutions),
                    _json_dumps(video.raw),
                    created_at,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return video

    def get_video(self, video_id: str) -> VideoItem | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        return self._row_to_video(row) if row else None

    def get_video_by_url(self, page_url: str) -> VideoItem | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM videos WHERE page_url = ?", (page_url,)).fetchone()
        return self._row_to_video(row) if row else None

    def list_videos(self, query: str | None = None, limit: int = 50) -> list[VideoItem]:
        limit = max(1, min(limit, 200))
        with self._lock:
            if query:
                like = f"%{query}%"
                rows = self._conn.execute(
                    """
                    SELECT * FROM videos
                    WHERE title LIKE ? OR creator LIKE ? OR tags_json LIKE ?
                    ORDER BY last_seen_at DESC
                    LIMIT ?
                    """,
                    (like, like, like, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM videos ORDER BY last_seen_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._row_to_video(row) for row in rows]

    def create_download(self, task: DownloadTask) -> DownloadTask:
        data = task.model_dump(mode="json")
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO downloads (
                    id, video_id, title, page_url, video_url, resolution, status, save_path,
                    progress, downloaded_bytes, total_bytes, speed_mbps, error_message,
                    created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data["id"],
                    data["video_id"],
                    data["title"],
                    data["page_url"],
                    data["video_url"],
                    data["resolution"],
                    data["status"],
                    data["save_path"],
                    data["progress"],
                    data["downloaded_bytes"],
                    data["total_bytes"],
                    data["speed_mbps"],
                    data["error_message"],
                    data["created_at"],
                    data["updated_at"],
                    data["completed_at"],
                ),
            )
            self._conn.commit()
        return task

    def update_download(self, task_id: str, **updates: Any) -> DownloadTask | None:
        if not updates:
            return self.get_download(task_id)

        updates["updated_at"] = datetime.utcnow()
        fields = []
        values: list[Any] = []
        for key, value in updates.items():
            if isinstance(value, Enum):
                value = value.value
            elif isinstance(value, datetime):
                value = value.isoformat(timespec="seconds")
            fields.append(f"{key} = ?")
            values.append(value)
        values.append(task_id)

        with self._lock:
            self._conn.execute(f"UPDATE downloads SET {', '.join(fields)} WHERE id = ?", values)
            self._conn.commit()
        return self.get_download(task_id)

    def get_download(self, task_id: str) -> DownloadTask | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM downloads WHERE id = ?", (task_id,)).fetchone()
        return self._row_to_download(row) if row else None

    def list_downloads(self, status: DownloadStatus | None = None, limit: int = 100) -> list[DownloadTask]:
        limit = max(1, min(limit, 500))
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM downloads WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status.value, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM downloads ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._row_to_download(row) for row in rows]

    def insert_event(self, event_type: str, query: str = "", content: str = "", metadata: dict[str, Any] | None = None) -> int:
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO agent_events(event_type, query, content, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (event_type, query, content, _json_dumps(metadata or {}), _utc_now()),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def list_events(self, query: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        with self._lock:
            if query:
                like = f"%{query}%"
                rows = self._conn.execute(
                    """
                    SELECT * FROM agent_events
                    WHERE query LIKE ? OR content LIKE ? OR metadata_json LIKE ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (like, like, like, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM agent_events ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(row) | {"metadata": _json_loads(row["metadata_json"], {})} for row in rows]

    def upsert_session(
        self,
        session_id: str,
        status: str,
        pending_action: str = "",
        query: str = "",
        candidates: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        now = _utc_now()
        with self._lock:
            existing = self._conn.execute("SELECT created_at FROM agent_sessions WHERE id = ?", (session_id,)).fetchone()
            created_at = existing["created_at"] if existing else now
            self._conn.execute(
                """
                INSERT INTO agent_sessions(
                    id, status, pending_action, query, candidates_json, context_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status = excluded.status,
                    pending_action = excluded.pending_action,
                    query = excluded.query,
                    candidates_json = excluded.candidates_json,
                    context_json = excluded.context_json,
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    status,
                    pending_action,
                    query,
                    _json_dumps(candidates or []),
                    _json_dumps(context or {}),
                    created_at,
                    now,
                ),
            )
            self._conn.commit()

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM agent_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "status": row["status"],
            "pending_action": row["pending_action"],
            "query": row["query"],
            "candidates": _json_loads(row["candidates_json"], []),
            "context": _json_loads(row["context_json"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE agent_sessions
                SET status = '', pending_action = '', query = '', candidates_json = '[]', updated_at = ?
                WHERE id = ?
                """,
                (_utc_now(), session_id),
            )
            self._conn.commit()

    @staticmethod
    def _row_to_video(row: sqlite3.Row) -> VideoItem:
        return VideoItem(
            id=row["id"],
            title=row["title"],
            page_url=row["page_url"],
            thumbnail_url=row["thumbnail_url"],
            creator=row["creator"],
            duration=row["duration"],
            views_text=row["views_text"],
            like_rate_text=row["like_rate_text"],
            released_at_text=row["released_at_text"],
            source=row["source"],
            tags=_json_loads(row["tags_json"], []),
            resolutions=_json_loads(row["resolutions_json"], {}),
            raw=_json_loads(row["raw_json"], {}),
        )

    @staticmethod
    def _row_to_download(row: sqlite3.Row) -> DownloadTask:
        return DownloadTask(
            id=row["id"],
            video_id=row["video_id"],
            title=row["title"],
            page_url=row["page_url"],
            video_url=row["video_url"],
            resolution=row["resolution"],
            status=DownloadStatus(row["status"]),
            save_path=row["save_path"],
            progress=row["progress"],
            downloaded_bytes=row["downloaded_bytes"],
            total_bytes=row["total_bytes"],
            speed_mbps=row["speed_mbps"],
            error_message=row["error_message"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
        )
