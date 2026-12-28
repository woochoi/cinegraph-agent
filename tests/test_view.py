"""그래프 화면이 같은 규칙으로 잘리고, 원문이 HTML로 실행되지 않는지 검사한다."""
import re

from cinegraph.graph import build
from cinegraph.visualization import graph_view as gv
from test_v5 import row
from test_v7 import DATA

g0 = build.build_g0(DATA)[0]
g1 = build.build_g1(g0, DATA)
S = "person:감독가"


def test_same_rule_same_places():
    a, b = gv.compare(g0, g1, S, 1, 30), gv.compare(g0, g1, S, 1, 30)
    assert a["html"] == b["html"]
    assert len({re.search(r"network.moveTo.*?},60", h)[0] for h in a["html"]}) == 1  # 배율과 중심도 같다
    both = set(a["views"][0]["nodes"]) & set(a["views"][1]["nodes"])
    assert S in both and len(both) > 1
    for n in both:  # 공통 노드는 두 파일에서 좌표가 같다
        x, y = a["places"][n]
        assert all(re.search(rf'"x": {x}, "y": {y}', h) for h in a["html"])


def test_new_shortcut_brings_people_into_radius_one():
    v0, v1 = gv.compare(g0, g1, S, 1, 30)["views"]
    assert not any(n.startswith("person:") and n != S for n in v0["nodes"])
    assert "person:배우나" in v1["nodes"] and any(r == "WORKED_WITH" for *_, r in v1["links"])


def test_limit_counts_what_was_cut():
    v = gv.neighborhood(g1, S, 2, 4)
    assert len(v["nodes"]) == 4 and v["nodes"][0] == S and v["found"] == 4 + v["cut"] and sum(v["cut_kinds"].values()) == v["cut"]


def test_stats_separate_whole_and_shown():
    rows = {(r["구분"], r["항목"]): r for r in gv.compare(g0, g1, S, 1, 3)["stats"]}
    assert rows["노드", "합계"]["G1 전체"] == g1.number_of_nodes() and rows["노드", "합계"]["G1 화면"] == 3
    assert rows["엣지", "합계"]["G0 전체"] == g0.number_of_edges()


def test_start_falls_back_and_says_why():
    assert gv.choose_start(g1, S, "WORKED_WITH") == (S, None)
    node, why = gv.choose_start(g1, "person:없는사람", "WORKED_WITH")
    assert node in g1 and "없는사람" in why
    assert "협업" in gv.choose_start(g0, S, "WORKED_WITH")[1]


def test_text_from_documents_cannot_run():
    bad = "</script><img src=x onerror=alert(1)>"
    g = build.build_g0(DATA + [row("감독가", "DIRECTED", bad)])[0]
    html = gv.compare(g, g, S)["html"][0]
    assert "<img src=x" not in html and "onerror=alert" in html
    assert not re.search(r'(?:src|href)="(?:https?:|\.\./)', html)


def test_selected_evidence_stands_out():
    keys = [k for *_, k, e in g0.edges(keys=True, data=True) if e["r"] in ("DIRECTED", "ACTED_IN")]
    html = gv.evidence_view(g0, keys, keys[:1])
    assert html.count('"width": 5') == 1 and gv.FADED in html
