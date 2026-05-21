from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import Depends, FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .agent import HanimeAgentService
from .config import get_settings
from .errors import AgentValidationError, HanimeAgentError, ResourceNotFoundError
from .models import (
    AgentChatRequest,
    AgentChatResponse,
    AgentRequest,
    AgentResult,
    DownloadRequest,
    DownloadStatus,
    DownloadTask,
    SearchRequest,
    VideoDetails,
    VideoItem,
    VectorHit,
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    service = HanimeAgentService.create(get_settings())
    await service.start()
    app.state.service = service
    try:
        yield
    finally:
        await service.stop()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Hanime Agent API",
        description="Search, inspect, download, persist, and vectorize Hanime1 resources.",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)
    register_routes(app)
    return app


def get_service(app: FastAPI = None) -> HanimeAgentService:
    if app is None:
        raise RuntimeError("FastAPI app dependency was not provided.")
    return app.state.service


def register_routes(app: FastAPI) -> None:
    def service() -> HanimeAgentService:
        return app.state.service

    @app.get("/health")
    async def health() -> dict:
        settings = get_settings()
        return {
            "status": "ok",
            "database": str(settings.database_path),
            "downloads": str(settings.downloads_dir),
            "vector_backend": app.state.service.vectors.backend,
            "llm_provider": settings.llm_provider,
            "llm_model": settings.llm_model,
            "embedding_model": settings.embedding_model,
        }

    @app.post("/agent/run", response_model=AgentResult)
    async def run_agent(request: AgentRequest, svc: HanimeAgentService = Depends(service)) -> AgentResult:
        return await svc.run_agent(
            request.message,
            auto_download=request.auto_download,
            limit=request.limit,
            resolution=request.resolution,
        )

    @app.post("/agent/chat", response_model=AgentChatResponse)
    async def chat_agent(request: AgentChatRequest, svc: HanimeAgentService = Depends(service)) -> AgentChatResponse:
        return await svc.chat(
            request.message,
            session_id=request.session_id,
            auto_download=request.auto_download,
            limit=request.limit,
            resolution=request.resolution,
        )

    @app.post("/search", response_model=list[VideoItem])
    async def search(request: SearchRequest, svc: HanimeAgentService = Depends(service)) -> list[VideoItem]:
        return await svc.search_resources(request)

    @app.get("/videos", response_model=list[VideoItem])
    async def videos(
        query: str | None = None,
        limit: int = Query(50, ge=1, le=200),
        svc: HanimeAgentService = Depends(service),
    ) -> list[VideoItem]:
        return svc.db.list_videos(query=query, limit=limit)

    @app.post("/videos/inspect", response_model=VideoDetails)
    async def inspect_video(request: DownloadRequest, svc: HanimeAgentService = Depends(service)) -> VideoDetails:
        if not request.page_url:
            raise AgentValidationError("page_url is required")
        return await svc.inspect_video(request.page_url, resolution=request.resolution)

    @app.post("/downloads", response_model=DownloadTask)
    async def create_download(request: DownloadRequest, svc: HanimeAgentService = Depends(service)) -> DownloadTask:
        return await svc.download_video(
            page_url=request.page_url,
            video_id=request.video_id,
            resolution=request.resolution,
            title=request.title,
        )

    @app.get("/downloads", response_model=list[DownloadTask])
    async def list_downloads(
        status: DownloadStatus | None = None,
        limit: int = Query(100, ge=1, le=500),
        svc: HanimeAgentService = Depends(service),
    ) -> list[DownloadTask]:
        return svc.task_manager.list_tasks(status=status, limit=limit)

    @app.get("/downloads/{task_id}", response_model=DownloadTask)
    async def get_download(task_id: str, svc: HanimeAgentService = Depends(service)) -> DownloadTask:
        task = svc.task_manager.get_task(task_id)
        if not task:
            raise ResourceNotFoundError("Download task not found", {"task_id": task_id})
        return task

    @app.post("/downloads/{task_id}/cancel", response_model=DownloadTask)
    async def cancel_download(task_id: str, svc: HanimeAgentService = Depends(service)) -> DownloadTask:
        task = await svc.task_manager.cancel(task_id)
        if not task:
            raise ResourceNotFoundError("Download task not found", {"task_id": task_id})
        return task

    @app.get("/memory/search", response_model=list[VectorHit])
    async def memory_search(
        query: str,
        limit: int = Query(10, ge=1, le=50),
        svc: HanimeAgentService = Depends(service),
    ) -> list[VectorHit]:
        return svc.search_memory(query, limit=limit)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(HanimeAgentError)
    async def handle_agent_error(_request: Request, exc: HanimeAgentError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())


app = create_app()
