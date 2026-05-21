from __future__ import annotations

import asyncio
import re
from contextlib import suppress
from typing import Any

import httpx
from bs4 import BeautifulSoup
from loguru import logger
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from ..config import Settings
from ..models import VideoDetails, VideoItem
from ..utils import absolute_url, build_search_url, choose_resolution, normalize_space, video_id_from_url
from .browser import BrowserSession
from .html_parser import parse_video_cards


class HanimeScraper:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._browser_lock = asyncio.Lock()

    def make_search_url(
        self,
        query: str | None = None,
        genre: str | None = None,
        sort: str | None = None,
        page: int = 1,
    ) -> str:
        return build_search_url(self.settings.base_url, query=query, genre=genre, sort=sort, page=page)

    async def search(
        self,
        query: str | None = None,
        genre: str | None = None,
        sort: str | None = None,
        page: int = 1,
        limit: int = 20,
        use_browser: bool = False,
    ) -> list[VideoItem]:
        url = self.make_search_url(query=query, genre=genre, sort=sort, page=page)
        html = await self.fetch_html(url, use_browser=use_browser)
        videos = parse_video_cards(html, self.settings.base_url)
        return videos[: max(1, limit)]

    async def fetch_html(self, url: str, use_browser: bool = False) -> str:
        if not use_browser:
            with suppress(Exception):
                html = await self._fetch_html_http(url)
                if html and not self._looks_like_browser_required(html):
                    return html
                logger.info("HTTP fetch did not return a normal content page; retrying with Playwright.")

        async with self._browser_lock:
            async with BrowserSession(self.settings) as browser:
                page = await browser.new_page()
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=self.settings.browser_timeout_ms)
                    await page.wait_for_timeout(1200)
                    return await page.content()
                finally:
                    await page.close()

    async def _fetch_html_http(self, url: str) -> str:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,ja;q=0.7",
            "Referer": self.settings.base_url + "/",
        }
        if self.settings.cookie:
            headers["Cookie"] = self.settings.cookie

        kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": self.settings.request_timeout,
            "follow_redirects": True,
        }
        if self.settings.proxy:
            kwargs["proxy"] = self.settings.proxy

        async with httpx.AsyncClient(**kwargs) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response.text

    @staticmethod
    def _looks_like_browser_required(html: str) -> bool:
        lower = html.lower()
        if "just a moment" in lower or "attention required" in lower:
            return True
        if "challenge-platform" in lower:
            return True
        return False

    async def get_video_details(self, page_url: str, preferred_resolution: str | None = None) -> VideoDetails:
        preferred_resolution = preferred_resolution or self.settings.preferred_resolution
        page_url = absolute_url(self.settings.base_url, page_url)

        with suppress(Exception):
            html = await self._fetch_html_http(page_url)
            if html and not self._looks_like_browser_required(html):
                details = await self._details_from_html(page_url, html, preferred_resolution)
                if details.selected_video_url:
                    return details
                download_sources = await self._get_download_page_sources(page_url)
                if download_sources:
                    details.resolutions.update(download_sources)
                    selected_resolution, selected_video_url = choose_resolution(details.resolutions, preferred_resolution)
                    details.selected_resolution = selected_resolution
                    details.selected_video_url = selected_video_url
                    return details

        media_candidates: list[str] = []

        async with self._browser_lock:
            async with BrowserSession(self.settings) as browser:
                page = await browser.new_page()

                def capture_response(response) -> None:
                    url = response.url
                    if re.search(r"\.(mp4|m3u8)(\?|$)", url, flags=re.IGNORECASE):
                        media_candidates.append(url)

                page.on("response", capture_response)
                try:
                    await page.goto(page_url, wait_until="domcontentloaded", timeout=self.settings.browser_timeout_ms)
                    with suppress(PlaywrightTimeoutError):
                        await page.wait_for_selector("video, video source", timeout=20_000)
                    await page.wait_for_timeout(1500)

                    source_data = await page.eval_on_selector_all(
                        "video source",
                        """
                        elements => elements.map(source => ({
                            src: source.src || source.getAttribute('src') || '',
                            size: source.getAttribute('size') || '',
                            type: source.getAttribute('type') || ''
                        }))
                        """,
                    )

                    video_src = ""
                    with suppress(Exception):
                        video_src = await page.eval_on_selector(
                            "video",
                            "video => video.currentSrc || video.src || video.getAttribute('src') || ''",
                        )
                    poster = ""
                    with suppress(Exception):
                        poster = await page.eval_on_selector("video", "video => video.poster || video.getAttribute('poster') || ''")

                    html = await page.content()
                finally:
                    await page.close()

        soup = BeautifulSoup(html, "html.parser")
        title = self._extract_title(soup)
        thumbnail_url = absolute_url(self.settings.base_url, poster or self._extract_meta(soup, "og:image"))
        creator = self._extract_creator(soup)
        tags = self._extract_tags(soup)
        resolutions = self._extract_resolutions(source_data, media_candidates, video_src)
        if not resolutions:
            resolutions.update(await self._get_download_page_sources(page_url))
        selected_resolution, selected_video_url = choose_resolution(resolutions, preferred_resolution)

        return VideoDetails(
            id=video_id_from_url(page_url),
            title=title or f"Video {video_id_from_url(page_url)}",
            page_url=page_url,
            thumbnail_url=thumbnail_url,
            creator=creator,
            tags=tags,
            resolutions=resolutions,
            selected_resolution=selected_resolution,
            selected_video_url=selected_video_url,
            raw={"media_candidates": media_candidates},
        )

    async def _details_from_html(self, page_url: str, html: str, preferred_resolution: str) -> VideoDetails:
        soup = BeautifulSoup(html, "html.parser")
        title = self._extract_title(soup)
        thumbnail_url = absolute_url(self.settings.base_url, self._extract_video_poster(soup) or self._extract_meta(soup, "og:image"))
        resolutions = self._extract_resolutions_from_soup(soup)
        selected_resolution, selected_video_url = choose_resolution(resolutions, preferred_resolution)
        return VideoDetails(
            id=video_id_from_url(page_url),
            title=title or f"Video {video_id_from_url(page_url)}",
            page_url=page_url,
            thumbnail_url=thumbnail_url,
            creator=self._extract_creator(soup),
            tags=self._extract_tags(soup),
            resolutions=resolutions,
            selected_resolution=selected_resolution,
            selected_video_url=selected_video_url,
        )

    async def _get_download_page_sources(self, page_url: str) -> dict[str, str]:
        download_url = f"{self.settings.base_url}/download?v={video_id_from_url(page_url)}"
        with suppress(Exception):
            html = await self._fetch_html_http(download_url)
            if html and not self._looks_like_browser_required(html):
                return self._extract_download_sources(html)
        return {}

    def _extract_resolutions(self, source_data: list[dict[str, str]], media_candidates: list[str], video_src: str) -> dict[str, str]:
        resolutions: dict[str, str] = {}

        for source in source_data or []:
            src = absolute_url(self.settings.base_url, source.get("src"))
            if not src:
                continue
            size = source.get("size") or ""
            key = f"{size}p" if size.isdigit() else self._resolution_from_url(src)
            if not key:
                key = "default"
            resolutions[key] = src

        for url in media_candidates:
            key = self._resolution_from_url(url) or "captured"
            resolutions.setdefault(key, url)

        if video_src and not video_src.startswith("blob:"):
            key = self._resolution_from_url(video_src) or "default"
            resolutions.setdefault(key, absolute_url(self.settings.base_url, video_src))

        return resolutions

    def _extract_resolutions_from_soup(self, soup: BeautifulSoup) -> dict[str, str]:
        resolutions: dict[str, str] = {}
        for source in soup.select("video source"):
            src = absolute_url(self.settings.base_url, source.get("src"))
            if not src:
                continue
            size = source.get("size") or ""
            key = f"{size}p" if size.isdigit() else self._resolution_from_url(src)
            resolutions[key or "default"] = src

        video = soup.select_one("video")
        if video:
            src = absolute_url(self.settings.base_url, video.get("src"))
            if src and not src.startswith("blob:"):
                resolutions.setdefault(self._resolution_from_url(src) or "default", src)

        for link in soup.select('link[rel="preload"][as="video"][href]'):
            src = absolute_url(self.settings.base_url, link.get("href"))
            if src:
                resolutions.setdefault(self._resolution_from_url(src) or "preload", src)

        return resolutions

    def _extract_download_sources(self, html: str) -> dict[str, str]:
        soup = BeautifulSoup(html, "html.parser")
        resolutions: dict[str, str] = {}
        for anchor in soup.select(".download-table a[data-url], a[data-url*='.mp4'], a[data-url*='.m3u8']"):
            url = absolute_url(self.settings.base_url, anchor.get("data-url"))
            if not url:
                continue
            row_text = normalize_space(anchor.find_parent("tr").get_text(" ", strip=True) if anchor.find_parent("tr") else "")
            key = self._resolution_from_url(row_text) or self._resolution_from_url(url) or "default"
            resolutions[key] = url
        return resolutions

    @staticmethod
    def _resolution_from_url(url: str) -> str:
        match = re.search(r"(?<!\d)(2160|1440|1080|720|540|480|360|240)p?(?!\d)", url)
        return f"{match.group(1)}p" if match else ""

    @staticmethod
    def _extract_title(soup: BeautifulSoup) -> str:
        for selector in ["#shareBtn-title", "h1", ".video-title", "meta[property='og:title']", "title"]:
            node = soup.select_one(selector)
            if not node:
                continue
            if node.name == "meta":
                value = node.get("content", "")
            else:
                value = node.get_text(" ", strip=True)
            value = normalize_space(value)
            value = re.sub(r"^下載\s+", "", value)
            value = re.sub(r"\s*-\s*Hanime1.*$", "", value)
            value = re.sub(r"\s*-\s*H動漫/裏番/線上看.*$", "", value)
            if value:
                return value
        return ""

    @staticmethod
    def _extract_meta(soup: BeautifulSoup, prop: str) -> str:
        node = soup.select_one(f"meta[property='{prop}']") or soup.select_one(f"meta[name='{prop}']")
        return normalize_space(node.get("content", "")) if node else ""

    @staticmethod
    def _extract_creator(soup: BeautifulSoup) -> str:
        for node in soup.select('a[href*="/search?query="], a[href*="search?query="]'):
            value = normalize_space(node.get_text(" ", strip=True))
            if value and len(value) < 80:
                return value
        return ""

    @staticmethod
    def _extract_tags(soup: BeautifulSoup) -> list[str]:
        primary_tags = HanimeScraper._collect_tag_texts(soup.select(".single-video-tag, .video-tag, .tag"))
        if primary_tags:
            return primary_tags[:80]

        keywords = soup.select_one('meta[name="keywords"]')
        if keywords and keywords.get("content"):
            values = [normalize_space(value) for value in keywords["content"].split(",")]
            values = [value for value in values if value and value not in {"Hanime1", "H動漫"}]
            if values:
                return values[:80]

        return HanimeScraper._collect_tag_texts(soup.select('a[href*="genre="]'))[:80]

    @staticmethod
    def _collect_tag_texts(nodes) -> list[str]:
        tags: list[str] = []
        for node in nodes:
            value = normalize_space(node.get_text(" ", strip=True))
            value = re.sub(r"\s*\(\d+\)\s*$", "", value)
            if value and value not in tags and len(value) < 40:
                tags.append(value)
        return tags

    @staticmethod
    def _extract_video_poster(soup: BeautifulSoup) -> str:
        video = soup.select_one("video")
        if not video:
            return ""
        return normalize_space(video.get("poster") or video.get("data-poster") or "")
