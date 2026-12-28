"""문항의 정답과 근거가 원문에 실제로 있는지 확인한다."""
import csv
import json
import re
from pathlib import Path

import pytest

from cinegraph.ingestion.extract import read_document, squash

pytestmark = pytest.mark.data
ROOT = Path(__file__).resolve().parents[1]
if not (ROOT / "data/triples/triples.json").exists():
    pytest.skip("실제 자료 없음: data", allow_module_level=True)
DOCS = {read_document(p)[0]: squash(p.read_text(encoding="utf-8")) for p in (ROOT / "data/docs").glob("*.md")}
CHECKS = list(csv.DictReader(open(ROOT / "data/checks.csv", encoding="utf-8")))
RETRIEVAL = json.loads((ROOT / "data/retrieval-checks.json").read_text(encoding="utf-8"))
ROWS = json.loads((ROOT / "data/triples/triples.json").read_text(encoding="utf-8"))
IDS = {c["id"]: {x.split(":", 1)[1] for x in c["expected_ids"].split(";") if x} for c in CHECKS}
find = lambda r, h=None, t=None: {(x["h"], x["t"]) for x in ROWS if x["r"] == r and h in (None, x["h"]) and t in (None, x["t"])}


def test_checks_have_sources_and_real_ids():
    names = {(x[k + "_type"].lower(), x[k[0]]) for x in ROWS for k in ("head", "tail")}
    assert [c["id"] for c in CHECKS] == [f"Q{i}" for i in range(1, 9)]
    for c in CHECKS:
        assert all(d in DOCS for d in c["source_doc"].split(";") if d), c["id"]
        assert all(tuple(x.split(":", 1)) in names for x in c["expected_ids"].split(";") if x), c["id"]


def test_answers_match_graph_facts():
    bong, song = {t for _, t in find("DIRECTED", h="봉준호")}, {t for _, t in find("ACTED_IN", h="송강호")}
    wrote = {t for _, t in find("WROTE", h="봉준호")}
    assert IDS["Q1"] == {h for h, _ in find("DIRECTED", t="기생충 (영화)")}
    assert IDS["Q2"] == bong & song and IDS["Q8"] == bong & song & wrote
    assert IDS["Q5"] == {h for h, _ in find("WROTE", t="설국열차")}
    assert IDS["Q6"] == {t for _, t in find("WROTE", h="이무영 (영화 감독)")}
    assert IDS["Q7"] == {h for h, t in find("WROTE") if t in bong} - {"봉준호"}
    # 조용한 가족의 수상은 원문에 있지만 추출에서 빠졌다. 기대값은 원문을 따른다.
    assert IDS["Q3"] - (song & {h for h, _ in find("WON_AWARD")}) == {"조용한 가족"}


def test_retrieval_evidence_is_in_source():
    for q in RETRIEVAL:
        if q["evidence"]:
            assert squash(q["evidence"]) in DOCS[q["answer_doc"]], q["id"]
        if q["status"] == "확정" and q["type"] != "답 없음":
            assert squash(q["expected_answer"]) in DOCS[q["answer_doc"]], q["id"]
        if q["type"] == "답 없음":
            assert q["expected_answer"] is None and q["answer_doc"] is None


def test_unanswerable_topics_are_absent():
    assert not any(re.search("인셉션|혈액형", text) for text in DOCS.values())
    assert not re.search(r"관객|만명", DOCS["넘버 3"])
