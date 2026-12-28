"""G1의 파생 관계와 각본 조회를 가상 데이터로 검사한다. 실제 영화 자료가 아니다."""
import json

import pytest

from cinegraph.graph import answer as ga
from cinegraph.graph import build, query
from test_v5 import row, says

# 플레이북의 가상 회귀 자료: D는 M1, M2를 연출하고 A는 M1에 출처가 둘, M2에 하나, B는 M1에만 나온다
SMALL = [row("D", "DIRECTED", "M1"), row("D", "DIRECTED", "M2"), row("A", "ACTED_IN", "M1"),
         row("A", "ACTED_IN", "M1", "문서2"), row("A", "ACTED_IN", "M2"), row("B", "ACTED_IN", "M1")]
ROWS = [row("감독가", "DIRECTED", "첫영화"), row("감독가", "DIRECTED", "둘영화"), row("감독가", "DIRECTED", "셋영화"),
        row("배우나", "ACTED_IN", "첫영화"), row("배우나", "ACTED_IN", "둘영화"), row("감독가", "ACTED_IN", "둘영화"),
        row("배우다", "ACTED_IN", "첫영화"),
        row("감독가", "WROTE", "첫영화"), row("작가마", "WROTE", "첫영화"), row("작가바", "WROTE", "셋영화"),
        row("작가마", "WROTE", "넷영화")]


def g1_of(rows):
    return build.build_g1(build.build_g0(rows)[0], rows)


def derived(g):
    return {(e["h"], e["r"], e["t"]): e for *_, e in g.edges(data=True) if e["origin"] == "derived"}


def test_playbook_regression():
    g0 = build.build_g0(SMALL)[0]
    g1 = build.build_g1(g0, SMALL)
    d = derived(g1)
    assert g0.number_of_edges() == 6 and len(d) == 3 and g1.number_of_edges() == 9
    assert {k: v["count"] for k, v in d.items()} == {
        ("D", "WORKED_WITH", "A"): 2, ("D", "WORKED_WITH", "B"): 1, ("A", "CO_STARRED_WITH", "B"): 1}
    edge = d["D", "WORKED_WITH", "A"]
    assert edge["movie_ids"] == ["movie:M1", "movie:M2"] and len(edge["evidence"]["movie:M1"]) == 3
    assert edge["source_docs"] == ["문서1", "문서2"] and edge["version"]


def test_g0_is_untouched_and_rebuild_adds_nothing(tmp_path):
    g0 = build.build_g0(SMALL)[0]
    before = build.save(g0, tmp_path / "a.json")
    g1 = build.build_g1(g0, SMALL)
    assert build.save(g0, tmp_path / "b.json") == before
    again = build.build_g1(g1, SMALL)  # 이미 만든 G1에 다시 적용해도 그대로다
    assert build.save(g1, tmp_path / "c.json") == build.save(again, tmp_path / "d.json")


def test_changed_source_replaces_old_counts():
    g1 = g1_of(SMALL)
    fewer = [r for r in SMALL if not (r["h"] == "A" and r["t"] == "M2")]
    assert derived(g1_of(fewer))["D", "WORKED_WITH", "A"]["count"] == 1
    assert derived(g1)["D", "WORKED_WITH", "A"]["count"] == 2


def test_no_self_relation_and_wrote_is_marked_as_extracted():
    g = g1_of(ROWS)
    assert all(h != t for h, _, t in derived(g))
    wrote = [e for *_, e in g.edges(data=True) if e["r"] == "WROTE"]
    assert len(wrote) == 4 and all(e["origin"] == "test" and e["evidence"] for e in wrote)


@pytest.mark.parametrize("own,partner", [("DIRECTED", "ACTED_IN"), ("ACTED_IN", "DIRECTED"), ("ACTED_IN", "ACTED_IN")])
def test_derived_ranking_equals_counting_on_g0(own, partner):
    g0 = build.build_g0(ROWS)[0]
    g1 = build.build_g1(g0, ROWS)
    keep = lambda r: [(x["id"], x["count"], x["rank"], x["movies"], sorted(x["triples"])) for x in r["rows"]]
    for person in (n for n in g0 if n.startswith("person:")):
        assert keep(query.ranking(g0, person, partner, 99, own)) == keep(query.ranking(g1, person, partner, 99, own))


def test_path_is_not_shortened_by_new_relations():
    g0 = build.build_g0(ROWS)[0]
    g1 = build.build_g1(g0, ROWS)
    a, b = "person:배우나", "person:배우다"
    assert query.path(g0, a, b)["edges"] == query.path(g1, a, b)["edges"] == 2
    assert query.path(g1, a, "person:작가마")["status"] == "no_path"


names = lambda p: [r["name"] for r in p["rows"]]


@pytest.mark.parametrize("question,expected", [
    ("《첫영화》의 각본을 쓴 사람은 누구인가?", ["감독가", "작가마"]),
    ("작가마가 각본을 쓴 영화는 무엇인가?", ["넷영화", "첫영화"]),
    ("감독가가 감독한 영화에 각본가로 참여한 다른 사람은 누구인가?", ["작가마", "작가바"]),
    ("감독가 감독과 배우 배우나가 함께한 영화 중 감독가가 각본도 쓴 작품은 무엇인가?", ["첫영화"]),
    ("감독가가 감독하고 각본도 쓴 영화는?", ["첫영화"]),
    ("배우나와 가장 많이 함께 출연한 배우는?", ["감독가", "배우다"])])
def test_new_questions(question, expected):
    p = ga.plan(g1_of(ROWS), question)
    assert p["status"] == "ok" and names(p) == expected


def test_g0_still_refuses_writers():
    assert ga.plan(build.build_g0(ROWS)[0], "《첫영화》의 각본을 쓴 사람은?")["status"] == "unsupported"


def test_writer_text_must_keep_the_right_film():
    g, q = g1_of(ROWS), "감독가가 감독한 영화에 각본가로 참여한 다른 사람은 누구인가?"
    p = ga.plan(g, q)
    r = ga.explain(g, p, q, "지침", says("작가마(《셋영화》) [T1][T2], 작가바(《첫영화》) [T3][T4]"))
    assert not r["model_used"] and "작품" in r["reason"]
    assert "작가마(《첫영화》)" in r["answer"] and "작가바(《셋영화》)" in r["answer"]


def test_build_g1_needs_matching_g0(tmp_path):
    path = tmp_path / "data/triples/triples.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(ROWS), encoding="utf-8")
    build.build("g0", tmp_path)
    assert build.build("g1", tmp_path)["sha256"] == build.build("g1", tmp_path)["sha256"]
    path.write_text(json.dumps(ROWS[:-1]), encoding="utf-8")
    with pytest.raises(SystemExit):
        build.build("g1", tmp_path)


def test_g1_does_not_inherit_lookup_cache():
    g0 = build.build_g0(ROWS)[0]
    query.has_relation(g0, "WROTE"), query.name_index(g0)
    g1 = build.build_g1(g0, ROWS)
    assert query.has_relation(g1, "WROTE") and ("Person", "작가마") in query.name_index(g1)
