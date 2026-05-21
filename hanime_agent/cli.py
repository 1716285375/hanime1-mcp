from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

import uvicorn
from loguru import logger

from .agent import HanimeAgentService
from .config import get_settings
from .models import SearchRequest


def configure_logging() -> None:
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="{time:HH:mm:ss} | {level:<8} | {message}")
    logging.basicConfig(level=logging.INFO)


async def run_search(args) -> None:
    service = HanimeAgentService.create(get_settings())
    await service.start()
    try:
        videos = await service.search_resources(
            SearchRequest(query=args.query, genre=args.genre, sort=args.sort, page=args.page, limit=args.limit, use_browser=args.browser)
        )
        print_json([video.model_dump(mode="json") for video in videos])
    finally:
        await service.stop()


async def run_download(args) -> None:
    service = HanimeAgentService.create(get_settings())
    await service.start()
    try:
        task = await service.download_video(page_url=args.url, resolution=args.resolution, title=args.title)
        if args.wait:
            task = await wait_for_task(service, task.id)
        print_json(task.model_dump(mode="json"))
    finally:
        await service.stop()


async def run_ask(args) -> None:
    service = HanimeAgentService.create(get_settings())
    await service.start()
    try:
        result = await service.chat(
            args.message,
            session_id=args.session_id,
            auto_download=args.auto_download,
            limit=args.limit,
            resolution=args.resolution,
        )
        print_json(result.model_dump(mode="json"))
    finally:
        await service.stop()


async def wait_for_task(service: HanimeAgentService, task_id: str):
    terminal = {"completed", "failed", "cancelled"}
    while True:
        task = service.task_manager.get_task(task_id)
        if task and task.status.value in terminal:
            return task
        await asyncio.sleep(1)


def serve_api(args) -> None:
    settings = get_settings()
    uvicorn.run(
        "hanime_agent.api:app",
        host=args.host or settings.api_host,
        port=args.port or settings.api_port,
        reload=args.reload,
        log_level="info",
    )


def print_json(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hanime-agent", description="Hanime1 resource agent")
    sub = parser.add_subparsers(dest="command", required=True)

    api = sub.add_parser("serve-api", help="Start FastAPI server")
    api.add_argument("--host")
    api.add_argument("--port", type=int)
    api.add_argument("--reload", action="store_true")

    mcp = sub.add_parser("mcp", help="Start MCP server over stdio")
    mcp.set_defaults(mcp=True)

    search = sub.add_parser("search", help="Search resources")
    search.add_argument("query", nargs="?")
    search.add_argument("--genre")
    search.add_argument("--sort")
    search.add_argument("--page", type=int, default=1)
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--browser", action="store_true")

    download = sub.add_parser("download", help="Download a watch URL")
    download.add_argument("url")
    download.add_argument("--resolution", default=get_settings().preferred_resolution)
    download.add_argument("--title")
    download.add_argument("--no-wait", dest="wait", action="store_false")
    download.set_defaults(wait=True)

    ask = sub.add_parser("ask", help="Run natural-language agent")
    ask.add_argument("message")
    ask.add_argument("--session-id")
    ask.add_argument("--auto-download", action="store_true")
    ask.add_argument("--limit", type=int, default=10)
    ask.add_argument("--resolution", default=get_settings().preferred_resolution)

    return parser


def main() -> None:
    configure_logging()
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "serve-api":
        serve_api(args)
    elif args.command == "mcp":
        from .mcp_server import main as mcp_main

        mcp_main()
    elif args.command == "search":
        asyncio.run(run_search(args))
    elif args.command == "download":
        asyncio.run(run_download(args))
    elif args.command == "ask":
        asyncio.run(run_ask(args))


if __name__ == "__main__":
    main()
