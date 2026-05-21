from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

from ..utils import absolute_url, normalize_space, video_id_from_url
from ..models import VideoItem


def parse_video_cards(html: str, base_url: str) -> list[VideoItem]:
    soup = BeautifulSoup(html, "html.parser")
    if soup.select("video, video source") and not soup.select("#home-rows-wrapper, .search-pagination"):
        return []

    videos: list[VideoItem] = []
    seen: set[str] = set()

    containers = soup.select(".video-item-container")
    if not containers:
        videos = _parse_legacy_search_cards(soup, base_url)
        if videos:
            return videos
        containers = _watch_link_containers(soup)

    for container in containers:
        video = _parse_container(container, base_url)
        if not video or video.page_url in seen:
            continue
        seen.add(video.page_url)
        videos.append(video)

    return videos


def _watch_link_containers(soup: BeautifulSoup) -> list[Tag]:
    containers: list[Tag] = []
    for link in soup.select('a[href*="/watch?v="]'):
        parent = link
        for _ in range(4):
            if parent.parent is None:
                break
            parent = parent.parent
            if isinstance(parent, Tag) and parent not in containers:
                containers.append(parent)
                break
    return containers


def _parse_legacy_search_cards(soup: BeautifulSoup, base_url: str) -> list[VideoItem]:
    videos: list[VideoItem] = []
    seen: set[str] = set()

    for link in soup.select('a[href*="/watch?v="]'):
        card = link.select_one(".home-rows-videos-div.search-videos")
        if not card:
            continue

        page_url = absolute_url(base_url, link.get("href"))
        if not page_url or page_url in seen:
            continue

        title_node = card.select_one(".home-rows-videos-title")
        title = normalize_space(title_node.get_text(" ", strip=True) if title_node else "")
        if not title:
            title = normalize_space(link.get("title") or "")
        if not title:
            title = f"Video {video_id_from_url(page_url)}"

        img = card.select_one("img")
        thumbnail_url = absolute_url(base_url, img.get("src")) if img and img.get("src") else ""
        if _is_ad_image(thumbnail_url):
            continue

        videos.append(
            VideoItem(
                id=video_id_from_url(page_url),
                title=title,
                page_url=page_url,
                thumbnail_url=thumbnail_url,
            )
        )
        seen.add(page_url)

    return videos


def _parse_container(container: Tag, base_url: str) -> VideoItem | None:
    link = container.select_one('a.video-link[href*="/watch?v="]') or container.select_one('a[href*="/watch?v="]')
    if not link:
        return None

    page_url = absolute_url(base_url, link.get("href"))
    if not page_url:
        return None

    title_node = link.select_one(".title") or container.select_one(".title") or container.select_one(".video-title")
    title = normalize_space(title_node.get_text(" ", strip=True) if title_node else "")
    if not title:
        title = normalize_space(container.get("title") or "")
    if not title:
        title = f"Video {video_id_from_url(page_url)}"

    img = link.select_one("img") or container.select_one("img")
    thumbnail_url = absolute_url(base_url, img.get("src")) if img and img.get("src") else ""

    duration_node = container.select_one(".duration")
    duration = normalize_space(duration_node.get_text(" ", strip=True) if duration_node else "")

    stats = [normalize_space(node.get_text(" ", strip=True)) for node in container.select(".stat-item")]
    like_rate_text = ""
    views_text = ""
    for stat in stats:
        percent = re.search(r"(\d{1,3}\s*%)", stat)
        if percent and not like_rate_text:
            like_rate_text = percent.group(1).replace(" ", "")
            continue
        stat_without_icon = normalize_space(stat.replace("thumb_up", ""))
        if stat_without_icon and not views_text:
            views_text = stat_without_icon

    subtitle_node = container.select_one(".subtitle a") or container.select_one('a[href*="/search?query="]')
    subtitle = normalize_space(subtitle_node.get_text(" ", strip=True) if subtitle_node else "")
    creator = subtitle
    released_at_text = ""
    if "•" in subtitle:
        parts = [normalize_space(part) for part in subtitle.split("•", 1)]
        creator = parts[0]
        released_at_text = parts[1] if len(parts) > 1 else ""

    return VideoItem(
        id=video_id_from_url(page_url),
        title=title,
        page_url=page_url,
        thumbnail_url=thumbnail_url,
        creator=creator,
        duration=duration,
        views_text=views_text,
        like_rate_text=like_rate_text,
        released_at_text=released_at_text,
        raw={"stats": stats},
    )


def _is_ad_image(url: str) -> bool:
    lower = url.lower()
    return "erolabs" in lower or "adserver" in lower or "juicyads" in lower


def parse_total_pages(html: str) -> int:
    soup = BeautifulSoup(html, "html.parser")
    pages: list[int] = []
    for node in soup.select("ul.pagination a.page-link, ul.pagination span.page-link"):
        text = normalize_space(node.get_text(" ", strip=True))
        if text.isdigit():
            pages.append(int(text))
    return max(pages) if pages else 1
