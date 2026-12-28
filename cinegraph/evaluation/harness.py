"""8문항을 G0와 G1에서 같은 조건으로 실행한다. 스키마 실험은 문서 검색을 쓰지 않고, 서비스 실험은 따로 저장한다."""
import csv
import json
import os
import re
import statistics
import time
import uuid
from datetime import datetime
from pathlib import Path

from cinegraph.doctor import ollama_call
from cinegraph.evaluation import verdicts
from cinegraph.graph import answer as ga
from cinegraph.graph import build, query
from cinegraph.ingestion.extract import base_name, read_document
from cinegraph.retrieval import names

BUDGET = 100_000  # 질문 하나가 살펴볼 수 있는 엣지 수. 두 그래프에 똑같이 적용한다


class Counted:
    """조회가 살펴본 엣지를 세는 그래프. 결과는 원래 그래프와 같다."""

    def __init__(self, graph, budget=BUDGET):
        self.source, self.budget, self.seen = graph, budget, 0

    def __getattr__(self, name):
        return getattr(self.source, name)

    def __contains__(self, node):
        return node in self.source

    def __getitem__(self, node):
        return self.source[node]

    def count(self, edges):
        edges = list(edges)
        self.seen += len(edges)
        if self.seen > self.budget:
            raise RuntimeError("탐색 예산 초과")
        return edges

    def out_edges(self, *args, **kwargs):
        return self.count(self.source.out_edges(*args, **kwargs))

    def in_edges(self, *args, **kwargs):
        return self.count(self.source.in_edges(*args, **kwargs))

    def edges(self, *args, **kwargs):
        return self.count(self.source.edges(*args, **kwargs))


def questions(root=build.ROOT):
    """문항과 기대값. 기대한 이름이 적어 둔 원문에 없으면 그 칸을 미확인으로 바꾼다."""
    texts = {read_document(p)[0]: p.read_text(encoding="utf-8") for p in (Path(root) / "data/docs").glob("*.md")}
    squash = lambda x: re.sub(r"[\s·]", "", x)
    with (Path(root) / "data/checks.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for q in rows:
        text = squash(" ".join(texts.get(d, "") for d in q["source_doc"].split(";")))
        lost = [i for i in filter(None, q["expected_ids"].split(";")) if squash(base_name(i.split(":", 1)[1])) not in text]
        if lost:
            q["reference_status"] = f"미확인: 원문에서 찾지 못한 기대값 {', '.join(lost)}"
    return rows


def judge(graph, q, status, ids, path, calls):
    """기대 ID, 관계, 보류 조건만 비교한다. 문장이 자연스러운지는 사람이 본다."""
    want = set(filter(None, q["expected_ids"].split(";")))
    if q["reference_status"].startswith("미확인"):
        return "미확인", "", ""
    if status == "error":
        return "틀림", "", ""
    if not want:
        return ("맞음", "", "") if not ids and calls == 0 else ("틀림", "GENERATION", "답이 없는 질문에 답하거나 생성 모델을 불렀다")
    got, relations = set(ids), set(re.findall(r"[A-Z_]{4,}", q["expected_path"]))
    if absent := sorted(r for r in relations if not query.has_relation(graph, r)):
        return ("틀림" if got != want else "맞음"), "GRAPH", f"스키마에 {', '.join(absent)} 관계가 없음"
    if got - want:
        return "틀림", "RETRIEVAL", f"기대하지 않은 항목: {', '.join(sorted(got - want))}"
    if missing := sorted(want - got):
        # 원본 관계 자체가 없으면 추출에서 빠진 것이고, 있는데 못 찾았으면 조회 잘못이다
        no_edge = {i: [r for r in sorted(relations) if i in graph and not query.neighbors(graph, i, r)] if i in graph else ["노드"] for i in missing}
        extracted = all(no_edge.values())
        why = "; ".join(f"{i}: {', '.join(r) or '관계는 있으나 조회되지 않음'}" + (" 없음" if r else "") for i, r in no_edge.items())
        return "일부 맞음" if got else "틀림", "GRAPH" if extracted else "RETRIEVAL", ("추출에서 빠짐. " if extracted else "") + why
    if lost := sorted(relations - set(re.findall(r"-([A-Z_]{4,})->", path))):
        return "일부 맞음", "RETRIEVAL", f"근거에 빠진 관계: {', '.join(lost)}"
    return "맞음", "", ""


def run_one(name, graph, q, titles, aliases, instructions, call):
    """문항 하나를 앞 질문과 상관없이 실행한다. 실패해도 행을 남긴다."""
    start, stage, counted = time.perf_counter(), "RETRIEVAL", Counted(graph)
    row = {"id": q["id"], "graph_version": name, "actual_answer": "", "actual_ids": "", "actual_path": "", "generation_calls": 0, "retries": 0,
           "run_id": uuid.uuid4().hex[:12], "edges_scanned": 0, "graph_ms": "", "model_text_used": ""}
    detail, failure = {}, None
    try:
        text = names.normalize(q["question"], aliases)
        order = ga.interpret(graph, text, titles, names.ambiguous(text, aliases))
        found = ga.execute(counted, order) if order["status"] == "ready" else order
        row["edges_scanned"] = counted.seen
        times = []
        for _ in range(30 if order["status"] == "ready" else 0):
            clock = time.perf_counter()
            ga.execute(graph, order)
            times.append((time.perf_counter() - clock) * 1000)
        measuring = sum(times) / 1000
        row["graph_ms"] = round(statistics.median(times), 3) if times else ""
        stage = "GENERATION"
        result = ga.explain(graph, found, q["question"], instructions, call)
        proof = {p["label"]: p for mine in ga.pick(found, result["evidence"]) for p in mine} if found["status"] == "ok" else {}
        row |= {"actual_answer": result["answer"], "actual_ids": ";".join(r["id"] for r in found["rows"]), "run_status": found["status"],
                "actual_path": "; ".join(dict.fromkeys(f"{p['h']} -{p['r']}-> {p['t']}" for p in proof.values())),
                "generation_calls": result["generation_calls"], "model_text_used": "예" if result["model_used"] else "아니오"}
        detail = {"found": {k: v for k, v in found.items() if k != "triples"}, "evidence": result["evidence"], "citations": result["citations"],
                  "model_output": result["model_output"], "model_reason": result["reason"], "query": order}
        start += measuring  # 시간을 재려고 되풀이한 조회는 응답 시간에서 뺀다
    except Exception as error:
        failure = f"{type(error).__name__}: {error}"
        row |= {"run_status": "error", "actual_answer": "처리 중 오류가 나서 답하지 못했습니다.", "edges_scanned": counted.seen}
    row["latency_ms"] = round((time.perf_counter() - start) * 1000)
    row["auto_verdict"], row["error_stage"], row["error_detail"] = judge(
        graph, q, row["run_status"], [i for i in row["actual_ids"].split(";") if i], row["actual_path"], row["generation_calls"])
    if failure:
        row |= {"error_stage": stage, "error_detail": failure}
    return row, detail


def run(root=build.ROOT, out=None, call=ollama_call):
    """8문항 x 2그래프. 모델 캐시가 한쪽에 유리하지 않도록 문항마다 실행 순서를 바꾼다."""
    root, out = Path(root), Path(out or verdicts.OUT)
    verdicts.collect(out)  # 오래 실행하기 전에 CSV에 적힌 판정부터 확인한다
    graphs = {n: build.load_graph(n, root) for n in ("g0", "g1")}
    for g in graphs.values():
        query.has_relation(g, "WROTE"), query.name_index(g)  # 한 번만 만드는 색인은 비용에서 뺀다
    titles, aliases = {base_name(read_document(p)[0]) for p in (root / "data/docs").glob("*.md")}, names.load_aliases(root)
    instructions = (root / "prompts/answer.md").read_text(encoding="utf-8").strip()
    model = os.getenv("CHAT_MODEL") or "qwen3:4b"
    stamp = {n: verdicts.digest((root / f"output/graph/{n}.json").read_text(encoding="utf-8")) for n in graphs}
    rows, log = [], []
    for number, q in enumerate(questions(root)):
        for place, name in enumerate(("g0", "g1") if number % 2 == 0 else ("g1", "g0"), 1):
            row, detail = run_one(name, graphs[name], q, titles, aliases, instructions, call)
            row |= {k: q[k] for k in ("question", "expected_answer", "expected_ids", "expected_path", "reference_status")}
            row |= {"run_order": place, "answer_hash": verdicts.digest(row["actual_answer"], row["actual_ids"], row["actual_path"]),
                    "input_hash": verdicts.digest(*(q[k] for k in ("question", "expected_answer", "expected_ids", "expected_path", "source_doc", "source_section")), stamp[name])}
            rows.append(row)
            log.append(row | {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "model": model, "budget": BUDGET, "text_fallback": False} | detail)
    rows.sort(key=lambda r: (r["id"], r["graph_version"]))
    file = out / "runs/schema.jsonl"
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in log)
    rows = verdicts.write(rows, out)
    show(rows)
    return rows


def show(rows):
    for r in rows:
        print(f"{r['id']} {r['graph_version'].upper()} 자동 {r['auto_verdict']}  엣지 {r['edges_scanned']}  조회 {r['graph_ms'] or '-'}ms  전체 {r['latency_ms']}ms"
              f"  생성 {r['generation_calls']}회" + (f"  {r['error_stage']}: {r['error_detail']}" if r["error_stage"] else ""))
    print("\n자동 비교")
    for name, ids in verdicts.groups(rows).items():
        print(f"  {name}: {len(ids)}건" + (f" ({', '.join(ids)})" if ids else ""))
    left = {s: sum(r["review_status"] == s for r in rows) for s in (verdicts.WAITING, verdicts.REVIEW, verdicts.DONE)}
    print("사람 판정: " + ", ".join(f"{k} {v}" for k, v in left.items()))


def names_in(graph, q, text):
    """답에 나온 (기대한 이름 수, 전체 기대 수, 기대하지 않은 이름). 질문에 있던 이름은 세지 않는다."""
    squash = lambda x: re.sub(r"[\s·,]", "", x)
    ids = [i for i in q["expected_ids"].split(";") if i]
    said = [i for i in ids if squash(base_name(i.split(":", 1)[1])) in squash(text)]
    kind, asked = ids[0].split(":")[0] + ":", {i for g in ga.find_entities(graph, q["question"])[0] for i in g}
    extra = {g[0] for g in ga.find_entities(graph, text)[0] if g[0].startswith(kind) and not set(g) & (set(ids) | asked)}
    return len(said), len(ids), sorted(query.label(graph, i) for i in extra)


def service(root=build.ROOT, out=None, invoke=None):
    """문서 검색까지 쓰는 실제 서비스의 결과. 스키마 비교와 섞지 않도록 다른 파일에 둔다."""
    if invoke is None:
        from cinegraph.agent.service import invoke
    rows = []
    for q in questions(root):
        for name in ("g0", "g1"):
            r = invoke(q["question"], graph_version=name, question_id=q["id"], version="v9")
            answered = r["status"] in ("ok", "partial")
            n, total, extra = names_in(build.load_graph(name, root), q, r["answer"]) if q["expected_ids"] and answered else (0, len(list(filter(None, q["expected_ids"].split(";")))), [])
            check = f"{n}/{total}" if total else "답함" if answered else "보류함"
            rows.append({"id": q["id"], "graph_version": name, "status": r["status"], "tool": r["strategy"], "expected_names_in_answer": check, "unexpected_names": ", ".join(extra),
                         "latency_ms": r["latency_ms"], "model_calls": sum(r["llm_calls"].values()), "retries": r["retry_count"], "run_id": r["run_id"], "actual_answer": r["answer"]})
            print(f"{q['id']} {name.upper()} {r['status']} 도구 {r['strategy']} 기대한 이름 {check}{" 더 나옴 " + ", ".join(extra) if extra else ""} {r['latency_ms'] / 1000:.1f}초", flush=True)
    file = Path(out or verdicts.OUT) / "service-results.csv"
    with file.open("w", encoding="utf-8-sig", newline="") as f:
        table = csv.DictWriter(f, list(rows[0]))
        table.writeheader()
        table.writerows(rows)
    return rows


def sources(q, root=build.ROOT):
    """판정할 때 읽을 원문: [(문서, 관련 줄)]. 기대한 이름과 관계 낱말이 있는 줄을 고른다."""
    docs = {read_document(p)[0]: p.read_text(encoding="utf-8") for p in (Path(root) / "data/docs").glob("*.md")}
    asked = [base_name(i.split(":", 1)[1]) for i in filter(None, q["expected_ids"].split(";"))] + re.findall(r"봉준호|송강호|이무영", q["question"])
    words = "|".join(w for r, w in (("WON_AWARD", "수상|영화상|미술상|작품상|대상|영화제"), ("WROTE", "각본|시나리오"), ("DIRECTED", "감독"),
                                    ("ACTED_IN", "출연|배역|주연|역 ")) if r in q["expected_path"])
    squash, out = lambda x: re.sub(r"[\s·,]", "", x), []
    for name in filter(None, q["source_doc"].split(";")):
        chosen, under = [], False
        for line in filter(None, (x.strip() for x in docs.get(name, "").splitlines())):
            if line.startswith("="):  # '각본 영화'처럼 제목에만 관계가 적힌 목록도 읽는다
                under, heading = bool(re.search(words, line)) if words else False, line
                continue
            named = base_name(name) in asked or any(squash(a) in squash(line) for a in asked)
            if named and words and (under or re.search(words, line)):
                chosen += [heading] if under and heading not in chosen else []
                chosen.append(line)
        out.append((name, chosen))
    return out
