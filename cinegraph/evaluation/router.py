"""질문마다 어떤 의도로 보냈는지 기대값과 비교한다. 조회와 답변 생성은 하지 않는다."""
import json

from cinegraph.agent.service import get_agent
from cinegraph.graph import build


def evaluate(source="router-checks", root=build.ROOT):
    agent = get_agent(version="v7")
    questions = json.loads((root / f"data/{source}.json").read_text(encoding="utf-8"))
    first = agent.graph.graph.setdefault("first_triple", min(k for *_, k, e in agent.graph.edges(keys=True, data=True) if e["r"] == "DIRECTED"))
    rows = []
    for q in questions:
        session = q.get("session")
        if session:
            session = session | {"previous_triples": [first]}
        s = agent.route_only(q["question"], session)
        want = q["expect"]
        rows.append({"id": q["id"], "question": q["question"], "expect": want, "intent": s["intent"], "strategy": s["strategy"],
                     "status": s["status"], "ok": s["intent"] == want, "routing_calls": s["llm_calls"]["routing"],
                     "note": s["route_note"] or s["reason"], "ms": round(sum(t["ms"] for t in s["tool_trace"]))})
    (root / f"output/eval/v7-{source}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"의도 일치 {sum(r['ok'] for r in rows)}/{len(rows)}, 라우팅에 모델을 부른 질문 {sum(r['routing_calls'] for r in rows)}개")
    for r in rows:
        if not r["ok"] or r["routing_calls"]:
            print(f"  {'맞음' if r['ok'] else '틀림'} {r['id']} {r['question']}  기대 {r['expect']} / 실제 {r['intent']}"
                  f"{' (모델)' if r['routing_calls'] else ''}  {r['note']}")
    return rows
