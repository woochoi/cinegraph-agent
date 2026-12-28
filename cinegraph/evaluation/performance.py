"""V1~V9의 성능표. 검색은 문서 단위로 맞춰 비교하고, 재지 않은 값은 0점이 아니라 이유로 남긴다."""
import hashlib
import json
import os
import re
import statistics
import time
from collections import Counter
from datetime import datetime
from itertools import combinations
from pathlib import Path

import networkx as nx

from cinegraph.doctor import ollama_call
from cinegraph.evaluation.retrieval import score_question
from cinegraph.ingestion.extract import base_name, read_document, squash
from cinegraph.retrieval import reranker, search, vector

K = 5
LABELS = {"v1": "벡터", "v2": "문서 구조 보강", "v3": "단어 검색 결합", "v4": "리랭커"}
STAGES = ("DATA", "GRAPH", "RETRIEVAL", "ROUTING", "AGGREGATION", "GENERATION", "SYSTEM")


def metrics(ranked_docs, relevant, k=K):
    """문서 순위의 점수. 같은 문서의 청크가 여러 개여도 문서는 한 번만 센다.

    Recall은 찾은 정답 문서 / 전체 정답 문서, Precision은 찾은 정답 문서 / k다. 결과가 k보다 적어도 분모는 k다.
    """
    relevant = set(relevant)
    if not relevant:
        raise ValueError("정답 문서가 없는 질문은 보류율로 따로 센다")
    top = list(dict.fromkeys(ranked_docs))[:k]
    found = [d for d in top if d in relevant]
    first = next((n for n, d in enumerate(top, 1) if d in relevant), None)
    return {"recall": len(found) / len(relevant), "precision": len(found) / k, "hit": bool(found), "rr": 1 / first if first else 0.0}


def labels(q, texts):
    """(정답 문서, 목록이 완전한가, 확인하지 못한 문서). 답이 적힌 다른 문서가 있으면 Recall을 정확히 잴 수 없다."""
    known = {q["answer_doc"], *(d for d, _ in q.get("other_evidence", []))}
    others = sorted(d for d, t in texts.items() if d not in known and squash(q["expected_answer"]) in t)
    return known, not others, others


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def conditions(root):
    return {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "embed_model": os.getenv("EMBED_MODEL") or "embeddinggemma",
            "rerank_model": reranker.model_name(), "chat_model": os.getenv("CHAT_MODEL") or "qwen3:4b",
            "chat_options": {"temperature": 0, "seed": 42, "num_ctx": 12288},
            "data_sha256": {name: digest(root / name) for name in
                            ("data/manifest.json", "data/retrieval-checks.json", "data/no-answer-checks.json", "output/graph/g0.json", "output/graph/g1.json")
                            if (root / name).exists()}}


def spread(ms):
    return {"n": len(ms), "median_ms": round(statistics.median(ms), 1), "max_ms": round(max(ms), 1)}


def timed(run):
    start = time.perf_counter()
    out = run()
    return out, (time.perf_counter() - start) * 1000


def unload(model, call):
    """모델을 메모리에서 내려 첫 호출에 읽는 시간이 들어가게 한다. 모델 파일은 지우지 않는다."""
    call("/api/embed" if "embed" in model else "/api/generate", {"model": model, "keep_alive": 0} | ({"input": "x"} if "embed" in model else {}))


def retrieval(root=vector.ROOT, call=ollama_call, repeats=3):
    """V1~V4를 같은 문항으로 비교한다. V4는 재작성 없이 리랭커만 켠다."""
    root = Path(root)
    from cinegraph.agent.service import RELEVANT
    everything = json.loads((root / "data/retrieval-checks.json").read_text(encoding="utf-8"))
    used = [q for q in everything if q["status"] == "확정" and q["answer_doc"]]
    unanswerable = [q["question"] for q in everything if q["status"] == "확정" and not q["answer_doc"]]
    unanswerable += [q["question"] for q in json.loads((root / "data/no-answer-checks.json").read_text(encoding="utf-8")) if q["question"] not in unanswerable]
    texts = {read_document(p)[0]: squash(p.read_text(encoding="utf-8")) for p in (root / "data/docs").glob("*.md")}
    truth = {q["id"]: labels(q, texts) for q in used}
    out = {"k": K, "conditions": conditions(root), "questions": len(used), "recall_questions": sum(done for _, done, _ in truth.values()),
           "excluded": [{"id": q["id"], "reason": q["note"] or q["status"]} for q in everything if q not in used],
           "recall_unknown": [{"id": i, "other_docs": others} for i, (_, done, others) in truth.items() if not done], "versions": {}}
    for version in search.VERSIONS:
        index, load_ms = timed(lambda: search.load(version, root))
        rerank = version == "v4"
        look = lambda text, k: search.search_v4(index, text, True, k, call, root) if rerank else (search.search(version, index, text, k, call, root), None)
        unload(out["conditions"]["embed_model"], call)
        if rerank:
            reranker.load.cache_clear()
        (_, info), cold = timed(lambda: look(used[0]["question"], K))
        if rerank and not info["rerank"]["used"]:
            out["versions"][version] = {"skipped": info["rerank"]["reason"]}
            continue
        rows, ms = [], []
        for q in used:
            for _ in range(1 if rerank else repeats):
                (hits, _), one = timed(lambda: look(q["question"], K))
                ms.append(one)
            wide = hits if rerank else look(q["question"], len(index["chunks"]))[0]
            if rerank:  # 순위는 리랭커가 다시 매긴 후보 20개 전체에서 본다
                wide = look(q["question"], 20)[0]
            known, done, _ = truth[q["id"]]
            rows.append({"id": q["id"], "type": q["type"], **metrics([h["doc"] for h in wide], known), "recall_known": done,
                         "evidence_rank": score_question(q, wide)["evidence_rank"]})
        exact = [r["recall"] for r in rows if r["recall_known"]]
        evidence = [r["evidence_rank"] for r in rows]
        result = {"recall_at_5": round(statistics.mean(exact), 4) if exact else None, "precision_at_5": round(statistics.mean(r["precision"] for r in rows if r["recall_known"]), 4) if exact else None,
                  "hit_at_5": sum(r["hit"] for r in rows), "doc_mrr": round(statistics.mean(r["rr"] for r in rows), 4),
                  "evidence_hits": sum(bool(e and e <= K) for e in evidence), "evidence_mrr": round(sum(1 / e for e in evidence if e and e <= K) / len(rows), 4),
                  "missed": [r["id"] for r, e in zip(rows, evidence) if not (e and e <= K)],
                  "index_load_ms": round(load_ms, 1), "cold_ms": round(cold, 1), "warm": spread(ms) | {"repeats": 1 if rerank else repeats}, "questions": rows, "hold": None}
        if rerank:
            low = lambda text: max((h["rerank_score"] for h in look(text, K)[0]), default=0) < RELEVANT
            answerable = sum(low(q["question"]) for q in used)
            result["hold"] = {"threshold": RELEVANT, "held": sum(map(low, unanswerable)), "unanswerable": len(unanswerable), "wrongly_held": answerable, "answerable": len(used)}
        out["versions"][version] = result
    done = {v: r for v, r in out["versions"].items() if "skipped" not in r}
    out["recommended"] = max(done, key=lambda v: (done[v]["evidence_hits"], done[v]["evidence_mrr"])) if done else None
    save(root, "retrieval-comparison", out)
    show_retrieval(out)
    return out


def save(root, name, out):
    path = Path(root) / f"output/eval/{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


def show_retrieval(out):
    n = out["questions"]
    print(f"문항 {n}개, Recall을 정확히 잴 수 있는 문항 {out['recall_questions']}개, 제외 {len(out['excluded'])}개")
    print("버전  Recall@5  Precision@5  Hit@5  문서MRR@5  근거@5  근거MRR@5  예열 전ms  예열 후 중앙값ms")
    for v, r in out["versions"].items():
        if "skipped" in r:
            print(f"{v}  미실행: {r['skipped']}")
            continue
        print(f"{v}  {r['recall_at_5']}  {r['precision_at_5']}  {r['hit_at_5']}/{n}  {r['doc_mrr']}  {r['evidence_hits']}/{n}  {r['evidence_mrr']}  "
              f"{r['cold_ms']:,.0f}  {r['warm']['median_ms']} (n={r['warm']['n']})" + (f"  놓침 {', '.join(r['missed'])}" if r["missed"] else ""))
        if r["hold"]:
            h = r["hold"]
            print(f"    답 없는 질문 {h['held']}/{h['unanswerable']} 보류, 답 있는 질문을 잘못 보류 {h['wrongly_held']}/{h['answerable']}")
    print("V1~V3은 관련도 기준이 없어 검색 단계의 보류율을 잴 수 없다(해당 없음)")
    print(f"권장 검색: {out['recommended']}")


def valid_paths(graphs, limit=300):
    """문서가 있는 인물 쌍의 경로를 다른 방법으로 다시 확인한다. 두 그래프의 길이도 같아야 한다."""
    from cinegraph.graph import answer as ga
    from cinegraph.graph import query
    g0 = graphs["g0"]
    people = sorted((n for n in g0 if n.startswith("person:")), key=lambda n: (-g0.degree(n), n))[:25]
    plain = nx.Graph((h, t) for h, t, e in g0.edges(data=True) if e["r"] in query.CREDITS)
    count, bad = Counter(), []
    for a, b in list(combinations(people, 2))[:limit]:
        want = nx.shortest_path_length(plain, a, b) if a in plain and b in plain and nx.has_path(plain, a, b) else None
        for name, g in graphs.items():
            found = query.path(g, a, b)
            wrong = ga.audit(g, found) if found["status"] == "ok" else None
            count["checked"] += 1
            if wrong or found["edges"] != want:
                bad.append([name, a, b, wrong or f"길이 {found['edges']}, 기대 {want}"])
    return {"pairs": count["checked"] // len(graphs), "checked": count["checked"], "valid": count["checked"] - len(bad), "bad": bad}


def valid_citations(root, graph, chunks, raw):
    """마지막 실행 기록의 인용이 실제 자료를 가리키는지 본다. 주장이 참인지는 보지 않는다."""
    runs = {}
    for version in ("v8", "v9"):
        path = root / f"output/runs/{version}.jsonl"
        for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
            r = json.loads(line)
            if r.get("question_id"):
                runs[version, r["question_id"], r["graph_version"]] = r
    edges = {k: e for *_, k, e in graph.edges(keys=True, data=True)}
    total, bad, answers, bare = 0, [], 0, []
    for (version, q, g), r in runs.items():
        if r["status"] not in ("ok", "partial"):
            continue
        answers += 1
        if not r["citations"]:
            bare.append(f"{version} {q}")
        for c in r["citations"]:
            total += 1
            e = edges.get(c)
            if not (c in chunks or e and squash(e["evidence"]) in raw.get(e["source_doc"], "")):
                bad.append([version, q, c])
    return {"answers": answers, "citations": total, "valid": total - len(bad), "bad": bad, "answers_without_citation": bare}


def agent(root=vector.ROOT, call=ollama_call, repeats=5):
    """V5~V9. 조회·경로·인용·라우팅은 지금 재고, 모델 답변은 저장된 실제 실행 결과를 읽는다."""
    from cinegraph.evaluation import router
    from cinegraph.evaluation.graph import evaluate as graph_checks
    from cinegraph.graph import build
    root = Path(root)
    graphs = {n: build.load_graph(n, root) for n in ("g0", "g1")}
    index = search.load("v3", root)
    raw = {read_document(p)[0]: squash(p.read_text(encoding="utf-8")) for p in (root / "data/docs").glob("*.md")}
    out = {"conditions": conditions(root), "sets": {}, "routing": {}, "answers": {}}
    kinds = {"Q1": "사실", "Q2": "공통 작품", "Q3": "수상 조건", "Q4": "자료에 없음", "Q5": "각본", "Q6": "각본", "Q7": "조건 결합", "Q8": "조건 결합"}
    for version in ("v5", "v6"):
        rows = graph_checks(root, version)
        out["sets"][version] = {k: [sum(r["ok"] for r in rows if kinds[r["id"]] == k), sum(x == k for x in kinds.values())] for k in dict.fromkeys(kinds.values())}
    out["paths"] = valid_paths(graphs)
    out["citations"] = valid_citations(root, graphs["g1"], {c["chunk_id"] for c in index["chunks"]}, raw)
    for source in ("router-checks", "router-heldout"):
        rows = router.evaluate(source, root)
        out["routing"][source] = {"ok": sum(r["ok"] for r in rows), "count": len(rows), "model_calls": sum(r["routing_calls"] for r in rows)}
    for name, file in (("답 없는 질문(V8)", "v8-no-answer-checks"), ("답 있는 문서 질문(V8)", "v8-answerable"), ("복합 질문(V9)", "v9-complex-checks")):
        path = root / f"output/eval/{file}.json"
        if not path.exists():
            out["answers"][name] = {"skipped": "실행 결과 없음"}
            continue
        rows = json.loads(path.read_text(encoding="utf-8"))
        out["answers"][name] = {"count": len(rows), "ok": sum(r["ok"] for r in rows), "complete": sum(r["complete"] for r in rows) if "complete" in rows[0] else None,
                                "held": sum(r["status"] not in ("ok", "partial") for r in rows), "retried": sum(r["retry_count"] > 0 for r in rows),
                                "recovered": sum(r["retry_count"] > 0 and r["ok"] and r["status"] in ("ok", "partial") for r in rows),
                                "latency": spread([r["latency_ms"] for r in rows]),
                                "measured": datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="minutes")}
    out["chat"] = chat_time(root, out["conditions"]["chat_model"], graphs["g1"], call, repeats)
    save(root, "agent-comparison", out)
    show_agent(out)
    return out


def chat_time(root, model, graph, call, repeats):
    """같은 질문으로 모델을 읽는 첫 호출과 예열 후 호출을 나눠 잰다."""
    from cinegraph.graph import answer as ga
    question, rules = "봉준호와 송강호가 함께한 영화는?", (root / "prompts/answer.md").read_text(encoding="utf-8").strip()
    found = ga.plan(graph, question)
    run = lambda: timed(lambda: ga.draft(graph, found, question, rules, call))
    unload(model, call)
    (first, cold), warm = run(), [run() for _ in range(repeats)]
    if failed := [d["reason"] for d, _ in [(first, cold), *warm] if d["reason"]]:
        return {"skipped": failed[0]}
    return {"question": question, "cold_ms": round(cold), "warm": spread([ms for _, ms in warm])}


def show_agent(out):
    print("\n질문 유형별 집합 일치")
    for v, kinds in out["sets"].items():
        print(f"  {v}: " + ", ".join(f"{k} {a}/{b}" for k, (a, b) in kinds.items()))
    p, c = out["paths"], out["citations"]
    print(f"경로: 인물 {p['pairs']}쌍 x 2그래프, 유효 {p['valid']}/{p['checked']}")
    print(f"인용: 답변 {c['answers']}개의 인용 {c['valid']}/{c['citations']}개가 실제 자료를 가리킴. 주장이 참이라는 뜻은 아님. 인용 없는 답변 {len(c['answers_without_citation'])}개")
    for name, r in out["routing"].items():
        print(f"라우팅 {name}: {r['ok']}/{r['count']}")
    for name, r in out["answers"].items():
        print(f"{name}: " + (f"미실행. {r['skipped']}" if "skipped" in r else f"맞음 {r['ok']}/{r['count']}, 보류 {r['held']}, 재검색 {r['retried']}, 재검색으로 회복 {r['recovered']}, 중앙값 {r['latency']['median_ms'] / 1000:.1f}초"))
    t = out["chat"]
    print(f"답변 모델: {t['skipped']}" if "skipped" in t else f"답변 모델: 예열 전 {t['cold_ms']:,}ms, 예열 후 중앙값 {t['warm']['median_ms']:,}ms (n={t['warm']['n']})")


def failures(root=vector.ROOT):
    return json.loads((Path(root) / "data/failures.json").read_text(encoding="utf-8"))
