"""답이 없는 질문을 거르는지(V8), 복합 질문을 계획대로 답하는지(V9) 실제 모델로 잰다."""
import json

from cinegraph.agent.service import invoke
from cinegraph.graph import build
from cinegraph.ingestion.extract import squash


def evaluate(version, root=build.ROOT):
    source = {"v8": "no-answer-checks", "v9": "complex-checks"}[version]
    rows = []
    for q in json.loads((root / f"data/{source}.json").read_text(encoding="utf-8")):
        r = invoke(q["question"], question_id=q["id"], version=version)
        row = {"id": q["id"], "question": q["question"], "intent": r["intent"], "status": r["status"], "retry_count": r["retry_count"],
               "llm_calls": r["llm_calls"], "latency_ms": r["latency_ms"], "answer": r["answer"], "dropped": r["dropped"], "reason": r["reason"]}
        if version == "v8":  # 원문에 답이 없으므로 답을 내면 틀린 것이다
            row["ok"] = r["status"] in ("empty", "unverified", "unsupported")
        else:
            row |= {"plan_source": r["plan_source"], "tools": [p["tool"] for p in r["plan"]], "plan_ok": [p["tool"] for p in r["plan"]] == q["tools"]}
            # 조회 목록에 제목이 나온 것만으로 맞았다고 하지 않도록 문서로 쓴 부분에서 찾는다
            graph_lines = [x for x in r["answer"].splitlines() if "[T" in x]
            text = "\n".join(x for x in r["answer"].splitlines() if x not in graph_lines) if "shortest_path" not in q["tools"] else r["answer"]
            row["ok"] = r["status"] in ("ok", "partial") and all(x in text for x in q["answer_contains"])
            row["complete"] = row["ok"] and r["status"] == "ok"  # 검증에서 빠진 문장이 있으면 완전한 답으로 세지 않는다
        rows.append(row)
        print(f"{'맞음' if row['ok'] else '틀림'} {row['id']} {row['status']} 재검색 {row['retry_count']} 호출 {row['llm_calls']} "
              f"{row['latency_ms'] / 1000:.0f}초 {row.get('plan_source', '')} {row['question']}", flush=True)
    (root / f"output/eval/{version}-{source}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{version}: {sum(r['ok'] for r in rows)}/{len(rows)}" + (f", 완전한 답 {sum(r['complete'] for r in rows)}" if version == "v9" else ""))
    return rows


def answerable(root=build.ROOT):
    """답이 있는 문서 질문을 잘못 막지 않는지. 확정한 검색 문항에서 3개마다 하나를 쓴다."""
    questions = [q for q in json.loads((root / "data/retrieval-checks.json").read_text(encoding="utf-8")) if q["status"] == "확정" and q["answer_doc"]][::3]
    rows = []
    for q in questions:
        r = invoke(q["question"], question_id=q["id"], version="v8")
        ok = r["status"] in ("ok", "partial") and squash(q["expected_answer"]) in squash(r["answer"])
        rows.append({"id": q["id"], "question": q["question"], "status": r["status"], "retry_count": r["retry_count"], "answer": r["answer"],
                     "dropped": r["dropped"], "latency_ms": r["latency_ms"], "ok": ok})
        print(f"{'맞음' if ok else '틀림'} {q['id']} {r['status']} {r['latency_ms'] / 1000:.0f}초 {q['question']}", flush=True)
    (root / "output/eval/v8-answerable.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"답 있는 질문: {sum(r['ok'] for r in rows)}/{len(rows)}")
    return rows
