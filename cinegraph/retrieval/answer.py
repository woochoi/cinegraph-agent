"""검색한 청크로 답을 만들고 질문마다 실행 기록을 남긴다."""
import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

from cinegraph.doctor import ollama_call
from cinegraph.retrieval import names, query_rewriter, search, vector

ROOT = vector.ROOT
NO_EVIDENCE = "제공된 자료에서 확인할 수 없습니다."


def citations(answer, ids):
    """대괄호 안의 근거 ID를 (실제로 제공한 ID, 없는 ID)로 나눈다."""
    valid, invalid = [], []
    for group in re.findall(r"\[([^\[\]]+)\]", answer):
        for chunk_id in sorted(ids, key=len, reverse=True):
            if re.search(re.escape(chunk_id) + r"(?!\d)", group):
                valid.append(chunk_id)
                group = re.sub(re.escape(chunk_id) + r"(?!\d)", "", group)
        invalid += [x.strip() for x in re.findall(r"[^,;]+#\d+", group)]
    return [i for i in ids if i in valid], list(dict.fromkeys(invalid))


def generate(question, hits, instructions, call=ollama_call):
    if not hits:
        return {"answer": NO_EVIDENCE, "generation_calls": 0}
    context = "\n\n".join(f"[{h['chunk_id']}]\n" + (f"문서: {h['doc']}, 절: {h['section']}\n" if "search_text" in h else "")
                          + h["text"] for h in hits)
    reply = call("/api/chat", {
        "model": os.getenv("CHAT_MODEL") or "qwen3:4b", "stream": False, "think": True,
        "options": {"temperature": 0, "seed": 42, "num_ctx": 12288, "num_predict": 6000},
        "messages": [{"role": "system", "content": instructions},
                     {"role": "user", "content": f"질문: {question}\n\n자료:\n{context}"}]})
    return {"answer": reply["message"]["content"].strip(), "generation_calls": 1,
            "done_reason": reply.get("done_reason"), "input_tokens": reply.get("prompt_eval_count"),
            "output_tokens": reply.get("eval_count")}


def ask(question, root=ROOT, call=ollama_call, question_id=None, note="", version="v1", rewrite=False,
        rerank=False, state=None):
    """rewrite와 rerank는 V4에서만 쓴다. state는 이전 차례의 인물과 작품이다."""
    root, start = Path(root), time.perf_counter()
    index = search.load(version, root)
    unclear = names.ambiguous(question, names.load_aliases(root)) if version != "v1" else {}
    extra, known = {}, query_rewriter.load_known(root) if version == "v4" else None
    query = question
    if version == "v4":
        extra = {"options": {"rewrite": rewrite, "rerank": rerank}}
        if rewrite:
            extra["rewrite"] = query_rewriter.rewrite(
                question, state or {}, known, (root / "prompts/rewrite.md").read_text(encoding="utf-8").strip(), call)
            query = extra["rewrite"]["query"]
        if rewrite and extra["rewrite"]["clarification"]:
            hits = []
        else:
            hits, info = search.search_v4(index, query, rerank, call=call, root=root)
            extra |= info
    else:
        hits = search.search(version, index, question, call=call, root=root)
    asking = extra.get("rewrite", {}).get("clarification")
    searched = time.perf_counter()
    instructions, failure = (root / "prompts/answer.md").read_text(encoding="utf-8").strip(), None
    try:
        result = {"answer": asking, "generation_calls": 0} if asking else generate(query, hits, instructions, call)
    except Exception as error:  # 실패한 호출도 기록한 뒤 그대로 알린다
        failure, result = error, {"answer": None, "generation_calls": 1, "error": type(error).__name__}
    valid, invalid = citations(result["answer"] or "", [h["chunk_id"] for h in hits])
    record = {"run_id": uuid.uuid4().hex[:12], "time": datetime.now().astimezone().isoformat(timespec="seconds"),
              "version": version, "question_id": question_id, "question": question, "note": note,
              "chat_model": os.getenv("CHAT_MODEL") or "qwen3:4b", "embed_model": vector.embed_model(),
              "docs_sha256": index["fingerprint"]["docs_sha256"],
              "ambiguous": unclear,
              "hits": [{k: h[k] for k in ("chunk_id", "doc", "section", "score", "vector_rank", "bm25_rank", "fusion_rank", "rerank_score")
                        if k in h} for h in hits], **extra,
              **result, "citations": valid, "invalid_citations": invalid, "embedding_calls": 0 if asking else 1,
              "search_ms": round((searched - start) * 1000), "latency_ms": round((time.perf_counter() - start) * 1000)}
    path = root / f"output/runs/{version}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    if failure:
        raise failure
    if known:
        record["next_state"] = (state or {}) if asking else query_rewriter.next_state(query, record["answer"], known)
    return record


def show(record):
    print(f"질문: {record['question']}")
    change = record.get("rewrite")
    if change and change["query"] != change["original"]:
        print(f"재작성: {change['query']}")
    if change and change["reason"]:
        print(f"재작성문을 쓰지 않음: {change['reason']}")
    if record.get("rerank") and not record["rerank"]["used"]:
        print(f"주의: {record['rerank']['reason']}")
    print("\n검색 결과")
    for rank, h in enumerate(record["hits"], 1):
        ranks = f"  벡터 {h['vector_rank'] or '-'}위, BM25 {h['bm25_rank'] or '-'}위" if "bm25_rank" in h else ""
        if "rerank_score" in h:
            ranks += f", 재정렬 전 {h['fusion_rank']}위, 리랭커 {h['rerank_score']:.3f}"
        print(f"  {rank}. {h['score']:.4f}  {h['chunk_id']}  ({h['section']}){ranks}")
    for name, candidates in record["ambiguous"].items():
        print(f"주의: 《{name}》은 같은 제목의 영화가 둘 이상입니다: {', '.join(candidates)}")
    print(f"\n답변\n{record['answer'] or '(빈 답변)'}\n")
    if record.get("done_reason") == "length":
        print("주의: 토큰 한도에서 답변이 잘렸습니다.")
    if record["invalid_citations"]:
        print("주의: 제공하지 않은 근거 ID:", ", ".join(record["invalid_citations"]))
    print(f"인용 {len(record['citations'])}개, 생성 호출 {record['generation_calls']}회, {record['latency_ms'] / 1000:.1f}초")
