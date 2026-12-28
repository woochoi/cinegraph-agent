"""질문을 그래프 조회로 바꾸고, 조회 결과로만 답한다. 모델 설명은 결과와 맞을 때만 쓴다."""
import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

from cinegraph.doctor import ollama_call
from cinegraph.graph import build, query
from cinegraph.ingestion.extract import base_name, read_document
from cinegraph.retrieval import names, search
from cinegraph.retrieval.hybrid import kiwi
from cinegraph.retrieval.query_rewriter import CONSTRAINT, NEGATION

PARTICLE = r"(?=(?:이랑|이나|이|가|은|는|을|를|의|과|와|랑|도|에게|에서|에|로|으로|하고)?(?:[^가-힣]|$))"
WRITER = r"각본|시나리오|집필|쓴"
UNSUPPORTED = [(r"원작", "그래프에 원작 관계가 없습니다"),
               (r"배역|맡은|맡았|무슨 역", "배역 질문은 아직 그래프 조회로 만들지 않았습니다"),
               (r"언제|몇 년|연도|왜|줄거리|장르|배경|제작사|배급", "이 조건은 아직 그래프 조회로 만들지 않았습니다")]
# 조회가 실제로 다루는 말. 여기에 없는 말이 남으면 조건을 놓친 것이므로 답하지 않는다
KNOWN_WORDS = re.compile(
    r"(?:영화|작품|수상작|출연작|연출작|감독|배우|각본|각본가|시나리오|연출|출연|수상|상|경로|최단|연결|관계|순위|사람|인물|자체|단계|다리|사이|목록|명단)(?:들)?"
    r"(?:이|가|은|는|을|를|의|과|와|도|에|에서|로|으로)?(?:인가|인가요|인지|야|이야)?"
    r"|(?:출연|감독|연출|수상|함께|작업|협업|공동)(?:한|했던|했나|했어|하는)|함께|같이|공동|공동으로|서로|둘|둘이|두|다|모두|전부|각각"
    r"|일한|캐스팅한|단골로|단골|편이야|명이야|편인지|명인지"
    r"|감독하고|연출하고|참여한|집필한|쓴|다른|만든|나온|나오는|받은|받았나|맞춘|호흡을|가장|제일|많이|자주|상위|몇|편|편인가|중|중에|중에서|가운데"
    r"|누구|누군가|누구인가|누구인가요|누구야|누구지|무엇|무엇인가|무엇인가요|뭐야|무슨|어떤|어떻게|어느"
    r"|연결(?:되|돼|된|될|해|하)[가-힣]*|이어|이어(?:지|져|진|질)[가-힣]*|(?:출연|감독|연출|작업|수상)(?:했|하셨)[가-힣]*|있어|있나|있는|있는가|줘|알려|알려줘|주세요|이|가|은|는|을|를|의|과|와|랑|이랑|에|에서|도|하고")
AWARD_NOTE = "배우나 감독 개인이 받은 상만 있는 영화는 뺀다"  # 작품 수상 조회가 원래 지키는 조건
GRAPHS = {"v5": "g0", "v6": "g1"}
SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}


def find_entities(graph, question, plain_titles=()):
    """(인물·영화 후보 목록, 그래프에 없는 《제목》, 이름을 지운 나머지 문장).

    《》 없는 두 글자 이하 제목은 일상어와 겹치므로 수집한 문서 제목일 때만 인정한다.
    """
    index, found, unknown = query.name_index(graph), [], []
    for title in re.findall(r"《([^《》]+)》", question):
        node = f"movie:{title.strip()}"
        ids = [node] if node in graph else index.get(("Movie", base_name(title.strip())), [])
        (found if ids else unknown).append(ids or title)
    rest = re.sub(r"《[^《》]+》", "《》", question)
    texts = {}
    for (kind, short), ids in index.items():
        if kind in ("Person", "Movie"):
            if kind == "Person" or len(short) >= 3 or short in plain_titles:
                texts.setdefault(short, ids)
            for i in ids:
                texts[graph.nodes[i]["name"]] = [i] if graph.nodes[i]["name"] != short else ids
    places = []
    for text in sorted((t for t in texts if t in rest), key=len, reverse=True):
        while match := re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(text)}{PARTICLE}", rest):
            places.append((match.start(), texts[text]))
            rest = rest[:match.start()] + "□" * len(text) + rest[match.end():]
    return found + [ids for _, ids in sorted(places)], unknown, rest


def stop(status, reason, **extra):
    return {"intent": None, "status": status, "reason": reason, "rows": [], "triples": [], **extra}


def interpret(graph, question, plain_titles=(), split=None, tolerant=False):
    """규칙으로 조회 방법을 정한다. 조회는 하지 않는다. 처리하지 못하는 조건은 버리지 않고 이유를 돌려준다.

    tolerant면 뜻을 모르는 동사와 부사는 넘어가고 ignored에 남긴다. 명사와 형용사는 조건일 수 있어 넘기지 않는다.
    """
    groups, unknown, rest = find_entities(graph, question, plain_titles)
    if unknown:
        return stop("not_found", f"그래프에 없는 작품: {', '.join(f'《{u}》' for u in unknown)}", unknown=unknown)
    for ids in groups:
        if len(ids) > 1:
            return stop("ambiguous", "이름이 같은 대상이 둘 이상입니다: " + ", ".join(graph.nodes[i]["name"] for i in ids))
    if split:
        return stop("ambiguous", "같은 제목의 영화가 둘 이상입니다: " + ", ".join(c for cs in split.values() for c in cs))
    if not groups:
        return stop("not_found", "질문에서 그래프에 있는 인물이나 작품을 찾지 못했습니다")
    has = lambda pattern: re.search(pattern, rest)
    ids = [g[0] for g in groups]
    seen = {"entities": list(dict.fromkeys(ids))}
    if has(WRITER) and not query.has_relation(graph, "WROTE"):
        return stop("unsupported", "G0에는 각본 관계(WROTE)가 없습니다", unread=["각본"], **seen)
    for pattern, reason in UNSUPPORTED:
        if word := has(pattern):
            return stop("unsupported", reason, unread=[word[0]], **seen)
    top = re.search(r"상위 ?(\d+) ?(?:명|위)?", rest)
    checked = rest.replace(top[0], "") if top else rest
    if (word := CONSTRAINT.search(checked)) or (word := NEGATION.search(checked)):
        return stop("unsupported", f"'{word[0]}' 조건은 아직 그래프 조회로 처리하지 못합니다", constraint=word[0], **seen)
    left = [w for w in re.findall(r"[가-힣A-Za-z0-9-]+", checked.replace(AWARD_NOTE, "").replace("□", " ")) if not KNOWN_WORDS.fullmatch(w)]
    blocking = [w for w in left if not tolerant or may_be_condition(w)]
    if blocking:
        return stop("unsupported", f"처리하지 못한 말이 있습니다: {', '.join(blocking)}", unread=blocking, **seen)
    # '각본' 바로 앞에 적힌 사람이 각본을 쓴 사람이다. □ 묶음 하나가 이름 하나다
    before = len(re.findall(r"□+", rest[:has(WRITER).start()])) if has(WRITER) else 0
    writer = ids[rest.count("《》") + before - 1] if before else None
    if len(ids) == 2 and ids[0] == ids[1] and has(r"경로|연결|이어"):
        return ready("path", ids, ids[:1], left)
    ids = list(dict.fromkeys(ids))
    persons, movies = ([i for i in ids if i.startswith(k)] for k in ("person:", "movie:"))
    award = has(r"수상|상을 받|받은 상|상 받|무슨 상")
    found = None
    if has(WRITER):
        if len(movies) == 1 and not persons:
            found = ("credits", [movies[0], "WROTE", "writers"])
        elif len(persons) == 2 and not movies and writer in persons and has(r"함께|같이|공동") and not has("다른"):
            found = ("common", [*persons, bool(award), writer])
        elif len(persons) == 1 and not movies and not award and not has(r"가장|많이|함께|같이|출연"):
            if has(r"(?:감독|연출)(?:한|하고)") and has(r"다른"):
                found = ("other_writers", persons)
            elif has(r"(?:감독|연출)(?:한|하고)"):
                found = ("directed_and_wrote", persons)
            elif not has("다른"):
                found = ("credits", [persons[0], "WROTE", "filmography"])
    elif has("다른"):
        pass  # '다른'의 대상을 확실히 정할 수 있는 질문은 각본가 조회뿐이다
    elif len(persons) == 2 and not movies:
        if has(r"경로|연결|이어|몇 단계|몇 다리"):
            found = ("path", persons)
        elif has(r"함께|같이|공동|둘 다|협업"):
            found = ("common", [*persons, bool(award)])
    elif len(persons) == 1 and not movies:
        person = persons[0]
        if has("단골") or (has(r"자주|많이") and has(r"□(?:의)? ?(?:감독의? )?(?:영화|작품)(?:들)?에") and has("배우")) or (has(r"가장|많이|순위|자주|상위") and has(r"함께|같이|공동|작업|협업|호흡|일한|캐스팅")):
            partner = "DIRECTED" if has(r"감독(?:은|이|을|\?|$| )") and not has("배우") else "ACTED_IN"
            costar = partner == "ACTED_IN" and (has("출연") or not query.neighbors(graph, person, "DIRECTED"))
            found = ("ranking", [person, partner, int(top[1]) if top else 1, "ACTED_IN" if costar else None])
        elif has(r"□(?:의)? ?(?:감독의? )?(?:영화|작품)(?:들)?에"):
            pass  # '봉준호 영화에 출연한 배우'는 봉준호 본인의 출연작이 아니다
        elif award:
            roles = [r for r, word in (("ACTED_IN", "출연"), ("DIRECTED", r"감독한|연출")) if has(word)]
            found = ("awarded_movies", [person, roles]) if roles else ("awards", [person])
        elif has(r"출연|나온|나오는"):
            found = ("credits", [person, "ACTED_IN", "filmography"])
        elif has(r"감독한|연출"):
            found = ("credits", [person, "DIRECTED", "filmography"])
    elif len(movies) == 1 and not persons:
        if award:
            found = ("awards", movies)
        elif has(r"감독|연출"):
            found = ("credits", [movies[0], "DIRECTED", "directors"])
        elif has(r"배우|출연|나온|나오는"):
            found = ("credits", [movies[0], "ACTED_IN", "actors"])
    if not found:
        return stop("unsupported", "아직 그래프 조회로 만들지 않은 질문입니다", entities=ids, ignored=left)
    return ready(*found, ids, left)


def ready(op, args, ids, ignored=()):
    return {"status": "ready", "op": op, "args": list(args), "entities": list(ids), "ignored": list(ignored), "reason": None}


def may_be_condition(word):
    """명사, 형용사, 외국어, 숫자가 들어 있으면 놓치면 안 되는 조건으로 본다."""
    return any(t.tag.startswith(("N", "VA", "XR", "SL", "SN", "MM")) and t.tag != "NP" for t in kiwi().tokenize(word))


OPERATIONS = {f.__name__: f for f in (query.credits, query.awards, query.common, query.awarded_movies, query.awarded_among,
                                     query.ranking, query.path, query.other_writers, query.directed_and_wrote)}


def execute(graph, order):
    """정해 둔 조회만 실행한다."""
    found = OPERATIONS[order["op"]](graph, *order["args"])
    reason = {"no_match": "수집한 자료에서 조건에 맞는 관계를 찾지 못했습니다. 실제로 없다는 뜻은 아닙니다",
              "no_path": "수집한 자료 안에서 두 사람을 잇는 감독·출연 경로가 없습니다",
              "same": "두 이름이 같은 인물입니다(엣지 0개, 연결 0단계)"}
    return found | {"entities": order["entities"], "reason": reason.get(found["status"])}


def plan(graph, question, plain_titles=(), split=None):
    order = interpret(graph, question, plain_titles, split)
    return execute(graph, order) if order["status"] == "ready" else order


def edge_keys(graph, triples):
    """triple_id 목록을 (시작, 끝, 키)로. 저장된 방향 그대로다."""
    where = {k: (h, t, k) for h, t, k in graph.edges(keys=True)}
    return [where[t] for t in triples]


def evidence(graph, triples):
    """근거 표. 짧은 번호 T1, T2…를 붙이고 원래 triple_id와 출처를 남긴다."""
    out = []
    for n, (h, t, key) in enumerate(edge_keys(graph, triples), 1):
        e = graph[h][t][key]
        out.append({"label": f"T{n}", "triple_id": key, "h": e["h"], "r": e["r"], "t": e["t"], "source_doc": e["source_doc"],
                    "evidence": e["evidence"], "props": {k: v for k, v in e["props"].items() if k != "original_name"}})
    return out


def fact_of(found, p):
    """같은 사실을 가리키는 근거를 묶는 열쇠. 작품이 받은 상은 하나만 있으면 된다."""
    return p["h"], p["r"], "" if p["r"] == "WON_AWARD" and found["intent"] != "awards" else p["t"]


def without(graph, found, lost):
    """원문에서 못 찾은 근거를 뺀다. 같은 사실의 다른 근거가 남지 않는 항목은 항목째 뺀다."""
    by_id, rows = {p["triple_id"]: p for p in evidence(graph, found["triples"])}, []
    for row in found["rows"]:
        left = [t for t in row["triples"] if t not in lost]
        facts = lambda ids: {fact_of(found, by_id[t]) for t in ids}
        if facts(left) == facts(row["triples"]):
            rows.append(row | {"triples": left})
    if len(rows) < len(found["rows"]) and found["intent"] in ("path", "ranking", "other_writers"):
        rows = []  # 일부만 빼면 경로가 끊기거나 편수가 달라진다
    return found | {"rows": rows, "triples": list(dict.fromkeys(t for r in rows for t in r["triples"]))}


def audit(graph, found):
    """조회 결과를 원본 엣지에서 다시 확인한다. 어긋나면 이유를 돌려준다."""
    rows = found["rows"]
    if len({r["id"] for r in rows}) != len(rows):
        return "같은 항목이 두 번 들어 있음"
    where = {k: (h, t) for h, t, k in graph.edges(keys=True)}
    if missing := [t for r in rows for t in r["triples"] if t not in where]:
        return f"그래프에 없는 근거: {missing[0]}"
    if found["intent"] == "path":
        if found["edges"] != len(rows) - 1 or found["steps"] != found["edges"] // 2:
            return "경로의 엣지 수가 노드 수와 맞지 않음"
        for a, b in zip(rows, rows[1:]):
            if not b["triples"] or any(set(where[t]) != {a["id"], b["id"]} or graph.edges[(*where[t], t)]["r"] not in query.CREDITS
                                       for t in b["triples"]):
                return f"이어지지 않은 경로: {a['name']} - {b['name']}"
    elif found["intent"] == "ranking":
        person, partner, own, limit = found["basis"]
        counts = {}  # 파생 관계를 읽지 않고 감독·출연 엣지에서 새로 센다
        for movie in query.neighbors(graph, person, own):
            for other in query.neighbors(graph, movie, partner):
                if other != person:
                    counts.setdefault(other, set()).add(movie)
        size = {p: len(m) for p, m in counts.items()}
        want = {p: n for p, n in size.items() if 1 + sum(x > n for x in size.values()) <= limit}
        if {r["id"]: r["count"] for r in rows} != want or any(len(set(r["movies"])) != r["count"] for r in rows):
            return "편수나 공동 순위가 원본 관계와 다름"
    elif found["intent"] != "other_writers":
        if bad := [r["name"] for r in rows if not r["triples"] or any(r["id"] not in where[t] for t in r["triples"])]:
            return f"근거가 항목과 이어지지 않음: {bad[0]}"
    return None


def pick(found, proof):
    """모델에 줄 근거. 행마다 같은 사실은 하나만, 작품이 받은 상도 하나만 보낸다."""
    by_id, chosen = {p["triple_id"]: p for p in proof}, []
    for row in found["rows"]:
        seen, mine = set(), []
        for t in row["triples"]:
            p = by_id[t]
            fact = fact_of(found, p)
            if fact not in seen:
                seen.add(fact)
                mine.append(p)
        chosen.append(mine)
    return chosen


def shown(row):
    return f"《{row['name']}》" if row["id"].startswith("movie:") else row["name"]


def summary(found, chosen=None):
    """Python이 확정한 결과. chosen을 주면 항목마다 근거 번호를 붙여 모델 없이도 답이 된다."""
    rows = found["rows"]
    marks = [" " + "".join(f"[{p['label']}]" for p in mine) if mine else "" for mine in chosen or [[]] * len(rows)]
    if found["intent"] == "path":
        chain = " - ".join(shown(r) + m for r, m in zip(rows, marks))
        return f"{chain} (원본 엣지 {found['edges']}개, 영화인 연결 {found['steps']}단계)"
    if found["intent"] == "ranking":
        return "; ".join(f"{r['rank']}위 {r['name']} {r['count']}편({', '.join(f'《{m}》' for m in r['movies'])}){k}"
                         for r, k in zip(rows, marks))
    if found["intent"] == "other_writers":
        return ", ".join(f"{r['name']}({', '.join(f'《{m}》' for m in r['movies'])}){k}" for r, k in zip(rows, marks)) + f" (총 {len(rows)}명)"
    unit = "편" if rows[0]["id"].startswith("movie:") else "개" if rows[0]["id"].startswith("award:") else "명"
    return f"{', '.join(shown(r) + m for r, m in zip(rows, marks))} (총 {len(rows)}{unit})"


def problem(graph, text, found, chosen, context):
    """모델 설명이 확정 결과와 어긋나면 이유를 돌려준다."""
    labels = {p["label"] for mine in chosen for p in mine}
    cited = set(re.findall(r"T\d+", " ".join(re.findall(r"\[([^\]]*)\]", text))))
    if cited - labels:
        return f"없는 근거 번호: {', '.join(sorted(cited - labels))}"
    plain = re.sub(r"\[[^\]]*\]", " ", text)
    for row, mine in zip(found["rows"], chosen):
        if row["name"] not in plain:
            return f"결과 누락: {row['name']}"
        for relation in dict.fromkeys(p["r"] for p in mine):
            if not cited & {p["label"] for p in mine if p["r"] == relation}:
                return f"근거 표시 없음: {row['name']} {relation}"
    if found["intent"] == "path":
        spot = 0
        for row in found["rows"]:
            spot = plain.find(row["name"], spot) + 1
            if not spot:
                return f"경로 순서가 다름: {row['name']}"
    if found["intent"] in ("ranking", "other_writers"):
        starts = [plain.find(r["name"]) for r in found["rows"]] + [len(plain)]
        for row, start in zip(found["rows"], starts):
            part = plain[start:min(x for x in starts if x > start)]
            if set(re.findall(r"《([^《》]+)》", part)) != set(row["movies"]) \
                    or ("count" in row and f"{row['count']}편" not in part):
                return f"작품이나 편수가 다름: {row['name']}"
    fixed = summary(found)
    wrong = [m for m in re.findall(r"\d+(?:편|명|단계)", plain) if m not in re.findall(r"\d+(?:편|명|단계)", fixed)]
    if wrong:
        return f"확정 결과와 다른 수: {wrong[0]}"
    extra = set(re.findall(r"\d+", plain)) - set(re.findall(r"\d+", re.sub(r"\[T\d+\]", " ", context)))
    if extra:
        return f"자료에 없는 숫자: {', '.join(sorted(extra))}"
    added = [g[0] for g in find_entities(graph, plain)[0] if base_name(graph.nodes[g[0]]["name"]) not in context]
    return f"결과에 없는 이름: {query.label(graph, added[0])}" if added else None


def draft(graph, found, question, instructions, call=ollama_call):
    """모델 초안과 검사에 필요한 자료. 아직 맞는지 모르는 글이므로 그대로 보여 주지 않는다."""
    proof = evidence(graph, found["triples"])
    chosen = pick(found, proof)
    lines = [f"확정 결과: {summary(found, chosen)}", "", "근거:"]
    for p in {p["label"]: p for mine in chosen for p in mine}.values():
        lines.append(f"[{p['label']}] {p['h']} -{p['r']}-> {p['t']} | 문서: {p['source_doc']} | 원문: {p['evidence'][:120]}")
    context, text, reason = f"질문: {question}\n\n" + "\n".join(lines), None, None
    try:
        reply = call("/api/chat", {
            "model": os.getenv("CHAT_MODEL") or "qwen3:4b", "stream": False, "think": False, "format": SCHEMA,
            "options": {"temperature": 0, "seed": 42, "num_ctx": 12288, "num_predict": 2000},
            "messages": [{"role": "system", "content": instructions + "\n근거 ID는 [T1]처럼 대괄호 안에 그대로 쓴다. "
                          "확정 결과의 모든 항목을 빠짐없이 적고, 항목마다 근거를 붙인다."},
                         {"role": "user", "content": context}]})
        text = json.loads(reply["message"]["content"])["answer"].strip()
    except Exception as error:
        reason = f"생성 실패: {type(error).__name__}"
    return {"text": text, "reason": reason, "context": context, "proof": proof, "chosen": chosen}


def finish(graph, found, d):
    """초안이 확정 결과와 맞으면 쓰고, 아니면 Python 문장을 쓴다."""
    reason = d["reason"] or problem(graph, d["text"], found, d["chosen"], d["context"])
    answer = d["text"] if reason is None else "수집한 자료에서 확인된 결과: " + summary(found, d["chosen"])
    cited = set(re.findall(r"T\d+", " ".join(re.findall(r"\[([^\]]*)\]", answer))))
    return {"answer": answer, "generation_calls": 1, "model_used": reason is None, "reason": reason, "model_output": d["text"],
            "citations": [p["triple_id"] for p in d["proof"] if p["label"] in cited], "evidence": d["proof"]}


def held(found):
    lead = "" if found["status"] == "same" else "제공된 자료에서 답할 수 없습니다. "
    return {"answer": f"{lead}{found['reason']}.", "generation_calls": 0, "model_used": False,
            "reason": None, "model_output": None, "citations": [], "evidence": []}


def explain(graph, found, question, instructions, call=ollama_call):
    """결과가 없으면 모델을 부르지 않는다."""
    return finish(graph, found, draft(graph, found, question, instructions, call)) if found["status"] == "ok" else held(found)


def ask(question, root=build.ROOT, call=ollama_call, question_id=None, version="v5"):
    """그래프로 답하고, 같은 질문의 V3 문서 검색 결과도 비교용으로 남긴다. 문서는 답변 모델에 주지 않는다."""
    root, start = Path(root), time.perf_counter()
    name = GRAPHS[version]
    graph = build.load_graph(name, root)
    titles = {base_name(read_document(p)[0]) for p in (root / "data/docs").glob("*.md")}
    clock = time.perf_counter()
    aliases = names.load_aliases(root)
    clean = names.normalize(question, aliases)
    found = plan(graph, clean, titles, names.ambiguous(clean, aliases))
    graph_ms = round((time.perf_counter() - clock) * 1000, 1)
    result = explain(graph, found, question, (root / "prompts/answer.md").read_text(encoding="utf-8").strip(), call)
    try:
        docs = [h["chunk_id"] for h in search.search("v3", search.load("v3", root), question, call=call, root=root)]
    except Exception as error:
        docs = [f"검색 실패: {type(error).__name__}"]
    record = {"run_id": uuid.uuid4().hex[:12], "time": datetime.now().astimezone().isoformat(timespec="seconds"),
              "version": version, "graph": name, "question_id": question_id, "question": question,
              "chat_model": os.getenv("CHAT_MODEL") or "qwen3:4b",
              "graph_result": found, **result, "document_hits": docs, "graph_ms": graph_ms,
              "latency_ms": round((time.perf_counter() - start) * 1000)}
    path = root / f"output/runs/{version}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def show(record):
    found = record["graph_result"]
    print(f"질문: {record['question']}\n\n그래프 조회: {found['intent'] or '없음'} ({found['status']}), {record['graph_ms']}ms")
    if found["status"] == "ok":
        print(f"확정 결과: {summary(found)}")
        if found.get("path_count", 1) > 1:
            print(f"같은 길이의 경로 {found['path_count']}개 중 하나")
        cited = [e for e in record["evidence"] if e["triple_id"] in record["citations"]]
        print(f"\n근거 삼중항 {len(record['evidence'])}개 중 답변에 표시한 {len(cited)}개")
        for e in cited:
            print(f"  [{e['label']}] {e['h']} -{e['r']}-> {e['t']}  문서: {e['source_doc']}  \"{e['evidence'][:60]}\"")
    print("\n참고 문서(V3 검색, 답변에는 쓰지 않음):", ", ".join(record["document_hits"]))
    print(f"\n답변\n{record['answer']}\n")
    if record["reason"]:
        print(f"모델 설명을 쓰지 않음: {record['reason']}")
    print(f"생성 호출 {record['generation_calls']}회, {record['latency_ms'] / 1000:.1f}초")
