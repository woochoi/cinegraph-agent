"""재작성과 리랭킹을 켜고 끈 네 조건을 같은 질문으로 비교한다."""
import json
import re
import time
from pathlib import Path

from cinegraph.doctor import ollama_call
from cinegraph.evaluation.retrieval import score_question
from cinegraph.retrieval import query_rewriter, search, vector

CONDITIONS = {"둘 다 끔 (V3)": (False, False), "재작성만": (True, False), "리랭킹만": (False, True), "둘 다 켬": (True, True)}


def check_rewrite(item, result):
    """기대한 대로 되묻거나, 지켜야 할 말을 모두 담았는가."""
    if item["expect"] == "clarify" or result["clarification"]:
        return item["expect"] == "clarify" and bool(result["clarification"])
    return all(re.search(word, result["query"]) for word in item["must_keep"]) and \
        not any(word in result["query"] for word in item.get("must_not", []))


def summarize(rows):
    n = len(rows)
    return {"count": n, "candidate_hits_20": sum(r["candidate_hit"] for r in rows),
            "final_hits_5": sum(r["evidence_hit"] for r in rows),
            "evidence_mrr": round(sum(1 / r["evidence_rank"] for r in rows if r["evidence_hit"]) / n, 4)}


def run(root=vector.ROOT, call=ollama_call):
    root = Path(root)
    index, known = search.load("v4", root), query_rewriter.load_known(root)
    chunk = {c["chunk_id"]: c for c in index["chunks"]}
    instructions = (root / "prompts/rewrite.md").read_text(encoding="utf-8").strip()
    single = [q | {"set": "단독"} for q in json.loads((root / "data/retrieval-checks.json").read_text(encoding="utf-8"))
              if q["status"] == "확정" and q["answer_doc"]]
    dialog = [q | {"set": "대화"} for q in json.loads((root / "data/dialog-checks.json").read_text(encoding="utf-8"))]
    start, rewrites = time.perf_counter(), {}
    for q in single + dialog:
        rewrites[q["id"]] = query_rewriter.rewrite(q["question"], q.get("previous", {}), known, instructions, call, always=True)
    rewrite_ms = round((time.perf_counter() - start) * 1000 / len(rewrites))
    checks = [{"id": q["id"], "ok": check_rewrite(q, rewrites[q["id"]]), **rewrites[q["id"]]} for q in dialog]

    done = {}  # 질문과 조건이 같으면 검색과 재정렬을 다시 하지 않는다
    results, scored = {}, [q for q in single + dialog if q.get("answer_doc")]
    for name, (rewrite, rerank) in CONDITIONS.items():
        rows, ms, failed = [], [], None
        for q in scored:
            query = rewrites[q["id"]]["query"] if rewrite else q["question"]
            if (query, rerank) not in done:
                done[query, rerank] = search.search_v4(index, query, rerank, call=call, root=root)
            hits, info = done[query, rerank]
            if rerank and not info["rerank"]["used"]:
                failed = info["rerank"]["reason"]
                break
            candidate = score_question(q, [chunk[i] for i in info["candidates"]], 20)
            rows.append(score_question(q, hits) | {"set": q["set"], "candidate_rank": candidate["evidence_rank"],
                                                   "candidate_hit": candidate["evidence_hit"]})
            ms += [info["rerank"]["ms"]] if rerank else []
        # 실행하지 못한 조건은 점수 대신 이유를 남긴다
        results[name] = {"skipped": failed} if failed else {
            "summary": {s: summarize([r for r in rows if r["set"] == s]) for s in ("단독", "대화")},
            "rerank_ms_median": sorted(ms)[len(ms) // 2] if ms else None, "questions": rows}
    output = {"version": "v4", "fingerprint": index["fingerprint"], "rewrite_ms_mean": rewrite_ms,
              "rewrite_checks": checks, "rewrites": rewrites, "conditions": results}
    path = root / "output/eval/v4-retrieval.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(output, ensure_ascii=False, indent=1), encoding="utf-8")
    show(output)
    return output


def show(output):
    print(f"대화 재작성 {sum(c['ok'] for c in output['rewrite_checks'])}/{len(output['rewrite_checks'])}, 평균 {output['rewrite_ms_mean']}ms")
    for c in output["rewrite_checks"]:
        print(f"  {'맞음' if c['ok'] else '틀림'} {c['id']}  {c['original']} → {c['clarification'] or c['query']}"
              + (f"  [모델 문장 버림: {c['reason']}]" if c["reason"] else ""))
    for name, r in output["conditions"].items():
        if "skipped" in r:
            print(f"{name}: 미실행. {r['skipped']}")
            continue
        for s, v in r["summary"].items():
            print(f"{name} · {s} {v['count']}문항: 후보 20 안 {v['candidate_hits_20']}, 최종 5 안 {v['final_hits_5']}, "
                  f"MRR@5 {v['evidence_mrr']}")
    done = [(n, r) for n, r in output["conditions"].items() if "questions" in r]
    print("근거 순위 (조건 순서는 위와 같음, 괄호는 후보 순위)")
    for rows in zip(*(r["questions"] for _, r in done)):
        if len({r["evidence_rank"] for r in rows}) > 1 or not all(r["evidence_hit"] for r in rows):
            print(f"  {rows[0]['id']}  " + "  ".join(f"{r['evidence_rank'] or '밖'}({r['candidate_rank'] or '밖'})" for r in rows)
                  + f"  {rows[0]['question']}")
