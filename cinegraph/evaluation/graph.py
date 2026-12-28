"""과제 문항의 기대 ID와 그래프 조회 결과를 비교한다. 모델은 부르지 않는다."""
import csv
import json
from pathlib import Path

from cinegraph.graph import answer, build
from cinegraph.ingestion.extract import base_name, read_document
from cinegraph.retrieval import names


def evaluate(root=build.ROOT, version="v5"):
    root = Path(root)
    graph, aliases = build.load_graph(answer.GRAPHS[version], root), names.load_aliases(root)
    titles = {base_name(read_document(p)[0]) for p in (root / "data/docs").glob("*.md")}
    rows = []
    with (root / "data/checks.csv").open(encoding="utf-8") as f:
        for q in csv.DictReader(f):
            found = answer.plan(graph, names.normalize(q["question"], aliases), titles)
            want, got = set(filter(None, q["expected_ids"].split(";"))), {r["id"] for r in found["rows"]}
            rows.append({"id": q["id"], "question": q["question"], "status": found["status"], "reason": found.get("reason"),
                         "expected": len(want), "found": len(want & got), "missing": sorted(want - got),
                         "extra": sorted(got - want), "ok": want == got})
    path = root / f"output/eval/{version}-graph.json"
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in rows:
        print(f"{'일치' if r['ok'] else '불일치'} {r['id']}  {r['found']}/{r['expected']}  {r['status']}"
              + (f"  빠짐: {', '.join(r['missing'])}" if r["missing"] else "") + (f"  더 나옴: {', '.join(r['extra'])}" if r["extra"] else "")
              + (f"  {r['reason']}" if r["reason"] else ""))
    return rows
