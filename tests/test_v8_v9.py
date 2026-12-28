"""근거 상태, 재검색 한도, 출력 전 검증, 복합 질문 계획을 모의 도구로 검사한다."""
import json

import pytest

from cinegraph.agent import planner
from cinegraph.graph import answer as ga
from cinegraph.graph import query
from test_v7 import HITS, Model, agent, nodes


def hit(i, score, doc="첫영화", text="가난한 가족 이야기"):
    return {"chunk_id": f"{doc}#{i}", "doc": doc, "section": "줄거리", "text": text, "score": 1.0, "rerank_score": score}


class Search:
    """부를 때마다 다음 결과를 준다. 입력을 모두 남긴다."""
    def __init__(self, *results):
        self.results, self.inputs = list(results), []

    def __call__(self, question, query=None, scope=(), earlier=()):
        self.inputs.append((question, query, tuple(scope)))
        found = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(found, Exception):
            raise found
        return found, {"used": True}


Q = "가난한 가족의 줄거리를 다룬 영화는?"


def test_good_evidence_needs_no_retry():
    s = Search([hit(1, 0.9)])
    r = agent(hybrid_search=s).invoke(Q)
    assert (r["status"], r["retry_count"], len(s.inputs)) == ("ok", 0, 1)


def test_partial_then_recovered():
    s, model = Search([hit(5, 0.2)], [hit(1, 0.9)]), Model()
    r = agent(model, hybrid_search=s).invoke(Q)
    assert (r["status"], r["retry_count"], r["llm_calls"]["answer"]) == ("ok", 1, 1)
    assert s.inputs[0] != s.inputs[1]  # 같은 요청을 반복하지 않는다
    assert nodes(r).count("text_search") == 2 and nodes(r).count("parse") == 1


def test_repeated_failure_stops_after_one_retry_without_generation():
    s, model = Search([hit(5, 0.1)]), Model()
    r = agent(model, hybrid_search=s).invoke(Q)
    assert (r["status"], r["retry_count"], len(s.inputs), model.calls) == ("empty", 1, 2, [])


def test_empty_makes_no_retry_and_no_generation():
    s, model = Search([]), Model()
    r = agent(model, hybrid_search=s).invoke(Q)
    assert (r["status"], r["retry_count"], model.calls) == ("empty", 0, [])


def test_entity_missing_from_documents_is_partial():
    s = Search([hit(1, 0.9)], [hit(1, 0.9), hit(0, 0.8, "배우다", "배우다의 데뷔")])
    r = agent(Model(answer="첫영화 이야기 [첫영화#1]"), hybrid_search=s).invoke("배우다가 데뷔한 계기는?")
    assert r["retry_count"] == 1 and s.inputs[1][2] == ("person:배우다",) and r["status"] == "ok"


def test_model_timeout_and_tool_error_are_errors():
    class Slow(Model):
        def __call__(self, *a, **k):
            raise TimeoutError
    r = agent(Slow()).invoke(Q)
    assert r["status"] == "error" and "오류" in r["answer"] and "TimeoutError" in r["reason"]
    r = agent(Slow()).invoke("감독가와 배우나가 함께한 영화는?")  # 확정 결과가 있으면 모델 없이도 답한다
    assert r["status"] == "ok" and "《첫영화》" in r["answer"]
    r = agent(hybrid_search=Search(RuntimeError())).invoke(Q)
    assert r["status"] == "error" and r["llm_calls"]["answer"] == 0 and r["retry_count"] == 0


def test_only_supported_lines_are_shown():
    text = "첫영화는 가난한 가족 이야기다 [첫영화#1]\n제작비는 900억이다 [첫영화#1]\n《섬영화》도 같다 [첫영화#1]\n모두 5편이다 [첫영화#1]\n가족이다 [없는문서#9]"
    r = agent(Model(answer=text), hybrid_search=Search([hit(1, 0.9)])).invoke(Q)
    assert r["status"] == "partial" and r["answer"].startswith("첫영화는 가난한")
    assert all(x not in r["answer"] for x in ("900", "섬영화", "5편", "없는문서")) and "4개" in r["answer"]


def test_wrong_citation_only_is_withheld():
    r = agent(Model(answer="가족이다 [없는문서#9]"), hybrid_search=Search([hit(1, 0.9)])).invoke(Q)
    assert r["status"] == "unverified" and "가족이다" not in r["answer"]


def test_model_saying_not_found_counts_as_empty():
    r = agent(Model(answer="자료에서 그 내용은 확인되지 않았습니다. [첫영화#1]"), hybrid_search=Search([hit(1, 0.9)])).invoke(Q)
    assert r["status"] == "empty"


def test_lost_proof_is_replaced_or_the_item_is_removed():
    q = "감독가와 배우나의 공동 작품 중 수상작은?"
    a = agent()
    lost = set()
    a.locate = lambda e: {"found": e["triple_id"] not in lost, "chunk_id": None, "section": ""}
    lost.add(a.invoke(q)["triples"][0]["triple_id"])
    r = a.invoke(q)  # 첫영화의 감독 근거는 하나뿐이라 대신할 것이 없다
    assert (r["status"], r["retry_count"]) == ("unverified", 1) and "《첫영화》" not in r["answer"]


def test_audit_catches_wrong_counts_ties_and_broken_paths():
    g = agent().graph
    good = query.ranking(g, "person:감독가", limit=2)
    assert ga.audit(g, good) is None
    assert ga.audit(g, good | {"rows": [good["rows"][0] | {"count": 9}] + good["rows"][1:]})
    tied = query.ranking(g, "person:배우나", limit=9, partner="ACTED_IN", own="ACTED_IN")
    assert ga.audit(g, tied | {"rows": tied["rows"][:-1]}) and ga.audit(g, tied) is None
    p = query.path(g, "person:배우다", "person:배우나")
    assert ga.audit(g, p) is None and ga.audit(g, p | {"rows": [p["rows"][0], p["rows"][2]], "edges": 1})


# 계획
IDS = ["person:감독가"]
TEXT = "감독가가 감독한 영화 중 가난한 가족을 다룬 것은?"


def step(i, tool, ids=(), after=(), relation=None, query=None):
    return {"id": i, "tool": tool, "entity_ids": list(ids), "relation": relation, "query": query, "after": list(after)}


GOOD = [step(1, "graph_lookup", IDS, relation="DIRECTED"), step(2, "hybrid_search", after=[1], query="가난한 가족")]


@pytest.mark.parametrize("steps,why", [
    ([GOOD[0], step(2, "hybrid_search", after=[2])], "순서"), ([GOOD[1] | {"id": 1, "after": [2]}, GOOD[0] | {"id": 2}], "순서"),
    ([GOOD[0] | {"entity_ids": ["person:지어낸이"]}, GOOD[1]], "개체"), ([GOOD[0] | {"relation": "ACTED_IN"}, GOOD[1]], "관계"),
    ([GOOD[0]], "문서"), ([GOOD[1] | {"id": 1, "after": []}], "개체"), ([GOOD[0], GOOD[1] | {"query": "우주 전쟁"}], "낱말"),
    ([GOOD[0], step(2, "hybrid_search", query="가난한 가족")], "앞 단계"), ([GOOD[0], GOOD[0] | {"id": 2}, GOOD[1] | {"id": 3}], "반복")])
def test_bad_plans_are_refused(steps, why):
    assert why in planner.problem(planner.TaskPlan.model_validate({"steps": steps}), TEXT, IDS)


def test_good_plan_passes_and_more_than_four_steps_is_refused():
    assert planner.problem(planner.TaskPlan.model_validate({"steps": GOOD}), TEXT, IDS) is None
    with pytest.raises(ValueError):
        planner.TaskPlan.model_validate({"steps": [step(i, "awards") for i in range(1, 6)]})


class Planning(Model):
    def __init__(self, plan, **k):
        super().__init__(**k)
        self.plan = plan

    def __call__(self, path, body, **k):
        if "PlanStep" in str(body.get("format")):
            self.calls.append("plan")
            if isinstance(self.plan, Exception):
                raise self.plan
            return {"message": {"content": json.dumps({"steps": self.plan})}}
        return super().__call__(path, body, **k)


def test_dependent_steps_pass_movie_ids_on():
    s, model = Search([hit(1, 0.9)]), Planning(GOOD)
    r = agent(model, hybrid_search=s).invoke(TEXT)
    assert r["status"] == "ok" and r["intent"] == "COMPLEX" and r["plan_source"] == "모델"
    assert s.inputs[0][2] == ("movie:둘영화", "movie:셋영화", "movie:첫영화")  # 1단계 결과만 찾는다
    assert r["llm_calls"] == {"routing": 0, "planning": 1, "answer": 1}
    assert "총 3편" in r["answer"] and "[첫영화#1]" in r["answer"]


@pytest.mark.parametrize("bad", [TimeoutError(), [GOOD[0]], [step(1, "shell")]])
def test_rule_plan_is_used_and_named_when_model_plan_fails(bad):
    r = agent(Planning(bad), hybrid_search=Search([hit(1, 0.9)])).invoke(TEXT)
    assert r["status"] == "ok" and r["plan_source"].startswith("규칙") and [p["tool"] for p in r["plan"]] == ["graph_lookup", "hybrid_search"]


def test_independent_searches_and_retry_only_the_weak_one():
    inputs = []

    def search(question, query=None, scope=(), earlier=()):
        inputs.append(tuple(scope))
        if tuple(scope) == ("movie:첫영화",):
            return [hit(1, 0.9)], {}
        return [hit(3, 0.8, "둘영화") if inputs.count(tuple(scope)) == 2 else hit(2, 0.1, "둘영화")], {}
    r = agent(Planning(TimeoutError(), answer="가난한 가족 [첫영화#1] [둘영화#3]"), hybrid_search=search).invoke("《첫영화》와 《둘영화》는 가족을 각각 어떻게 다루나?")
    assert r["status"] == "ok" and r["retry_count"] == 1
    assert len(inputs) == 3 and inputs[2] == ("movie:둘영화",)


def test_empty_first_step_stops_the_plan():
    s, model = Search([hit(1, 0.9)]), Planning(TimeoutError())
    r = agent(model, hybrid_search=s).invoke("외딴이가 감독한 영화 중 가난한 가족을 다룬 것은?")
    assert r["status"] == "empty" and s.inputs == [] and r["llm_calls"]["answer"] == 0


def test_second_half_of_a_question_is_not_dropped():
    r = agent(Planning(TimeoutError()), hybrid_search=Search([hit(1, 0.9)])).invoke("배우다와 배우나는 어떤 경로로 이어지고, 배우다는 어떻게 배우가 되었나?")
    assert [p["tool"] for p in r["plan"]] == ["shortest_path", "hybrid_search"]


def test_v7_mode_keeps_old_behaviour():
    from cinegraph.agent.service import Agent
    a = agent(hybrid_search=Search([hit(5, 0.1)]))
    a.version = "v7"
    r = a.invoke("가난한 가족의 줄거리를 다룬 영화는?")
    assert r["retry_count"] == 0 and r["llm_calls"]["answer"] == 1


def two(*_, **__):
    return [hit(1, 0.9), hit(4, 0.8, "첫영화", "1998년에 찍었다")], {}


@pytest.mark.parametrize("text", ["가난한 가족이다 [D1, D2]", "가난한 가족이다 [D1][D2]", "가난한 가족이다: D1, D2", "1998년 작품이다 (D1, D2)"])
def test_short_labels_become_real_document_ids(text):
    r = agent(Model(answer=text), hybrid_search=two).invoke(Q)
    assert r["status"] == "ok" and r["citations"] == ["첫영화#1", "첫영화#4"], r["answer"]
    assert "[첫영화#1]" in r["answer"] and "D1" not in r["answer"]


def test_unknown_short_label_is_refused():
    r = agent(Model(answer="가난한 가족이다 [D7]"), hybrid_search=two).invoke(Q)
    assert r["status"] == "unverified"


def test_title_with_commas_is_recognised():
    rows = [hit(1, 0.9, "좋은 놈, 나쁜 놈", "《좋은 놈, 나쁜 놈》은 만주 이야기")]
    r = agent(Model(answer="만주 이야기는 《좋은 놈, 나쁜 놈》이다 [D1]"), hybrid_search=lambda *a, **k: (rows, {})).invoke(Q)
    assert r["status"] == "ok", r["dropped"]


def test_absence_is_not_claimed_as_a_fact():
    r = agent(Model(answer="마지막 작품이므로 속편이 존재하지 않습니다 [D1]\n- 첫영화 [D1]"), hybrid_search=two).invoke(Q)
    assert r["status"] == "empty" and "존재하지 않" not in r["answer"]


def test_partly_found_answer_is_kept():
    text = "첫영화의 촬영 시기는 확인되었으나 다른 작품의 시기는 확인할 수 없습니다.\n- 첫영화: 1998년 (D2)"
    r = agent(Model(answer=text), hybrid_search=two).invoke(Q)
    assert r["status"] == "ok" and "1998년" in r["answer"], r["reason"]


@pytest.mark.parametrize("text", ["검색된 자료에서 확인된 작품: [D1], [D2]\n결론: 별명은 자료에서 확인되지 않았습니다.",
                                  "자료의 범위는 넓으나 별명은 확인되지 않았습니다. [D1]"])
def test_not_found_conclusion_after_a_scope_line_is_empty(text):
    assert agent(Model(answer=text), hybrid_search=two).invoke(Q)["status"] == "empty"


def test_model_is_asked_only_for_the_part_python_did_not_answer():
    seen = []

    class Spy(Planning):
        def __call__(self, path, body, **k):
            seen.append(body["messages"][-1]["content"])
            return super().__call__(path, body, **k)
    agent(Spy(TimeoutError()), hybrid_search=Search([hit(1, 0.9)])).invoke("배우다와 배우나는 어떤 경로로 이어지고, 배우다는 어떻게 배우가 되었나?")
    assert "배우다는 어떻게 배우가 되었나" in seen[-1] and "경로" not in seen[-1]


def test_unfinished_generation_says_so():
    class Cut(Model):
        def __call__(self, *a, **k):
            return {"message": {"content": ""}, "done_reason": "length"}
    r = agent(Cut(), hybrid_search=two).invoke(Q)
    assert r["status"] == "unverified" and "끝맺지" in r["answer"]


@pytest.mark.xfail(strict=True, reason="남은 문제 F11: 인용한 문장이 다른 영화의 이야기인지는 검사하지 못한다")
def test_number_of_another_film_is_not_accepted():
    """P02의 R15. 배우 문서의 '이 영화는 514만명'을 질문한 영화의 관객 수로 답했다."""
    s = Search([hit(1, 0.9), hit(18, 0.8, "배우나", "이 영화는 전국 관객수는 514만명")])
    r = agent(Model(answer="《첫영화》의 전국 관객 수는 514만명이다 [배우나#18]"), hybrid_search=s).invoke("《첫영화》의 전국 관객 수는 몇 명인가?")
    assert "514" not in r["answer"]
