"""질문 한 건을 LangGraph로 처리한다. CLI와 UI는 invoke 하나만 부른다.

LangGraph의 실행 노드는 아래 메서드다. 영화 그래프의 Person·Movie 노드는 cinegraph/graph/build.py의 add_row가 만든다.
State는 두 그래프 사이에서 개체 ID(entities, movie_ids)와 근거 triple_id(triples)를 나른다.
"""
import json
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field

from cinegraph.agent import planner
from cinegraph.doctor import ollama_call
from cinegraph.graph import answer as ga
from cinegraph.graph import build, query
from cinegraph.ingestion.extract import base_name, read_document, squash
from cinegraph.retrieval import answer as text_answer
from cinegraph.retrieval import hybrid, names, query_rewriter, reranker, search

Tool = Literal["graph_lookup", "shortest_path", "rank_actors", "common_movies", "awards", "hybrid_search", "evidence_lookup"]
# 조회 함수 → (의도, 도구). 수상이나 각본 조건이 붙은 공통 작품은 COMPOSITE로 바뀐다
OPERATION_TOOLS = {"credits": ("FACT", "graph_lookup"), "awards": ("FACT", "graph_lookup"), "other_writers": ("FACT", "graph_lookup"),
                   "directed_and_wrote": ("FACT", "graph_lookup"), "path": ("PATH", "shortest_path"),
                   "ranking": ("RANK", "rank_actors"), "common": ("INTERSECTION", "common_movies"),
                   "awarded_movies": ("COMPOSITE", "graph_lookup"), "awarded_among": ("COMPOSITE", "awards")}
VERIFY = re.compile(r"근거|출처|맞아|맞나|맞는지|맞습니까|사실이야|사실인가|사실인지")
SEMANTIC = re.compile(r"다룬|다루는|소재|주제|분위기|비슷|줄거리|이야기|내용|촬영|언제|왜|계기|이유|맡은|맡았|연기한|연기했|배역|평가|관객|흥행|의미|배경")
COUNTING = re.compile(r"몇 ?(?:편|작품)|가장 많이|순위|상위|제일 많이")
RELEVANT = 0.36  # 리랭커 점수가 이보다 낮으면 관련 문서로 보지 않는다. 정한 방법은 output/eval/v8-threshold.json
MAX_RETRY = 1
NOT_FOUND = re.compile(r"(?:확인|명시|언급|기재|포함|제공|기술)(?:되지|되어 있지|돼 있지|하지) (?:않|못)|(?:확인할|찾을|알) 수 없|(?:정보|내용|언급|자료|근거|기록)(?:이|가|는|은)? ?(?:없(?:습|다|음|어)|존재하지 않)|나와 있지 않|존재하지 않(?:습|는다|음|았)")
EMPTY_SESSION = {"confirmed_entities": [], "previous_movie_ids": [], "previous_triples": []}


class RouterPlan(BaseModel):
    """모델이 제안할 수 있는 계획. 여기에 없는 의도와 도구는 받지 않는다."""
    model_config = ConfigDict(extra="forbid")
    intent: Literal["FACT", "PATH", "RANK", "INTERSECTION", "SEMANTIC", "VERIFY", "COMPOSITE", "CLARIFY"]
    entity_ids: list[str]
    steps: list[Tool] = Field(max_length=4)
    clarification: str | None


class State(TypedDict, total=False):
    question: str
    rewritten_query: str
    entities: list[str]
    intent: str
    graph_version: str
    strategy: str
    documents: list[dict[str, Any]]
    triples: list[dict[str, Any]]
    paths: list[list[str]]
    movie_ids: list[str]
    aggregation: dict[str, Any]
    citations: list[str]
    answer: str
    status: str
    retry_count: int
    tool_trace: list[dict[str, Any]]
    latency_ms: int
    llm_calls: dict[str, int]
    reason: str
    route_note: str
    session: dict[str, list[str]]
    order: dict[str, Any]
    draft: dict[str, Any]
    plan: list[dict[str, Any]]
    plan_source: str
    results: list[dict[str, Any]]
    searched: list[list[Any]]
    notes: list[str]
    dropped: list[str]


class Agent:
    def __init__(self, graph_version="g1", root=build.ROOT, call=ollama_call, rerank=True, version="v9", **given):
        """version: v7은 경로 선택만, v8은 재검색과 검증, v9는 복합 질문 계획까지 한다.

        given으로 graph, titles, aliases, known, locate를 주면 파일 대신 쓴다(테스트용)."""
        self.version, self.lock = version, threading.Lock()
        self.root, self.call, self.rerank, self.graph_version = Path(root), call, rerank, graph_version
        for name, value in given.items():
            self.__dict__[name] = value
        look = lambda order: ga.execute(self.graph, order)
        self.tools = {"graph_lookup": look, "shortest_path": look, "rank_actors": look, "common_movies": look, "awards": look,
                      "hybrid_search": self.hybrid_search, "evidence_lookup": self.evidence}
        self.app = self.compile()

    # 자료는 처음 쓸 때 한 번만 읽는다
    @cached_property
    def graph(self):
        return build.load_graph(self.graph_version, self.root)

    @cached_property
    def index(self):
        return search.load("v4", self.root)

    @cached_property
    def aliases(self):
        return names.load_aliases(self.root)

    @cached_property
    def known(self):
        return query_rewriter.load_known(self.root)

    @cached_property
    def titles(self):
        return {base_name(read_document(p)[0]) for p in (self.root / "data/docs").glob("*.md")}

    @cached_property
    def raw(self):
        return {read_document(p)[0]: squash(p.read_text(encoding="utf-8")) for p in (self.root / "data/docs").glob("*.md")}

    @cached_property
    def instructions(self):
        path = self.root / "prompts/answer.md"
        return path.read_text(encoding="utf-8").strip()

    # 도구
    def hybrid_search(self, question, query=None, scope=(), earlier=()):
        """query로 후보를 찾고 question으로 순서를 매긴다. scope를 주면 그 인물과 작품을 다룬 청크에서만 찾는다."""
        off = {"used": False, "reason": "리랭커 끔"}
        if not (query or scope):
            hits, info = search.search_v4(self.index, question, self.rerank, call=self.call, root=self.root)
            return hits, info["rerank"] or off
        found = hybrid.search(self.index, query or question, hybrid.CANDIDATES, self.call, self.chunks_about(scope) if scope else None)
        found += [h for h in earlier if h["chunk_id"] not in {f["chunk_id"] for f in found}]
        if not self.rerank:
            return found[:5], off
        with self.lock:  # 검색은 동시에 해도 리랭커는 한 번에 하나만 쓴다
            return reranker.rerank(question, found)

    def chunks_about(self, ids):
        """개체의 자기 문서와 작품 제목이 《》로 적힌 청크. 자기 문서가 없는 인물은 이름이 나온 청크."""
        chunks, found = self.index["chunks"], set()
        for name in (self.graph.nodes[i]["name"] for i in ids):
            short = base_name(name)
            docs = {c["doc"] for c in chunks}
            own = {name} & docs or {d for d in docs if base_name(d) == short}
            found |= {i for i, c in enumerate(chunks) if c["doc"] in own or f"《{short}》" in c["text"] or (not own and short in c["text"])}
        return found

    def locate(self, e):
        """근거 구절이 원문 어디에 있는지 찾는다."""
        text = squash(e["evidence"])
        for c in self.index["chunks"]:
            if c["doc"] == e["source_doc"] and text in squash(c["text"]):
                return {"found": True, "chunk_id": c["chunk_id"], "section": c["section"]}
        return {"found": text in self.raw.get(e["source_doc"], ""), "chunk_id": None, "section": "분류 또는 절 경계"}

    def evidence(self, proof):
        return [p | self.locate(p) for p in proof]

    # 실행 노드
    def parse(self, s):
        """이전 결과를 비우고, 앞 대화를 가리키는 말을 푼다."""
        session, question = EMPTY_SESSION | (s.get("session") or {}), s["question"].strip()
        out = {"question": question, "rewritten_query": names.normalize(question, self.aliases), "entities": [], "intent": "",
               "graph_version": self.graph_version, "strategy": "", "documents": [], "triples": [], "paths": [], "movie_ids": [],
               "aggregation": {}, "citations": [], "answer": "", "status": "pending", "retry_count": 0, "reason": "",
               "route_note": "", "llm_calls": {"routing": 0, "planning": 0, "answer": 0}, "session": session, "order": {}, "draft": {},
               "plan": [], "plan_source": "", "results": [], "searched": [], "notes": [], "dropped": []}
        persons, movies = session["confirmed_entities"], session["previous_movie_ids"]
        if any(p.search(question) for p in (query_rewriter.PERSON_REF, query_rewriter.MOVIE_REF, query_rewriter.LIST_REF)):
            asking = query_rewriter.unclear(question, persons, movies)
            if asking:
                return out | {"intent": "CLARIFY", "status": "ambiguous", "reason": asking}
            out["rewritten_query"] = names.normalize(query_rewriter.substitute(question, persons, movies), self.aliases)
        return out

    def resolve(self, s):
        """이름을 그래프의 고유 ID로 바꾼다. 조회 방법도 규칙으로 정해 본다."""
        if s["status"] != "pending":
            return {}
        text = s["rewritten_query"]
        order = ga.interpret(self.graph, text, self.titles, names.ambiguous(text, self.aliases), tolerant=True)
        return {"entities": order.get("entities", []), "order": order}

    def route(self, s):
        """규칙으로 정하고, 규칙으로 안 되는 질문만 모델에 묻는다."""
        if s["status"] != "pending":
            return {}
        text, order, session = s["rewritten_query"], s["order"], s["session"]
        ids = s["entities"]
        persons, movies = ([i for i in ids if i.startswith(k)] for k in ("person:", "movie:"))
        if query_rewriter.LIST_REF.search(s["question"]) and re.search(r"수상|상을 받|상 받", s["question"]):
            return self.go(ga.ready("awarded_among", session["previous_movie_ids"], session["previous_movie_ids"]), "앞 답변의 작품 ID를 사용")
        if VERIFY.search(text):
            if len(persons) == 1 and len(movies) == 1:
                relations = [r for r, w in (("ACTED_IN", "출연|나온|나왔|나오"), ("DIRECTED", "감독|연출"), ("WROTE", "각본|시나리오|썼|쓴"))
                             if re.search(w, text)] or ["ACTED_IN", "DIRECTED", "WROTE"]
                return {"intent": "VERIFY", "strategy": "evidence_lookup",
                        "order": {"triples": query.between(self.graph, persons[0], movies[0], relations)}}
            if not ids and order["status"] == "not_found" and not order.get("unknown"):
                if session["previous_triples"]:
                    return {"intent": "VERIFY", "strategy": "evidence_lookup", "order": {"triples": session["previous_triples"]}}
                return {"intent": "CLARIFY", "status": "ambiguous", "reason": "어떤 답변의 근거를 찾는지 알려 주세요"}
        if self.version == "v9" and ids and order["status"] != "ambiguous" and not order.get("unknown"):
            masked = ga.find_entities(self.graph, text, self.titles)[2]
            if planner.is_complex(masked, ids):
                if word := planner.condition(masked):
                    return {"intent": "UNSUPPORTED", "status": "unsupported", "reason": f"'{word}' 조건은 아직 처리하지 못합니다"}
                return {"intent": "COMPLEX", "strategy": "plan", "route_note": "그래프 조회와 문서 내용이 함께 필요한 질문"}
        if order["status"] == "ready":
            return self.go(order, "규칙")
        if order["status"] == "ambiguous":
            return {"intent": "CLARIFY", "status": "ambiguous", "reason": order["reason"] + ". 어느 쪽인지 알려 주세요"}
        if order.get("unknown"):
            return {"intent": "FACT", "status": "empty", "reason": order["reason"]}
        if COUNTING.search(text) or (order.get("constraint") and persons):
            # 문서 후보 몇 개로 전체 편수나 목록을 말하면 틀리므로 문서 검색으로 넘기지 않는다
            return {"intent": "UNSUPPORTED", "status": "unsupported", "reason": order["reason"]}
        if SEMANTIC.search(text):
            return {"intent": "SEMANTIC", "strategy": "hybrid_search", "route_note": "규칙"}
        return self.ask_router(s, persons, movies)

    def go(self, order, note):
        intent, tool = OPERATION_TOOLS[order["op"]]
        if order["op"] == "common" and any(order["args"][2:]):
            intent = "COMPOSITE"
        if order["ignored"]:
            note += f". 뜻을 확인하지 못하고 넘어간 말: {', '.join(order['ignored'])}"
        return {"intent": intent, "strategy": tool, "order": order, "route_note": note}

    def ask_router(self, s, persons, movies):
        """모델은 의도만 제안한다. 개체와 도구는 코드가 확인하고 고른다."""
        calls = s["llm_calls"] | {"routing": 1}
        documents = lambda why: {"intent": "SEMANTIC", "strategy": "hybrid_search", "route_note": why, "llm_calls": calls}
        given = [{"id": i, "name": query.label(self.graph, i)} for i in s["entities"]]
        try:
            reply = self.call("/api/chat", {
                "model": os.getenv("CHAT_MODEL") or "qwen3:4b", "stream": False, "think": False,
                "format": RouterPlan.model_json_schema(), "options": {"temperature": 0, "seed": 42, "num_predict": 400},
                "messages": [{"role": "system", "content": (Path(build.ROOT) / "prompts/router.md").read_text(encoding="utf-8").strip()},
                             {"role": "user", "content": json.dumps({"question": s["rewritten_query"], "entities": given}, ensure_ascii=False)}]})
            plan = RouterPlan.model_validate_json(reply["message"]["content"])
            unknown = set(plan.entity_ids) - set(s["entities"])
            if unknown:
                return documents(f"모델 계획 거절: 없는 개체 {', '.join(sorted(unknown))}")
        except Exception as error:
            return documents(f"모델 계획을 쓰지 못함: {type(error).__name__}")
        if plan.intent == "SEMANTIC":
            return documents("모델 판단")
        if s["order"].get("unread") or s["order"].get("constraint"):
            return documents(f"모델은 {plan.intent}를 제안했으나 읽지 못한 조건이 있어 문서 검색으로 바꿈: {s['order']['reason']}")
        if plan.intent == "CLARIFY" and plan.clarification and not s["entities"]:
            return {"intent": "CLARIFY", "status": "ambiguous", "reason": plan.clarification, "route_note": "모델 판단", "llm_calls": calls}
        two = len(persons) == 2 and not movies
        award = bool(re.search(r"수상|상을 받|상 받", s["rewritten_query"]))  # 질문에 없는 수상 조건을 붙이지 않는다
        order = {"PATH": two and ("path", persons), "INTERSECTION": two and ("common", persons),
                 "COMPOSITE": two and ("common", [*persons, award]),
                 "RANK": len(persons) == 1 and not movies and ("ranking", persons)}.get(plan.intent)
        if not order:
            return documents(f"모델은 {plan.intent}를 제안했으나 맞는 조회가 없어 문서 검색으로 바꿈")
        return self.go(ga.ready(*order, s["entities"], s["order"].get("ignored", [])), f"모델 판단({plan.intent})") | {"llm_calls": calls}

    def graph_search(self, s):
        found = self.tools[s["strategy"]](s["order"])
        rows = found["rows"]
        out = {"aggregation": found, "movie_ids": [r["id"] for r in rows if r["id"].startswith("movie:")],
               "paths": [[r["id"] for r in rows]] if found["intent"] == "path" and rows else [], "reason": found["reason"] or ""}
        if found["status"] == "ok":
            out["triples"] = ga.evidence(self.graph, found["triples"])
        return out | {"trace": {"tool": s["strategy"], "input": {"op": s["order"]["op"], "args": s["order"]["args"]},
                                "output": f"{found['status']}, 결과 {len(rows)}개, 삼중항 {len(found['triples'])}개"}}

    def text_search(self, s):
        question, query, scope = (s["searched"] or [[s["rewritten_query"], None, []]])[-1]
        if s["retry_count"]:
            hits, info = self.tools["hybrid_search"](question, query=query, scope=scope, earlier=() if scope else s["documents"])
        else:
            hits, info = self.tools["hybrid_search"](question)
        return {"documents": hits, "searched": s["searched"] or [[question, query, scope]],
                "trace": {"tool": "hybrid_search", "input": {"question": question, "query": query or question, "scope": scope},
                          "output": [h["chunk_id"] for h in hits], "scores": [round(h["rerank_score"], 3) for h in hits if "rerank_score" in h],
                          "rerank": info}}

    def weak(self, hits, ids=()):
        """문서가 질문에 답하기에 모자란 이유. 충분하면 None. 점수가 없으면(리랭커 끔) 점수는 보지 않는다."""
        scores = [h["rerank_score"] for h in hits if "rerank_score" in h]
        if scores and max(scores) < RELEVANT:
            return f"관련도가 낮음(최고 {max(scores):.3f}, 기준 {RELEVANT})"
        text = squash(" ".join(f"{h['doc']} {h['text']}" for h in hits))
        lost = [n for n in (base_name(self.graph.nodes[i]["name"]) for i in ids) if squash(n) not in text]
        return f"찾은 문서에 {', '.join(lost)}에 관한 내용이 없음" if lost else None

    def retry(self, s):
        """모자란 부분만 다른 방법으로 한 번 더 찾는다. 앞에서 한 요청과 같으면 하지 않는다."""
        again = {"retry_count": s["retry_count"] + 1, "status": "pending"}
        if s["intent"] == "COMPLEX":
            return again | {"trace": {"why": s["reason"]}, "reason": ""}
        if s["strategy"] == "hybrid_search":
            words = [t.form for t in hybrid.kiwi().tokenize(s["rewritten_query"]) if t.tag in ("NNG", "NNP", "SL", "SN", "XR")
                     and t.form not in ("영화", "작품", "배우", "감독")]
            request = [s["rewritten_query"], " ".join(words) or None, s["entities"]]
            if request in s["searched"] or request[1:] == [None, []]:
                return {"status": "empty", "reason": "다르게 찾을 방법이 없습니다", "trace": {"why": s["reason"]}}
            return again | {"searched": s["searched"] + [request], "trace": {"why": s["reason"], "next": request}, "reason": ""}
        found, lost = self.prove(s["aggregation"])
        gone = [r["name"] for r in s["aggregation"]["rows"] if r["id"] not in {x["id"] for x in found["rows"]}]
        out = again | {"aggregation": found, "triples": ga.evidence(self.graph, found["triples"]), "documents": [], "reason": "",
                       "movie_ids": [r["id"] for r in found["rows"] if r["id"].startswith("movie:")],
                       "notes": [f"원문에서 근거를 확인하지 못한 항목 {len(gone)}개는 뺐습니다"] if gone else [],
                       "trace": {"why": s["reason"], "lost": lost}}
        return out if found["rows"] else out | {"status": "unverified", "reason": "근거를 원문에서 확인하지 못해 답을 보류합니다"}

    def prove(self, found):
        """원문에서 못 찾은 근거는 같은 사실의 다른 근거로 바꾸고, 바꿀 것이 없는 항목은 뺀다."""
        lost = []
        while True:
            chosen = ga.pick(found, ga.evidence(self.graph, found["triples"]))
            bad = [p["triple_id"] for mine in chosen for p in self.tools["evidence_lookup"](mine) if not p["found"]]
            if not bad:
                return found, lost
            lost += bad
            found = ga.without(self.graph, found, bad)

    # 복합 질문
    def make_plan(self, s):
        """모델에 작업 순서를 묻고 검사한다. 쓸 수 없으면 규칙으로 정한다."""
        text, ids, calls = s["rewritten_query"], s["entities"], s["llm_calls"] | {"planning": 1}
        given = [{"id": i, "name": query.label(self.graph, i)} for i in ids]
        try:
            plan = planner.ask_model(text, given, (Path(build.ROOT) / "prompts/planner.md").read_text(encoding="utf-8").strip(), self.call)
            proposed, why = [p.model_dump() for p in plan.steps], planner.problem(plan, text, ids)
        except Exception as error:
            proposed, why = None, f"모델 계획을 쓰지 못함({type(error).__name__})"
        source = "모델"
        if why:
            plan, source = planner.by_rule(text, ga.find_entities(self.graph, text, self.titles)[2], ids), f"규칙. {why}"
        trace = {"proposed": proposed, "refused": why}
        if not plan:  # 계획 없이 문서만 찾는다
            return {"intent": "SEMANTIC", "strategy": "hybrid_search", "llm_calls": calls, "plan_source": f"없음. {why}", "trace": trace}
        return {"plan": [p.model_dump() for p in plan.steps], "plan_source": source, "llm_calls": calls, "trace": trace}

    def run_plan(self, s):
        """앞 단계를 기다려야 하면 차례로, 서로 상관없는 문서 검색은 동시에 실행한다. 두 번째에는 모자란 검색만 다시 한다."""
        results = {r["id"]: r for r in s["results"]}
        todo = [p for p in s["plan"] if not s["retry_count"] or results[p["id"]].get("weak")]
        log = []
        while todo:
            waiting = {p["id"] for p in todo}
            now = [p for p in todo if not set(p["after"]) & waiting]
            run = lambda p: self.run_task(p, results, s)
            searches = [p for p in now if p["tool"] == "hybrid_search"]
            done = [run(p) for p in now if p not in searches]
            with ThreadPoolExecutor(4) as pool:
                done += list(pool.map(run, searches))
            for r in done:
                results[r["id"]] = r
                log.append({"id": r["id"], "tool": r["tool"], "input": r["input"], "output": r["output"], "weak": r.get("weak"),
                            "together": len(searches) if r["tool"] == "hybrid_search" else 1})
            todo = [p for p in todo if p not in now]
        rows = [results[p["id"]] for p in s["plan"]]
        limit = 5 if sum(bool(r.get("hits")) for r in rows) < 2 else 3
        hits = {h["chunk_id"]: h for r in rows if not r.get("weak") for h in r.get("hits", [])[:limit]}
        graph = [r for r in rows if r.get("found")]
        triples = list(dict.fromkeys(t for r in graph for t in r["found"]["triples"]))
        listed = [r["movie_ids"] for r in graph if r["movie_ids"]]
        return {"results": rows, "documents": list(hits.values()), "triples": ga.evidence(self.graph, triples),
                "movie_ids": listed[-1] if listed else [], "trace": {"tool": "plan", "steps": log}}

    def run_task(self, p, results, s):
        """계획의 한 단계. 입력 ID는 질문의 개체이거나 앞 단계의 결과다."""
        ids = p["entity_ids"] or [i for a in p["after"] for i in results[a]["movie_ids"]]
        out = {"id": p["id"], "tool": p["tool"], "input": {"ids": ids}, "movie_ids": []}
        if not ids:
            return out | {"output": "앞 단계 결과가 없어 실행하지 않음", "skipped": True}
        if p["tool"] == "hybrid_search":
            named = f"{', '.join(query.label(self.graph, i) for i in p['entity_ids'])}: " if p["entity_ids"] else ""
            question = s["rewritten_query"] if s["retry_count"] else named + p["query"]
            hits, _ = self.tools["hybrid_search"](question, query=None, scope=ids)
            why = self.weak(hits) if hits else "찾은 문서가 없음"
            return out | {"input": {"question": question, "ids": ids}, "hits": hits, "weak": why, "output":
                          [[h["chunk_id"], round(h["rerank_score"], 3)] if "rerank_score" in h else [h["chunk_id"]] for h in hits]}
        op, args = {"graph_lookup": ("credits", [*ids, p["relation"], "filmography"]), "common_movies": ("common", ids),
                    "shortest_path": ("path", ids), "rank_actors": ("ranking", ids), "awards": ("awarded_among", ids)}[p["tool"]]
        found = self.tools[p["tool"]](ga.ready(op, args, ids))
        why, lost = ga.audit(self.graph, found) if found["status"] == "ok" else None, []
        if why:
            raise ValueError(why)
        if found["status"] == "ok":
            found, lost = self.prove(found)
        title = {"graph_lookup": {"DIRECTED": "감독 작품", "ACTED_IN": "출연 작품", "WROTE": "각본 작품"}.get(p["relation"]), "common_movies": "함께한 작품",
                 "shortest_path": "연결 경로", "rank_actors": "함께 가장 많이 작업한 배우", "awards": "그중 상을 받은 작품"}[p["tool"]]
        who = "" if p["tool"] == "awards" else "·".join(query.label(self.graph, i) for i in ids) + " "
        return out | {"found": found if found["rows"] else None, "title": who + title, "lost": lost, "reason": found["reason"],
                      "movie_ids": [r["id"] for r in found["rows"] if r["id"].startswith("movie:")] if p["tool"] in planner.LISTS else [],
                      "output": f"{found['status']}, 결과 {len(found['rows'])}개" + (f", 원문에서 확인하지 못한 근거 {len(lost)}개" if lost else "")}

    def facts(self, s, marked=True):
        """그래프 단계의 확정 결과를 한 줄씩."""
        return [f"{r['title']}: " + ga.summary(r["found"], ga.pick(r["found"], s["triples"]) if marked else None) for r in s["results"] if r.get("found")]

    def check_plan(self, s):
        failed = [r for r in s["results"] if r.get("weak")]
        if failed and s["retry_count"] < MAX_RETRY:
            return {"status": "partial", "reason": "; ".join(f"{r['id']}단계 {r['weak']}" for r in failed)}
        empty = [r for r in s["results"] if r["tool"] != "hybrid_search" and not r.get("found") and not r.get("skipped")]
        notes = [f"{r['title']}: {r.get('reason') or '근거를 원문에서 확인하지 못했습니다'}" for r in empty]
        for r in failed:
            named = [query.label(self.graph, i) for i in next(p for p in s["plan"] if p["id"] == r["id"])["entity_ids"]]
            notes.append(f"문서에서 {', '.join(named) + '에 관한 ' if named else ''}답을 찾지 못했습니다")
        if not s["documents"] and not any(r.get("found") for r in s["results"]):
            return {"status": "empty", "reason": ". ".join(notes)}
        return {"status": "ok", "notes": notes, "reason": ""}

    def evidence_lookup(self, s):
        """삼중항의 근거 구절을 원문에서 다시 찾는다."""
        if s["intent"] == "VERIFY":
            proof = ga.evidence(self.graph, [t for t in s["order"]["triples"]])
        else:
            proof = list({p["label"]: p for mine in ga.pick(s["aggregation"], s["triples"]) for p in mine}.values())
        placed = self.tools["evidence_lookup"](proof)
        out = {"documents": placed, "trace": {"tool": "evidence_lookup", "input": [p["triple_id"] for p in proof],
                                              "output": f"원문에서 확인 {sum(p['found'] for p in placed)}/{len(placed)}"}}
        return out | ({"triples": placed} if s["intent"] == "VERIFY" else {})

    def check(self, s):
        """답을 쓸 만한 근거가 있는지 본다."""
        if s["status"] != "pending":
            return {}
        if s["intent"] == "COMPLEX":
            return self.check_plan(s)
        fixing = self.version != "v7"
        if s["strategy"] == "hybrid_search":
            why = fixing and s["documents"] and self.weak(s["documents"], s["entities"])
            if why and s["retry_count"] < MAX_RETRY:
                return {"status": "partial", "reason": why}
            if why:
                return {"status": "empty", "reason": f"다시 찾아도 근거가 모자랍니다. {why}"}
            return {"status": "ok"} if s["documents"] else {"status": "empty", "reason": "관련 문서를 찾지 못했습니다"}
        if s["intent"] == "VERIFY":
            if not s["triples"]:
                return {"status": "empty", "reason": "수집한 자료에서 그 관계의 근거를 찾지 못했습니다. 실제로 아니라는 뜻은 아닙니다"}
        elif s["aggregation"]["status"] != "ok":
            return {"status": "same" if s["aggregation"]["status"] == "same" else "empty"}
        elif fixing and (wrong := ga.audit(self.graph, s["aggregation"])):
            return {"status": "unverified", "reason": f"조회 결과가 원본 관계와 맞지 않아 보류합니다: {wrong}"}
        lost = [d["triple_id"] for d in s["documents"] if not d["found"]]
        if lost and fixing and s["intent"] == "VERIFY" and len(lost) < len(s["triples"]):
            return {"status": "ok", "triples": [p for p in s["triples"] if p["found"]],
                    "notes": [f"원문에서 확인하지 못한 근거 {len(lost)}개는 뺐습니다"]}
        if lost and fixing and s["intent"] != "VERIFY" and s["retry_count"] < MAX_RETRY:
            return {"status": "partial", "reason": f"원문에서 확인하지 못한 근거: {', '.join(lost)}"}
        if lost:
            return {"status": "unverified", "reason": f"원문에서 확인하지 못한 근거가 있습니다: {', '.join(lost)}"}
        return {"status": "ok"}

    def compose(self, s):
        if s["intent"] == "VERIFY":
            lines = [f"[{p['label']}] {p['h']} -{p['r']}-> {p['t']}: 문서 '{p['source_doc']}'({p['section']})의 \"{p['evidence'][:100]}\""
                     for p in s["triples"][:10]]
            more = f"\n외 {len(s['triples']) - 10}개" if len(s["triples"]) > 10 else ""
            return {"draft": {"text": f"원문에서 확인한 근거 {len(s['triples'])}개입니다.\n" + "\n".join(lines) + more}}
        calls = s["llm_calls"] | {"answer": 1}
        if s["intent"] == "COMPLEX":
            if not s["documents"]:
                return {"draft": {"text": None}}
            facts = self.facts(s, marked=False)
            if not any(p["after"] for p in s["plan"]) and facts:  # 그래프로 답한 부분은 다시 묻지 않는다
                facts, asked = [], ". ".join(p["query"] for p in s["plan"] if p["tool"] == "hybrid_search") + "?"
            else:
                asked = s["rewritten_query"]
            question = asked + ("\n이미 확정된 조회 결과(다시 세거나 바꾸지 않는다. 작품은 이 안에서만 고른다):\n- " + "\n- ".join(facts) if facts else "")
            try:
                reply = text_answer.generate(question, self.labelled(s), self.instructions, self.call)
            except Exception as error:
                if not s["triples"]:
                    raise
                return {"draft": {"text": None}, "llm_calls": calls, "notes": s["notes"] + [f"문서로 답을 쓰는 중 오류가 났습니다({type(error).__name__})"]}
            return {"draft": {"text": reply["answer"], "done_reason": reply.get("done_reason")}, "llm_calls": calls}
        if s["strategy"] == "hybrid_search":
            given = s["documents"] if self.version == "v7" else self.labelled(s)
            reply = text_answer.generate(s["rewritten_query"], given, self.instructions, self.call)
            return {"draft": {"text": reply["answer"], "done_reason": reply.get("done_reason")}, "llm_calls": calls}
        return {"draft": ga.draft(self.graph, s["aggregation"], s["rewritten_query"], self.instructions, self.call), "llm_calls": calls}

    @staticmethod
    def labelled(s):
        """모델이 긴 문서 ID를 잘못 옮겨 쓰지 않도록 D1, D2로 줄여 준다."""
        return [h | {"chunk_id": f"D{n}"} for n, h in enumerate(s["documents"], 1)]

    @staticmethod
    def restore(s, text):
        """D1을 실제 문서 ID로 되돌린다. 주지 않은 번호는 없는 근거로 남긴다."""
        ids = [h["chunk_id"] for h in s["documents"]]
        real = lambda m: f"[{ids[int(m[1]) - 1]}]" if 0 < int(m[1]) <= len(ids) else f"[없는 문서#{m[1]}]"
        label = r"(?<![A-Za-z0-9])D(\d+)(?!\d)"
        text = re.sub(rf"[\[(]\s*({label}(?:\s*[,;·]\s*{label})*)\s*[\])]", lambda m: m[1] + " ", text)  # 묶음 괄호를 먼저 벗긴다
        return re.sub(label, real, text)

    def screen(self, s, text):
        """초안을 줄마다 대조해 (남길 글, 뺀 줄, 인용한 청크)를 돌려준다. 인용, 숫자, 이름만 확인하고 문장의 뜻까지 보증하지는 않는다."""
        docs = {h["chunk_id"]: squash(f"{h['doc']} {h['text']}").replace(",", "") for h in s["documents"]}
        given = squash(" ".join([s["rewritten_query"], *self.facts(s, marked=False)])).replace(",", "")
        inside = {i for r in s["results"] if r["tool"] == "hybrid_search" for i in r["input"]["ids"]}
        lines = [x.strip() for x in text.splitlines() if x.strip() and x.strip() not in set(self.instructions.splitlines())]
        marks = [text_answer.citations(x, list(docs)) for x in lines]
        everything = {c for valid, invalid in marks if not invalid for c in valid}

        def wrong(line, valid, invalid):
            if invalid:
                return f"없는 근거 {', '.join(invalid)}"
            plain = re.sub(r"\[[^\]]*\]", " ", line)
            source = given + " ".join(docs[c] for c in valid or sorted(everything))
            flat = squash(plain).replace(",", "")
            numbers = re.findall(r"\d+(?:편|명|단계)", flat) + re.findall(r"\d+", re.sub(r"^\d+[.)]", "", flat))
            if new := [n for n in numbers if not re.search(rf"(?<!\d){n}(?!\d)", source)]:
                return f"자료에 없는 숫자 {new[0]}"
            groups = ga.find_entities(self.graph, plain, self.titles)
            if new := [t for t in re.findall(r"《([^《》]+)》", plain) if squash(base_name(t)).replace(",", "") not in source]:
                return f"자료에 없는 작품 {new[0]}"
            for ids in groups[0]:
                name = base_name(self.graph.nodes[ids[0]]["name"])
                if squash(name).replace(",", "") not in source:
                    return f"자료에 없는 이름 {name}"
                if s["movie_ids"] and ids[0].startswith("movie:") and not set(ids) & (inside | set(s["entities"]) | set(s["movie_ids"])):
                    return f"조회 결과 밖의 작품 {name}"
            return None
        kept, dropped = [], []
        for line, (valid, invalid) in zip(lines, marks):
            why = wrong(line, valid, invalid)
            (dropped if why else kept).append(f"{line} ({why})" if why else line)
        cited = text_answer.citations("\n".join(kept), list(docs))[0]
        return "\n".join(kept), dropped, cited

    def finish_text(self, s):
        """문서로 쓴 초안에서 확인된 줄만 남긴다."""
        d, facts = s["draft"], self.facts(s) if s["intent"] == "COMPLEX" else []
        used = {t["triple_id"] for r in s["results"] if r.get("found") for mine in ga.pick(r["found"], s["triples"]) for t in mine}
        body, dropped, cited, notes = "", [], [], list(s["notes"])
        failure = None
        if d["text"] is not None:
            d = d | {"text": self.restore(s, d["text"])}
            body, dropped, cited = self.screen(s, d["text"])
            # 자료 범위만 적은 줄은 건너뛰고 첫 결론을 본다. 일부만 못 찾았다는 답은 근거가 달린 다른 줄이 있을 때만 남긴다
            bare = lambda x: re.sub(r"\[[^\]]*\]|자료 범위|검색된 자료에서|확인된 작품|근거 ID|첫 문장|결론|\W", "", x)
            said = [x for x in d["text"].splitlines() if x.strip() not in set(self.instructions.splitlines()) and len(bare(x)) > 1]
            first = said[0] if said else ""
            rest = [x for x in said[1:] if "[" in x and not NOT_FOUND.search(x)]
            if NOT_FOUND.search(first) and not (re.search(r"(?:으나|지만)[ ,]", first) and rest):
                failure = {"status": "empty", "reason": "찾은 문서에 질문의 답이 없습니다"}
            elif d.get("done_reason") == "length":
                failure = {"status": "unverified", "reason": "모델이 답을 끝맺지 못했습니다. 찾은 문서: " + ", ".join(h["chunk_id"] for h in s["documents"])}
            elif not cited:
                failure = {"status": "unverified", "reason": "답변의 근거를 확인하지 못했습니다. 찾은 문서: " + ", ".join(h["chunk_id"] for h in s["documents"])}
            elif dropped:
                notes.append(f"근거와 맞지 않거나 확인하지 못한 문장 {len(dropped)}개는 뺐습니다")
        if failure and not facts:
            return failure | {"dropped": dropped}
        if failure:
            body, cited = "", []
            notes.append(failure["reason"].split(". 찾은 문서")[0])
        text = "\n".join([*facts, *([""] if facts and body else []), *([body] if body else [])])
        out = {"answer": text + "".join(f"\n\n({n.rstrip('.')}.)" if i == 0 else f"\n({n.rstrip('.')}.)" for i, n in enumerate(notes)),
               "citations": sorted(used) + cited, "status": "partial" if notes else "ok", "dropped": dropped, "notes": notes, "reason": ""}
        known = query_rewriter.next_state(s["rewritten_query"], body or text, self.known)
        return out | {"session": known | {"previous_triples": sorted(used)}}

    def verify(self, s):
        """초안을 결과와 대조한다. 통과한 글만 answer가 된다."""
        d = s["draft"]
        if s["intent"] == "VERIFY":
            out = {"answer": d["text"], "citations": [p["triple_id"] for p in s["triples"]]}
        elif s["intent"] == "COMPLEX" or (s["strategy"] == "hybrid_search" and self.version != "v7"):
            return self.finish_text(s)
        elif s["strategy"] == "hybrid_search":
            rules = set(self.instructions.splitlines())  # 모델이 지침 문장을 답변에 옮겨 쓰는 일이 있다
            d = d | {"text": "\n".join(x for x in (d["text"] or "").splitlines() if x.strip() not in rules).strip()}
            valid, invalid = text_answer.citations(d["text"] or "", [h["chunk_id"] for h in s["documents"]])
            if not valid or invalid or d["done_reason"] == "length":
                return {"status": "unverified", "reason": "답변의 근거를 확인하지 못했습니다. 찾은 문서: " + ", ".join(h["chunk_id"] for h in s["documents"])}
            out = {"answer": d["text"], "citations": valid}
        else:
            r = ga.finish(self.graph, s["aggregation"], d)
            out = {"answer": r["answer"], "citations": r["citations"], "reason": f"모델 설명을 쓰지 않음: {r['reason']}" if r["reason"] else ""}
        if s["notes"]:
            out |= {"answer": out["answer"] + "\n\n(" + ". ".join(s["notes"]) + ".)", "status": "partial"}
        return out | {"session": self.next_session(s, out)}

    def next_session(self, s, out):
        """다음 질문이 가리킬 수 있는 것만 남긴다."""
        if s["strategy"] == "hybrid_search":
            return query_rewriter.next_state(s["rewritten_query"], out["answer"], self.known) | {"previous_triples": []}
        if s["intent"] == "VERIFY":
            return s["session"] | {"previous_triples": out["citations"]}
        rows = [] if s["intent"] == "PATH" else [r["id"] for r in s["aggregation"]["rows"]]
        kind = lambda ids, k: [i for i in ids if i.startswith(k)]
        return {"confirmed_entities": kind(rows, "person:") or kind(s["entities"], "person:"),
                "previous_movie_ids": kind(rows, "movie:") or kind(s["entities"], "movie:"), "previous_triples": out["citations"]}

    def hold(self, s):
        """생성 모델을 부르지 않고 멈춘 이유를 알린다."""
        lead = {"ambiguous": "", "same": "", "empty": "제공된 자료에서 확인할 수 없습니다. ", "unsupported": "아직 답할 수 없는 질문입니다. ",
                "unverified": "", "error": "처리 중 오류가 났습니다. 자료가 없다는 뜻은 아닙니다. "}[s["status"]]
        return {"answer": lead + s["reason"].rstrip(".") + ("" if s["reason"].endswith("?") else "."), "citations": []}

    def compile(self):
        flow = StateGraph(State)
        for name in ("parse", "resolve", "route", "graph_search", "text_search", "evidence_lookup", "make_plan", "run_plan", "check", "retry", "compose", "verify", "hold"):
            flow.add_node(name, self.step(name))
        flow.add_edge(START, "parse")
        flow.add_edge("parse", "resolve")
        flow.add_edge("resolve", "route")
        flow.add_conditional_edges("route", self.after_route, ["graph_search", "text_search", "evidence_lookup", "make_plan", "hold"])
        flow.add_conditional_edges("make_plan", lambda s: "run_plan" if s["plan"] else "text_search", ["run_plan", "text_search"])
        flow.add_edge("run_plan", "check")
        flow.add_conditional_edges("graph_search", self.after_graph, ["evidence_lookup", "check"])
        flow.add_edge("text_search", "check")
        flow.add_edge("evidence_lookup", "check")
        flow.add_conditional_edges("check", lambda s: {"ok": "compose", "partial": "retry"}.get(s["status"], "hold"), ["compose", "retry", "hold"])
        flow.add_conditional_edges("retry", self.after_retry, ["text_search", "evidence_lookup", "run_plan", "hold"])
        flow.add_edge("compose", "verify")
        flow.add_conditional_edges("verify", lambda s: END if s["status"] in ("ok", "partial") else "hold", {END: END, "hold": "hold"})
        flow.add_edge("hold", END)
        return flow.compile()

    @staticmethod
    def after_route(s):
        if s["status"] != "pending":
            return "hold"
        return {"hybrid_search": "text_search", "evidence_lookup": "evidence_lookup", "plan": "make_plan"}.get(s["strategy"], "graph_search")

    @staticmethod
    def after_retry(s):
        if s["status"] != "pending":
            return "hold"
        return {"hybrid_search": "text_search", "plan": "run_plan"}.get(s["strategy"], "evidence_lookup")

    @staticmethod
    def after_graph(s):
        return "evidence_lookup" if s["intent"] == "COMPOSITE" and s["triples"] and s["status"] == "pending" else "check"

    def step(self, name):
        """노드마다 시간과 도구 입출력을 남기고, 예외는 error 상태로 바꾼다."""
        run = getattr(self, name)

        def node(s):
            start = time.perf_counter()
            if s.get("status") == "error" and name != "hold":
                return {}
            try:
                out = run(s)
            except Exception as error:
                out = {"status": "error", "reason": f"{name} 단계 {type(error).__name__}"}
            entry = {"node": name, **out.pop("trace", {}), "ms": round((time.perf_counter() - start) * 1000, 1)}
            before = [] if name == "parse" else s["tool_trace"]
            return out | {"tool_trace": before + [entry]}
        return node

    def invoke(self, question, session=None):
        """질문 하나를 처리한다. session은 앞 질문의 결과에 담긴 session이고, 주지 않으면 독립 질문이다."""
        start = time.perf_counter()
        s = self.app.invoke({"question": question, "session": session or {}, "status": "pending", "tool_trace": []})
        return s | {"latency_ms": round((time.perf_counter() - start) * 1000)}

    def route_only(self, question, session=None):
        """경로 선택만 확인한다. 조회와 답변 생성은 하지 않는다."""
        s = {"question": question, "session": session or {}}
        for name in ("parse", "resolve", "route"):
            s |= self.step(name)(s)
        return s

    def mermaid(self):
        # 어두운 화면에서도 읽히도록 밝은 상자에 어두운 글자를 쓴다
        return re.sub(r"(classDef (?:default|last) .*)", r"\1,color:#1f2328", self.app.get_graph().draw_mermaid())


@lru_cache(4)
def get_agent(graph_version="g1", rerank=True, version="v9"):
    return Agent(graph_version, rerank=rerank, version=version)


def invoke(question, session=None, graph_version="g1", rerank=True, question_id=None, version="v9"):
    """CLI와 UI가 함께 쓰는 입구. 실행 기록을 남긴다."""
    s = get_agent(graph_version, rerank, version).invoke(question, session)
    keep = {k: v for k, v in s.items() if k not in ("documents", "order", "draft", "aggregation", "triples", "results")}
    record = {"run_id": uuid.uuid4().hex[:12], "time": datetime.now().astimezone().isoformat(timespec="seconds"), "version": version,
              "question_id": question_id, "chat_model": os.getenv("CHAT_MODEL") or "qwen3:4b", **keep,
              "model_draft": s["draft"].get("text"), "aggregation": {k: v for k, v in s["aggregation"].items() if k != "triples"},
              "documents": [{k: d.get(k) for k in ("chunk_id", "doc", "source_doc", "section", "found") if k in d} for d in s["documents"]],
              "triples": [{k: t[k] for k in ("label", "triple_id", "h", "r", "t", "source_doc", "evidence")} for t in s["triples"]]}
    path = build.ROOT / f"output/runs/{version}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def show(r):
    print(f"질문: {r['question']}")
    if r["rewritten_query"] != r["question"]:
        print(f"재작성: {r['rewritten_query']}")
    print(f"의도 {r['intent']}, 도구 {r['strategy'] or '없음'}, 상태 {r['status']}" + (f"\n경로 선택: {r['route_note']}" if r["route_note"] else ""))
    print("실행:", " → ".join(t["node"] + (f"({t['tool']})" if "tool" in t else "") for t in r["tool_trace"]))
    if r["plan"]:
        print(f"계획({r['plan_source']}): " + " → ".join(f"{p['id']}.{p['tool']}" + (f"(앞 {p['after'][0]}단계)" if p["after"] else "") for p in r["plan"]))
    for t in (t for t in r["tool_trace"] if t["node"] == "retry"):
        print(f"재검색 이유: {t['why']}")
    print(f"\n답변\n{r['answer']}\n")
    if r["status"] in ("ok", "partial"):
        for t in [t for t in r["triples"] if t["triple_id"] in r["citations"]] if r["intent"] != "VERIFY" else []:
            print(f"  [{t['label']}] {t['h']} -{t['r']}-> {t['t']}  문서: {t['source_doc']}  \"{t['evidence'][:50]}\"")
        if r["reason"]:
            print(r["reason"])
    print(f"모델 호출: 라우팅 {r['llm_calls']['routing']}회, 계획 {r['llm_calls']['planning']}회, 답변 {r['llm_calls']['answer']}회, {r['latency_ms'] / 1000:.1f}초\n")
