from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class DownloadStatus(str, Enum):
    QUEUED = "queued"
    RESOLVING = "resolving"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AgentTurnStatus(str, Enum):
    DONE = "done"
    NEEDS_SELECTION = "needs_selection"
    ERROR = "error"


class VideoItem(BaseModel):
    id: str
    title: str
    page_url: str
    thumbnail_url: str = ""
    creator: str = ""
    duration: str = ""
    views_text: str = ""
    like_rate_text: str = ""
    released_at_text: str = ""
    source: str = "hanime1"
    tags: list[str] = Field(default_factory=list)
    resolutions: dict[str, str] = Field(default_factory=dict)
    raw: dict[str, Any] = Field(default_factory=dict)

    def searchable_text(self) -> str:
        parts = [
            self.title,
            self.creator,
            self.duration,
            self.views_text,
            self.like_rate_text,
            self.released_at_text,
            " ".join(self.tags),
        ]
        return " | ".join(part for part in parts if part)


class VideoDetails(VideoItem):
    selected_resolution: str = ""
    selected_video_url: str = ""


class DownloadTask(BaseModel):
    id: str
    video_id: str = ""
    title: str
    page_url: str
    video_url: str = ""
    resolution: str = ""
    status: DownloadStatus = DownloadStatus.QUEUED
    save_path: str = ""
    progress: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed_mbps: float = 0.0
    error_message: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: datetime | None = None


class SearchRequest(BaseModel):
    query: str | None = None
    genre: str | None = None
    sort: str | None = None
    page: int = 1
    limit: int = 20
    use_browser: bool = False


class DownloadRequest(BaseModel):
    page_url: str | None = None
    video_id: str | None = None
    resolution: str | None = None
    title: str | None = None


class AgentRequest(BaseModel):
    message: str
    auto_download: bool = False
    limit: int = 10
    resolution: str | None = None


class AgentResult(BaseModel):
    action: str
    answer: str
    videos: list[VideoItem] = Field(default_factory=list)
    downloads: list[DownloadTask] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CandidateVideo(BaseModel):
    index: int
    score: float = 0.0
    video: VideoItem
    reason: str = ""


class AgentChatRequest(BaseModel):
    message: str
    session_id: str | None = None
    auto_download: bool = False
    limit: int = 10
    resolution: str | None = None


class AgentChatResponse(BaseModel):
    session_id: str
    status: AgentTurnStatus
    answer: str
    candidates: list[CandidateVideo] = Field(default_factory=list)
    selected: VideoItem | None = None
    downloads: list[DownloadTask] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class VectorHit(BaseModel):
    id: str
    score: float
    text: str
    metadata: dict[str, Any] = Field(default_factory=dict)
