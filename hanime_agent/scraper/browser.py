from __future__ import annotations

from contextlib import suppress

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

from ..config import Settings


AD_HOST_PARTS = (
    "juicyads",
    "exoclick",
    "impactserving",
    "mavrtracktor",
    "bluetrafficstream",
    "googletagmanager",
    "google-analytics",
)


class BrowserSession:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.playwright: Playwright | None = None
        self.context: BrowserContext | None = None

    async def __aenter__(self) -> "BrowserSession":
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def start(self) -> None:
        if self.context:
            return

        self.playwright = await async_playwright().start()
        browser_type = getattr(self.playwright, self.settings.browser_type)

        headers = {
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,ja;q=0.7",
        }
        if self.settings.cookie:
            headers["Cookie"] = self.settings.cookie

        launch_options = {
            "headless": self.settings.headless,
            "viewport": {"width": 1440, "height": 1000},
            "locale": "zh-CN",
            "timezone_id": "Asia/Shanghai",
            "extra_http_headers": headers,
            "args": [
                "--disable-notifications",
                "--disable-popup-blocking",
            ],
        }
        if self.settings.proxy:
            launch_options["proxy"] = {"server": self.settings.proxy}

        self.context = await browser_type.launch_persistent_context(
            user_data_dir=str(self.settings.browser_profile_dir),
            **launch_options,
        )
        self.context.set_default_timeout(self.settings.browser_timeout_ms)
        await self.context.route("**/*", self._route_request)

    async def close(self) -> None:
        if self.context:
            with suppress(Exception):
                await self.context.close()
            self.context = None
        if self.playwright:
            with suppress(Exception):
                await self.playwright.stop()
            self.playwright = None

    async def new_page(self) -> Page:
        if not self.context:
            await self.start()
        assert self.context is not None
        return await self.context.new_page()

    async def _route_request(self, route) -> None:
        url = route.request.url.lower()
        resource_type = route.request.resource_type
        if resource_type in {"image", "media"}:
            await route.continue_()
            return
        if any(host_part in url for host_part in AD_HOST_PARTS):
            await route.abort()
            return
        await route.continue_()
