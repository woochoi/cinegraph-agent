"""저장된 실측 결과와 사람 판정을 읽어 REPORT.md를 만든다. 수치를 여기서 새로 정하지 않는다. 사용자가 쓴 회고는 지우지 않는다."""
import csv
import json
import re
from pathlib import Path
from urllib.parse import unquote

from cinegraph.evaluation import verdicts
from cinegraph.graph import build
from cinegraph.visualization import graph_view

START, END = "<!-- 회고 시작: 이 줄과 끝 줄 사이는 직접 쓰는 곳이다. report 명령이 지우지 않는다 -->", "<!-- 회고 끝 -->"
EMPTY = "_아직 쓰지 않았습니다. 만든 사람이 직접 적습니다._"
SAMPLE_TRIPLE = "t:35cab03f1f4e039a"  # 삼중항 ID를 설명할 때 쓰는 예시
OK, NO, UNKNOWN = "충족", "미충족", "미확인"


def cell(text):
    return re.sub(r"\s+", " ", str(text or "")).replace("|", "\\|").replace("<", "&lt;") or "없음"


def table(head, rows):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(map(cell, r)) + " |" for r in rows)])


def reflection(path):
    """지금 REPORT.md에 있는 회고. 표시가 깨졌으면 덮어쓰지 않도록 멈춘다."""
    if not path.exists():
        return EMPTY
    text = path.read_text(encoding="utf-8")
    if text.count(START) != 1 or text.count(END) != 1 or text.index(START) > text.index(END):
        raise ValueError("REPORT.md의 회고 표시 줄이 없거나 바뀌었습니다. 쓴 글을 지키려고 멈춥니다. 표시 줄을 되살리거나 파일을 옮긴 뒤 다시 실행하세요.")
    return text.split(START)[1].split(END)[0].strip() or EMPTY


def rag_tables(root):
    """README의 RAG 방식 표 세 개. 두 문서가 어긋나지 않도록 README 한 곳에서만 고친다."""
    section = (root / "README.md").read_text(encoding="utf-8").partition("## 사용한 RAG 방식\n")[2].split("\n## ")[0]
    found = [t.strip() for t in re.findall(r"(?:^\|.*\n?)+", section, re.M)]
    if len(found) != 3:
        raise ValueError("README.md의 '사용한 RAG 방식'에서 표 세 개를 찾지 못했습니다.")
    return found


def broken_links(text, root):
    """문서에 적은 상대 경로 가운데 실제로 없는 것."""
    found = re.findall(r"\]\(([^)#\s]+)", text)
    return sorted({x for x in found if "://" not in x and not (root / unquote(x)).exists()})


def criteria(root, rows, wrote_reflection):
    """교안의 세 기준을 조건별로 나눈다. 파일이나 저장된 기록으로 확인되지 않으면 충족으로 적지 않는다."""
    has = lambda *names: all((root / n).exists() for n in names)
    log = root / "output/runs/v9.jsonl"
    runs = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    good = any(r["status"] == "ok" and r["triples"] for r in runs)
    done, total = len(rows) - verdicts.waiting(rows), len(rows)
    wrong = [r for r in rows if r["auto_verdict"] != "맞음"]
    record = root / "output/publish-check.json"
    shared = json.loads(record.read_text(encoding="utf-8")) if record.exists() else None
    yes = lambda ok: OK if ok else NO
    return [
        ("1. 구동과 제출물", "입력부터 그래프 조회, 결과까지 오류 없이 실행", yes(good), "`output/runs/v9.jsonl`, `tests/test_app.py`"),
        ("1. 구동과 제출물", "화면에 조회한 삼중항이나 경로 표시", yes(has("app.py", "output/demo.png")), "`app.py`, `output/demo.png`"),
        ("1. 구동과 제출물", "전체 실행 코드와 캡처가 담긴 REPORT.md", yes(has("README.md", "requirements.txt", "output/before.png", "output/after.png", "output/demo.png")), "`README.md`, `REPORT.md`"),
        ("1. 구동과 제출물", "채점자가 열 수 있는 GitHub 저장소", *((OK, f"{shared['url']} ({shared['checked']} 로그인 없이 복제 확인)") if shared else (UNKNOWN, "공개한 뒤 로그인 없이 열리는지 확인한다"))),
        ("2. 스키마와 시각화", "질문에서 이끌어 낸 변경 이유, 방법, 뺀 것의 대가", yes(has("docs/SCHEMA.md")), "2장, `docs/SCHEMA.md`"),
        ("2. 스키마와 시각화", "같은 조건의 인터랙티브 전후 비교와 개수 변화", yes(has("output/before.html", "output/after.html", "output/graph-stats.csv")), "`output/before.html`, `output/after.html`, `output/graph-stats.csv`"),
        ("3. 확인 문항", "기대 결과와 따라갈 관계를 적은 8문항", yes(has("data/checks.csv") and len({r["id"] for r in rows}) == 8), "`data/checks.csv`"),
        ("3. 확인 문항", "바꾸기 전과 후에 넣어 실행", yes(total == 16), "`output/schema-results.csv`"),
        ("3. 확인 문항", f"답변을 직접 판정 ({done}/{total}건)", yes(total and done == total), "`output/human-verdicts.jsonl`"),
        ("3. 확인 문항", "틀린 문항의 원인 기록", yes(total and all(r["error_stage"] for r in wrong)), "5장, `data/failures.json`"),
        ("과제 안내", "회고 작성", yes(wrote_reflection), "6장"),
    ]


def build_report(root=build.ROOT):
    root = Path(root)
    load = lambda name: json.loads((root / name).read_text(encoding="utf-8"))
    rows = verdicts.merge(verdicts.read(root / "output"), root / "output")
    stats, meta, count = load("output/graph/g1-stats.json"), load("data/triples/extraction-meta.json"), load("data/manifest.json")["count"]
    search, agent, failures = load("output/eval/retrieval-comparison.json"), load("output/eval/agent-comparison.json"), load("data/failures.json")
    with (root / "output/graph-stats.csv").open(encoding="utf-8-sig") as f:
        view = list(csv.DictReader(f))
    note = reflection(root / "REPORT.md")
    examples, types, versions = rag_tables(root)
    triples = load("data/triples/triples.json")
    sample = next(x for x in triples if x["triple_id"] == SAMPLE_TRIPLE)
    same = [x for x in triples if (x["h"], x["r"], x["t"]) == (sample["h"], sample["r"], sample["t"])]
    by = {(r["id"], r["graph_version"]): r for r in rows}
    ids = list(dict.fromkeys(r["id"] for r in rows))
    human = lambda r: r["human_verdict"] + (" (재검토)" if r["review_status"] == verdicts.REVIEW else "") if r["human_verdict"] else "판정 대기"
    left = verdicts.waiting(rows)
    split = lambda column: "; ".join(f"{k} {len(v)}건({', '.join(v)})" for k, v in verdicts.groups(rows, column).items() if v)
    change = lambda d: f"{d['change']:+,}"
    nodes, edges, relations = stats["nodes"], stats["edges"], stats["relations"]
    shown = next(r for r in view if r["구분"] == "노드" and r["항목"] == "상")

    parts = [f"""# CineGraph AI 보고서

한국 영화인의 협업 편수, 함께한 작품, 연결 경로를 근거와 함께 보여 주는 LangGraph 에이전트다. 실행 방법은 [README.md](README.md)에 있다.

이 문서는 `python -m cinegraph report`가 저장된 실행 결과로 만든다. 6장의 회고만 사람이 직접 쓴다.

## 1. 만든 것

나는 영화 그래프로 **영화 팬과 연구자**가 **감독, 배우, 각본가의 협업을 찾고 원문까지 확인**하도록 돕는다. 이를 위해 그래프에 **각본(WROTE), 협업(WORKED_WITH), 공동 출연(CO_STARRED_WITH)** 관계를 더한다.

{table(["그래프에 던지는 질문", "따라가는 관계", "바꾸기 전에 답할 수 있나"], [
    ("봉준호와 송강호가 함께한 영화는?", "감독 → 영화 ← 출연", "예"),
    ("배두나와 이병헌은 어떻게 연결돼?", "감독·출연 관계의 최단 경로", "예"),
    ("봉준호와 가장 많이 작업한 배우는?", "감독 → 영화 ← 출연을 세거나 협업 한 번 조회", "예. 여러 단계를 세어야 한다"),
    ("이무영이 각본을 쓴 영화는?", "각본", "아니요"),
    ("봉준호와 송강호의 영화 중 봉준호가 각본도 쓴 것은?", "감독, 출연, 각본", "아니요")])}

자료는 한국어 위키백과 {count}건이다. 교안의 예시 데이터는 쓰지 않고 문서를 새로 모아 삼중항 {meta['triples']:,}행을 만들었다. 모든 편수와 순위는 이 {count}건 안에서 센 값이며 실제 전체 편수가 아니다.

### 삼중항 ID

삼중항마다 `{sample['triple_id']}` 같은 ID가 있다. 순서대로 붙인 번호가 아니라 **내용으로 계산한 값**이라, 내용이 같으면 언제나 같은 ID가 나온다.

{table(["부분", "뜻"], [
    ("`t:`", "삼중항(triple) 표시. `person:`, `movie:` 같은 다른 ID와 구별한다"),
    (f"`{sample['triple_id'][2:]}`", "인물, 관계, 작품, 출처 문서, 근거 문장 등을 합쳐 SHA-256으로 계산한 값의 앞 16자리")])}

이 ID는 "{sample['h']} → {sample['r']} → {sample['t']}"를 가리키고, 출처는 "{sample['source_doc']}" 문서다. 순서 번호를 쓰지 않은 이유는 세 가지다.

- **다시 만들어도 그대로다.** 문서를 더해도 기존 ID가 밀리지 않아, 저장한 답변의 근거가 엉뚱한 줄을 가리키지 않는다.
- **바뀐 것을 알아챌 수 있다.** 근거 문장이 한 글자만 달라져도 다시 계산한 값이 ID와 달라진다.
- **같은 사실도 근거별로 구별한다.** 위 사실은 근거가 다른 {len(same)}줄로 저장되어 ID도 {len(same)}개다. 편수는 영화 ID로 세므로 중복되지 않는다.

답변에는 긴 ID 대신 `[T1]`, `[T2]`처럼 짧은 번호를 보여 준다. 짧은 번호는 답변마다 새로 붙는다.

## 2. 스키마 변경

바꾸기 전 그래프를 G0, 바꾼 뒤를 G1이라고 부른다. G0는 고치지 않고 G1을 따로 만든다.

{table(["더한 관계", "이유", "만든 방법", "개수"], [
    ("WROTE (각본가 → 영화)", "G0에는 각본 정보가 없어 각본 질문에 답할 수 없다", "원문에서 추출", f"{relations['WROTE']['change']:,}"),
    ("WORKED_WITH (감독 → 배우)", "편수를 셀 때 여러 단계를 거친다", "감독과 출연 관계에서 계산. 편수와 작품 목록을 담는다", f"{relations['WORKED_WITH']['change']:,}"),
    ("CO_STARRED_WITH (배우 - 배우)", "함께 출연한 배우를 바로 잇는다", "출연 관계에서 계산. 한 쌍은 한 번만 저장한다", f"{relations['CO_STARRED_WITH']['change']:,}")])}

새 정보를 주는 것은 WROTE뿐이다. 협업과 공동 출연은 이미 있는 사실을 다시 정리한 것이라 답은 G0와 같고 조회만 짧아진다.

**뺀 것과 대가.** 경로를 찾을 때는 감독과 출연 관계만 쓴다. 그래서 같은 상, 같은 장르, 각본가를 거치는 연결은 찾지 못한다. 협업과 공동 출연 관계도 경로에서 뺐다. 넣으면 같은 사실인데 단계 수가 줄어든다. 노드는 지우지 않았다.

**유지 비용.** 원본 삼중항이 바뀌면 계산한 관계를 다시 만들어야 한다. 엣지는 {edges['g0']:,}개에서 {edges['g1']:,}개로 늘었고 대부분 공동 출연이다. 추출에는 `{meta['model']}`로 {meta['usd']:.2f}달러, 시험까지 합쳐 {meta['usd_total_project']:.2f}달러가 들었다.

자세한 내용: [docs/SCHEMA.md](docs/SCHEMA.md), [docs/DATA.md](docs/DATA.md)

## 3. 시각화 비교

두 그림은 시작 노드({graph_view.START.split(':', 1)[1]}), 반경 {graph_view.RADIUS}, 노드 상한 {graph_view.LIMIT}개, 고르는 순서, 좌표가 같다. 주황색은 협업, 파란색은 공동 출연이다.

| 바꾸기 전 G0 | 바꾼 뒤 G1 |
|---|---|
| ![G0에서 봉준호 주변](output/before.png) | ![G1에서 봉준호 주변](output/after.png) |

움직이는 그림: [output/before.html](output/before.html), [output/after.html](output/after.html). GitHub에서는 코드로 보이므로 내려받아 브라우저로 연다.

{table(list(view[0]), [list(r.values()) for r in view if r["항목"] == "합계" or any(r[c] not in ("", "0") for c in ("전체 증감", "화면 증감"))])}

- 노드는 {nodes['g0']:,}개에서 {nodes['g1']:,}개({change(nodes)}), 엣지는 {edges['g0']:,}개에서 {edges['g1']:,}개({change(edges)})가 됐다. 표에 없는 관계는 그대로다. 전체 표: [output/graph-stats.csv](output/graph-stats.csv)
- 화면에서 상 노드가 {shown['G0 화면']}개에서 {shown['G1 화면']}개로 준 것은 지워져서가 아니다. 상한 {graph_view.LIMIT}개 안에서 새로 이어진 인물이 먼저 뽑혔기 때문이다. 상 노드는 전체 그래프에 그대로 {shown['G1 전체']}개 있다.

## 4. 에이전트 구조

질문 하나가 답변이나 보류로 끝나기까지의 흐름이다. 작은 글자는 코드의 노드 이름이다.

![질문을 정리해 답할 수 있는지 판단하고, 그래프 조회, 근거 재확인, 문서 검색, 나눠서 찾기 가운데 맞는 방법으로 근거를 찾은 뒤, 충분하면 대조한 답변을 내고 모자라면 한 번 더 찾거나 보류하는 흐름도](docs/diagrams/agent-flow.png)

아래 표의 노드 13개가 모두 있다. 점선은 필요할 때만 지나는 길이다. 읽기 쉽도록 세부 연결은 줄였고, 모든 연결은 아래 상세 흐름도에 있다.

{table(["노드", "하는 일", "State에 쓰는 값"], [
    ("parse, resolve", "질문을 정리하고 이름을 그래프 ID로 바꾼다", "rewritten_query, entities"),
    ("route", "질문 유형을 정한다. 규칙으로 안 되는 것만 모델에 묻는다", "intent, strategy"),
    ("graph_search", "영화 그래프를 조회하고 편수, 순위, 경로를 계산한다", "aggregation, movie_ids, triples, paths"),
    ("text_search", "문서를 검색하고 순서를 다시 매긴다", "documents"),
    ("evidence_lookup", "근거 문장을 원문에서 다시 찾는다", "triples"),
    ("make_plan, run_plan", "그래프와 문서가 모두 필요한 질문을 나눠 실행한다", "plan, results"),
    ("check, retry", "근거가 모자라면 다르게 한 번 더 찾는다", "status, retry_count"),
    ("compose, verify", "답변을 쓰고 근거와 대조한다", "draft, answer, citations"),
    ("hold", "답할 수 없는 이유를 알린다", "answer, reason")])}

- **빈 결과.** 그래프에 없는 이름이거나 조회 결과가 비면 `hold`로 가고 답변 모델을 부르지 않는다.
- **재시도 종료.** 재검색은 `retry_count`로 한 번만 허용한다. 같은 요청이 되풀이되거나 다시 찾아도 모자라면 `hold`로 끝난다. 나눠서 찾은 질문은 일부라도 찾았으면 못 찾은 부분을 알리고 답한다.
- **역할.** 편수, 순위, 경로는 Python이 계산하고 모델은 설명만 쓴다.

### 상세 흐름도

![질문 분석부터 답변이나 보류까지 노드 13개와 연결 26개를 조건과 함께 그린 상세 흐름도](docs/diagrams/agent-flow-detail.png)

노드 13개와 연결 26개를 모두 그렸다. 선 옆의 글은 그 길로 가는 조건이고, 영문은 코드의 `status` 값이다. A, B, C는 재검색할 때 돌아가는 곳이다. 그림의 연결이 실행 코드와 같은지는 `tests/test_v12.py`가 확인한다.

자세한 내용: [docs/AGENT.md](docs/AGENT.md)

### 사용한 RAG 방식

지식 그래프 조회를 중심으로 하이브리드 문서 검색을 더한 **Agentic GraphRAG**다. 에이전트가 질문에 맞는 방법을 고르고, 근거를 확인한 뒤 답한다.

**질문별 예문.** V9를 실제로 실행한 결과이며 답변은 핵심만 줄였다.

{examples}

**RAG 타입 종합표.** RAG 타입에는 공식 목록이 없고 서로 겹치기도 한다. 쓰지 않은 타입의 예문은 이해를 돕기 위한 것이며, 이 프로그램이 답하는 질문이 아니다.

{types}

- AI Agent Harness는 RAG를 실행하고 관리하는 틀이고, CAG는 RAG를 대신하는 방법이다.
- Self-RAG는 학습한 모델이 스스로 평가하는 방식이다. 여기서는 학습 없이 Python 코드로 대조하며, 문장의 뜻까지 확인하지는 못한다.
- 재검색으로 답을 찾아낸 경우는 모의 테스트에서만 확인했다. 실제 질문에서는 아직 없다.

**버전별 발전 과정.** 버전별 검색 측정값은 5장에 있다.

{versions}

## 5. 확인 결과

두 그래프에 같은 8문항, 같은 모델을 쓰고 문서 검색은 껐다. 자동 비교는 코드가 기대한 ID와 견준 것이고, 사람 판정은 답변을 읽고 정한 것이다. **사람 판정은 {len(rows)}건 중 {len(rows) - left}건을 마쳤고 {left}건이 남았다.**

{table(["문항", "질문", "기대값", "따라갈 관계"], [(i, by[i, "g0"]["question"], by[i, "g0"]["expected_answer"], by[i, "g0"]["expected_path"]) for i in ids])}

{table(["문항", "G0 답변", "G1 답변", "자동 비교 G0 → G1", "사람 판정 G0 → G1", "틀린 원인"], [
    (i, by[i, "g0"]["actual_answer"], by[i, "g1"]["actual_answer"], f"{by[i, 'g0']['auto_verdict']} → {by[i, 'g1']['auto_verdict']}",
     f"{human(by[i, 'g0'])} → {human(by[i, 'g1'])}", "; ".join(dict.fromkeys(f"{r['error_stage']}: {r['error_detail']}" for r in (by[i, "g0"], by[i, "g1"]) if r["error_stage"]))) for i in ids])}

- 자동 비교: {split('auto_verdict')}
- 사람 판정: {split('human_verdict')}
- 각본을 묻는 네 문항은 G1에 WROTE를 넣기로 하고 만들었다. 새로 맞힌 것은 스키마의 차이를 보여 줄 뿐 처음 보는 질문의 성능은 아니다.
- 실제로 따라간 경로와 근거는 [output/schema-results.csv](output/schema-results.csv)에 있다.

### 검색 방식 비교

{search['questions']}문항에서 근거 문장이 상위 5개에 드는지 쟀다.

{table(["버전", "방식", "근거 문장 적중", "근거 MRR@5", "예열 후 중앙값"], [
    (v.upper(), name, "미실행", r["skipped"], "") if "skipped" in r else (v.upper(), name, f"{r['evidence_hits']}/{search['questions']}", r["evidence_mrr"], f"{r['warm']['median_ms']:,}ms")
    for v, name in (("v1", "벡터"), ("v2", "문서 제목과 절 추가"), ("v3", "V2와 단어 검색 결합"), ("v4", "V3와 리랭커")) for r in [search["versions"][v]]])}

경로 {agent['paths']['valid']}/{agent['paths']['checked']}개가 유효했고, 인용 {agent['citations']['valid']}/{agent['citations']['citations']}개가 실제 자료를 가리켰다. 인용한 문장의 뜻이 맞는지는 재지 않았다.

### 실패와 원인

{table(["ID", "분류", "실패", "최초 원인", "상태"], [(f["id"], f["stage"], f"{f['question']}: {f['symptom']}", f["first_cause"], f["state"]) for f in failures])}

재현 테스트는 [data/failures.json](data/failures.json)에 연결해 두었다.

## 6. 데모와 회고

![질문, 답변, 조회한 삼중항과 그래프가 함께 보이는 데모 화면](output/demo.png)

`streamlit run app.py`로 연다. 답변 옆에 조회한 삼중항과 그 부분만 그린 그래프가 나온다.

**설계에서 신경 쓴 점**

- 편수와 순위를 모델에 맡기지 않고 고유 영화 ID로 센다.
- 답변마다 삼중항 번호와 원문 문장을 붙여 직접 확인할 수 있다.
- 찾지 못한 것과 실제로 없는 것을 구별해 말한다.

**고치고 싶은 점**

{chr(10).join(f"- {f['question']}: {f['symptom']}. {f['first_cause']}." for f in failures if "남음" in f["state"])}

### 회고

{START}
{note}
{END}
"""]
    checks = criteria(root, rows, note != EMPTY)
    parts.append(f"""## 평가 기준 점검

기준마다 조건을 모두 갖춰야 1점이다. 파일과 저장된 기록으로 확인되는 것만 충족으로 적었다.

{table(["기준", "조건", "상태", "근거"], checks)}

자료 출처: 한국어 위키백과, CC BY-SA 4.0. 문서별 주소와 판은 [data/ATTRIBUTION.md](data/ATTRIBUTION.md)에 있다.
""")
    return "\n".join(parts), checks


def write(root=build.ROOT):
    root = Path(root)
    text, checks = build_report(root)
    draft = root / "REPORT.md.tmp"
    draft.write_text(text, encoding="utf-8")
    draft.replace(root / "REPORT.md")
    for group, condition, state, _ in checks:
        print(f"[{state}] {group} · {condition}")
    if bad := broken_links(text, root):
        print("없는 파일을 가리키는 링크:", ", ".join(bad))
    return checks
