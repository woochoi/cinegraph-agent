"""성능 지표와 실패 기록."""
import re
import socket
from pathlib import Path

import pytest

from cinegraph.evaluation import performance as p

ROOT = Path(__file__).resolve().parents[1]


def test_three_answers_two_found():
    """정답 문서 3개, 상위 5개에 2개. Recall은 2/3, Precision은 2/5다."""
    m = p.metrics(["가", "정답1", "나", "정답2", "다", "정답3"], {"정답1", "정답2", "정답3"})
    assert m["recall"] == pytest.approx(2 / 3) and m["precision"] == pytest.approx(2 / 5)
    assert m["hit"] and m["rr"] == 1 / 2


def test_chunks_of_one_document_count_once():
    m = p.metrics(["정답"] * 5 + ["가", "나", "다", "라", "마"], {"정답"})
    assert (m["recall"], m["precision"], m["rr"]) == (1, 1 / 5, 1)


def test_missed_and_short_results():
    assert p.metrics(["가", "나", "다", "라", "마", "정답"], {"정답"}) == {"recall": 0, "precision": 0, "hit": False, "rr": 0}
    assert p.metrics(["정답"], {"정답"})["precision"] == 1 / 5


def test_question_without_answer_is_not_scored_as_zero():
    with pytest.raises(ValueError, match="보류율"):
        p.metrics(["가"], set())


def test_recall_is_unknown_when_other_documents_hold_the_answer():
    q = {"answer_doc": "가", "expected_answer": "윤 태호", "other_evidence": [["나", "x"]]}
    assert p.labels(q, {"가": "윤태호", "나": "윤태호"}) == ({"가", "나"}, True, [])
    assert p.labels(q, {"가": "윤태호", "다": "윤태호"})[1:] == (False, ["다"])


def test_failures_name_a_stage_a_cause_and_a_real_test():
    if not (ROOT / "data/failures.json").exists():
        pytest.skip("실제 자료 없음: data/failures.json")
    rows = p.failures(ROOT)
    assert {r["stage"] for r in rows} == set(p.STAGES) and all(r["first_cause"] and r["state"] for r in rows)
    for r in rows:
        if r["test"]:
            file, name = r["test"].split("::")
            assert re.search(rf"^def {name}\(", (ROOT / "tests" / file).read_text(encoding="utf-8"), re.M), r["test"]
        else:
            assert "남음" in r["state"] or "자동 테스트 없음" in r["state"]


def test_outside_connections_are_blocked():
    with socket.socket() as s, pytest.raises(RuntimeError, match="외부 연결"):
        s.connect(("192.0.2.1", 443))


@pytest.mark.data
def test_paths_are_valid_in_both_graphs():
    from cinegraph.graph import build
    r = p.valid_paths({n: build.load_graph(n) for n in ("g0", "g1")}, 40)
    assert r["checked"] == 80 and r["bad"] == []
