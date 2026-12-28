import json

import pytest

from cinegraph.ingestion import extract as e

BODY = "봉준호가 감독, 박은교와 공동 각본을 쓰고\n윤제문 - 제문 역\n기생충에도 출연"
MOVIES = {"마더": "마더 (2009년 영화)", "기생충": "기생충 (영화)"}


def item(h, r, t, evidence, head="Person", **extra):
    return e.Triple(h=h, head_type=head, r=r, t=t, evidence=evidence,
                    **{"character": "", "year": "", "award_category": "", **extra})


def run(*items):
    return e.check(items, "마더 (2009년 영화)", BODY, MOVIES)


def test_valid_rows_get_canonical_movie_and_props():
    good, bad = run(item("윤제문", "ACTED_IN", "마더", "윤제문  - 제문 역", character="제문"),
                    item("윤제문", "ACTED_IN", "《기생충》", "기생충에도 출연"))
    assert not bad
    assert [r["t"] for r in good] == ["마더 (2009년 영화)", "기생충 (영화)"]
    assert good[0]["props"] == {"character": "제문"} and good[0]["tail_type"] == "Movie"


@pytest.mark.parametrize("bad_item,reason", [
    (item("봉준호", "DIRECTED", "마더", "봉준호가 연출했다"), "원문에 없는 근거"),
    (item("봉준호", "DIRECTED", "마더", " "), "원문에 없는 근거"),
    (item("홍경표", "WROTE", "마더", "공동 각본을 쓰고"), "원문에 없는 이름"),
    (item("마더", "ACTED_IN", "마더", "제문 역", head="Movie"), "허용하지 않는")])
def test_invalid_rows_are_rejected(bad_item, reason):
    good, bad = run(bad_item)
    assert not good and reason in bad[0]["reason"]


def test_duplicates_collapse_and_ids_are_stable():
    one = item("봉준호", "DIRECTED", "마더", "봉준호가 감독")
    assert len(run(one, one)[0]) == 1
    assert run(one)[0][0]["triple_id"] == run(one)[0][0]["triple_id"]


def test_rules_use_only_clear_categories():
    rows = e.rule_triples("괴물", ["2006년 영화", "봉준호 감독 영화", "감독 데뷔 영화", "대한민국의 SF 영화",
                                 "서울특별시를 배경으로 한 영화", "청룡영화상 수상작", "한국어 영화 작품"])
    assert {(r["h"], r["r"], r["t"]) for r in rows} == {
        ("봉준호", "DIRECTED", "괴물"), ("괴물", "HAS_GENRE", "SF"),
        ("괴물", "SET_IN", "서울특별시"), ("괴물", "WON_AWARD", "청룡영화상")}
    person = e.rule_triples("송강호", ["대한민국의 남자 영화 배우", "대종상 수상자"])
    assert [(r["r"], r["t"]) for r in person] == [("WON_AWARD", "대종상")]


def test_budget_blocks_before_the_call(tmp_path):
    doc = tmp_path / "마더.md"
    doc.write_text("# 마더\n분류: 2009년 영화\n본문", encoding="utf-8")
    called = []
    budget = e.Budget(tmp_path / "cost.jsonl", 0.001)
    with pytest.raises(RuntimeError, match="한도"):
        e.extract_document(doc, "claude-opus-5-6", {}, budget, lambda *a: called.append(a))
    assert not called


def test_cost_is_recorded(tmp_path):
    doc = tmp_path / "마더.md"
    doc.write_text("# 마더\n분류: 2009년 영화\n본문", encoding="utf-8")
    budget = e.Budget(tmp_path / "cost.jsonl", 5)
    result = e.extract_document(doc, "gpt-5.6-luna", {}, budget, lambda *_: ([], 1_000_000, 100_000))
    assert result["usd"] == pytest.approx(0.32) and budget.spent() == pytest.approx(0.32)
    assert json.loads((tmp_path / "cost.jsonl").read_text())["doc"] == "마더"


def test_split_repeats_headings_and_loses_nothing():
    lines = ["머리말", "== 작품 ==", "=== 영화 ==="] + [f"《영화{i}》 역할{i}" for i in range(40)] + ["=== 드라마 ===", "《드라마》"]
    chunks = e.split_body("\n".join(lines), 120)
    assert len(chunks) > 2 and "== 작품 ==\n=== 영화 ===" in chunks[1]
    joined = "\n".join(chunks).split("\n")
    assert all(line in joined for line in lines)
    assert "=== 영화 ===" not in chunks[-1] or chunks[-1].index("영화") < chunks[-1].index("드라마")


def test_cache_prevents_second_call(tmp_path):
    calls = []
    fake = lambda *a: calls.append(a) or ([item("봉준호", "DIRECTED", "마더", "봉준호가 감독")], 10, 5)
    budget = e.Budget(tmp_path / "cost.jsonl", 5)
    first = e.ask("마더", BODY, "gpt-5.6-luna", budget, tmp_path / "c", fake)
    assert e.ask("마더", BODY, "gpt-5.6-luna", budget, tmp_path / "c", fake)[0] == first[0]
    assert len(calls) == 1 and budget.reserved == pytest.approx(0)


def test_truncated_output_is_billed_and_retried_in_halves(tmp_path):
    chunk = "\n".join("가" * 50 for _ in range(40))

    def fake(_, content):
        if len(content) > 1500:
            raise e.Incomplete(100, 16000)
        return [], 10, 1

    budget = e.Budget(tmp_path / "cost.jsonl", 5)
    e.ask("문서", chunk, "gpt-5.6-luna", budget, None, fake)
    log = [json.loads(x) for x in (tmp_path / "cost.jsonl").read_text().splitlines()]
    assert log[0]["status"] == "incomplete" and log[0]["usd"] > 0 and len(log) >= 3


def test_normalize_merges_names_and_keeps_original():
    row = lambda r, t, kind, **p: e.make_row("마더", kind, r, t, p, "마더", "근거", "llm")
    rows = e.normalize_rows([row("WON_AWARD", "제4회 청룡영화상 시상식", "Movie", award_category="조명상"),
                             row("WON_AWARD", "청룡영화상 신인남우상", "Person"),
                             row("HAS_GENRE", "블랙코미디", "Movie"), row("HAS_GENRE", "블랙 코미디", "Movie"),
                             row("HAS_GENRE", "블랙 코미디 영화", "Movie")])
    assert rows[0]["t"] == rows[1]["t"] == "청룡영화상"
    assert rows[0]["props"] == {"award_category": "조명상", "edition": "제4회", "original_name": "제4회 청룡영화상 시상식"}
    assert rows[1]["props"]["award_category"] == "신인남우상"
    assert {r["t"] for r in rows[2:]} == {"블랙 코미디"}


def test_person_names_follow_document_titles():
    row = e.make_row("이정은", "Person", "ACTED_IN", "옥자", {}, "옥자", "이정은", "llm")
    assert e.normalize_rows([row], {"이정은": "이정은 (1970년)"})[0]["h"] == "이정은 (1970년)"


def test_adaptation_only_is_not_writing():
    body = "2010년 《마더》 ... 각색 & 감독\n2011년 《마더》 ... 각색 & 각본"
    good, bad = e.check([item("김지운", "WROTE", "마더", "《마더》 ... 각색 & 감독"),
                         item("김지운", "WROTE", "마더", "《마더》 ... 각색 & 각본")], "김지운", body, MOVIES)
    assert len(good) == 1 and "각색" in bad[0]["reason"]


def test_aliases_merge_split_and_keep_original():
    aliases = {"movies": {"올드 보이": ["올드보이", ""]}, "awards": {"아카데미 각본상": ["아카데미상", "각본상"]},
               "split_movies": {"선물": {"김태희": ["선물 (2001년 영화)", ""], "김지운": ["선물 (2009년 영화)", ""]}}}
    row = lambda t, doc, r="ACTED_IN": e.make_row("김태희", "Person", r, t, {}, doc, t, "llm")
    rows = e.normalize_rows([row("올드 보이", "박찬욱"), row("선물", "김태희"), row("선물", "김지운"),
                             row("아카데미 각본상", "박찬욱", "WON_AWARD")], aliases=aliases)
    assert [r["t"] for r in rows] == ["올드보이", "선물 (2001년 영화)", "선물 (2009년 영화)", "아카데미상"]
    assert rows[0]["props"]["original_name"] == "올드 보이" and rows[3]["props"]["award_category"] == "각본상"


def test_year_suffix_is_removed():
    t = item("봉준호", "DIRECTED", "마더", "2009년 《마더》", year="2009년")
    good, _ = e.check([t], "봉준호", "2009년 《마더》", MOVIES)
    assert good[0]["props"]["year"] == "2009"
