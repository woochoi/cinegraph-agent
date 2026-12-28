"""재작성 검사와 리랭킹을 가짜 모델로 검사한다."""
import json

import pytest

from cinegraph.retrieval import query_rewriter as w
from cinegraph.retrieval import reranker, search

BONG = {"confirmed_entities": ["person:봉준호"], "previous_movie_ids": ["movie:기생충 (영화)"]}
KNOWN = {"persons": ["봉준호", "송강호", "박찬욱", "켈리 마스터슨"], "movies": {"기생충": ["movie:기생충 (영화)"], "올드보이": ["movie:올드보이"]}}


def model(text, calls=None):
    def call(path, payload, **_):
        if calls is not None:
            calls.append(payload)
        return {"message": {"content": json.dumps({"rewritten_query": text, "preserved_constraints": [],
                                                   "clarification": None}, ensure_ascii=False)}}
    return call


def no_call(*_, **__):
    raise AssertionError("모델을 부르면 안 된다")


def rewrite(question, state, call):
    return w.rewrite(question, state, KNOWN, "지침", call)


def test_pronoun_is_resolved_and_both_questions_are_kept():
    r = rewrite("그 사람이 송강호와 함께 만든 영화는?", BONG, model("봉준호가 송강호와 함께 만든 영화는?"))
    assert (r["original"], r["query"]) == ("그 사람이 송강호와 함께 만든 영화는?", "봉준호가 송강호와 함께 만든 영화는?")
    assert r["used"] and r["clarification"] is None


def test_unclear_reference_asks_back_without_model():
    two = {"confirmed_entities": ["person:봉준호", "person:켈리 마스터슨"], "previous_movie_ids": []}
    assert "켈리 마스터슨" in rewrite("그 사람이 쓴 다른 영화는?", two, no_call)["clarification"]
    assert rewrite("그 사람이 감독한 영화는?", {}, no_call)["clarification"]
    assert rewrite("그중 수상작은?", BONG | {"previous_movie_ids": []}, no_call)["clarification"]


@pytest.mark.parametrize("question,bad,reason", [
    ("그 사람이 2010년 이후 만든 영화는?", "봉준호가 만든 영화는?", "2010"),
    ("그 사람과 세 편 이상 함께한 배우는?", "봉준호와 함께한 배우는?", "세 편"),
    ("그 사람이 감독하지 않은 영화는?", "봉준호가 감독한 영화는?", "부정"),
    ("그 사람이 송강호와 만든 영화는?", "봉준호가 만든 영화는?", "송강호"),
    ("그 사람이 만든 영화는?", "봉준호와 박찬욱이 만든 영화는?", "박찬욱"),
    ("그 사람이 만든 영화는?", "그 사람이 만든 영화는?", "대명사"),
])
def test_bad_rewrite_is_rejected(question, bad, reason):
    r = rewrite(question, BONG, model(bad))
    assert not r["used"] and reason in r["reason"]
    assert r["query"] == question.replace("그 사람이", "봉준호가").replace("그 사람과", "봉준호와")  # 코드로 대명사만 바꾼다


def test_model_failure_falls_back():
    def broken(*_, **__):
        raise TimeoutError
    r = w.rewrite("《올드보이》의 감독은?", BONG, KNOWN, "지침", broken, always=True)
    assert r["query"] == "《올드보이》의 감독은?" and "TimeoutError" in r["reason"]


def test_previous_movies_are_passed_on():
    state = {"confirmed_entities": [], "previous_movie_ids": ["movie:기생충 (영화)", "movie:올드보이"]}
    calls = []
    r = rewrite("그중 수상작은?", state, model("기생충, 올드보이 중 수상작은?", calls))
    assert r["candidate_movie_ids"] == state["previous_movie_ids"]
    assert "movie:올드보이" in calls[0]["messages"][1]["content"]


def test_state_comes_from_question_and_answer():
    s = w.next_state("기생충의 감독은?", "《기생충》의 감독은 봉준호입니다.", KNOWN)
    assert s == BONG
    assert w.next_state("봉준호의 배우는?", "봉준호와 일한 배우는 송강호입니다.", KNOWN)["confirmed_entities"] == ["person:송강호"]


class Fake:
    def predict(self, pairs, **_):
        return [text.count("정답") for _, text in pairs]


HITS = [{"chunk_id": f"가#{i}", "text": "딴말", "search_text": "딴말"} for i in range(19)] + \
       [{"chunk_id": "나#0", "text": "정답", "search_text": "정답"}]


def test_rerank_moves_answer_up_and_keeps_old_rank(monkeypatch):
    monkeypatch.setattr(reranker, "load", lambda: Fake())
    hits, status = reranker.rerank("질문", HITS, 5)
    assert hits[0]["chunk_id"] == "나#0" and hits[0]["fusion_rank"] == 20 and len(hits) == 5
    assert [h["chunk_id"] for h in hits[1:]] == ["가#0", "가#1", "가#2", "가#3"]  # 동점은 원래 순서
    assert status["used"]


def test_rerank_failure_keeps_v3_order(monkeypatch):
    def missing():
        raise OSError("모델 없음")
    monkeypatch.setattr(reranker, "load", missing)
    hits, status = reranker.rerank("질문", HITS, 5)
    assert [h["chunk_id"] for h in hits] == [h["chunk_id"] for h in HITS[:5]]
    assert not status["used"] and "OSError" in status["reason"]


def test_v4_options_are_independent(monkeypatch):
    seen = []
    monkeypatch.setattr(search.hybrid, "search", lambda index, q, k, call: seen.append((q, k)) or HITS[:k])
    monkeypatch.setattr(search.names, "load_aliases", lambda root: {"movies": {}})
    monkeypatch.setattr(search.reranker, "load", lambda: Fake())
    hits, info = search.search_v4({}, "질문", rerank=False)
    assert len(hits) == 5 and seen == [("질문", 20)] and info["rerank"] is None and len(info["candidates"]) == 20
    assert search.search_v4({}, "질문", rerank=True)[0][0]["chunk_id"] == "나#0"


def test_negated_phrase_must_stay_as_written():
    bad = "박찬욱 감독이 아닌 영화 감독 봉준호가 쓴 작품은?"
    r = rewrite("그가 각본을 쓴 영화 중 박찬욱이 감독하지 않은 작품은?", BONG, model(bad))
    assert not r["used"] and "부정" in r["reason"]
    assert r["query"] == "봉준호가 각본을 쓴 영화 중 박찬욱이 감독하지 않은 작품은?"


def test_substitution_fixes_particles():
    assert w.substitute("거기서 월퍼드를 연기한 배우는?", [], ["movie:설국열차"]) == "《설국열차》에서 월퍼드를 연기한 배우는?"
    assert w.substitute("그가 쓴 영화는?", ["person:이무영 (영화 감독)"], []) == "이무영이 쓴 영화는?"
    assert w.substitute("그 감독과 일한 배우는?", ["person:강제규"], []) == "강제규와 일한 배우는?"


def test_question_without_reference_is_not_rewritten():
    r = w.rewrite("영화 《기생충》의 본 촬영은 언제 시작했는가?", BONG, KNOWN, "지침", no_call)
    assert r["query"] == r["original"] and r["calls"] == 0 and r["reason"] is None
