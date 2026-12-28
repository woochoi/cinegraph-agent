"""사람 판정을 결과와 따로 보관한다. 다시 실행해도 지우지 않고, 근거가 바뀐 판정은 재검토로 표시한다."""
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path

from cinegraph.graph import build

OUT = build.ROOT / "output"
CHOICES = ("맞음", "일부 맞음", "틀림")
WAITING, REVIEW, DONE = "판정 대기", "재검토", "확정"
FIELDS = ["id", "graph_version", "actual_answer", "actual_ids", "actual_path", "auto_verdict", "human_verdict", "human_note", "error_stage",
          "latency_ms", "generation_calls", "retries", "run_id", "review_status", "question", "expected_answer", "expected_ids", "expected_path",
          "reference_status", "run_status", "error_detail", "graph_ms", "edges_scanned", "model_text_used", "run_order", "input_hash", "answer_hash"]


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:16]


def key(row):
    return f"{row['id']}-{row['graph_version']}"


def paths(out=None):
    out = Path(out or OUT)
    return out / "schema-results.csv", out / "human-verdicts.jsonl"


def read(out=None):
    file = paths(out)[0]
    if not file.exists():
        return []
    with file.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def latest(out=None):
    """질문과 그래프마다 마지막 판정. 파일에는 지난 판정도 모두 남아 있다."""
    file = paths(out)[1]
    lines = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
    return {f"{r['id']}-{r['graph_version']}": r for r in map(json.loads, filter(None, lines))}


def merge(rows, out=None):
    """저장된 판정을 결과 행에 붙인다. 입력이나 답변이 달라졌으면 판정은 보여 주되 재검토로 둔다."""
    saved, merged = latest(out), []
    for row in rows:
        v = saved.get(key(row))
        same = v and v["input_hash"] == row["input_hash"] and v["answer_hash"] == row["answer_hash"]
        verdict = v["human_verdict"] if v else ""
        merged.append(row | {"human_verdict": verdict, "human_note": v["human_note"] if v else "",
                             "review_status": WAITING if not verdict else DONE if same else REVIEW})
    return merged


def collect(out=None):
    """CSV에 직접 적은 판정을 보관 파일로 옮긴다. 결과를 다시 쓸 때 사라지지 않게 한다."""
    rows, saved = read(out), latest(out)
    typed = lambda r: (r["human_verdict"].strip(), r["human_note"].strip())
    changed = [r for r in rows if any(typed(r)) and typed(r) != ((v := saved.get(key(r), {})).get("human_verdict", ""), v.get("human_note", ""))]
    if bad := [f"{key(r)} '{r['human_verdict']}'" for r in changed if r["human_verdict"].strip() not in ("", *CHOICES)]:
        raise ValueError(f"schema-results.csv의 판정은 {', '.join(CHOICES)} 가운데 하나여야 합니다: {', '.join(bad)}")
    for r in changed:
        append(r, *typed(r), out)


def append(row, verdict, note, out=None):
    file = paths(out)[1]
    file.parent.mkdir(parents=True, exist_ok=True)
    record = {k: row[k] for k in ("id", "graph_version", "run_id", "input_hash", "answer_hash", "actual_answer")} | {
        "human_verdict": verdict, "human_note": note, "time": datetime.now().astimezone().isoformat(timespec="seconds")}
    with file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def write(rows, out=None):
    """판정을 붙여 CSV를 바꿔 쓴다. 쓰다가 멈춰도 이전 파일이 남는다."""
    collect(out)
    rows, file = merge(rows, out), paths(out)[0]
    file.parent.mkdir(parents=True, exist_ok=True)
    draft = file.with_suffix(".tmp")
    with draft.open("w", encoding="utf-8-sig", newline="") as f:
        table = csv.DictWriter(f, FIELDS)
        table.writeheader()
        table.writerows({k: r.get(k, "") for k in FIELDS} for r in rows)
    draft.replace(file)
    return rows


def save(row_key, verdict, note="", out=None, answer_hash=None):
    """화면에서 고른 판정을 저장한다. 빈 판정은 다시 대기로 되돌린다."""
    if verdict not in ("", *CHOICES):
        raise ValueError(f"판정은 {', '.join(CHOICES)} 가운데 하나여야 합니다")
    collect(out)
    rows = read(out)
    row = next(r for r in rows if key(r) == row_key)
    if answer_hash and answer_hash != row["answer_hash"]:
        raise ValueError("보고 있던 답변이 그사이 바뀌었습니다. 새 답변을 읽고 다시 판정해 주세요")
    append(row, verdict, note.strip(), out)
    file = paths(out)[0]
    # 방금 저장한 판정이 최신이므로 CSV의 옛 값은 다시 읽지 않는다
    blank = [r | {"human_verdict": "", "human_note": ""} if key(r) == row_key else r for r in rows]
    draft = file.with_suffix(".tmp")
    with draft.open("w", encoding="utf-8-sig", newline="") as f:
        table = csv.DictWriter(f, FIELDS)
        table.writeheader()
        table.writerows(merge(blank, out))
    draft.replace(file)


def waiting(rows):
    return sum(r["review_status"] != DONE for r in rows)


def groups(rows, column="auto_verdict"):
    """문항을 전후 결과로 나눈다. 판정이 없는 문항은 어느 쪽에도 넣지 않는다."""
    pairs = {}
    for r in rows:
        pairs.setdefault(r["id"], {})[r["graph_version"]] = r[column] if column != "human_verdict" or r["review_status"] == DONE else ""
    rank = {"맞음": 2, "일부 맞음": 1, "틀림": 0}
    out = {"둘 다 맞음": [], "새로 맞힘": [], "나아졌지만 다 맞지는 않음": [], "오히려 나빠짐": [], "둘 다 다 맞지는 않음(변화 없음)": [], "비교 전": []}
    for q, p in pairs.items():
        a, b = rank.get(p.get("g0")), rank.get(p.get("g1"))
        name = ("비교 전" if a is None or b is None else "둘 다 맞음" if a == b == 2 else "오히려 나빠짐" if b < a else
                "새로 맞힘" if b == 2 else "나아졌지만 다 맞지는 않음" if b > a else "둘 다 다 맞지는 않음(변화 없음)")
        out[name].append(q)
    return out
