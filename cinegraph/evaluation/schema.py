"""G0와 G1에서 같은 답이 나오는지, 살펴본 엣지가 얼마나 줄었는지 잰다. 모델은 부르지 않는다."""
import json
import statistics
import time
from pathlib import Path

from cinegraph.graph import build, query

ROLES = {"감독의 배우": ("DIRECTED", "ACTED_IN"), "배우의 감독": ("ACTED_IN", "DIRECTED"), "함께 출연한 배우": ("ACTED_IN", "ACTED_IN")}


def scanned(graph, person, own, partner):
    """순위 한 번에 살펴본 엣지 수. query.partners가 실제로 도는 범위와 같다."""
    if query.has_relation(graph, "WORKED_WITH"):
        return (graph.out_degree(person) if own == "DIRECTED" or own == partner else 0) + \
            (graph.in_degree(person) if own == "ACTED_IN" else 0)
    return graph.degree(person) + sum(graph.degree(m) for m in query.neighbors(graph, person, own))


def run(root=build.ROOT, samples=(("봉준호", "감독의 배우"), ("송강호", "배우의 감독"), ("송강호", "함께 출연한 배우"))):
    g0, g1 = build.load_graph("g0", root), build.load_graph("g1", root)
    simple = lambda r: [(x["id"], x["count"], x["rank"], x["movies"], sorted(x["triples"])) for x in r["rows"]]
    people, out = [n for n in g0 if n.startswith("person:")], {"same_answer": {}, "samples": []}
    for name, (own, partner) in ROLES.items():
        same = [simple(query.ranking(g0, p, partner, 9999, own)) == simple(query.ranking(g1, p, partner, 9999, own)) for p in people]
        out["same_answer"][name] = {"people": len(people), "same": sum(same)}
    for name, kind in samples:
        own, partner = ROLES[kind]
        person, row = f"person:{name}", {"person": name, "kind": kind}
        for label, graph in (("g0", g0), ("g1", g1)):
            times = []
            for _ in range(100):
                start = time.perf_counter()
                query.partners(graph, person, own, partner)
                times.append((time.perf_counter() - start) * 1000)
            row[label] = {"edges": scanned(graph, person, own, partner), "ms": round(statistics.median(times), 3)}
        out["samples"].append(row)
    path = Path(root) / "output/eval/g0-g1.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for name, v in out["same_answer"].items():
        print(f"{name}: {v['people']}명 중 {v['same']}명에서 G0와 G1의 순위가 같음")
    for r in out["samples"]:
        print(f"{r['person']}, {r['kind']}: 살펴본 엣지 {r['g0']['edges']:,} → {r['g1']['edges']:,}, 시간 {r['g0']['ms']} → {r['g1']['ms']}ms")
    return out
