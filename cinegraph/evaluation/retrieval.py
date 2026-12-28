"""원문으로 확정한 문항에서 정답 문서와 근거 문장이 몇 위에 있는지 잰다."""
import json
from pathlib import Path

from cinegraph.doctor import ollama_call
from cinegraph.ingestion.extract import squash
from cinegraph.retrieval import search, vector


def score_question(q, ranked, k=vector.TOP_K):
    def first(match):
        return next((rank for rank, c in enumerate(ranked, 1) if match(c)), None)
    accepted = [(q["answer_doc"], q["evidence"])] + q.get("other_evidence", [])
    doc = first(lambda c: c["doc"] in {d for d, _ in accepted})
    evidence = first(lambda c: any(c["doc"] == d and squash(e) in squash(c["text"]) for d, e in accepted))
    return {"id": q["id"], "question": q["question"], "doc_rank": doc, "evidence_rank": evidence,
            "doc_hit": bool(doc and doc <= k), "evidence_hit": bool(evidence and evidence <= k)}


def summarize(scored):
    return {"count": len(scored), "doc_hits": sum(s["doc_hit"] for s in scored),
            "evidence_hits": sum(s["evidence_hit"] for s in scored),
            "evidence_mrr": round(sum(1 / s["evidence_rank"] for s in scored if s["evidence_hit"]) / len(scored), 4)}


def evaluate(version="v1", root=vector.ROOT, call=ollama_call):
    """V3의 순위는 두 검색의 상위 20개를 합친 목록까지만 있다. 그 밖은 None이다."""
    root = Path(root)
    index = search.load(version, root)
    questions = json.loads((root / "data/retrieval-checks.json").read_text(encoding="utf-8"))
    used = [q for q in questions if q["status"] == "확정" and q["answer_doc"]]
    scored = [score_question(q, search.search(version, index, q["question"], len(index["chunks"]), call, root))
              | {"set": q["set"]} for q in used]
    sets = {name: summarize([s for s in scored if s["set"] == name]) for name in dict.fromkeys(q["set"] for q in used)}
    result = {"version": version, "fingerprint": index["fingerprint"], "k": vector.TOP_K,
              "summary": sets | {"전체": summarize(scored)},
              "excluded": [{"id": q["id"], "reason": q["note"]} for q in questions if q not in used], "questions": scored}
    path = root / f"output/eval/{version}-retrieval.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def compare(versions, root=vector.ROOT, call=ollama_call):
    results = [evaluate(v, root, call) for v in versions]
    print("근거 문장의 순위 (Top 5 밖은 *)\n문항  " + "  ".join(f"{v:>5}" for v in versions))
    for rows in zip(*(r["questions"] for r in results)):
        cells = [f"{r['evidence_rank'] or '밖'}{'' if r['evidence_hit'] else '*'}" for r in rows]
        print(f"{rows[0]['id']}   " + "  ".join(f"{c:>5}" for c in cells) + f"  {rows[0]['question']}")
    for r in results:
        for name, s in r["summary"].items():
            print(f"{r['version']} {name}: Top 5 안 정답 문서 {s['doc_hits']}/{s['count']}, "
                  f"근거 {s['evidence_hits']}/{s['count']}, 근거 MRR@5 {s['evidence_mrr']}")
    return results
