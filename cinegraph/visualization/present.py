"""실행 기록을 화면에 보일 문장과 표로 바꾼다. 화면 라이브러리를 쓰지 않아 따로 검사할 수 있다."""
import re

from cinegraph.graph import answer as ga
from cinegraph.graph import query
from cinegraph.ingestion.extract import base_name

STATUS = {"ok": "답변 완료", "partial": "확인된 부분만 답변", "empty": "자료에서 확인할 수 없음", "ambiguous": "대상을 정해 주세요",
          "unsupported": "아직 답할 수 없는 질문", "unverified": "검증하지 못해 보류", "same": "같은 인물", "error": "처리 중 오류"}


def plain(text):
    """자료나 모델이 쓴 글이 링크, 그림, 서식으로 바뀌지 않게 한다. 줄바꿈은 남긴다."""
    return re.sub(r"([\\`*_{}\[\]()#+!|<>~$:.\-])", r"\\\1", text or "").replace("\n", "  \n")


def conclusion(record, documents):
    """답변 첫 줄. 어느 자료에서 나온 결론인지 함께 적는다."""
    scope = f"수집한 위키백과 {documents}건 기준"
    if record["status"] not in ("ok", "partial"):
        return f"{scope}, {STATUS[record['status']]}"
    found = record["aggregation"]
    if found.get("rows") and found["intent"] == "path":
        return f"{scope}, 두 사람은 엣지 {found['edges']}개(영화인 연결 {found['steps']}단계)로 이어집니다"
    if found.get("rows"):
        names = [ga.shown(r) + (f" {r['count']}편" if "count" in r else "") for r in found["rows"]]
        unit = "편" if found["rows"][0]["id"].startswith("movie:") else "개" if found["rows"][0]["id"].startswith("award:") else "명"
        return f"{scope}, {', '.join(names[:4])}{' 외' if len(names) > 4 else ''} 총 {len(names)}{unit}"
    if record["intent"] == "VERIFY":
        return f"{scope}, 근거 {len(record['triples'])}개를 원문에서 확인했습니다"
    return f"{scope}, {STATUS[record['status']]}. 근거 문서 {len({d['doc'] for d in record['documents'] if d.get('doc')})}건"


def items(graph, record):
    """화면에서 고를 수 있는 작품·인물: [(ID, 이름)]. 답에 쓰인 삼중항이 있는 것만 보인다."""
    ids = [r["id"] for r in record["aggregation"].get("rows", [])] or record["movie_ids"]
    if not ids:
        ids = [n for k in record["triples"] for n in ga.edge_keys(graph, [k["triple_id"]])[0][:2] if n.startswith("movie:")]
    return [(i, query.label(graph, i)) for i in dict.fromkeys(ids) if i in graph and related(graph, record, i)]


def related(graph, record, item):
    """고른 항목의 근거. 순위의 인물은 그 인물과 함께한 작품의 근거를, 경로의 노드는 양옆 엣지를 고른다."""
    row = next((r for r in record["aggregation"].get("rows", []) if r["id"] == item), None)
    if row and record["aggregation"]["intent"] in ("ranking", "other_writers"):
        return [t for t in record["triples"] if t["triple_id"] in row["triples"]]
    where = {k: (h, t) for h, t, k in ga.edge_keys(graph, [t["triple_id"] for t in record["triples"]])}
    return [t for t in record["triples"] if item in where[t["triple_id"]]]


def relation_path(graph, triples):
    """고른 근거가 말하는 관계를 저장된 방향대로 적는다."""
    names = {"DIRECTED": "감독", "ACTED_IN": "출연", "WROTE": "각본", "WON_AWARD": "수상"}
    lines = {}
    for t in triples:
        lines.setdefault(t["t"] if t["r"] != "WON_AWARD" else t["h"], []).append(
            f"{base_name(t['h'])} -{names.get(t['r'], t['r'])}→ {base_name(t['t'])}")
    return [", ".join(dict.fromkeys(v)) for v in lines.values()]
