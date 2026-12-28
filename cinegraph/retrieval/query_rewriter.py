"""이전 대화를 보고 질문의 대명사를 푼다. 모델이 쓴 문장은 코드로 검사하고, 어긋나면 쓰지 않는다."""
import json
import os
import re
from pathlib import Path

from cinegraph.doctor import ollama_call
from cinegraph.ingestion.extract import base_name, read_document

PERSON_REF = re.compile(r"그 ?(?:사람|감독|배우|작가|인물)|그녀|(?<![가-힣])그(?=(?:가|는|의|와|를)(?![가-힣]))")
MOVIE_REF = re.compile(r"(?:그|이) ?(?:영화|작품)(?!들)|거기서")
LIST_REF = re.compile(r"그 ?중|이 ?중|그 ?(?:영화|작품)들")
NEGATION = re.compile(r"않|못한|아닌|아니|제외|빼고|없는")
CONSTRAINT = re.compile(r"\d+(?:년|편|번|명|회)?|(?:한|두|세|네|다섯|여섯) ?(?:편|번|명)|이상|이하|이후|이전|미만|초과")
SCHEMA = {"type": "object", "required": ["rewritten_query", "preserved_constraints", "clarification"], "properties": {
    "rewritten_query": {"type": "string"}, "preserved_constraints": {"type": "array", "items": {"type": "string"}},
    "clarification": {"type": ["string", "null"]}}}
label = lambda entity_id: base_name(entity_id.split(":", 1)[1])
squash = lambda text: re.sub(r"\s+", "", text)


def load_known(root):
    """삼중항의 인물 이름과, 수집한 영화 문서의 제목. 제목 하나에 여러 ID가 달릴 수 있다."""
    root = Path(root)
    rows = json.loads((root / "data/triples/triples.json").read_text(encoding="utf-8"))
    names = {(r[k + "_type"], r[k[0]]) for r in rows for k in ("head", "tail")}
    movies = {}
    for kind, name in sorted(names):
        if kind == "Movie":
            movies.setdefault(base_name(name), []).append(f"movie:{name}")
    return {"persons": sorted({n for kind, n in names if kind == "Person"}), "movies": movies,
            "titles": sorted(base_name(read_document(p)[0]) for p in (root / "data/docs").glob("*.md"))}


def mentions(text, known):
    """글에 나온 인물 ID와 영화 ID. 《》가 없는 제목은 수집한 문서의 제목만 인정한다."""
    has = lambda name: re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}", text)
    persons = [f"person:{p}" for p in known["persons"] if len(base_name(p)) >= 3 and has(base_name(p))]
    quoted = {x.strip() for x in re.findall(r"《([^《》]+)》", text)}
    titles = set(known.get("titles", known["movies"]))
    movies = [i for name, ids in known["movies"].items() if name in quoted or (name in titles and has(name)) for i in ids]
    return persons, movies


def next_state(question, answer, known):
    """다음 질문의 '그 사람', '그중'이 가리킬 후보. 답변에서 새로 나온 것을 우선한다."""
    (asked, asked_movies), (said, said_movies) = mentions(question, known), mentions(answer, known)
    return {"confirmed_entities": [p for p in said if p not in asked] or said or asked,
            "previous_movie_ids": said_movies or asked_movies}


def unclear(question, persons, movies):
    """되물을 문장. 분명하면 None."""
    if LIST_REF.search(question):
        return None if movies else "어떤 작품들 가운데서 찾을까요? 작품 제목을 알려 주세요."
    for pattern, found, noun in ((PERSON_REF, persons, "인물"), (MOVIE_REF, movies, "영화")):
        if pattern.search(question) and len(found) != 1:
            return f"어느 {noun}을 말하는지 알려 주세요: {', '.join(map(label, found))}" if found else \
                f"어느 {noun}을 말하는지 알 수 없습니다. 이름을 알려 주세요."
    return None


def with_particle(name, particle):
    """이름의 받침에 맞춰 조사를 고친다. 예: 이무영 + 가 → 이무영이."""
    if not re.search(r"[가-힣]$", name):
        return name + particle
    closed = (ord(name[-1]) - ord("가")) % 28 > 0
    for pair in (("이", "가"), ("은", "는"), ("을", "를"), ("과", "와")):
        if particle in pair:
            return name + pair[0 if closed else 1]
    return name + particle


def substitute(question, persons, movies):
    """모델 문장을 쓸 수 없을 때 대명사만 바꾼다."""
    if LIST_REF.search(question):
        return LIST_REF.sub(lambda _: ", ".join(map(label, movies)) + " 중", question)
    if persons:
        question = re.sub(rf"(?:{PERSON_REF.pattern})(이|가|은|는|을|를|과|와)?(?=[^가-힣]|$)",
                          lambda m: with_particle(label(persons[0]), m[1] or ""), question)
        question = PERSON_REF.sub(lambda _: label(persons[0]), question)
    if movies:
        question = question.replace("거기서", f"《{label(movies[0])}》에서")
    return MOVIE_REF.sub(lambda _: f"《{label(movies[0])}》", question) if movies else question


def problem(question, rewritten, persons, movies, known):
    """재작성문이 조건을 빠뜨리거나 새 이름을 넣었으면 이유를 돌려준다."""
    text = squash(rewritten)
    if not text:
        return "빈 문장"
    for word in CONSTRAINT.findall(question):
        if squash(word) not in text:
            return f"조건 누락: {word}"
    # 부정하는 대상이 바뀌면 뜻이 달라지므로 부정어와 바로 앞 어절은 그대로 있어야 한다
    for phrase in re.findall(rf"\S+\s+\S*(?:{NEGATION.pattern})\S*", question):
        if squash(phrase) not in text:
            return f"부정 조건이 달라짐: {phrase}"
    if NEGATION.search(question) and not NEGATION.search(rewritten):
        return "부정 조건 누락"
    if any(p.search(rewritten) for p in (PERSON_REF, MOVIE_REF) if p.search(question)):
        return "대명사가 남음"
    (asked_p, asked_m), (new_p, new_m) = mentions(question, known), mentions(rewritten, known)
    needed = set(asked_p) | (set(persons) if PERSON_REF.search(question) else set())
    if LIST_REF.search(question) or MOVIE_REF.search(question):
        lost = [m for m in movies if squash(label(m)) not in text]
        if lost:
            return f"이름 누락: {label(lost[0])}"
    lost = [i for i in needed if squash(label(i)) not in text] + [t for t in re.findall(r"《([^《》]+)》", question)
                                                                  if squash(t) not in text]
    if lost:
        return f"이름 누락: {label(lost[0]) if ':' in lost[0] else lost[0]}"
    added = (set(new_p) | set(new_m)) - set(asked_p) - set(asked_m) - set(persons) - set(movies)
    if added:
        return f"질문에 없던 이름 추가: {', '.join(sorted(map(label, added)))}"
    return None


def rewrite(question, state, known, instructions, call=ollama_call, always=False):
    """앞 대화를 가리키는 말이 없으면 질문을 그대로 쓴다. always는 비교 실험에서만 켠다."""
    persons, movies = state.get("confirmed_entities", []), state.get("previous_movie_ids", [])
    result = {"original": question, "query": question, "model_output": None, "used": False, "reason": None,
              "clarification": unclear(question, persons, movies),
              "candidate_movie_ids": movies if LIST_REF.search(question) else [], "calls": 0}
    if result["clarification"] or not (always or any(p.search(question) for p in (PERSON_REF, MOVIE_REF, LIST_REF))):
        return result
    payload = {"question": question, "confirmed_entities": persons, "previous_movie_ids": movies}
    try:
        result["calls"] = 1
        reply = call("/api/chat", {
            "model": os.getenv("CHAT_MODEL") or "qwen3:4b", "stream": False, "think": False, "format": SCHEMA,
            "options": {"temperature": 0, "seed": 42, "num_predict": 500},
            "messages": [{"role": "system", "content": instructions},
                         {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]})
        result["model_output"] = json.loads(reply["message"]["content"])["rewritten_query"].strip()
        result["reason"] = problem(question, result["model_output"], persons, movies, known)
    except Exception as error:
        result["reason"] = f"재작성 실패: {type(error).__name__}"
    result["used"] = result["reason"] is None
    result["query"] = result["model_output"] if result["used"] else substitute(question, persons, movies)
    return result
