from hanime_agent.agent.langchain_agent import CandidateRanking, LLMIntent, LangChainAgent, RankedCandidate
from hanime_agent.models import VideoItem


def test_langchain_ranking_schema_maps_video_ids_to_candidates():
    videos = [
        VideoItem(id="1", title="完全不相关", page_url="https://hanime1.me/watch?v=1"),
        VideoItem(id="2", title="今天我會把戒指摘下來…… 2", page_url="https://hanime1.me/watch?v=2"),
    ]
    ranking = CandidateRanking(candidates=[RankedCandidate(index=2, video_id="2", score=0.97, reason="标题最匹配")])

    candidates = LangChainAgent._ranking_to_candidates(ranking, videos, limit=2)

    assert candidates[0].index == 1
    assert candidates[0].video.id == "2"
    assert candidates[0].reason == "标题最匹配"


def test_llm_intent_to_plan_selects_candidate():
    intent = LLMIntent(action="select", candidate_index=2, video_id="405847", auto_download=True)

    plan = LangChainAgent._intent_to_plan(intent, default_limit=10, default_resolution="1080p")

    assert plan.action == "select"
    assert plan.candidate_index == 2
    assert plan.video_id == "405847"
    assert plan.auto_download is True
    assert plan.resolution == "1080p"
