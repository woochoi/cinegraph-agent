"""G0 생성, 조회, 답변 연결을 가상 데이터로 검사한다. 실제 영화 자료가 아니다."""
import json

import pytest

from cinegraph.graph import build, query
from cinegraph.graph import answer as ga


def row(h, r, t, doc="문서1", ht="Person", tt="Movie", **props):
    return {"h": h, "r": r, "t": t, "head_type": ht, "tail_type": tt, "props": props, "source_doc": doc,
            "evidence": f"{h} {t}", "origin": "test"}


ROWS = [row("감독가", "DIRECTED", "첫영화"), row("감독가", "DIRECTED", "둘영화"),
        row("배우나", "ACTED_IN", "첫영화"), row("배우나", "ACTED_IN", "첫영화", "문서2"), row("배우나", "ACTED_IN", "둘영화"),
        row("배우다", "ACTED_IN", "첫영화"), row("배우라", "ACTED_IN", "둘영화"), row("감독가", "ACTED_IN", "둘영화"),
        row("외딴이", "ACTED_IN", "섬영화"),
        row("동명인 (배우)", "ACTED_IN", "첫영화"), row("동명인 (감독)", "DIRECTED", "섬영화"),
        row("첫영화", "WON_AWARD", "큰상", ht="Movie", tt="Award"), row("배우나", "WON_AWARD", "큰상", tt="Award"),
        row("작가마", "WROTE", "첫영화")]


@pytest.fixture
def g():
    return build.build_g0(ROWS)[0]


names_of = lambda result: [r["name"] for r in result["rows"]]


def test_g0_drops_wrote_and_keeps_every_source(g):
    graph, stats = build.build_g0(ROWS)
    assert stats["excluded_wrote"] == 1 and graph.number_of_edges() == 13
    assert graph.number_of_edges("person:배우나", "movie:첫영화") == 2  # 두 출처를 모두 보존
    assert {e["source_doc"] for e in graph["person:배우나"]["movie:첫영화"].values()} == {"문서1", "문서2"}
    assert "person:작가마" not in graph
    assert stats["relations"]["ACTED_IN"] == {"edges": 8, "facts": 7}


def test_ids_are_stable_and_reversed_rows_are_turned_around():
    a, b = build.adapt(ROWS)[0], build.adapt(ROWS)[0]
    assert [r["triple_id"] for r in a] == [r["triple_id"] for r in b] and len({r["triple_id"] for r in a}) == len(ROWS)
    turned = build.adapt([row("첫영화", "DIRECTED", "감독가", ht="Movie", tt="Person")])[0][0]
    assert (turned["h"], turned["t"], turned["reversed"]) == ("감독가", "첫영화", True)


def test_missing_values_are_listed_not_dropped_silently():
    good, missing = build.adapt([ROWS[0], ROWS[1] | {"t": ""}, ROWS[2] | {"evidence": None}])
    assert len(good) == 1 and [(m["row"], m["missing"]) for m in missing] == [(1, ["t"]), (2, ["evidence"])]


def test_duplicate_triple_id_is_an_error():
    with pytest.raises(ValueError):
        build.build_g0([ROWS[0] | {"triple_id": "x"}, ROWS[1] | {"triple_id": "x"}])


def test_save_and_load_give_the_same_graph_and_hash(g, tmp_path):
    first = build.save(g, tmp_path / "a.json")
    loaded = build.load(tmp_path / "a.json")
    assert build.save(loaded, tmp_path / "b.json") == first
    assert loaded.number_of_edges("person:배우나", "movie:첫영화") == 2


def test_fixed_g0_is_not_overwritten(tmp_path):
    path = tmp_path / "data/triples/triples.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(ROWS), encoding="utf-8")
    assert build.build("g0", tmp_path)["sha256"] == build.build("g0", tmp_path)["sha256"]
    path.write_text(json.dumps(ROWS[:-3]), encoding="utf-8")
    with pytest.raises(SystemExit):
        build.build("g0", tmp_path)


def test_basic_lookups(g):
    assert names_of(query.credits(g, "movie:첫영화", "DIRECTED")) == ["감독가"]
    assert names_of(query.credits(g, "person:배우나", "ACTED_IN")) == ["둘영화", "첫영화"]
    assert names_of(query.common(g, "person:감독가", "person:배우나")) == ["둘영화", "첫영화"]
    assert len(query.common(g, "person:감독가", "person:배우나")["rows"][1]["triples"]) == 3
    assert names_of(query.awarded_movies(g, "person:배우나", ["ACTED_IN"])) == ["첫영화"]  # 개인 수상은 세지 않음
    assert query.common(g, "person:감독가", "person:외딴이")["status"] == "no_match"


def test_ranking_counts_movies_once_and_keeps_ties(g):
    r = query.ranking(g, "person:감독가", limit=2)
    assert [(x["name"], x["count"], x["rank"]) for x in r["rows"]] == \
        [("배우나", 2, 1), ("동명인 (배우)", 1, 2), ("배우다", 1, 2), ("배우라", 1, 2)]


def test_path_units_and_original_direction(g):
    r = query.path(g, "person:배우다", "person:배우라")
    assert (r["edges"], r["steps"]) == (4, 2) and r["rows"][0]["id"] == "person:배우다"
    edges = [g.get_edge_data(h, t)[k] for h, t, k in ga.edge_keys(g, r["triples"])]
    assert all(e["r"] in ("DIRECTED", "ACTED_IN") for e in edges)
    assert query.path(g, "person:감독가", "person:배우나")["steps"] == 1


def test_path_edge_cases(g):
    assert query.path(g, "person:배우나", "person:외딴이")["status"] == "no_path"
    same = query.path(g, "person:배우나", "person:배우나")
    assert (same["status"], same["edges"], same["steps"]) == ("same", 0, 0)


def plan(g, question):
    return ga.plan(g, question)


@pytest.mark.parametrize("question,intent", [
    ("《첫영화》의 감독은 누구인가?", "directors"), ("첫영화에 출연한 배우는?", "actors"),
    ("감독가와 배우나가 함께한 영화는?", "common"), ("배우나가 출연한 영화 중 상을 받은 작품은?", "awarded_movies"),
    ("감독가와 가장 많이 작업한 배우는?", "ranking"), ("배우다와 배우라는 어떻게 연결돼?", "path"),
    ("첫영화가 받은 상은?", "awards"), ("배우나가 출연한 영화는?", "filmography")])
def test_intents(g, question, intent):
    assert plan(g, question)["intent"] == intent


def test_unanswerable_questions_say_why(g):
    assert plan(g, "《없는영화》의 감독은?")["status"] == "not_found"
    assert plan(g, "동명인과 배우나가 함께한 영화는?")["status"] == "ambiguous"
    assert plan(g, "첫영화의 각본을 쓴 사람은?")["status"] == "unsupported"
    assert plan(g, "감독가가 2010년 이후 감독한 영화는?")["status"] == "unsupported"  # 조건을 몰래 버리지 않는다
    assert plan(g, "《첫영화》와 《없는영화》의 감독은?")["status"] == "not_found"


def no_call(*_, **__):
    raise AssertionError("모델을 부르면 안 된다")


def test_no_result_means_no_generation(g):
    for q in ("《없는영화》의 감독은?", "감독가와 외딴이가 함께한 영화는?", "배우나와 외딴이의 연결 경로는?", "첫영화의 각본은?"):
        assert ga.explain(g, plan(g, q), q, "지침", no_call)["generation_calls"] == 0


def says(text):
    return lambda *_, **__: {"message": {"content": json.dumps({"answer": text}, ensure_ascii=False)}}


def test_model_text_is_used_only_when_it_matches_the_result(g):
    q = "감독가와 배우나가 함께한 영화는?"
    p = plan(g, q)
    ok = "《둘영화》[T1][T3], 《첫영화》[T4][T5]"
    good = ga.explain(g, p, q, "지침", says(f"자료에서 확인된 영화는 2편으로 {ok}입니다."))
    assert good["model_used"] and len(good["citations"]) == 4
    for bad, why in (("《둘영화》[T1][T3]뿐입니다.", "결과 누락"), (f"3편: {ok}", "3편"), (f"{ok}[T99]", "없는 근거"),
                     ("《둘영화》, 《첫영화》입니다.", "근거 표시 없음"), (f"{ok}, 《섬영화》[T4]", "없는 이름")):
        r = ga.explain(g, p, q, "지침", says(bad))
        assert not r["model_used"] and why in r["reason"], (bad, r["reason"])
        assert "둘영화" in r["answer"] and "첫영화" in r["answer"] and "2편" in r["answer"]


def test_swapped_ranking_or_path_text_is_rejected(g):
    q = "감독가와 상위 2명으로 많이 작업한 배우는?"
    found = query.ranking(g, "person:감독가", limit=2) | {"reason": None}
    chosen = ga.pick(found, ga.evidence(g, found["triples"]))
    right = ga.summary(found, chosen)
    check = lambda text, f=found, c=chosen: ga.problem(g, text, f, c, f"질문: {q}\n{ga.summary(f, c)}")
    assert check(right) is None
    assert "배우다" in check(right.replace("배우다 1편(《첫영화》)", "배우다 1편(《둘영화》)"))
    route = query.path(g, "person:배우다", "person:배우라") | {"reason": None}
    marks = ga.pick(route, ga.evidence(g, route["triples"]))
    text = ga.summary(route, marks)
    assert check(text, route, marks) is None
    assert "순서" in check(text.replace("배우다", "잠시").replace("배우라", "배우다").replace("잠시", "배우라"), route, marks)


def test_prompt_holds_only_triples_of_the_result(g):
    q, sent = "감독가와 배우나가 함께한 영화는?", []
    ga.explain(g, plan(g, q), q, "지침", lambda p, body, **_: sent.append(body) or says("x")())
    text = sent[0]["messages"][1]["content"]
    assert "첫영화" in text and "섬영화" not in text and "배우다" not in text


def test_unknown_words_are_reported_not_ignored(g):
    for q, word in (("모르는이가 출연한 감독가의 영화는?", "모르는이"), ("배우나가 출연한 영화 중 다른상 수상작은?", "다른상"),
                    ("첫영화에 출연한 신인 배우는?", "신인")):
        p = plan(g, q)
        assert p["status"] == "unsupported" and word in p["reason"], q


def test_same_person_twice(g):
    assert plan(g, "배우나와 배우나의 연결 경로는?")["status"] == "same"


def test_title_shared_by_two_movies_without_quotes(g):
    assert ga.plan(g, "선물의 감독은?", split={"선물": ["선물 (2001년 영화)", "선물 (2009년 영화)"]})["status"] == "ambiguous"


def test_every_item_shows_proof_of_each_relation(g):
    q = "배우나가 출연한 영화 중 상을 받은 작품은?"
    p = plan(g, q)
    fallback = ga.explain(g, p, q, "지침", says("엉뚱한 말"))
    shown = {e["r"] for e in fallback["evidence"] if e["triple_id"] in fallback["citations"]}
    assert shown == {"ACTED_IN", "WON_AWARD"} and "《첫영화》" in fallback["answer"]
    only_cast = ga.explain(g, p, q, "지침", says("《첫영화》[T1] 1편입니다."))
    assert not only_cast["model_used"] and "WON_AWARD" in only_cast["reason"]
