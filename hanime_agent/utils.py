from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlparse


INVALID_FILENAME_CHARS = r'<>:"/\|?*'


def normalize_space(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def safe_filename(value: str, default: str = "video", max_length: int = 120) -> str:
    value = normalize_space(value)
    for char in INVALID_FILENAME_CHARS:
        value = value.replace(char, "")
    value = re.sub(r"[\x00-\x1f]", "", value).strip(" .")
    if not value:
        value = default
    return value[:max_length].rstrip(" .")


def absolute_url(base_url: str, href: str | None) -> str:
    if not href:
        return ""
    return urljoin(base_url.rstrip("/") + "/", href)


def video_id_from_url(url: str) -> str:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    if "v" in query and query["v"]:
        return query["v"][0]
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
    return f"url-{digest[:16]}"


def build_search_url(base_url: str, query: str | None = None, genre: str | None = None, sort: str | None = None, page: int = 1) -> str:
    params: dict[str, str | int] = {}
    if query:
        params["query"] = query
    if genre:
        params["genre"] = genre
    if sort:
        params["sort"] = sort
    if page and page > 1:
        params["page"] = page
    encoded = urlencode(params)
    return f"{base_url.rstrip('/')}/search" + (f"?{encoded}" if encoded else "")


def resolution_rank(resolution: str) -> int:
    match = re.search(r"(\d+)", resolution or "")
    return int(match.group(1)) if match else 0


def choose_resolution(resolutions: dict[str, str], preferred: str) -> tuple[str, str]:
    if not resolutions:
        return "", ""
    if preferred in resolutions:
        return preferred, resolutions[preferred]

    preferred_rank = resolution_rank(preferred)
    sorted_items = sorted(resolutions.items(), key=lambda item: resolution_rank(item[0]))
    if preferred_rank:
        not_above = [item for item in sorted_items if resolution_rank(item[0]) <= preferred_rank]
        if not_above:
            return not_above[-1]
    return sorted_items[-1]


def ensure_unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    for index in range(1, 10_000):
        candidate = parent / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"Could not find a unique path for {path}")
