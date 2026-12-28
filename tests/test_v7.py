"""라우팅과 상태 전이를 가상 그래프와 모의 도구로 검사한다. 실제 모델과 자료를 쓰지 않는다."""
import json

import pytest

from cinegraph.agent.service import Agent, RouterPlan
from cinegraph.graph import answer as ga
from cinegraph.graph import build
from test_v6 import ROWS
from test_v5 import row

DATA = ROWS + [row("첫영화", "WON_AWARD", "큰상", ht="Movie", tt="Award"), row("외딴이", "ACTED_IN", "섬영화")]
HITS = [{"chunk_id": "첫영화#1", "doc": "첫영화", "section": "줄거리", "text": "가난한 가족 이야기", "score": 1.0}]


class Model:
    """모의 모델. 라우터 호출과 답변 호출을 구별해 센다."""
    def __init__(self, route=None, answer="첫영화가 맞습니다 [첫영화#1]"):
        self.route, self.answer, self.calls = route, answer, []

    def __call__(self, path, body, **_):
        kind = "route" if "steps" in str(body.get("format")) else "graph" if body.get("format") else "text"
        self.calls.append(kind)
        if kind == "route":
            if isinstance(self.route, Exception):
                raise self.route
            return {"message": {"content": self.route if isinstance(self.route, str) else json.dumps(self.route)}}
        return {"message": {"content": json.dumps({"answer": "엉뚱"}) if kind == "graph" else self.answer}, "done_reason": "stop"}


def agent(model=None, **tools):
    g1 = build.build_g1(build.build_g0(DATA)[0], DATA)
    a = Agent(call=model or Model(), graph=g1, titles=set(), aliases={"movies": {}, "split_movies": {}},
              locate=lambda e: {"found": True, "chunk_id": f"{e['source_doc']}#0", "section": "머리말"},
              known={"persons": [], "movies": {}, "titles": []})
    a.tools["hybrid_search"] = lambda q, *a, **k: (HITS, {"used": False})
    a.tools.update(tools)
    return a


def nodes(r):
    return [t["node"] for t in r["tool_trace"]]


@pytest.mark.parametrize("question,intent,tool", [
    ("첫영화의 감독은?", "FACT", "graph_lookup"), ("배우다와 배우나의 연결 경로는?", "PATH", "shortest_path"),
    ("감독가와 가장 많이 작업한 배우는?", "RANK", "rank_actors"),
    ("감독가와 배우나가 함께한 영화는?", "INTERSECTION", "common_movies"),
    ("가난한 가족의 줄거리를 다룬 영화는?", "SEMANTIC", "hybrid_search"),
    ("배우나가 첫영화에 출연했다는 근거는?", "VERIFY", "evidence_lookup"),
    ("감독가와 배우나의 공동 작품 중 수상작은?", "COMPOSITE", "common_movies")])
def test_each_intent_uses_its_tool(question, intent, tool):
    model = Model()
    r = agent(model).invoke(question)
    assert (r["intent"], r["status"]) == (intent, "ok"), r["reason"]
    assert tool in [t.get("tool") for t in r["tool_trace"]] and "route" not in model.calls


@pytest.mark.parametrize("intent,question,tool", [
    ("PATH", "배우다와 배우나의 연결 경로는?", "shortest_path"), ("RANK", "감독가와 가장 많이 작업한 배우는?", "rank_actors"),
    ("INTERSECTION", "감독가와 배우나가 함께한 영화는?", "common_movies"), ("FACT", "첫영화의 감독은?", "graph_lookup"),
    ("SEMANTIC", "줄거리를 알려줘", "hybrid_search")])
def test_tool_failure_is_not_reported_as_missing_data(intent, question, tool):
    def broken(*_, **__):
        raise RuntimeError("고장")
    r = agent(**{tool: broken}).invoke(question)
    assert r["status"] == "error" and "오류" in r["answer"] and r["llm_calls"]["answer"] == 0
    assert nodes(r)[-1] == "hold"


def test_composite_runs_steps_in_order():
    r = agent().invoke("감독가와 배우나의 공동 작품 중 수상작은?")
    assert nodes(r) == ["parse", "resolve", "route", "graph_search", "evidence_lookup", "check", "compose", "verify"]
    assert r["movie_ids"] == ["movie:첫영화"] and r["documents"]


def test_holds_are_told_apart_and_call_no_model():
    model = Model()
    a = agent(model)
    want = {"《없는영화》의 감독은?": "empty", "감독가와 외딴이가 함께한 영화는?": "empty", "그 사람이 감독한 영화는?": "ambiguous",
            "그 근거를 보여 줘": "ambiguous", "감독가가 2010년 이후 감독한 영화는 몇 편인가?": "unsupported"}
    for q, status in want.items():
        r = a.invoke(q)
        assert r["status"] == status, (q, r["status"])
    assert model.calls == []


def test_cast_of_a_directors_films_is_not_his_own_filmography():
    g1 = build.build_g1(build.build_g0(DATA)[0], DATA)
    assert ga.plan(g1, "감독가 영화에 출연한 배우는?")["status"] == "unsupported"


ROUTE = {"intent": "INTERSECTION", "entity_ids": ["person:감독가", "person:배우나"], "steps": ["common_movies"], "clarification": None}


def test_model_routes_only_when_rules_cannot():
    model = Model(ROUTE)
    r = agent(model).invoke("감독가와 배우나가 뭉친 영화는?")
    assert r["intent"] == "INTERSECTION" and r["movie_ids"] == ["movie:둘영화", "movie:첫영화"]
    assert model.calls.count("route") == 1 and r["llm_calls"]["routing"] == 1


@pytest.mark.parametrize("bad", ["글자", {**ROUTE, "entity_ids": ["person:지어낸이"]}, {**ROUTE, "steps": ["rm -rf"]},
                                 {**ROUTE, "intent": "HACK"}, {**ROUTE, "extra": 1}, {**ROUTE, "steps": ["awards"] * 5}, TimeoutError()])
def test_bad_model_plan_is_refused_and_falls_back_to_documents(bad):
    r = agent(Model(bad)).invoke("감독가와 배우나가 뭉친 영화는?")
    assert r["strategy"] == "hybrid_search" and r["route_note"]


def test_model_cannot_drop_a_name_it_did_not_understand():
    r = agent(Model({**ROUTE, "intent": "RANK", "entity_ids": ["person:감독가"]})).invoke("홍길동이 뭉친 감독가 영화는?")
    assert r["strategy"] == "hybrid_search"  # '홍길동'을 버리고 순위를 내면 안 된다


def test_schema_limits_tools():
    with pytest.raises(ValueError):
        RouterPlan.model_validate({**ROUTE, "steps": ["shell"]})


def test_session_carries_only_what_the_next_question_needs():
    a = agent()
    first = a.invoke("감독가와 배우나가 함께한 영화는?")
    assert set(first["session"]) == {"confirmed_entities", "previous_movie_ids", "previous_triples"}
    second = a.invoke("그중 상을 받은 작품은?", first["session"])
    assert second["intent"] == "COMPOSITE" and second["movie_ids"] == ["movie:첫영화"]
    proof = a.invoke("그 근거를 보여 줘", second["session"])
    assert proof["intent"] == "VERIFY" and proof["triples"] and proof["llm_calls"] == {"routing": 0, "planning": 0, "answer": 0}
    fresh = a.invoke("그중 상을 받은 작품은?")
    assert fresh["status"] == "ambiguous" and not fresh["triples"]  # 세션을 주지 않으면 앞 질문이 섞이지 않는다


def test_pronoun_follow_up():
    a = agent()
    s = a.invoke("셋영화의 감독은?")["session"]
    r = a.invoke("그 사람이 배우나와 함께 만든 영화는?", s)
    assert r["rewritten_query"].startswith("감독가가") and r["movie_ids"] == ["movie:둘영화", "movie:첫영화"]


def test_document_answer_without_valid_citation_is_withheld():
    r = agent(Model(answer="근거 없이 단정합니다")).invoke("가난한 가족의 줄거리를 다룬 영화는?")
    assert r["status"] == "unverified" and "단정" not in r["answer"]


def test_mermaid_shows_every_node():
    text = agent().mermaid()
    for n in ("parse", "resolve", "route", "graph_search", "text_search", "evidence_lookup", "check", "compose", "verify", "hold"):
        assert n in text


def test_route_only_stops_before_lookup():
    def broken(*_):
        raise AssertionError("조회하면 안 된다")
    r = agent(graph_lookup=broken).route_only("첫영화의 감독은?")
    assert r["intent"] == "FACT" and nodes(r) == ["parse", "resolve", "route"]


def test_model_cannot_add_an_award_condition():
    r = agent(Model({**ROUTE, "intent": "COMPOSITE"})).invoke("감독가와 배우나가 뭉친 영화는?")
    assert r["intent"] == "INTERSECTION" and r["movie_ids"] == ["movie:둘영화", "movie:첫영화"]
    assert "뭉친" in r["route_note"]


def test_verb_endings_of_known_words_are_understood():
    assert agent().invoke("배우다하고 배우나는 어떤 관계로 연결되나요?")["intent"] == "PATH"


def test_phrases_found_by_the_paraphrased_set():
    assert agent().invoke("감독가 영화에 자주 나오는 배우가 누구인지 알려줘")["intent"] == "RANK"
    assert agent().invoke("감독가와 배우나가 둘 다 출연한 영화가 몇 편인지 알려줘")["intent"] == "INTERSECTION"


def test_instruction_lines_do_not_leak_into_the_answer():
    a = agent()
    line = a.instructions.splitlines()[1]
    a.call = Model(answer=f"{line}\n첫영화입니다 [첫영화#1]")
    assert a.invoke("가난한 가족의 줄거리를 다룬 영화는?")["answer"] == "첫영화입니다 [첫영화#1]"
