"""평가 하네스와 사람 판정. 실제 그래프와 문항을 쓰고 답변 모델만 끈다."""
import csv

import pytest

from cinegraph.evaluation import harness, verdicts
from cinegraph.graph import answer as ga
from cinegraph.graph import build

pytestmark = pytest.mark.data


def off(*_, **__):
    raise ConnectionError


@pytest.fixture
def rows(tmp_path):
    return harness.run(out=tmp_path, call=off)


def pick(rows, k):
    return next(r for r in rows if verdicts.key(r) == k)


def test_sixteen_rows_and_required_columns(rows, tmp_path):
    assert sorted(verdicts.key(r) for r in rows) == [f"Q{i}-g{g}" for i in range(1, 9) for g in (0, 1)]
    saved = verdicts.read(tmp_path)
    head = "id,graph_version,actual_answer,actual_ids,actual_path,auto_verdict,human_verdict,human_note,error_stage,latency_ms,generation_calls,retries,run_id"
    assert ",".join(list(saved[0])[:13]) == head and len(saved) == 16
    assert all(r["human_verdict"] == "" and r["review_status"] == "판정 대기" for r in saved)
    assert len((tmp_path / "runs/schema.jsonl").read_text().splitlines()) == 16


def test_expected_results(rows):
    auto = {verdicts.key(r): r["auto_verdict"] for r in rows}
    assert [auto[f"Q{i}-g0"] for i in range(1, 9)] == ["맞음", "맞음", "일부 맞음", "맞음", "틀림", "틀림", "틀림", "틀림"]
    assert [auto[f"Q{i}-g1"] for i in range(1, 9)] == ["맞음", "맞음", "일부 맞음", "맞음", "맞음", "맞음", "맞음", "맞음"]
    assert pick(rows, "Q3-g1")["error_stage"] == "GRAPH" and "추출에서 빠짐" in pick(rows, "Q3-g1")["error_detail"]
    assert "WROTE" in pick(rows, "Q5-g0")["error_detail"]
    assert pick(rows, "Q4-g0")["generation_calls"] == pick(rows, "Q4-g1")["generation_calls"] == 0


def test_groups_keep_empty_categories(rows):
    g = verdicts.groups(rows)
    assert g["둘 다 맞음"] == ["Q1", "Q2", "Q4"] and g["새로 맞힘"] == ["Q5", "Q6", "Q7", "Q8"] and g["오히려 나빠짐"] == []
    assert len(verdicts.groups(rows, "human_verdict")["비교 전"]) == 8


def test_same_edges_give_same_count_and_answer():
    graph = build.load_graph("g0")
    counted = harness.Counted(graph)
    order = ga.interpret(graph, "봉준호와 송강호가 함께한 영화는?")
    assert ga.execute(counted, order) == ga.execute(graph, order) and counted.seen > 0


def test_failed_rows_stay(monkeypatch, tmp_path):
    monkeypatch.setattr(harness, "BUDGET", 1)
    monkeypatch.setattr(harness.Counted.__init__, "__defaults__", (1,))
    rows = harness.run(out=tmp_path, call=off)
    assert len(rows) == 16 and pick(rows, "Q1-g0")["run_status"] == "error" and pick(rows, "Q1-g0")["error_stage"] == "RETRIEVAL"
    assert pick(rows, "Q1-g0")["auto_verdict"] == "틀림"


def test_verdict_survives_rerun_and_history_stays(rows, tmp_path):
    verdicts.save("Q1-g0", "맞음", "원문 머리말 확인", tmp_path)
    verdicts.save("Q1-g0", "틀림", "", tmp_path)
    r = pick(harness.run(out=tmp_path, call=off), "Q1-g0")
    assert (r["human_verdict"], r["review_status"]) == ("틀림", "확정")
    assert len((tmp_path / "human-verdicts.jsonl").read_text().splitlines()) == 2


def test_changed_input_or_answer_needs_review(rows, tmp_path):
    verdicts.save("Q1-g0", "맞음", "메모", tmp_path)
    for field in ("input_hash", "answer_hash"):
        changed = [r | ({field: "x"} if verdicts.key(r) == "Q1-g0" else {}) for r in rows]
        r = pick(verdicts.merge(changed, tmp_path), "Q1-g0")
        assert (r["human_verdict"], r["human_note"], r["review_status"]) == ("맞음", "메모", "재검토")
        assert "Q1" in verdicts.groups([r, pick(rows, "Q1-g1")], "human_verdict")["비교 전"]


def test_verdict_can_return_to_waiting(rows, tmp_path):
    verdicts.save("Q2-g1", "맞음", "", tmp_path)
    verdicts.save("Q2-g1", "", "", tmp_path)
    assert pick(verdicts.read(tmp_path), "Q2-g1")["review_status"] == "판정 대기"
    assert pick(harness.run(out=tmp_path, call=off), "Q2-g1")["human_verdict"] == ""


def test_verdict_typed_into_csv_is_kept(rows, tmp_path):
    def type_in(value):
        table = verdicts.read(tmp_path)
        pick(table, "Q3-g1")["human_verdict"] = value
        with verdicts.paths(tmp_path)[0].open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, list(table[0]))
            w.writeheader()
            w.writerows(table)
    type_in("일부 맞음")
    assert pick(harness.run(out=tmp_path, call=off), "Q3-g1")["review_status"] == "확정"
    type_in("정답")
    with pytest.raises(ValueError, match="Q3-g1"):
        harness.run(out=tmp_path, call=off)
    assert pick(verdicts.read(tmp_path), "Q3-g1")["human_verdict"] == "정답"  # 덮어쓰지 않는다


def test_stale_screen_cannot_overwrite(rows, tmp_path):
    with pytest.raises(ValueError, match="바뀌었"):
        verdicts.save("Q1-g0", "맞음", "", tmp_path, answer_hash="old")


def test_expected_names_are_in_the_sources():
    qs = harness.questions()
    assert len(qs) == 8 and not [q["id"] for q in qs if q["reference_status"].startswith("미확인")]
    assert all(lines for q in qs for _, lines in harness.sources(q))
    assert "휴머니스트" in " ".join(harness.sources(qs[5])[0][1]) and "미술상" in " ".join(dict(harness.sources(qs[2]))["김지운 (영화 감독)"])


def test_unconfirmed_reference_is_not_scored():
    q = harness.questions()[0] | {"reference_status": "미확인"}
    assert harness.judge(build.load_graph("g1"), q, "ok", ["person:봉준호"], "", 1)[0] == "미확인"


def test_wrong_person_is_wrong():
    q, g = harness.questions()[0], build.load_graph("g1")
    assert harness.judge(g, q, "ok", ["person:송강호"], "x -DIRECTED-> y", 1)[0] == "틀림"
    assert harness.judge(g, q, "ok", ["person:봉준호"], "x -ACTED_IN-> y", 1)[0] == "일부 맞음"


@pytest.mark.parametrize("question, graph", [
    ("봉준호 감독과 배우 송강호가 함께한 영화 중 봉준호가 각본도 쓴 작품은 무엇인가?", "g0"),
    ("봉준호와 송강호가 함께한 영화의 원작은?", "g1")])
def test_model_router_cannot_drop_a_condition_the_graph_lacks(question, graph):
    """서비스 실험의 Q8 G0에서 각본 조건이 말없이 빠지고 4편이 정상 답변으로 나왔다."""
    import json
    from cinegraph.agent.service import Agent
    plan = {"intent": "COMPOSITE", "entity_ids": ["person:봉준호", "person:송강호"], "steps": [], "clarification": None}
    s = Agent(graph, call=lambda *_: {"message": {"content": json.dumps(plan)}}).route_only(question)
    assert s["llm_calls"]["routing"] == 1 and s["strategy"] == "hybrid_search"


def test_service_check_counts_names_that_should_not_be_there():
    q, g = harness.questions()[7], build.load_graph("g0")
    assert harness.names_in(g, q, "《기생충》, 《설국열차》") == (2, 2, [])
    assert harness.names_in(g, q, "《괴물》, 《기생충》, 《살인의 추억》, 《설국열차》")[2] == ["괴물", "살인의 추억"]
