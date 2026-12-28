"""원문과 삼중항을 점검해 output/data-audit.json과 docs/DATA.md에 기준값을 남긴다."""
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from cinegraph.ingestion.extract import RELATIONS, base_name, is_movie, read_document, squash

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_SIZE, SEED = 10, 20261228
CLUES = {"DIRECTED": r"감독|연출", "ACTED_IN": r"출연|주연|조연|배역|캐스팅|\s역\b", "WROTE": r"각본|시나리오|극본"}


def problems(rows, texts):
    """(문제 종류, triple_id) 목록. 비어 있어야 정상이다."""
    found, ids = [], Counter(r["triple_id"] for r in rows)
    for r in rows:
        checks = {
            "허용하지 않는 관계나 방향": r["r"] not in RELATIONS or r["head_type"] not in RELATIONS[r["r"]][0]
            or r["tail_type"] != RELATIONS[r["r"]][1],
            "빈 값": not all(str(r.get(k, "")).strip() for k in ("h", "r", "t", "source_doc", "evidence", "origin")),
            "없는 출처 문서": r["source_doc"] not in texts,
            "원문에 없는 근거": squash(r["evidence"]) not in texts.get(r["source_doc"], ""),
            "중복 ID": ids[r["triple_id"]] > 1,
        }
        found += [{"problem": name, "triple_id": r["triple_id"]} for name, bad in checks.items() if bad]
    return found


def pick_sample(rows):
    """모델이 뽑은 행만 관계별로 최대 10개. 시드를 고정해 다시 뽑아도 같다."""
    sample = []
    for relation in RELATIONS:
        group = sorted((r for r in rows if r["r"] == relation and r["origin"] == "llm"), key=lambda r: r["triple_id"])
        sample += random.Random(SEED).sample(group, min(SAMPLE_SIZE, len(group)))
    return sample


def missing_relations(rows, docs):
    """영화 문서마다 빠진 관계와, 원문에 단서 단어가 있는 줄."""
    have = defaultdict(set)
    for r in rows:
        have[r["r"]].add(r["t"])
    result = []
    for title, (_, categories, body) in sorted(docs.items()):
        if is_movie(categories):
            for relation, clue in CLUES.items():
                if title not in have[relation]:
                    lines = [line.strip() for line in body.split("\n") if re.search(clue, line)]
                    result.append({"movie": title, "relation": relation, "clues": [x[:200] for x in lines[:8]]})
    return result


def build(root=ROOT):
    root = Path(root)
    docs = {}
    for path in sorted((root / "data" / "docs").glob("*.md")):
        title, categories, body = read_document(path)
        docs[title] = (path, categories, body)
    rows = json.loads((root / "data/triples/triples.json").read_text(encoding="utf-8"))
    rejected = json.loads((root / "data/triples/rejected.json").read_text(encoding="utf-8"))
    review_path = root / "data" / "audit-review.json"
    review = json.loads(review_path.read_text(encoding="utf-8")) if review_path.exists() else {"sample": {}, "missing": {}}
    texts = {t: squash(p.read_text(encoding="utf-8")) for t, (p, _, _) in docs.items()}
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()

    sample, scores = pick_sample(rows), {}
    for r in sample:
        verdict = review["sample"].get(r["triple_id"], {"verdict": "미검토", "note": ""})
        r |= verdict
        scores.setdefault(r["r"], Counter())[verdict["verdict"]] += 1
    missing = [m | {"reason": review["missing"].get(f"{m['relation']}|{m['movie']}", "미검토")}
               for m in missing_relations(rows, docs)]
    counts = Counter((r["r"], r["origin"]) for r in rows)
    facts = {(r["h"], r["r"], r["t"]) for r in rows}
    nodes = {(r["head_type"], r["h"]) for r in rows} | {(r["tail_type"], r["t"]) for r in rows}
    movies = sum(is_movie(c) for _, c, _ in docs.values())
    return {
        "documents": {"total": len(docs), "movie": movies, "other": len(docs) - movies,
                      "without_model_triples": sorted(set(docs) - {r["source_doc"] for r in rows if r["origin"] == "llm"})},
        "triples": {"rows": len(rows), "unique_facts": len(facts), "rejected": len(rejected),
                    "rejected_reasons": Counter(x["reason"].split(":")[0] for x in rejected),
                    "relations": {k: {"llm": counts[k, "llm"], "rule": counts[k, "rule"],
                                      "unique": sum(f[1] == k for f in facts)} for k in RELATIONS},
                    "nodes": Counter(kind for kind, _ in nodes)},
        "missing_props": {"ACTED_IN 배역 없음": sum(r["r"] == "ACTED_IN" and "character" not in r["props"] for r in rows),
                          "WON_AWARD 부문 없음": sum(r["r"] == "WON_AWARD" and "award_category" not in r["props"] for r in rows),
                          "WON_AWARD 연도 없음": sum(r["r"] == "WON_AWARD" and "year" not in r["props"] for r in rows)},
        "problems": problems(rows, texts),
        "sample_scores": scores, "sample": sample, "missing_relations": missing,
        "known_missing": review.get("known_missing", []),
        "sha256": {"data/triples/triples.json": sha(root / "data/triples/triples.json"),
                   "data/aliases.json": sha(root / "data/aliases.json"),
                   **{f"data/docs/{p.name}": sha(p) for p, _, _ in docs.values()}},
    }


def render(a):
    t = a["triples"]
    lines = ["# 데이터 기준값", "", "`python -m cinegraph audit`이 만든 문서다. 직접 고치지 않는다.", "",
             "## 규모", "",
             f"- 문서 {a['documents']['total']}건: 영화 {a['documents']['movie']}건, 그 밖 {a['documents']['other']}건",
             f"- 삼중항 {t['rows']:,}행, 중복을 뺀 사실 {t['unique_facts']:,}개, 탈락 {t['rejected']}행",
             "- 노드: " + ", ".join(f"{k} {v:,}" for k, v in sorted(t["nodes"].items())),
             f"- 문제 행: {len(a['problems'])}개",
             f"- `triples.json` SHA-256: `{a['sha256']['data/triples/triples.json']}`", "",
             "## 관계별 개수와 표본 대조", "",
             "표본은 모델이 뽑은 행에서 시드를 고정해 관계마다 최대 10개를 골랐다. Claude가 근거 구절과 원문을 읽고 판정했다.", "",
             "| 관계 | 모델 | 규칙 | 고유 사실 | 표본 맞음 | 표본 수 |", "|---|---|---|---|---|---|"]
    right = total = 0
    for k, v in t["relations"].items():
        s = a["sample_scores"].get(k, {})
        right, total = right + s.get("맞음", 0), total + sum(s.values())
        lines.append(f"| {k} | {v['llm']:,} | {v['rule']:,} | {v['unique']:,} | {s.get('맞음', 0)} | {sum(s.values())} |")
    lines += ["", f"표본 전체: {total}개 중 {right}개 맞음.", ""]
    lines += [f"- {r['verdict']}: {r['h']} → {r['r']} → {r['t']} ({r['source_doc']}). {r['note']}"
              for r in a["sample"] if r["verdict"] != "맞음"]
    lines += ["", "## 비어 있는 속성", ""] + [f"- {k}: {v:,}행" for k, v in a["missing_props"].items()]
    lines += ["", "## 감독·출연·각본이 없는 영화 문서", "", "| 영화 | 관계 | 원인 |", "|---|---|---|"]
    lines += [f"| {m['movie']} | {m['relation']} | {m['reason']} |" for m in a["missing_relations"]]
    lines += ["", "## 확인된 추출 누락", ""] + [f"- {x}" for x in a["known_missing"]]
    lines += ["", "## 한계", "",
              "- 평문 본문에는 위키백과의 표와 정보상자가 없다. 다음 문서에서는 모델이 뽑은 행이 없다: "
              + ", ".join(a["documents"]["without_model_triples"]) + ".",
              "- 관계가 없다는 것은 수집한 문서에 없다는 뜻이며 실제로 없다는 뜻이 아니다.",
              "- 표본은 뽑힌 행이 맞는지만 본다. 빠뜨린 사실의 비율은 재지 않았다.",
              "- 이름을 합치고 나눈 규칙과 이유는 `data/aliases.json`에 있다.", ""]
    return "\n".join(lines)


def audit(root=ROOT):
    root = Path(root)
    result = build(root)
    (root / "output").mkdir(exist_ok=True)
    (root / "output/data-audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (root / "docs/DATA.md").write_text(render(result), encoding="utf-8")
    print(f"삼중항 {result['triples']['rows']}행, 문제 {len(result['problems'])}개, 표본 {len(result['sample'])}개, "
          f"누락 영화 관계 {len(result['missing_relations'])}건")
    return 1 if result["problems"] else 0
