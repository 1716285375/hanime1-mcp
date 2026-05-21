from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..config import Settings
from ..errors import AgentConfigurationError, AgentLLMError
from ..models import CandidateVideo, VideoItem


@dataclass
class AgentPlan:
    action: Literal["search", "inspect", "download", "memory_search", "select"]
    query: str = ""
    urls: list[str] = field(default_factory=list)
    genre: str | None = None
    sort: str | None = None
    limit: int = 10
    resolution: str | None = None
    semantic: bool = False
    auto_download: bool = False
    candidate_index: int | None = None
    video_id: str | None = None
    confidence: float = 0.0
    rationale: str = ""


class LLMIntent(BaseModel):
    action: Literal["search", "inspect", "download", "memory_search", "select"] = Field(
        description=(
            "search=查找资源; inspect=解析单个 watch 页面详情; download=下载资源; "
            "memory_search=搜索本地历史/向量记录; select=用户正在从候选列表中确认某一个结果"
        )
    )
    query: str = Field(default="", description="用于站内搜索或向量检索的干净关键词，保留片名原文。")
    urls: list[str] = Field(default_factory=list, description="用户明确提供的 Hanime1 watch 页面 URL。")
    genre: str | None = Field(default=None, description="用户要求的站点分类原文，例如 里番、MMD、3DCG。")
    sort: str | None = Field(default=None, description="用户要求的站点排序原文，例如 最新上传、本日排行、他们在看。")
    limit: int | None = Field(default=None, description="候选数量，默认 10，最大 50。")
    resolution: str | None = Field(default=None, description="画质，例如 1080p、720p、480p。")
    auto_download: bool = Field(default=False, description="只有用户明确要求直接下载、下载第一个或无需确认时才为 true。")
    candidate_index: int | None = Field(default=None, description="候选编号，1-based。仅 action=select 时使用。")
    video_id: str | None = Field(default=None, description="候选的视频 ID。仅 action=select 时使用。")
    confidence: float = Field(default=0.0, ge=0.0, le=1.0, description="意图解析置信度。")
    rationale: str = Field(default="", description="一句话说明为什么选择该动作。")


class RankedCandidate(BaseModel):
    index: int = Field(description="候选原始编号，1-based。")
    video_id: str = Field(description="候选视频 ID，必须来自输入候选。")
    score: float = Field(ge=0.0, le=1.0, description="相关度评分。")
    reason: str = Field(default="", description="一句话说明排序原因。")


class CandidateRanking(BaseModel):
    candidates: list[RankedCandidate] = Field(description="按相关度从高到低排列的候选。")


class LangChainAgent:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._llm: Any | None = None
        self._structured: Any | None = None

    async def aplan(
        self,
        message: str,
        default_limit: int = 10,
        default_resolution: str | None = None,
        candidates: list[CandidateVideo] | None = None,
        session: dict[str, Any] | None = None,
    ) -> AgentPlan:
        llm = self._ensure_model()
        messages = self._messages(
            message=message,
            default_limit=default_limit,
            default_resolution=default_resolution,
            candidates=candidates or [],
            session=session,
        )
        intent = await self._invoke_structured(llm, messages)
        return self._intent_to_plan(intent, default_limit=default_limit, default_resolution=default_resolution)

    async def arank_candidates(self, query: str, videos: list[VideoItem], limit: int) -> list[CandidateVideo]:
        if not videos:
            return []
        llm = self._ensure_model()
        payload = {
            "query": query,
            "limit": limit,
            "candidates": [
                {
                    "index": index,
                    "video_id": video.id,
                    "title": video.title,
                    "creator": video.creator,
                    "duration": video.duration,
                    "views": video.views_text,
                    "like_rate": video.like_rate_text,
                    "released_at": video.released_at_text,
                    "tags": video.tags,
                }
                for index, video in enumerate(videos, start=1)
            ],
        }
        messages = [
            self._system_message(
                "你是 Hanime1 agent 的候选排序器。必须只根据输入候选排序，不要创造新视频。"
                "返回最相关的候选，video_id 必须来自输入，score 在 0 到 1 之间。"
            ),
            self._human_message(json.dumps(payload, ensure_ascii=False)),
        ]
        try:
            structured = llm.with_structured_output(CandidateRanking)
            ranking = await structured.ainvoke(messages)
            if not isinstance(ranking, CandidateRanking):
                ranking = CandidateRanking.model_validate(ranking)
        except Exception as exc:
            raise AgentLLMError("LangChain candidate ranking failed.", {"reason": str(exc)}) from exc
        return self._ranking_to_candidates(ranking, videos, limit)

    def _ensure_model(self) -> Any:
        if not self.settings.llm_enabled:
            raise AgentConfigurationError("Natural-language agent is disabled. Set HANIME_AGENT_LLM_ENABLED=true.")
        if self.settings.llm_provider != "ollama":
            raise AgentConfigurationError(
                f"Unsupported LLM provider: {self.settings.llm_provider}. Current implementation supports ollama."
            )
        try:
            from langchain_ollama import ChatOllama
        except ImportError as exc:
            raise AgentConfigurationError("LangChain Ollama support is not installed. Run: uv sync --extra langchain") from exc

        if self._llm is None:
            self._llm = ChatOllama(
                model=self.settings.llm_model,
                base_url=self.settings.ollama_base_url,
                temperature=0,
            )
        return self._llm

    async def _invoke_structured(self, llm: Any, messages: list[Any]) -> LLMIntent:
        try:
            if self._structured is None:
                self._structured = llm.with_structured_output(LLMIntent)
            result = await self._structured.ainvoke(messages)
            if isinstance(result, LLMIntent):
                return result
            return LLMIntent.model_validate(result)
        except Exception as exc:
            raise AgentLLMError("LangChain intent planning failed.", {"reason": str(exc)}) from exc

    def _messages(
        self,
        message: str,
        default_limit: int,
        default_resolution: str | None,
        candidates: list[CandidateVideo],
        session: dict[str, Any] | None,
    ) -> list[Any]:
        system = (
            "你是一个 Hanime1 资源 agent 的 LangChain 意图规划器。"
            "你的任务不是搜索网页，而是把用户自然语言转换成后端工具计划。"
            "必须使用结构化输出，不要编造搜索结果、视频地址或下载状态。"
            "当用户只是描述风格、分类、作者或片名时，使用 search。"
            "当用户要求下载但目标不唯一时，使用 download 并保留 query，auto_download=false。"
            "只有用户明确说直接下载、第一个、最匹配、无需确认，auto_download 才能为 true。"
            "当存在候选列表且用户回复编号、视频 ID、片名确认或说下载某个候选时，使用 select。"
            "当用户提到历史、记录、看过、向量、相似记录、本地库时，使用 memory_search。"
            "分类和排序请使用用户原文或站点常见中文名，不要做额外翻译。"
        )
        payload: dict[str, Any] = {
            "user_message": message,
            "defaults": {"limit": default_limit, "resolution": default_resolution},
        }
        if session:
            payload["session"] = {
                "pending_action": session.get("pending_action"),
                "query": session.get("query"),
                "context": session.get("context") or {},
            }
        if candidates:
            payload["candidates"] = [
                {
                    "index": candidate.index,
                    "video_id": candidate.video.id,
                    "title": candidate.video.title,
                    "creator": candidate.video.creator,
                    "duration": candidate.video.duration,
                    "page_url": candidate.video.page_url,
                    "score": candidate.score,
                }
                for candidate in candidates
            ]
        return [self._system_message(system), self._human_message(json.dumps(payload, ensure_ascii=False))]

    @staticmethod
    def _system_message(content: str) -> Any:
        from langchain_core.messages import SystemMessage

        return SystemMessage(content=content)

    @staticmethod
    def _human_message(content: str) -> Any:
        from langchain_core.messages import HumanMessage

        return HumanMessage(content=content)

    @staticmethod
    def _intent_to_plan(
        intent: LLMIntent,
        default_limit: int = 10,
        default_resolution: str | None = None,
    ) -> AgentPlan:
        limit = intent.limit or default_limit
        limit = max(1, min(int(limit), 50))
        return AgentPlan(
            action=intent.action,
            query=(intent.query or "").strip(),
            urls=[url.strip() for url in intent.urls if url and url.strip()],
            genre=(intent.genre or "").strip() or None,
            sort=(intent.sort or "").strip() or None,
            limit=limit,
            resolution=(intent.resolution or default_resolution or "").strip() or None,
            semantic=intent.action == "memory_search",
            auto_download=bool(intent.auto_download),
            candidate_index=intent.candidate_index,
            video_id=(intent.video_id or "").strip() or None,
            confidence=float(intent.confidence or 0.0),
            rationale=intent.rationale,
        )

    @staticmethod
    def _ranking_to_candidates(ranking: CandidateRanking, videos: list[VideoItem], limit: int) -> list[CandidateVideo]:
        by_id = {video.id: video for video in videos}
        candidates: list[CandidateVideo] = []
        seen: set[str] = set()
        for ranked in ranking.candidates:
            if ranked.video_id in seen:
                continue
            video = by_id.get(ranked.video_id)
            if not video:
                raise AgentLLMError("LangChain returned a candidate video_id that was not in the input.", {"video_id": ranked.video_id})
            seen.add(ranked.video_id)
            candidates.append(
                CandidateVideo(
                    index=len(candidates) + 1,
                    score=ranked.score,
                    video=video,
                    reason=ranked.reason,
                )
            )
            if len(candidates) >= limit:
                break
        if not candidates:
            raise AgentLLMError("LangChain returned no candidates for a non-empty search result.")
        return candidates
