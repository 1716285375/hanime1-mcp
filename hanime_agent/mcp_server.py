from __future__ import annotations

from .agent import HanimeAgentService
from .config import get_settings
from .models import SearchRequest

_service: HanimeAgentService | None = None
_started = False


async def _get_service() -> HanimeAgentService:
    global _service, _started
    if _service is None:
        _service = HanimeAgentService.create(get_settings())
    if not _started:
        await _service.start()
        _started = True
    return _service


def create_mcp():
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("hanime-agent")

    @mcp.tool()
    async def search_hanime(query: str = "", genre: str = "", sort: str = "", page: int = 1, limit: int = 10) -> list[dict]:
        """Search Hanime1 resources and store results in local memory."""
        service = await _get_service()
        videos = await service.search_resources(
            SearchRequest(query=query or None, genre=genre or None, sort=sort or None, page=page, limit=limit)
        )
        return [video.model_dump(mode="json") for video in videos]

    @mcp.tool()
    async def inspect_hanime_video(url: str, resolution: str = "1080p") -> dict:
        """Inspect a Hanime1 watch page and extract available video sources."""
        service = await _get_service()
        details = await service.inspect_video(url, resolution=resolution)
        return details.model_dump(mode="json")

    @mcp.tool()
    async def download_hanime_video(url: str, resolution: str = "1080p") -> dict:
        """Create a local download task for a Hanime1 watch page."""
        service = await _get_service()
        task = await service.download_video(page_url=url, resolution=resolution)
        return task.model_dump(mode="json")

    @mcp.tool()
    async def semantic_history_search(query: str, limit: int = 10) -> list[dict]:
        """Search local vectorized records for prior videos and agent events."""
        service = await _get_service()
        hits = service.search_memory(query, limit=limit)
        return [hit.model_dump(mode="json") for hit in hits]

    @mcp.tool()
    async def run_hanime_agent(message: str, auto_download: bool = False, limit: int = 10, resolution: str = "1080p") -> dict:
        """Run the LangChain/Ollama natural-language Hanime agent."""
        service = await _get_service()
        result = await service.run_agent(message, auto_download=auto_download, limit=limit, resolution=resolution)
        return result.model_dump(mode="json")

    @mcp.tool()
    async def chat_hanime_agent(
        message: str,
        session_id: str = "",
        auto_download: bool = False,
        limit: int = 10,
        resolution: str = "1080p",
    ) -> dict:
        """Interactive LangChain/Ollama session. Returns candidates and asks for confirmation when ambiguous."""
        service = await _get_service()
        result = await service.chat(
            message,
            session_id=session_id or None,
            auto_download=auto_download,
            limit=limit,
            resolution=resolution,
        )
        return result.model_dump(mode="json")

    return mcp


def main() -> None:
    create_mcp().run()


if __name__ == "__main__":
    main()
