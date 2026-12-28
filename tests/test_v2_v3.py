"""고정 벡터와 가상 문서로 보강, 이름 정리, BM25, RRF를 검사한다."""
import json
import unicodedata

import pytest

from cinegraph.evaluation.retrieval import score_question
from cinegraph.retrieval import hybrid, names
from cinegraph.retrieval import vector as v

ALIASES = {"movies": {"올드 보이": ["올드보이", ""], "지구를 지켜라": ["지구를 지켜라!", ""]}, "awards": {},
           "split_movies": {"선물": {"김태희": ["선물 (2001년 영화)", ""], "김지운": ["선물 (2009년 영화)", ""]}}}


@pytest.fixture
def root(tmp_path):
    docs = tmp_path / "data" / "docs"
    docs.mkdir(parents=True)
    (tmp_path / "data/aliases.json").write_text(json.dumps(ALIASES), encoding="utf-8")
    for title, categories, body in [
            ("올드보이", "2003년 영화, 박찬욱 감독 영화", "== 줄거리 ==\n그는 군만두를 먹으며 갇혀 지냈다."),
            ("괴물 (2006년 영화)", "2006년 영화", "한강에 괴생명체가 나타났다."),
            ("괴물 (1982년 영화)", "1982년 영화", "남극 기지에 외계인이 나타났다."),
            ("이무영", "대한민국의 영화 감독", "== 각본 영화 ==\n1997년 《3인조》")]:
        (docs / f"{title}.md").write_text(f"# {title}\n분류: {categories}\n{body}", encoding="utf-8")
    return tmp_path


def fake_embed(inputs):
    def call(path, payload, **_):
        inputs.extend(payload["input"])
        return {"embeddings": [[1.0, len(t) % 7 + 1.0] for t in payload["input"]], "prompt_eval_count": 1}
    return call


def test_v2_adds_title_year_and_section_but_keeps_source_text(root):
    inputs = []
    chunk = next(c for c in v.build_index(root, fake_embed(inputs), "v2")["chunks"] if c["doc"] == "올드보이")
    assert chunk["text"].startswith("== 줄거리 ==")
    assert chunk["search_text"] == "올드보이 (2003년 영화) > 줄거리\n" + chunk["text"]
    assert "title: 올드보이 | text: " + chunk["search_text"] in inputs


def test_versions_have_separate_indexes(root):
    v.build_index(root, fake_embed([]), "v1")
    v.build_index(root, fake_embed([]), "v2")
    assert "search_text" not in v.load_index(root, "v1")["chunks"][0]
    assert v.load_index(root, "v2")["fingerprint"]["version"] == "v2"


def test_names_are_normalized_without_double_replacement():
    fix = lambda text: names.normalize(text, ALIASES)
    assert fix("《올드 보이》의 감독") == "《올드보이》의 감독"
    assert fix("지구를 지켜라!와 지구를 지켜라") == "지구를 지켜라!와 지구를 지켜라!"
    assert fix(unicodedata.normalize("NFD", "봉준호")) == "봉준호"


def test_same_title_is_reported_unless_year_is_given():
    both = {"선물": ["선물 (2001년 영화)", "선물 (2009년 영화)"]}
    assert names.ambiguous("선물의 감독은?", ALIASES) == both
    assert names.ambiguous("2009년 영화 《선물》의 감독은?", ALIASES) == {}
    assert names.ambiguous("선물상자와 마지막선물", ALIASES) == {}


def test_rrf_prefers_item_found_by_both():
    result = hybrid.rrf([["A", "B"], ["B", "C"]])
    assert [key for key, _ in result] == ["B", "A", "C"]
    assert result[0][1] == pytest.approx(1 / 62 + 1 / 61)


def test_rrf_counts_duplicates_once_and_fixes_ties():
    assert hybrid.rrf([["A", "A", "B"]]) == [("A", 1 / 61), ("B", 1 / 62)]
    assert [k for k, _ in hybrid.rrf([["B"], ["A"]])] == [k for k, _ in hybrid.rrf([["A"], ["B"]])] == ["A", "B"]


def test_spacing_of_titles_does_not_change_tokens():
    known = ["올드보이", "좋은놈,나쁜놈,이상한놈"]
    for text in ("올드보이 감독", "올드 보이의 감독"):
        assert "올드보이" in hybrid.tokenize(text, known)
    assert "봉준호" in hybrid.tokenize("봉준호가 만든 영화", [])


def test_bm25_finds_exact_name_and_drops_unrelated(root):
    index = hybrid.build_index(root, fake_embed([]))
    hits = hybrid.bm25(index, "이무영의 3인조")
    assert index["chunks"][hits[0]]["doc"] == "이무영"
    assert all(index["chunks"][i]["doc"] != "괴물 (2006년 영화)" for i in hits)
    assert hybrid.bm25(index, "xyzzy") == []


def test_same_title_movies_are_separated_by_year(root):
    index = hybrid.build_index(root, fake_embed([]))
    assert index["chunks"][hybrid.bm25(index, "1982년 괴물")[0]]["doc"] == "괴물 (1982년 영화)"


def test_v3_logs_both_ranks(root):
    index = hybrid.build_index(root, fake_embed([]))
    hits = hybrid.search(index, "이무영의 3인조", 5, fake_embed([]))
    top = next(h for h in hits if h["doc"] == "이무영")
    assert top["bm25_rank"] == 1 and top["vector_rank"] >= 1
    assert top["score"] == pytest.approx(1 / 61 + 1 / (60 + top["vector_rank"]))
    assert any(h["bm25_rank"] is None for h in hits)


def test_other_evidence_also_counts():
    ranked = [{"doc": "나", "text": "같은 사실"}, {"doc": "가", "text": "근거"}]
    q = {"id": "R", "question": "?", "answer_doc": "가", "evidence": "근거", "other_evidence": [["나", "같은 사실"]]}
    assert score_question(q, ranked)["evidence_rank"] == 1
