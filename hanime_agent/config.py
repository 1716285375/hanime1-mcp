from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _path_from_env(name: str, default: str, base: Path) -> Path:
    value = os.getenv(name, default)
    path = Path(value)
    if not path.is_absolute():
        path = base / path
    return path.resolve()


@dataclass(frozen=True)
class Settings:
    project_dir: Path
    base_url: str
    data_dir: Path
    downloads_dir: Path
    database_path: Path
    vector_dir: Path
    browser_profile_dir: Path
    api_host: str
    api_port: int
    headless: bool
    browser_type: str
    proxy: str | None
    cookie: str | None
    request_timeout: float
    browser_timeout_ms: int
    max_concurrent_downloads: int
    preferred_resolution: str
    vector_backend: str
    vector_dim: int
    embedding_model: str
    llm_enabled: bool
    llm_provider: str
    llm_model: str
    ollama_base_url: str

    def ensure_dirs(self) -> None:
        for path in [self.data_dir, self.downloads_dir, self.vector_dir, self.browser_profile_dir]:
            path.mkdir(parents=True, exist_ok=True)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    project_dir = Path(__file__).resolve().parents[1]
    data_dir = _path_from_env("HANIME_AGENT_DATA_DIR", ".data", project_dir)
    downloads_dir = _path_from_env("HANIME_AGENT_DOWNLOADS_DIR", "downloads", project_dir)

    settings = Settings(
        project_dir=project_dir,
        base_url=os.getenv("HANIME_AGENT_BASE_URL", "https://hanime1.me").rstrip("/"),
        data_dir=data_dir,
        downloads_dir=downloads_dir,
        database_path=data_dir / "hanime_agent.sqlite3",
        vector_dir=data_dir / "vectors",
        browser_profile_dir=_path_from_env("HANIME_AGENT_BROWSER_PROFILE", ".browser-profile", project_dir),
        api_host=os.getenv("HANIME_AGENT_HOST", "127.0.0.1"),
        api_port=_env_int("HANIME_AGENT_PORT", 8765),
        headless=_env_bool("HANIME_AGENT_HEADLESS", True),
        browser_type=os.getenv("HANIME_AGENT_BROWSER", "chromium"),
        proxy=os.getenv("HANIME_AGENT_PROXY") or None,
        cookie=os.getenv("HANIME_AGENT_COOKIE") or None,
        request_timeout=float(os.getenv("HANIME_AGENT_REQUEST_TIMEOUT", "45")),
        browser_timeout_ms=_env_int("HANIME_AGENT_BROWSER_TIMEOUT_MS", 60000),
        max_concurrent_downloads=max(1, _env_int("HANIME_AGENT_MAX_DOWNLOADS", 2)),
        preferred_resolution=os.getenv("HANIME_AGENT_RESOLUTION", "1080p"),
        vector_backend=os.getenv("HANIME_AGENT_VECTOR_BACKEND", "auto").lower(),
        vector_dim=max(64, _env_int("HANIME_AGENT_VECTOR_DIM", 512)),
        embedding_model=os.getenv("HANIME_AGENT_EMBEDDING_MODEL", "ollama:nomic-embed-text"),
        llm_enabled=_env_bool("HANIME_AGENT_LLM_ENABLED", True),
        llm_provider=os.getenv("HANIME_AGENT_LLM_PROVIDER", "ollama").strip().lower(),
        llm_model=os.getenv("HANIME_AGENT_LLM_MODEL", "qwen3:1.7b").strip(),
        ollama_base_url=os.getenv("HANIME_AGENT_OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/"),
    )
    settings.ensure_dirs()
    return settings
