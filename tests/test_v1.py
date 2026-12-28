"""고정 벡터로 분할, 색인, 정렬, 출처, 보류를 검사한다. 실제 모델은 부르지 않는다."""
import json

import numpy as np
import pytest

from cinegraph.evaluation.retrieval import score_question
from cinegraph.ingestion.chunker import chunk_text
from cinegraph.retrieval import answer as a
from cinegraph.retrieval import vector as v

DOC = "첫머리 문장이다.\n\n\n== 생애 ==\n" + "가나다라 마바사. " * 100 + "\n\n=== 데뷔 ===\n끝 문장이다."


@pytest.fixture
def root(tmp_path):
    docs = tmp_path / "data" / "docs"
    docs.mkdir(parents=True)
    for name, body in {"가": "빨강", "나": "파랑", "다": "빨강 파랑"}.items():
        (docs / f"{name}.md").write_text(f"# {name}\n분류: 영화\n{body}", encoding="utf-8")
    return tmp_path


def fake_embed(calls):
    def call(path, payload):
        calls.append(payload)
        assert payload["truncate"] is False
        return {"embeddings": [[3.0 * ("빨강" in t), 4.0 * ("파랑" in t)] for t in payload["input"]],
                "prompt_eval_count": len(payload["input"])}
    return call


def test_chunks_keep_document_section_and_position():
    chunks = chunk_text("봉준호", DOC)
    assert [c["chunk_id"] for c in chunks] == [f"봉준호#{i}" for i in range(len(chunks))]
    assert chunks[0]["section"] == "머리말" and chunks[-1]["section"] == "생애 > 데뷔"
    assert all(len(c["text"]) <= 800 and DOC[c["start"]:].startswith(c["text"]) for c in chunks)
    assert any(c["section"] == "생애" for c in chunks)
    assert chunk_text("빈 문서", " \n\n ") == []


def test_index_uses_document_prefix_and_is_reused(root):
    calls = []
    index = v.build_index(root, call=fake_embed(calls))
    assert calls[0]["input"][0] == "title: none | text: 빨강"
    assert np.allclose(np.linalg.norm(index["vectors"], axis=1), 1)
    assert index["chunks"][0]["text"] == "빨강"  # 저장한 원문에는 접두어가 없다
    v.build_index(root, call=fake_embed(calls))
    assert len(calls) == 1
    (root / "data/docs/가.md").write_text("# 가\n분류: 영화\n파랑", encoding="utf-8")
    v.build_index(root, call=fake_embed(calls))
    assert len(calls) == 2


def test_stale_index_is_not_searched(root):
    v.build_index(root, call=fake_embed([]))
    (root / "data/docs/가.md").write_text("# 가\n분류: 영화\n파랑", encoding="utf-8")
    with pytest.raises(RuntimeError, match="index --version v1"):
        v.load_index(root)


def test_search_orders_by_cosine_and_breaks_ties_by_position(root):
    index, calls = v.build_index(root, call=fake_embed([])), []
    hits = v.search(index, "빨강", k=3, call=fake_embed(calls))
    assert calls[0]["input"] == ["task: search result | query: 빨강"]
    assert [h["chunk_id"] for h in hits] == ["가#0", "다#0", "나#0"]
    assert [round(h["score"], 2) for h in hits] == [1.0, 0.6, 0.0]


def test_zero_vector_and_dimension_mismatch_are_errors(root):
    with pytest.raises(ValueError, match="0벡터"):
        v.normalize([[0.0, 0.0]])
    index = v.build_index(root, call=fake_embed([]))
    with pytest.raises(ValueError, match="차원"):
        v.search(index, "빨강", call=lambda p, d: {"embeddings": [[1.0, 0.0, 0.0]], "prompt_eval_count": 1})


def test_citations_are_checked_against_hits():
    ids = ["좋은 놈, 나쁜 놈#1", "나#0"]
    assert a.citations("가 [좋은 놈, 나쁜 놈#1, 나#0] 나 [없음#3]", ids) == (ids, ["없음#3"])
    assert a.citations("근거 없음", ids) == ([], [])


def test_ask_writes_run_log(root):
    v.build_index(root, call=fake_embed([]))
    (root / "prompts").mkdir()
    (root / "prompts/answer.md").write_text("지침", encoding="utf-8")
    seen = []

    def call(path, payload):
        if path == "/api/embed":
            return fake_embed([])(path, payload)
        seen.append(payload)
        return {"message": {"content": "빨강이다 [가#0]"}, "done_reason": "stop", "prompt_eval_count": 9, "eval_count": 3}

    a.ask("빨강?", root=root, call=call)
    log = json.loads((root / "output/runs/v1.jsonl").read_text(encoding="utf-8"))
    assert log["citations"] == ["가#0"] and log["generation_calls"] == 1 and log["embedding_calls"] == 1
    assert len(log["hits"]) == 3 and {"chunk_id", "doc", "section", "score"} <= set(log["hits"][0])
    assert seen[0]["messages"][0]["content"] == "지침" and "[가#0]" in seen[0]["messages"][1]["content"]


def test_no_hits_means_no_generation():
    def call(*_):
        raise AssertionError("생성 모델을 부르면 안 된다")
    result = a.generate("질문", [], "지침", call=call)
    assert result["generation_calls"] == 0 and "확인할 수 없습니다" in result["answer"]


def test_retrieval_score_separates_document_and_evidence():
    ranked = [{"doc": "나", "text": "딴 글"}, {"doc": "가", "text": "딴 글"}, {"doc": "가", "text": "근거  문장이 있다"}]
    q = {"id": "R1", "question": "?", "answer_doc": "가", "evidence": "근거 문장"}
    assert score_question(q, ranked, k=2) == {"id": "R1", "question": "?", "doc_rank": 2, "evidence_rank": 3,
                                              "doc_hit": True, "evidence_hit": False}


def test_failed_generation_is_logged_and_raised(root):
    v.build_index(root, call=fake_embed([]))
    (root / "prompts").mkdir()
    (root / "prompts/answer.md").write_text("지침", encoding="utf-8")

    def call(path, payload, **_):
        if path == "/api/embed":
            return fake_embed([])(path, payload)
        raise TimeoutError("timed out")

    with pytest.raises(TimeoutError):
        a.ask("빨강?", root=root, call=call)
    log = json.loads((root / "output/runs/v1.jsonl").read_text(encoding="utf-8"))
    assert log["error"] == "TimeoutError" and log["answer"] is None and log["generation_calls"] == 1
