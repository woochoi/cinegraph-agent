"""실제 로컬 모델로 확인한다. 유료 모델은 부르지 않는다."""
import pytest

from cinegraph.agent.service import Agent
from cinegraph.retrieval import search

pytestmark = [pytest.mark.data, pytest.mark.model]


def test_real_search_and_reranker_find_the_composer():
    hits, info = search.search_v4(search.load("v4"), "《설국열차》의 음악을 맡은 작곡가는 누구인가?", True)
    assert info["rerank"]["used"] and any("마르코 벨트라미" in h["text"] for h in hits)


def test_real_graph_answer():
    s = Agent().invoke("봉준호와 송강호가 함께한 영화는?")
    assert s["status"] == "ok" and s["llm_calls"]["answer"] == 1 and len(s["movie_ids"]) == 4


def test_real_document_answer_cites_its_source():
    s = Agent().invoke("《설국열차》의 음악을 맡은 작곡가는 누구인가?")
    assert s["status"] in ("ok", "partial") and "벨트라미" in s["answer"] and any(c.startswith("설국열차#") for c in s["citations"])


def test_missing_title_calls_no_model():
    s = Agent().invoke("영화 《TEST-NOT-FOUND-001》의 감독은 누구인가?")
    assert s["status"] == "empty" and sum(s["llm_calls"].values()) == 0
