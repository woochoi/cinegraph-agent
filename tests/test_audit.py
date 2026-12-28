from cinegraph.ingestion.audit import missing_relations, pick_sample, problems
from cinegraph.ingestion.extract import make_row

ROW = make_row("봉준호", "Person", "DIRECTED", "마더", {}, "마더", "봉준호 감독", "llm")
TEXTS = {"마더": "봉준호감독"}


def test_clean_row_has_no_problem():
    assert problems([ROW], TEXTS) == []


def test_each_problem_is_reported():
    kinds = lambda rows: {p["problem"] for p in problems(rows, TEXTS)}
    assert kinds([ROW, ROW]) == {"중복 ID"}
    assert "허용하지 않는 관계나 방향" in kinds([ROW | {"head_type": "Movie"}])
    assert "원문에 없는 근거" in kinds([ROW | {"evidence": "박찬욱 감독"}])
    assert "빈 값" in kinds([ROW | {"h": " "}])
    assert "없는 출처 문서" in kinds([ROW | {"source_doc": "없음"}])


def test_sample_is_stable_and_model_only():
    rows = [make_row(f"배우{i}", "Person", "ACTED_IN", "마더", {}, "마더", "근거", "llm") for i in range(30)]
    rows.append(make_row("규칙", "Person", "ACTED_IN", "마더", {}, "마더", "근거", "rule"))
    first = pick_sample(rows)
    assert len(first) == 10 and first == pick_sample(list(reversed(rows)))
    assert all(r["origin"] == "llm" for r in first)


def test_missing_relation_keeps_clue_lines():
    docs = {"마더": (None, ["2009년 영화"], "각본: 박은교\n기타")}
    found = {m["relation"]: m["clues"] for m in missing_relations([ROW], docs)}
    assert set(found) == {"ACTED_IN", "WROTE"} and found["WROTE"] == ["각본: 박은교"]
