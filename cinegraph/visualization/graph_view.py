"""영화 그래프의 일부를 같은 규칙으로 잘라 PyVis로 그린다. G0와 G1은 고르는 규칙과 좌표가 같다."""
import csv
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from pyvis.network import Network

from cinegraph.graph import build, query

START, RADIUS, LIMIT, SEED = "person:봉준호", 1, 30, 42
KINDS = {"Movie": "영화", "Person": "인물", "Award": "상", "Genre": "장르", "Theme": "주제", "Setting": "배경", "Company": "회사"}
RELATIONS = {"DIRECTED": "감독", "ACTED_IN": "출연", "WROTE": "각본", "WON_AWARD": "수상", "HAS_GENRE": "장르", "HAS_THEME": "주제",
             "SET_IN": "배경", "PRODUCED_OR_DISTRIBUTED_BY": "제작·배급", "WORKED_WITH": "협업", "CO_STARRED_WITH": "공동 출연"}
COLORS = {"WORKED_WITH": "#e07b00", "CO_STARRED_WITH": "#2f6fdb"}  # 나머지는 원본 관계라 회색
GRAY, FADED = "#8a8f98", "#dde0e5"
SHAPES = {"Movie": ("box", "#fff4d6"), "Person": ("dot", "#7fb8a4"), "Award": ("diamond", "#c9a7d8")}


def choose_start(graph, wanted=START, need=None):
    """(시작 노드, 바꾼 이유). 그 노드나 필요한 관계가 없으면 이어진 엣지가 가장 많은 인물을 쓴다."""
    has = lambda n: need is None or any(e["r"] == need for *_, e in [*graph.out_edges(n, data=True), *graph.in_edges(n, data=True)])
    if wanted in graph and has(wanted):
        return wanted, None
    people = [n for n, d in graph.nodes(data=True) if d["kind"] == "Person" and has(n)] or \
        [n for n, d in graph.nodes(data=True) if d["kind"] == "Person"]
    chosen = min(people, key=lambda n: (-graph.degree(n), n))
    why = "그래프에 없어" if wanted not in graph else f"{RELATIONS[need]} 관계가 없어"
    return chosen, f"{wanted.split(':', 1)[1]}이(가) {why} {query.label(graph, chosen)}(으)로 바꿈"


def neighborhood(graph, start=START, radius=RADIUS, limit=LIMIT, hidden=()):
    """방향을 가리지 않고 반경 안의 노드를 고른다. 넘치면 가까운 순, 영화·인물·그 밖 순, 연결 횟수, ID 순으로 자른다."""
    order = {k: i for i, k in enumerate(KINDS)}
    distance, strength, edge = {start: 0}, {start: 0}, [start]
    for step in range(1, radius + 1):
        found = defaultdict(int)
        for node in edge:
            for h, t, e in [*graph.out_edges(node, data=True), *graph.in_edges(node, data=True)]:
                other = t if h == node else h
                if e["r"] not in hidden and other not in distance:
                    found[other] = max(found[other], e.get("count", 1))
        distance |= dict.fromkeys(found, step)
        strength |= found
        edge = sorted(found)
    ranked = sorted(distance, key=lambda n: (distance[n], order[graph.nodes[n]["kind"]], -strength[n], n))
    kept, cut = ranked[:limit], ranked[limit:]
    links = defaultdict(list)
    for h, t, key, e in graph.edges(keys=True, data=True):
        if h in kept and t in kept and e["r"] not in hidden:
            links[h, t, e["r"]].append((key, e))
    return {"nodes": kept, "distance": distance, "links": dict(sorted(links.items())), "cut": len(cut),
            "cut_kinds": dict(Counter(KINDS[graph.nodes[n]["kind"]] for n in cut)), "found": len(ranked)}


def layout(graphs, views, start):
    """두 화면이 함께 쓰는 좌표. 가운데가 시작 노드, 안쪽 고리가 영화, 바깥 고리가 나머지다. 무작위 값을 쓰지 않는다."""
    rings, kind = defaultdict(set), {}
    for graph, view in zip(graphs, views):
        for n in view["nodes"]:
            kind[n] = graph.nodes[n]["kind"]
    for n in kind:
        near = min(v["distance"][n] for v in views if n in v["distance"])
        if n != start:
            rings[near, kind[n] != "Movie"].add(n)
    places, r = {start: (0, 0)}, 0
    for key in sorted(rings):
        ring = sorted(rings[key], key=lambda n: (list(KINDS).index(kind[n]), n))
        r = max(r + 190, len(ring) * 74 / (2 * math.pi))
        for i, n in enumerate(ring):
            angle = 2 * math.pi * i / len(ring) - math.pi / 2
            places[n] = (round(r * 1.25 * math.cos(angle)), round(r * math.sin(angle)))
    return places


def network(height=620):
    net = Network(height=f"{height}px", width="100%", directed=True, cdn_resources="in_line", bgcolor="#ffffff", font_color="#22252b")
    net.toggle_physics(False)
    return net


def add_node(net, graph, node, place=None, start=False, faded=False):
    data = graph.nodes[node]
    shape, color = SHAPES.get(data["kind"], ("triangle", "#b8c4d0"))
    name = data["name"]
    label = "\n".join(re.findall(r".{1,14}", query.label(graph, node)))
    net.add_node(node, label=label, title=f"{name}\n종류: {KINDS[data['kind']]}\nID: {node}", shape=shape,
                 color=FADED if faded else "#d9483b" if start else color, size=26 if start else 14,
                 font={"size": 17 if start else 14, "color": "#9aa0a8" if faded else "#22252b"},
                 **({"x": place[0], "y": place[1]} if place else {}))


def add_link(net, graph, h, t, relation, edges, near, faded=False, strong=False):
    """같은 두 노드의 같은 관계는 선 하나로 모으고 근거는 설명에 모두 적는다."""
    e, name = edges[0][1], RELATIONS[relation]
    derived = relation in COLORS
    count = e["count"] if derived else 1
    lines = [f"{query.label(graph, h)} - {name} - {query.label(graph, t)}"]
    if derived:
        lines += [f"함께한 작품 {count}편: " + ", ".join(query.label(graph, m) for m in e["movie_ids"]), "출처 문서: " + ", ".join(e["source_docs"])]
    else:
        lines += [f"원문 근거 {len(edges)}개"] + [f"[{x['source_doc']}] {x['evidence'][:80]}" for _, x in edges[:3]]
    label = f"{name} {count}편" if derived else name
    net.add_edge(h, t, title="\n".join(lines), label=label if near or count > 2 or strong else "",
                 color=FADED if faded else {"color": COLORS.get(relation, GRAY), "opacity": 1 if near or strong else 0.35},
                 width=5 if strong else 1 + 1.2 * (count - 1) if derived else 1.5,
                 arrows="" if relation == "CO_STARRED_WITH" else "to",
                 font={"size": 11, "color": "#9aa0a8" if faded else COLORS.get(relation, "#5b616b"), "strokeWidth": 3},
                 smooth={"type": "curvedCW", "roundness": 0.08 + 0.09 * (list(RELATIONS).index(relation) % 3)})


def to_html(net, size=None):
    """외부 주소를 부르지 않는 한 파일로 만든다."""
    html = net.generate_html(notebook=False)
    html = re.sub(r"<link[^>]*(?:https?:|\.\./)[^>]*?/?>", "", html, flags=re.S)
    html = re.sub(r"<script[^>]*src=\"(?:https?:|\.\./)[^>]*>\s*</script>", "", html, flags=re.S)
    html = re.sub(r"<center>\s*<h1>\s*</h1>\s*</center>", "", html)  # pyvis가 넣는 빈 제목
    html = html.replace("</head>", "<style>body{margin:0;overflow:hidden}#mynetwork{border:0!important}</style></head>", 1)
    # 숨은 탭에서는 크기가 0이라 화면 맞춤이 틀어진다. 크기가 정해질 때 다시 맞춘다
    view = "network.fit()" if size is None else (  # 비교 화면은 두 그림이 같은 배율과 중심을 쓴다
        f"const b=document.getElementById('mynetwork');network.moveTo({{position:{{x:0,y:0}},scale:Math.min(b.clientWidth/{size[0]},b.clientHeight/{size[1]})}})")
    fit = ("<script>new ResizeObserver(()=>setTimeout(()=>{network.setSize('100%','" + net.height + "');network.redraw();" + view + "},60))"
           ".observe(document.getElementById('mynetwork'))</script></body>")
    html = html.replace("</body>", fit, 1)
    return html.replace("<html>", '<html lang="ko">', 1)


def draw(graph, view, places, start, height=620):
    net = network(height)
    for n in view["nodes"]:
        add_node(net, graph, n, places[n], n == start)
    for (h, t, relation), edges in view["links"].items():
        add_link(net, graph, h, t, relation, edges, start in (h, t))
    return to_html(net, [2 * max(abs(p[k]) for p in places.values()) + 150 for k in (0, 1)])


def compare(g0, g1, start=START, radius=RADIUS, limit=LIMIT, hidden=(), height=620):
    """같은 조건으로 고른 두 화면과 개수표."""
    views = [neighborhood(g, start, radius, limit, hidden) for g in (g0, g1)]
    places = layout((g0, g1), views, start)
    return {"views": views, "html": [draw(g, v, places, start, height) for g, v in zip((g0, g1), views)], "places": places,
            "stats": stats((g0, g1), views)}


def stats(graphs, views):
    """전체와 화면을 나눠 센다. 화면의 엣지는 모아 그린 선이 아니라 원래 엣지 수다."""
    rows = []

    def add(group, name, whole, seen):
        rows.append({"구분": group, "항목": name, "G0 전체": whole[0], "G1 전체": whole[1], "전체 증감": whole[1] - whole[0],
                     "G0 화면": seen[0], "G1 화면": seen[1], "화면 증감": seen[1] - seen[0]})
    kinds = [Counter(d["kind"] for _, d in g.nodes(data=True)) for g in graphs]
    shown = [Counter(g.nodes[n]["kind"] for n in v["nodes"]) for g, v in zip(graphs, views)]
    links = [Counter(e["r"] for *_, e in g.edges(data=True)) for g in graphs]
    drawn = [Counter() for _ in views]
    for count, v in zip(drawn, views):
        for (_, _, r), edges in v["links"].items():
            count[r] += len(edges)
    total = lambda cs: [sum(c.values()) for c in cs]
    add("노드", "합계", total(kinds), total(shown))
    for k, name in KINDS.items():
        add("노드", name, [c[k] for c in kinds], [c[k] for c in shown])
    add("엣지", "합계", total(links), total(drawn))
    for r, name in RELATIONS.items():
        add("엣지", f"{name}({r})", [c[r] for c in links], [c[r] for c in drawn])
    return rows


def evidence_view(graph, triple_ids, strong=(), height=420):
    """답에 쓰인 삼중항만 그린다. strong이 있으면 그 근거만 진하게 둔다."""
    where = {k: (h, t) for h, t, k in graph.edges(keys=True)}
    links = defaultdict(list)
    for k in triple_ids:
        if k in where:
            h, t = where[k]
            links[h, t, graph.edges[h, t, k]["r"]].append((k, graph.edges[h, t, k]))
    bright = {n for (h, t, _), es in links.items() if not strong or {k for k, _ in es} & set(strong) for n in (h, t)}
    net = network(height)
    net.toggle_physics(True)
    net.set_options('{"physics": {"solver": "forceAtlas2Based", "stabilization": {"iterations": 250}}, "layout": {"randomSeed": %d}}' % SEED)
    for n in dict.fromkeys(n for h, t, _ in links for n in (h, t)):
        add_node(net, graph, n, faded=n not in bright)
    for (h, t, r), es in links.items():
        chosen = bool({k for k, _ in es} & set(strong))
        add_link(net, graph, h, t, r, es, True, faded=bool(strong) and not chosen, strong=chosen)
    return to_html(net)


def save(root=build.ROOT, wanted=START):
    """기본 조건의 before.html, after.html, graph-stats.csv."""
    g0, g1 = build.load_graph("g0", root), build.load_graph("g1", root)
    start, why = choose_start(g1, wanted, "WORKED_WITH")
    if start not in g0:
        start, why = choose_start(g0, wanted)
    result, out = compare(g0, g1, start, height=900), Path(root) / "output"
    for name, html in zip(("before", "after"), result["html"]):
        (out / f"{name}.html").write_text(html, encoding="utf-8")
    with (out / "graph-stats.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, result["stats"][0])
        writer.writeheader()
        writer.writerows(result["stats"])
    print(f"시작 {start}, 반경 {RADIUS}, 최대 {LIMIT}노드" + (f". {why}" if why else ""))
    for name, v in zip(("G0", "G1"), result["views"]):
        print(f"{name}: 반경 안 {v['found']}개 중 {len(v['nodes'])}개 표시, 잘린 노드 {v['cut']}개 {v['cut_kinds'] or ''}")
    return result
