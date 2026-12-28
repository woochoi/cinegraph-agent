"""그래프 조회. 목록, 편수, 순위, 경로를 Python으로 계산하고 근거 triple_id를 함께 돌려준다."""
from collections import defaultdict

import networkx as nx

from cinegraph.ingestion.extract import base_name

CREDITS = ("DIRECTED", "ACTED_IN")


def name_index(graph):
    """{(종류, 표시명): [ID, ...]}. 표시명이 같은 ID가 둘 이상이면 사용자에게 되묻는다."""
    if "names" not in graph.graph:
        found = defaultdict(list)
        for node, data in sorted(graph.nodes(data=True)):
            found[data["kind"], base_name(data["name"])].append(node)
        graph.graph["names"] = dict(found)
    return graph.graph["names"]


def has_relation(graph, relation):
    if "relations" not in graph.graph:
        graph.graph["relations"] = {e["r"] for *_, e in graph.edges(data=True)}
    return relation in graph.graph["relations"]


def label(graph, node):
    """표시명. 겹치는 이름이면 괄호 설명까지 보여 준다."""
    data = graph.nodes[node]
    short = base_name(data["name"])
    return short if len(name_index(graph)[data["kind"], short]) == 1 else data["name"]


def result(intent, rows, **extra):
    triples = list(dict.fromkeys(t for r in rows for t in r["triples"]))
    return {"intent": intent, "status": "ok" if rows else "no_match", "rows": rows, "triples": triples, **extra}


def neighbors(graph, node, relation):
    """관계로 이어진 {상대 ID: [triple_id]}. 방향은 가리지 않는다."""
    found = defaultdict(list)
    for h, t, key, edge in [*graph.out_edges(node, keys=True, data=True), *graph.in_edges(node, keys=True, data=True)]:
        if edge["r"] == relation:
            found[t if h == node else h].append(key)
    return {k: sorted(set(v)) for k, v in found.items()}


def to_rows(graph, found, **extra):
    return [{"id": n, "name": label(graph, n), "triples": found[n], **extra} for n in sorted(found)]


def credits(graph, node, relation, intent="credits"):
    """영화를 주면 감독·배우를, 인물을 주면 작품을 돌려준다."""
    return result(intent, to_rows(graph, neighbors(graph, node, relation)))


def awards(graph, node):
    return result("awards", to_rows(graph, neighbors(graph, node, "WON_AWARD")))


def works(graph, person, relations=CREDITS):
    found = defaultdict(list)
    for relation in relations:
        for movie, keys in neighbors(graph, person, relation).items():
            found[movie] += keys
    return found


def common(graph, a, b, awarded=False, writer=None):
    """두 사람이 감독 또는 배우로 함께한 작품의 교집합."""
    left, right = works(graph, a), works(graph, b)
    found = {m: left[m] + right[m] for m in left.keys() & right.keys()}
    found = also_wrote(graph, found, writer) if writer else found
    return result("common", to_rows(graph, only_awarded(graph, found) if awarded else found))


def only_awarded(graph, movies):
    """작품이 직접 받은 상만 본다. 배우나 감독 개인의 상은 세지 않는다."""
    won = {m: [k for h, _, k, e in graph.out_edges(m, keys=True, data=True) if e["r"] == "WON_AWARD"] for m in movies}
    return {m: movies[m] + sorted(won[m]) for m in movies if won[m]}


def awarded_movies(graph, person, relations):
    return result("awarded_movies", to_rows(graph, only_awarded(graph, works(graph, person, relations))))


def partners(graph, person, own, partner):
    """{상대: {영화: [근거]}}. G1에 파생 관계가 있으면 그것을 읽고, 없으면 원본 관계에서 센다."""
    found = defaultdict(dict)
    if has_relation(graph, "WORKED_WITH"):
        relation = "CO_STARRED_WITH" if own == partner else "WORKED_WITH"
        edges = []
        if relation == "CO_STARRED_WITH" or own == "DIRECTED":
            edges += [(t, e) for _, t, e in graph.out_edges(person, data=True) if e["r"] == relation]
        if relation == "CO_STARRED_WITH" or own == "ACTED_IN":
            edges += [(h, e) for h, _, e in graph.in_edges(person, data=True) if e["r"] == relation]
        return {other: e["evidence"] for other, e in edges}
    for movie, keys in neighbors(graph, person, own).items():
        for other, others in neighbors(graph, movie, partner).items():
            if other != person:
                found[other][movie] = sorted(keys + others)
    return found


def awarded_among(graph, *movies):
    """앞 대화에서 넘겨받은 작품 가운데 작품이 직접 상을 받은 것."""
    return result("awarded_movies", to_rows(graph, only_awarded(graph, {m: [] for m in movies if m in graph})))


def directed_and_wrote(graph, person):
    return result("filmography", to_rows(graph, also_wrote(graph, works(graph, person, ["DIRECTED"]), person)))


def between(graph, person, movie, relations):
    """인물과 영화를 직접 잇는 원본 triple_id."""
    return sorted(k for r in relations for m, keys in neighbors(graph, person, r).items() if m == movie for k in keys)


def ranking(graph, person, partner="ACTED_IN", limit=1, own=None):
    """함께한 상대를 고유 영화 수로 센다. own은 이 사람의 역할이다. 공동 순위는 모두 남긴다."""
    own = own or ("DIRECTED" if partner == "ACTED_IN" else "ACTED_IN")
    found, rows = partners(graph, person, own, partner), []
    for other in sorted(found, key=lambda p: (-len(found[p]), p)):
        count = len(found[other])
        rank = 1 + sum(len(m) > count for m in found.values())
        if rank <= limit:
            rows.append(with_movies(graph, other, found[other]) | {"count": count, "rank": rank})
    return result("ranking", rows, partners=len(found), basis=[person, partner, own, limit])


def with_movies(graph, node, movies):
    return {"id": node, "name": label(graph, node), "movies": [label(graph, m) for m in sorted(movies)],
            "triples": [k for m in sorted(movies) for k in movies[m]]}


def other_writers(graph, director):
    """감독한 영화의 각본을 쓴 다른 사람과 그 영화."""
    found = defaultdict(dict)
    for movie, keys in neighbors(graph, director, "DIRECTED").items():
        for writer, others in neighbors(graph, movie, "WROTE").items():
            if writer != director:
                found[writer][movie] = sorted(keys + others)
    return result("other_writers", [with_movies(graph, w, found[w]) for w in sorted(found)])


def also_wrote(graph, movies, writer):
    """작품 가운데 writer가 각본도 쓴 것만 남긴다."""
    wrote = neighbors(graph, writer, "WROTE")
    return {m: movies[m] + wrote[m] for m in movies if m in wrote}


def path(graph, a, b):
    """감독·출연 관계만 남긴 무방향 그래프의 최단 경로. 엣지 2개가 영화인 연결 1단계다."""
    if a == b:
        return result("path", [], edges=0, steps=0) | {"status": "same"}
    simple = nx.Graph()
    simple.add_nodes_from((a, b))
    simple.add_edges_from(sorted((h, t) for h, t, e in graph.edges(data=True) if e["r"] in CREDITS))
    try:
        paths = sorted(nx.all_shortest_paths(simple, a, b))
    except nx.NetworkXNoPath:
        return result("path", [], edges=None, steps=None) | {"status": "no_path"}
    nodes, rows = paths[0], []
    for i, node in enumerate(nodes):
        # 앞 노드와 이어 준 원본 엣지를 저장된 방향 그대로 되찾는다
        keys = [] if i == 0 else sorted(k for x, y in ((nodes[i - 1], node), (node, nodes[i - 1])) if graph.has_edge(x, y)
                                        for k, e in graph[x][y].items() if e["r"] in CREDITS)
        rows.append({"id": node, "name": label(graph, node), "triples": keys})
    return result("path", rows, edges=len(nodes) - 1, steps=(len(nodes) - 1) // 2, path_count=len(paths))
