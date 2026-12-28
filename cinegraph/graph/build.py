"""삼중항으로 원본 그래프 G0와, 관계를 더한 G1을 만든다. 사실이 같아도 출처가 다르면 엣지를 모두 남긴다."""
import hashlib
import json
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import networkx as nx

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = ("h", "r", "t", "head_type", "tail_type", "source_doc", "evidence")
G0_RELATIONS = ("DIRECTED", "ACTED_IN", "WON_AWARD", "HAS_GENRE", "HAS_THEME", "SET_IN", "PRODUCED_OR_DISTRIBUTED_BY")

DERIVED_VERSION = "1"  # 파생 관계의 계산 방법을 바꾸면 올린다


def node_id(kind, name):
    return f"{kind.lower()}:{name}"


def adapt(rows):
    """원본 행을 내부 형식으로 바꾼다. (쓸 수 있는 행, 값이 빠진 행 목록)."""
    good, missing = [], []
    for number, raw in enumerate(rows):
        empty = [k for k in REQUIRED if not raw.get(k)]
        if empty:
            missing.append({"row": number, "triple_id": raw.get("triple_id"), "missing": empty})
            continue
        row = {k: raw[k] for k in REQUIRED} | {"props": raw.get("props") or {}, "origin": raw.get("origin") or "unknown",
                                               "reversed": False}
        if row["r"] in ("DIRECTED", "ACTED_IN", "WROTE") and (row["head_type"], row["tail_type"]) == ("Movie", "Person"):
            row |= {"h": row["t"], "t": row["h"], "head_type": "Person", "tail_type": "Movie", "reversed": True}
        text = json.dumps([raw["source_doc"], number, raw["h"], raw["r"], raw["t"]], ensure_ascii=False)
        row["triple_id"] = raw.get("triple_id") or "g:" + hashlib.sha256(text.encode()).hexdigest()[:16]
        good.append(row)
    return good, missing


def add_row(graph, row):
    h, t = node_id(row["head_type"], row["h"]), node_id(row["tail_type"], row["t"])
    graph.add_node(h, kind=row["head_type"], name=row["h"])
    graph.add_node(t, kind=row["tail_type"], name=row["t"])
    graph.add_edge(h, t, key=row["triple_id"], **row)
    return h, t


def build_g0(rows):
    """(그래프, 통계). WROTE는 G1에서 추가할 관계라 뺀다."""
    rows, missing = adapt(rows)
    repeated = [i for i, n in Counter(r["triple_id"] for r in rows).items() if n > 1]
    if repeated:
        raise ValueError(f"triple_id 중복: {repeated[:5]}")
    graph, facts, unknown = nx.MultiDiGraph(), defaultdict(set), Counter()
    for row in rows:
        if row["r"] not in G0_RELATIONS:
            unknown[row["r"]] += 1
            continue
        facts[row["r"]].add(add_row(graph, row))
    edges = Counter(e["r"] for *_, e in graph.edges(data=True))
    kinds = defaultdict(set)
    for _, n in graph.nodes(data=True):
        kinds[n["name"]].add(n["kind"])
    return graph, {
        "nodes": graph.number_of_nodes(), "edges": graph.number_of_edges(),
        "node_types": dict(sorted(Counter(n["kind"] for _, n in graph.nodes(data=True)).items())),
        "relations": {r: {"edges": edges[r], "facts": len(facts[r])} for r in G0_RELATIONS},
        "excluded_wrote": unknown.pop("WROTE", 0), "excluded_other": dict(unknown), "missing": missing,
        "reversed": sum(r["reversed"] for r in rows),
        "same_name_different_type": {n: sorted(k) for n, k in sorted(kinds.items()) if len(k) > 1}}


def save(graph, path):
    """정렬해 저장하므로 같은 입력이면 해시가 같다."""
    data = {"nodes": [{"id": n, **d} for n, d in sorted(graph.nodes(data=True))],
            "edges": [{"source": h, "target": t, "key": k, **d}
                      for h, t, k, d in sorted(graph.edges(keys=True, data=True), key=lambda e: (e[2], e[0], e[1]))]}
    raw = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def load(path):
    data, graph = json.loads(Path(path).read_text(encoding="utf-8")), nx.MultiDiGraph()
    for n in data["nodes"]:
        graph.add_node(n.pop("id"), **n)
    for e in data["edges"]:
        graph.add_edge(e.pop("source"), e.pop("target"), key=e.pop("key"), **e)
    return graph


def load_graph(name="g0", root=ROOT):
    path = Path(root) / f"output/graph/{name}.json"
    if not path.exists():
        raise SystemExit(f"{name}가 없습니다. 먼저 실행: python -m cinegraph graph build --graph {name}")
    if hashlib.sha256(path.read_bytes()).hexdigest() != json.loads(path.with_name(f"{name}-stats.json").read_text(encoding="utf-8"))["sha256"]:
        raise SystemExit(f"{name}.json이 통계 파일에 적힌 해시와 다릅니다.")
    return load(path)


def build_g1(g0, rows):
    """G0를 복사해 WROTE와 파생 관계를 더한다. 파생 관계는 늘 원본 엣지에서 처음부터 다시 센다."""
    graph = g0.copy()
    graph.graph.clear()  # 조회용 캐시를 물려받지 않는다
    graph.remove_edges_from([(h, t, k) for h, t, k, e in graph.edges(keys=True, data=True) if e["origin"] == "derived"])
    for row in adapt(rows)[0]:
        if row["r"] == "WROTE":
            add_row(graph, row)
    cast = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))  # 영화 → 관계 → 사람 → [triple_id]
    for h, t, key, e in graph.edges(keys=True, data=True):
        if e["r"] in ("DIRECTED", "ACTED_IN"):
            cast[t][e["r"]][h].append(key)
    proof = defaultdict(dict)
    for movie, roles in cast.items():
        actors = roles["ACTED_IN"]
        for director, keys in roles["DIRECTED"].items():
            for actor in actors:
                if actor != director:
                    proof[director, "WORKED_WITH", actor][movie] = sorted(keys + actors[actor])
        for a, b in combinations(sorted(actors), 2):
            proof[a, "CO_STARRED_WITH", b][movie] = sorted(actors[a] + actors[b])
    docs = {k: e["source_doc"] for *_, k, e in graph.edges(keys=True, data=True)}
    for (a, relation, b), movies in proof.items():
        graph.add_edge(a, b, key="derived:" + relation, r=relation, h=graph.nodes[a]["name"], t=graph.nodes[b]["name"],
                       count=len(movies), movie_ids=sorted(movies), evidence={m: movies[m] for m in sorted(movies)},
                       source_docs=sorted({docs[k] for keys in movies.values() for k in keys}),
                       origin="derived", version=DERIVED_VERSION)
    return graph


def compare(old, new):
    """전체와 종류별 증감. 관계는 (이전, 이후)로 적는다."""
    def count(graph):
        return {"nodes": graph.number_of_nodes(), "edges": graph.number_of_edges(),
                "node_types": Counter(n["kind"] for _, n in graph.nodes(data=True)),
                "relations": Counter(e["r"] for *_, e in graph.edges(data=True)),
                "origins": Counter("derived" if e["origin"] == "derived" else "extracted" for *_, e in graph.edges(data=True))}
    a, b = count(old), count(new)
    pair = lambda x, y: {"g0": x, "g1": y, "change": y - x}
    return {k: pair(a[k], b[k]) if isinstance(a[k], int) else {n: pair(a[k][n], b[k][n]) for n in sorted(a[k] | b[k])} for k in a}


def build(name="g0", root=ROOT):
    """G0는 한 번 고정하면 덮어쓰지 않는다. G1은 고정한 G0에서 다시 만든다."""
    root = Path(root)
    source, folder = root / "data/triples/triples.json", root / "output/graph"
    rows, source_hash = json.loads(source.read_text(encoding="utf-8")), hashlib.sha256(source.read_bytes()).hexdigest()
    stats_path = folder / f"{name}-stats.json"
    if name == "g0":
        graph, stats = build_g0(rows)
        fresh = folder / "g0.new.json"
        digest = save(graph, fresh)
        if stats_path.exists() and json.loads(stats_path.read_text(encoding="utf-8"))["sha256"] != digest:
            raise SystemExit(f"고정한 g0와 결과가 다릅니다. 기존 파일은 그대로 두었고 새 결과는 {fresh.relative_to(root)}에 있습니다.")
        fresh.replace(folder / "g0.json")
    else:
        g0 = load_graph("g0", root)
        fixed = json.loads((folder / "g0-stats.json").read_text(encoding="utf-8"))
        if fixed["triples_sha256"] != source_hash:
            raise SystemExit("삼중항이 G0를 만들 때와 다릅니다. G0와 G1은 같은 삼중항에서 만들어야 합니다.")
        graph = build_g1(g0, rows)
        stats = {"g0_sha256": fixed["sha256"], "derived_version": DERIVED_VERSION} | compare(g0, graph)
        digest = save(graph, folder / "g1.json")
    stats = {"graph": name, "sha256": digest, "triples_sha256": source_hash} | stats
    stats_path.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


def show(stats, root=ROOT):
    graph = load_graph(stats["graph"], root)
    if stats["graph"] == "g1":
        print(f"G1: SHA-256 {stats['sha256'][:16]} (G0 {stats['g0_sha256'][:16]}에서 만듦)")
        line = lambda label, v: print(f"  {label}: {v['g0']:,} → {v['g1']:,} ({v['change']:+,})")
        line("노드", stats["nodes"])
        line("엣지", stats["edges"])
        for group in ("node_types", "relations", "origins"):
            for label, v in stats[group].items():
                if v["change"] or group == "origins":
                    line(label, v)
        return
    print(f"G0: 노드 {stats['nodes']:,}개, 엣지 {stats['edges']:,}개, SHA-256 {stats['sha256'][:16]}")
    print("노드:", ", ".join(f"{k} {v}" for k, v in stats["node_types"].items()))
    print(f"뺀 WROTE {stats['excluded_wrote']}행, 값이 빠진 행 {len(stats['missing'])}개, 방향을 바꾼 행 {stats['reversed']}개")
    for relation, n in stats["relations"].items():
        h, t, e = min(((h, t, e) for h, t, e in graph.edges(data=True) if e["r"] == relation), key=lambda x: x[2]["triple_id"])
        print(f"  {relation}: 엣지 {n['edges']}, 고유 사실 {n['facts']}\n    예: {e['h']} → {e['t']}  [{e['source_doc']}] {e['evidence'][:50]}")
    for name, kinds in stats["same_name_different_type"].items():
        print(f"  이름이 같고 종류가 다른 노드: {name} ({', '.join(kinds)})")
