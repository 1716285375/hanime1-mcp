from __future__ import annotations

import uuid

from loguru import logger

from ..config import Settings, get_settings
from ..db import AgentDatabase
from ..errors import AgentSelectionError, AgentStateError, AgentValidationError, ResourceNotFoundError
from ..models import (
    AgentChatResponse,
    AgentResult,
    AgentTurnStatus,
    CandidateVideo,
    DownloadTask,
    SearchRequest,
    VideoDetails,
    VideoItem,
    VectorHit,
)
from ..scraper import HanimeScraper
from ..tasks import DownloadTaskManager
from ..utils import absolute_url
from ..vector import VectorStore, create_embedder
from .langchain_agent import AgentPlan, LangChainAgent


class HanimeAgentService:
    def __init__(
        self,
        settings: Settings,
        db: AgentDatabase,
        scraper: HanimeScraper,
        vectors: VectorStore,
        task_manager: DownloadTaskManager,
        langchain_agent: LangChainAgent | None = None,
    ):
        self.settings = settings
        self.db = db
        self.scraper = scraper
        self.vectors = vectors
        self.task_manager = task_manager
        self.langchain_agent = langchain_agent or LangChainAgent(settings)

    @classmethod
    def create(cls, settings: Settings | None = None) -> "HanimeAgentService":
        settings = settings or get_settings()
        db = AgentDatabase(settings.database_path)
        scraper = HanimeScraper(settings)
        vectors = VectorStore(settings, create_embedder(settings))
        task_manager = DownloadTaskManager(settings, db)
        return cls(settings, db, scraper, vectors, task_manager)

    async def start(self) -> None:
        await self.task_manager.start()

    async def stop(self) -> None:
        await self.task_manager.stop()
        self.db.close()

    async def search_resources(self, request: SearchRequest) -> list[VideoItem]:
        videos = await self.scraper.search(
            query=request.query,
            genre=request.genre,
            sort=request.sort,
            page=request.page,
            limit=request.limit,
            use_browser=request.use_browser,
        )
        for video in videos:
            self.remember_video(video)
        self._remember_event(
            "search",
            query=request.query or request.genre or request.sort or "",
            content=f"Search returned {len(videos)} videos",
            metadata=request.model_dump(mode="json"),
        )
        return videos

    async def inspect_video(self, page_url: str, resolution: str | None = None) -> VideoDetails:
        details = await self.scraper.get_video_details(page_url, preferred_resolution=resolution)
        self.remember_video(details)
        self._remember_event(
            "inspect",
            query=page_url,
            content=details.searchable_text(),
            metadata={"video_id": details.id, "page_url": details.page_url},
        )
        return details

    async def download_video(
        self,
        page_url: str | None = None,
        video_id: str | None = None,
        resolution: str | None = None,
        title: str | None = None,
    ) -> DownloadTask:
        if page_url:
            details = await self.inspect_video(page_url, resolution=resolution)
        elif video_id:
            video = self.db.get_video(video_id)
            if not video:
                raise ResourceNotFoundError(f"Unknown video_id: {video_id}", {"video_id": video_id})
            details = await self.inspect_video(video.page_url, resolution=resolution)
        else:
            raise AgentValidationError("Either page_url or video_id is required.")

        task = await self.task_manager.enqueue(details, resolution=resolution, title=title)
        self._remember_event(
            "download_queued",
            query=details.page_url,
            content=f"Queued download for {details.title} at {task.resolution}",
            metadata={"task_id": task.id, "video_id": details.id, "resolution": task.resolution},
        )
        return task

    def search_memory(self, query: str, limit: int = 10) -> list[VectorHit]:
        return self.vectors.search(query, top_k=limit)

    async def chat(
        self,
        message: str,
        session_id: str | None = None,
        auto_download: bool = False,
        limit: int = 10,
        resolution: str | None = None,
    ) -> AgentChatResponse:
        session_id = session_id or str(uuid.uuid4())
        session = self.db.get_session(session_id)
        pending_candidates = self._session_candidates(session)

        plan = await self._plan_message(
            message,
            default_limit=limit,
            default_resolution=resolution or self.settings.preferred_resolution,
            candidates=pending_candidates,
            session=session,
        )

        plan.auto_download = auto_download or plan.auto_download
        logger.info(f"Agent chat plan: {plan}")

        if pending_candidates and plan.action == "select":
            selected = self._candidate_from_plan(plan, pending_candidates)
            if not selected:
                raise AgentSelectionError(
                    "LangChain did not map the reply to a valid candidate.",
                    {"plan": plan.__dict__, "candidate_count": len(pending_candidates)},
                )

            pending_action = (session or {}).get("pending_action") or "inspect"
            should_download = plan.auto_download or pending_action == "download"
            if should_download:
                task = await self.download_video(
                    page_url=selected.video.page_url,
                    resolution=resolution or self._session_resolution(session),
                )
                self.db.clear_session(session_id)
                return AgentChatResponse(
                    session_id=session_id,
                    status=AgentTurnStatus.DONE,
                    answer=f"已选中「{selected.video.title}」，并创建下载任务：{task.id}。",
                    selected=selected.video,
                    downloads=[task],
                    metadata={"plan": plan.__dict__},
                )

            details = await self.inspect_video(selected.video.page_url, resolution=resolution or self._session_resolution(session))
            selected_candidate = CandidateVideo(index=1, score=selected.score, video=details, reason=selected.reason)
            self.db.upsert_session(
                session_id,
                status=AgentTurnStatus.NEEDS_SELECTION.value,
                pending_action="download",
                query=(session or {}).get("query", ""),
                candidates=[selected_candidate.model_dump(mode="json")],
                context={"resolution": resolution or self._session_resolution(session)},
            )
            return AgentChatResponse(
                session_id=session_id,
                status=AgentTurnStatus.NEEDS_SELECTION,
                answer=(
                    f"已选中「{details.title}」。可用画质：{', '.join(details.resolutions) or '未解析到'}。"
                    "如果确认下载，回复“下载”。"
                ),
                candidates=[selected_candidate],
                selected=details,
                metadata={"plan": plan.__dict__},
            )

        if pending_candidates and plan.action != "select":
            self.db.clear_session(session_id)

        if plan.action == "memory_search":
            hits = self.search_memory(plan.query or message, plan.limit)
            videos = self._videos_from_hits(hits)
            return AgentChatResponse(
                session_id=session_id,
                status=AgentTurnStatus.DONE,
                answer=f"在本地向量记录中找到 {len(hits)} 条相关记录。",
                candidates=[CandidateVideo(index=i, score=hit.score, video=video) for i, (hit, video) in enumerate(zip(hits, videos), start=1)],
                metadata={"hits": [hit.model_dump(mode="json") for hit in hits]},
            )

        if plan.urls:
            if plan.action == "download":
                downloads = [
                    await self.download_video(page_url=absolute_url(self.settings.base_url, url), resolution=plan.resolution)
                    for url in plan.urls
                ]
                return AgentChatResponse(
                    session_id=session_id,
                    status=AgentTurnStatus.DONE,
                    answer=f"已创建 {len(downloads)} 个下载任务。",
                    downloads=downloads,
                )

            details = await self.inspect_video(absolute_url(self.settings.base_url, plan.urls[0]), resolution=plan.resolution)
            return AgentChatResponse(
                session_id=session_id,
                status=AgentTurnStatus.DONE,
                answer=f"已解析「{details.title}」，可用画质：{', '.join(details.resolutions) or '未解析到'}。",
                selected=details,
            )

        request = SearchRequest(
            query=plan.query or None,
            genre=plan.genre,
            sort=plan.sort,
            limit=max(plan.limit, limit),
        )
        videos = await self.search_resources(request)
        candidates = await self.langchain_agent.arank_candidates(plan.query or plan.genre or message, videos, limit=plan.limit)
        if not candidates:
            self.db.clear_session(session_id)
            return AgentChatResponse(
                session_id=session_id,
                status=AgentTurnStatus.DONE,
                answer="没有找到候选资源。可以换一个关键词、分类或更完整的标题再试。",
            )

        if plan.action == "download" and plan.auto_download:
            task = await self.download_video(page_url=candidates[0].video.page_url, resolution=plan.resolution)
            self.db.clear_session(session_id)
            return AgentChatResponse(
                session_id=session_id,
                status=AgentTurnStatus.DONE,
                answer=f"找到 {len(candidates)} 个候选，已按你的要求下载最匹配的「{candidates[0].video.title}」。",
                candidates=candidates,
                selected=candidates[0].video,
                downloads=[task],
            )

        pending_action = "download" if plan.action == "download" else "inspect"
        self.db.upsert_session(
            session_id,
            status=AgentTurnStatus.NEEDS_SELECTION.value,
            pending_action=pending_action,
            query=plan.query or message,
            candidates=[candidate.model_dump(mode="json") for candidate in candidates],
            context={"resolution": plan.resolution, "genre": plan.genre, "sort": plan.sort},
        )

        action_hint = "要下载请回复“下载第 N 个”或直接回复编号。" if pending_action == "download" else "回复编号可查看详情，也可以说“下载第 N 个”。"
        return AgentChatResponse(
            session_id=session_id,
            status=AgentTurnStatus.NEEDS_SELECTION,
            answer=f"找到 {len(candidates)} 个候选，需要你确认具体影片。{action_hint}",
            candidates=candidates,
            metadata={"plan": plan.__dict__},
        )

    async def run_agent(self, message: str, auto_download: bool = False, limit: int = 10, resolution: str | None = None) -> AgentResult:
        plan = await self._plan_message(
            message,
            default_limit=limit,
            default_resolution=resolution or self.settings.preferred_resolution,
        )
        plan.auto_download = auto_download or plan.auto_download
        logger.info(f"Agent plan: {plan}")

        if plan.action == "memory_search":
            hits = self.search_memory(plan.query or message, plan.limit)
            videos = self._videos_from_hits(hits)
            self._remember_event("memory_search", query=message, content=f"Memory search returned {len(hits)} hits")
            return AgentResult(
                action="memory_search",
                answer=f"在本地向量记录中找到 {len(hits)} 条相关记录。",
                videos=videos,
                metadata={"hits": [hit.model_dump(mode="json") for hit in hits]},
            )

        if plan.action in {"inspect", "download"} and plan.urls:
            downloads: list[DownloadTask] = []
            videos: list[VideoItem] = []
            for url in plan.urls:
                full_url = absolute_url(self.settings.base_url, url)
                if plan.action == "download":
                    downloads.append(await self.download_video(page_url=full_url, resolution=plan.resolution))
                else:
                    videos.append(await self.inspect_video(full_url, resolution=plan.resolution))
            answer = f"已创建 {len(downloads)} 个下载任务。" if downloads else f"已解析 {len(videos)} 个视频。"
            return AgentResult(action=plan.action, answer=answer, videos=videos, downloads=downloads)

        request = SearchRequest(query=plan.query or None, genre=plan.genre, sort=plan.sort, limit=plan.limit)
        videos = await self.search_resources(request)

        downloads = []
        if plan.action == "download" and plan.auto_download and videos:
            downloads.append(await self.download_video(page_url=videos[0].page_url, resolution=plan.resolution))
            answer = f"找到 {len(videos)} 个候选资源，并已下载第一个。"
        elif plan.action == "download":
            answer = f"找到 {len(videos)} 个候选资源。为避免误下，返回候选列表；设置 auto_download=true 可自动下载第一个。"
        else:
            answer = f"找到 {len(videos)} 个资源。"

        self._remember_event(
            "agent_run",
            query=message,
            content=answer,
            metadata={"plan": plan.__dict__},
        )
        return AgentResult(action=plan.action, answer=answer, videos=videos, downloads=downloads)

    def remember_video(self, video: VideoItem) -> None:
        self.db.upsert_video(video)
        self.vectors.upsert(
            f"video:{video.id}",
            video.searchable_text(),
            metadata={
                "type": "video",
                "video_id": video.id,
                "title": video.title,
                "page_url": video.page_url,
                "thumbnail_url": video.thumbnail_url,
                "creator": video.creator,
            },
        )

    def _remember_event(self, event_type: str, query: str = "", content: str = "", metadata: dict | None = None) -> None:
        event_id = self.db.insert_event(event_type, query=query, content=content, metadata=metadata)
        text = " | ".join(part for part in [event_type, query, content] if part)
        self.vectors.upsert(
            f"event:{event_id}",
            text,
            metadata={"type": "event", "event_id": event_id, "event_type": event_type, **(metadata or {})},
        )

    def _videos_from_hits(self, hits: list[VectorHit]) -> list[VideoItem]:
        videos: list[VideoItem] = []
        seen: set[str] = set()
        for hit in hits:
            if hit.metadata.get("type") != "video":
                continue
            video_id = hit.metadata.get("video_id")
            if not video_id or video_id in seen:
                continue
            video = self.db.get_video(video_id)
            if video:
                videos.append(video)
                seen.add(video_id)
        return videos

    async def _plan_message(
        self,
        message: str,
        default_limit: int = 10,
        default_resolution: str | None = None,
        candidates: list[CandidateVideo] | None = None,
        session: dict | None = None,
    ) -> AgentPlan:
        return await self.langchain_agent.aplan(
            message,
            default_limit=default_limit,
            default_resolution=default_resolution,
            candidates=candidates,
            session=session,
        )

    @staticmethod
    def _candidate_from_plan(plan: AgentPlan, candidates: list[CandidateVideo]) -> CandidateVideo | None:
        if plan.candidate_index is not None:
            for candidate in candidates:
                if candidate.index == plan.candidate_index:
                    return candidate
        if plan.video_id:
            for candidate in candidates:
                if candidate.video.id == plan.video_id:
                    return candidate
        return None

    @staticmethod
    def _session_candidates(session: dict | None) -> list[CandidateVideo]:
        if not session or session.get("status") != AgentTurnStatus.NEEDS_SELECTION.value:
            return []
        candidates = []
        for item in session.get("candidates", []):
            try:
                candidates.append(CandidateVideo.model_validate(item))
            except Exception as exc:
                raise AgentStateError("Stored agent session contains an invalid candidate.", {"session_id": session.get("id")}) from exc
        return candidates

    @staticmethod
    def _session_resolution(session: dict | None) -> str | None:
        if not session:
            return None
        context = session.get("context") or {}
        return context.get("resolution")
