"""복합 질문의 작업 순서. 모델이 제안하고 코드가 검사한다. 쓸 수 없으면 규칙으로 정한다."""
import json
import os
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cinegraph.graph.answer import KNOWN_WORDS, may_be_condition
from cinegraph.retrieval.hybrid import kiwi
from cinegraph.retrieval.query_rewriter import CONSTRAINT, NEGATION

SPLIT = re.compile(r"(?<=[가-힣]고),\s*|\s그리고\s")
ASKS_TEXT = re.compile(r"다룬|다루|소재|주제|분위기|줄거리|이야기|내용|촬영|언제|왜|어떻게|계기|이유|평가|의미|배경")
TOGETHER = r"함께|같이|공동|둘 다|협업"
LINK = r"경로|연결|이어"
AWARD = r"수상|상을 받|상 받|상을 탄"
RELATIONS = {"DIRECTED": r"감독|연출", "ACTED_IN": r"출연|나온|나오", "WROTE": r"각본|시나리오|집필|쓴"}
LISTS = ("graph_lookup", "common_movies", "awards")  # 결과가 작품 목록인 도구
PEOPLE = {"graph_lookup": 1, "common_movies": 2, "shortest_path": 2, "rank_actors": 1, "awards": 0}


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    tool: Literal["graph_lookup", "common_movies", "shortest_path", "rank_actors", "awards", "hybrid_search"]
    entity_ids: list[str]
    relation: Literal["DIRECTED", "ACTED_IN", "WROTE"] | None
    query: str | None
    after: list[int]


class TaskPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steps: list[PlanStep] = Field(min_length=1, max_length=4)


def kinds(ids):
    return [[i for i in ids if i.startswith(k)] for k in ("person:", "movie:")]


def is_complex(masked, ids):
    """그래프 조회와 문서 내용이 둘 다 필요한가. masked는 이름을 □로 가린 질문이다."""
    persons, movies = kinds(ids)
    if len(movies) >= 2 and not persons:
        return bool(re.search(r"각각|비교|차이|공통점", masked))
    parts = SPLIT.split(masked, maxsplit=1)
    if len(parts) == 2 and persons and ASKS_TEXT.search(parts[1]):
        return bool(re.search("|".join([TOGETHER, LINK, *RELATIONS.values()]), parts[0]))
    return bool(persons and not movies and re.search(r"(?:영화|작품|수상작)(?:들)? ?(?:중|가운데)", masked)
                and ASKS_TEXT.search(masked) and re.search("|".join([TOGETHER, *RELATIONS.values()]), masked))


def condition(masked):
    """계획의 도구로 처리하지 못하는 조건."""
    word = CONSTRAINT.search(masked) or NEGATION.search(masked)
    return word[0] if word else None


def problem(plan, text, ids):
    """계획을 실행하면 안 되는 이유. 괜찮으면 None."""
    steps, seen = plan.steps, []
    if [s.id for s in steps] != list(range(1, len(steps) + 1)) or any(a >= s.id or a < 1 for s in steps for a in s.after):
        return "단계 순서가 잘못됨(앞 단계만 기다릴 수 있음)"
    for s in steps:
        if new := set(s.entity_ids) - set(ids):
            return f"질문에 없는 개체: {', '.join(sorted(new))}"
        same = s.model_dump(exclude={"id"})
        if same in seen:
            return f"같은 작업 반복: {s.tool}"
        seen.append(same)
        if s.relation and not re.search(RELATIONS[s.relation], text):
            return f"질문에 없는 관계: {s.relation}"
        if s.query and (new := [t.form for t in kiwi().tokenize(s.query) if t.tag in ("NNG", "NNP", "SL", "SN")
                                and t.form not in text and t.form not in ("영화", "작품")]):
            return f"질문에 없는 낱말: {', '.join(new)}"
    if not any(s.tool == "hybrid_search" for s in steps):
        return "문서에서 찾는 단계가 없음"
    if unused := set(ids) - {i for s in steps for i in s.entity_ids}:
        return f"쓰지 않은 개체: {', '.join(sorted(unused))}"
    tool = {s.id: s.tool for s in steps}
    for s in steps:
        persons, movies = kinds(s.entity_ids)
        if len(s.after) > 1 or any(tool[a] not in LISTS for a in s.after):
            return f"{s.id}단계 입력이 작품 목록 하나가 아님"
        if s.tool == "hybrid_search":
            if not s.query or bool(s.after) == bool(s.entity_ids):
                return f"{s.id}단계 문서 검색에 앞 단계나 개체 중 하나와 검색어가 있어야 함"
        elif len(persons) != PEOPLE[s.tool] or movies or bool(s.after) != (s.tool == "awards") or bool(s.relation) != (s.tool == "graph_lookup"):
            return f"{s.id}단계 {s.tool}의 입력이 맞지 않음"
    if not SPLIT.search(text):
        used = {a for s in steps for a in s.after}
        if left := [s.id for s in steps if s.tool in LISTS and s.id not in used]:
            return f"앞 단계 결과를 쓰지 않음: {left[0]}단계"
    if bool(re.search(AWARD, text)) != ("awards" in tool.values()):
        return "수상 조건이 질문과 다름"
    persons = kinds(ids)[0]
    if len(persons) == 2 and re.search(TOGETHER, text) and "common_movies" not in tool.values():
        return "두 사람이 함께한 조건이 빠짐"
    return None


def by_rule(text, masked, ids):
    """규칙으로 정한 작업 순서. 정하지 못하면 None."""
    persons, movies = kinds(ids)
    steps = []

    def add(tool, entity_ids=(), after=(), relation=None, query=None):
        steps.append({"id": len(steps) + 1, "tool": tool, "entity_ids": list(entity_ids), "relation": relation, "query": query,
                      "after": list(after)})
    if len(movies) >= 2 and not persons:
        tail = re.sub(r"^(?:은|는|이|가|에서|의|을|를|에|와|과)\s", "", re.split(r"[□》]", masked)[-1])
        for m in movies[:4]:
            add("hybrid_search", [m], query=re.sub(r"각각\s*", "", tail).strip(" ?"))
    else:
        cut = SPLIT.search(text)
        head = SPLIT.split(masked, maxsplit=1)[0]
        if len(persons) == 2 and re.search(LINK, head):
            add("shortest_path", persons)
        elif len(persons) == 2 and re.search(TOGETHER, head):
            add("common_movies", persons)
        elif len(persons) == 1 and (relation := next((r for r in ("WROTE", "ACTED_IN", "DIRECTED") if re.search(RELATIONS[r], head)), None)):
            add("graph_lookup", persons, relation=relation)
        else:
            return None
        if re.search(AWARD, head):
            add("awards", after=[len(steps)])
        if cut:
            second = text[cut.end():]
            named = [p for p in persons if p.split(":", 1)[1].split(" (")[0] in second] or persons
            add("hybrid_search", named, query=second.strip(" ?"))
        else:
            words = [w for w in re.findall(r"[가-힣A-Za-z0-9-]+", re.sub(r"[□《》]", " ", head))
                     if not KNOWN_WORDS.fullmatch(w) and w not in ("것은", "것", "건")]
            if not any(may_be_condition(w) for w in words):
                return None
            add("hybrid_search", after=[len(steps)], query=" ".join(words))
    plan = TaskPlan.model_validate({"steps": steps})
    return None if problem(plan, text, ids) else plan


def ask_model(text, entities, instructions, call):
    """모델에 계획을 한 번 묻는다. 실패하면 예외가 난다."""
    reply = call("/api/chat", {
        "model": os.getenv("CHAT_MODEL") or "qwen3:4b", "stream": False, "think": False,
        "format": TaskPlan.model_json_schema(), "options": {"temperature": 0, "seed": 42, "num_predict": 700},
        "messages": [{"role": "system", "content": instructions},
                     {"role": "user", "content": json.dumps({"question": text, "entities": entities}, ensure_ascii=False)}]})
    return TaskPlan.model_validate_json(reply["message"]["content"])
