"""CineGraph AI 데모. 실행: .venv/bin/python -m streamlit run app.py"""
import csv
import json
import os
import time

import streamlit as st
from dotenv import load_dotenv

from cinegraph.agent import service
from cinegraph.doctor import ollama_call
from cinegraph.evaluation import harness, verdicts
from cinegraph.graph import answer as ga
from cinegraph.graph import build
from cinegraph.retrieval import names, search
from cinegraph.visualization import graph_view, present

load_dotenv()
st.set_page_config(page_title="CineGraph AI", page_icon="🎬", layout="wide")
ROOT = build.ROOT
GRAPHS = {"G1 (각본·협업·공동 출연 추가)": "g1", "G0 (처음 추출한 관계)": "g0"}
EXAMPLES = ["봉준호와 송강호가 함께한 영화는?", "배두나와 이병헌은 어떻게 연결돼?", "봉준호와 가장 많이 작업한 배우는?",
            "이무영이 각본을 쓴 영화는 무엇인가?", "영화 《TEST-NOT-FOUND-001》의 감독은 누구인가?"]


@st.cache_resource
def graph(name):
    return build.load_graph(name)


@st.cache_data(ttl=30)
def model_state():
    """로컬 모델이 준비됐는지. 값이나 주소는 보이지 않는다."""
    wanted = [os.getenv("CHAT_MODEL") or "qwen3:4b", os.getenv("EMBED_MODEL") or "embeddinggemma"]
    try:
        have = {m["name"].removesuffix(":latest") for m in ollama_call("/api/tags", timeout=3)["models"]}
    except Exception:
        return False, "Ollama가 꺼져 있습니다. 그래프로 답하는 질문은 모델 설명 없이 동작합니다"
    missing = [m for m in wanted if m.removesuffix(":latest") not in have]
    return not missing, f"설치 필요: {', '.join(missing)}" if missing else f"{', '.join(wanted)} 준비됨"


@st.cache_data
def read_json(path, stamp):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def saved(path):
    file = ROOT / path
    return read_json(path, file.stat().st_mtime) if file.exists() else None


def show_html(html, height):
    st.iframe(html, height=height)


def show_answer(record, documents):
    g = graph(record["graph_version"])
    st.subheader("답변")
    st.markdown(f"**{present.plain(present.conclusion(record, documents))}**")
    if record["status"] in ("ok", "partial"):
        st.markdown(present.plain(record["answer"]))
    else:
        (st.error if record["status"] == "error" else st.info)(present.plain(record["answer"]))
    calls = record["llm_calls"]
    st.caption(f"{record['graph_version'].upper()} · {present.STATUS[record['status']]} · {record['latency_ms'] / 1000:.1f}초 · "
               f"모델 호출 {sum(calls.values())}회(라우팅 {calls['routing']}, 계획 {calls['planning']}, 답변 {calls['answer']}) · 재검색 {record['retry_count']}회")
    choices = present.items(g, record)
    if choices:
        st.subheader("근거")
        label = dict(choices)
        chosen = st.selectbox("작품이나 인물을 고르면 그 근거만 강조합니다", [None, *label], key=f"item-{record['run_id']}",
                              format_func=lambda i: "전체 보기" if i is None else label[i])
        mine = present.related(g, record, chosen) if chosen else [t for t in record["triples"] if t["triple_id"] in record["citations"]]
        left, right = st.columns([1, 1])
        with left:
            for line in present.relation_path(g, mine)[:12]:
                st.markdown("관계: " + present.plain(line))
            agent = service.get_agent(record["graph_version"])
            table = []
            for t in mine:
                place = agent.locate(t)
                table.append({"번호": t["label"], "주어": t["h"], "관계": graph_view.RELATIONS.get(t["r"], t["r"]), "대상": t["t"],
                              "원문 문서": t["source_doc"], "섹션": place["section"], "원문": t["evidence"], "삼중항 ID": t["triple_id"]})
            st.dataframe(table, hide_index=True, width="stretch")
        with right:
            keys = [t["triple_id"] for t in record["triples"]] if chosen else [t["triple_id"] for t in mine]
            show_html(graph_view.evidence_view(g, keys, [t["triple_id"] for t in mine] if chosen else ()), 440)
            st.caption("끌어서 옮기고, 선에 마우스를 올리면 원문을 볼 수 있습니다")
    chunks = [d for d in record["documents"] if d.get("chunk_id") and d.get("doc") and "found" not in d]
    if chunks:
        st.subheader("찾은 문서")
        texts = {c["chunk_id"]: c for c in service.get_agent(record["graph_version"]).index["chunks"]}
        for d in chunks:
            used = " (답변에 인용)" if d["chunk_id"] in record["citations"] else ""
            with st.expander(present.plain(f"{d['chunk_id']} · {d['section']}{used}")):
                st.text(texts[d["chunk_id"]]["text"])


def ask_tab(documents):
    state = st.session_state
    state.setdefault("records", [])
    state.setdefault("talk", {})
    columns = st.columns(len(EXAMPLES))
    for column, example in zip(columns, EXAMPLES):
        if column.button(example, width="stretch"):
            state["question"] = example
            state["run"] = True
    with st.form("ask", border=False):
        question = st.text_input("질문", key="question", placeholder="영화인이나 작품에 대해 물어보세요")
        a, b, c = st.columns([3, 2, 1])
        version = a.radio("그래프", list(GRAPHS), horizontal=True, key="graph_choice", help="G0에 필요한 관계가 없으면 문서를 검색해 답합니다")
        follow = b.checkbox("앞 답변에 이어서 묻기", help="'그중 상을 받은 작품은?'처럼 앞 답변을 가리킬 때 켭니다")
        sent = c.form_submit_button("질문하기", type="primary", width="stretch")
    if (sent or state.pop("run", False)) and question.strip():
        with st.spinner("근거를 찾고 있습니다. 문서를 읽어야 하는 질문은 1분쯤 걸립니다"):
            record = service.invoke(question.strip(), state["talk"] if follow else None, GRAPHS[version], version="v9")
        state["records"].append(record)
        state["talk"] = record["session"]
    if state["records"]:
        record = state["records"][-1]
        st.markdown(f"**질문** {present.plain(record['question'])}")
        if record["rewritten_query"] != record["question"]:
            st.caption(present.plain(f"이렇게 이해했습니다: {record['rewritten_query']}"))
        show_answer(record, documents)


def compare_tab():
    g0, g1 = graph("g0"), graph("g1")
    people = sorted((n for n, d in g0.nodes(data=True) if d["kind"] == "Person"), key=lambda n: g0.nodes[n]["name"])
    first, why = graph_view.choose_start(g1, graph_view.START, "WORKED_WITH")
    a, b, c, d = st.columns([2, 1, 1, 3])
    start = a.selectbox("시작 인물", people, index=people.index(first), format_func=lambda n: g0.nodes[n]["name"])
    radius = b.selectbox("반경", [1, 2])
    limit = c.slider("최대 노드", 10, 60, graph_view.LIMIT, 5)
    hidden = d.multiselect("숨길 관계", list(graph_view.RELATIONS), format_func=graph_view.RELATIONS.get, placeholder="모두 표시")
    if why:
        st.warning(present.plain(why))
    result = graph_view.compare(g0, g1, start, radius, limit, tuple(hidden), 600)
    st.caption("회색은 원문에서 뽑은 관계, 주황은 협업, 파랑은 공동 출연입니다. 함께한 작품이 많을수록 선이 굵습니다. 두 그림에 모두 있는 노드는 같은 자리에 있습니다.")
    for column, name, html, view in zip(st.columns(2), ("G0", "G1"), result["html"], result["views"]):
        with column:
            st.subheader(name)
            show_html(html, 620)
            cut = f". 넘쳐서 뺀 노드 {view['cut']}개({', '.join(f'{k} {v}' for k, v in view['cut_kinds'].items())})" if view["cut"] else ""
            st.caption(f"반경 {radius} 안의 노드 {view['found']}개 중 {len(view['nodes'])}개 표시{cut}")
    st.caption("넘치면 가까운 순, 영화·인물·그 밖 순, 함께한 작품 수, ID 순으로 남깁니다. G0와 G1에 같은 규칙을 씁니다.")
    st.subheader("개수 비교")
    st.dataframe([r for r in result["stats"] if any(r[k] for k in ("G0 전체", "G1 전체"))], hide_index=True, width="stretch")


MARKS = {verdicts.DONE: "✅", verdicts.REVIEW: "🔁", verdicts.WAITING: "⬜"}


def judge_form(row):
    """답변 하나의 판정을 고르고 저장한다."""
    k = verdicts.key(row)
    st.markdown(f"{MARKS[row['review_status']]} **{row['review_status']}**" + (f" · 저장된 판정: {row['human_verdict']}" if row["human_verdict"] else ""))
    if row["review_status"] == verdicts.REVIEW:
        st.warning("판정한 뒤에 질문, 그래프 또는 답변이 바뀌었습니다. 다시 확인해 주세요")
    options = [*verdicts.CHOICES, verdicts.WAITING]
    # 답변이 바뀌면 화면의 선택도 새로 시작하도록 답변 해시를 키에 넣는다
    with st.form(f"judge-{k}-{row['answer_hash']}-{row['input_hash']}"):
        choice = st.radio("내 판정", options, index=options.index(row["human_verdict"]) if row["human_verdict"] in options else None, horizontal=True)
        note = st.text_input("메모 (선택)", value=row["human_note"], placeholder="빠진 작품이나 그렇게 판정한 이유")
        if st.form_submit_button("판정 저장", type="primary"):
            if choice is None:
                st.error("판정을 먼저 골라 주세요")
                return
            try:
                verdicts.save(k, "" if choice == verdicts.WAITING else choice, note, answer_hash=row["answer_hash"])
            except ValueError as error:
                st.error(present.plain(str(error)))
                return
            st.session_state["judged"] = f"{row['id']} {row['graph_version'].upper()} 판정을 저장했습니다"
            st.rerun()


def check_tab():
    rows = verdicts.merge(verdicts.read())
    if not rows:
        st.info("아직 실행 결과가 없습니다. 터미널에서 python -m cinegraph evaluate --suite schema 를 실행해 주세요")
        return
    if message := st.session_state.pop("judged", None):
        st.success(message)
    left = verdicts.waiting(rows)
    st.progress((len(rows) - left) / len(rows), f"내 판정 {len(rows) - left}/{len(rows)} · 남은 답변 {left}개")
    st.caption("맞음: 조건, 목록, 편수, 근거가 모두 일치 · 일부 맞음: 관계는 맞지만 일부가 빠짐 · 틀림: 다른 대상, 잘못된 수치, 허위 근거, 또는 답할 수 있는 질문을 보류")
    by_id = {}
    for r in rows:
        by_id.setdefault(r["id"], {})[r["graph_version"]] = r
    st.markdown(" · ".join(f"{i} " + "".join(MARKS[r["review_status"]] for r in pair.values()) for i, pair in by_id.items()))
    st.caption("문항마다 G0, G1 순서입니다. ⬜ 판정 대기, ✅ 확정, 🔁 재검토")
    pick = st.selectbox("문항", list(by_id), format_func=lambda i: f"{i}. {by_id[i]['g0']['question']}", key="judge_question")
    pair = by_id[pick]
    question = next(q for q in harness.questions() if q["id"] == pick)
    st.markdown("**기대 답** " + present.plain(question["expected_answer"]))
    st.caption(present.plain(f"기대 경로: {question['expected_path'] or '없음'} · 기대값 상태: {question['reference_status']}"))
    found = harness.sources(question)
    with st.expander(f"원문 보기 ({len(found)}개 문서)", expanded=True):
        with st.container(height=260):
            for name, lines in found:
                st.markdown(f"**{present.plain(name)}**")
                st.text("\n".join(lines))
            if not found:
                st.markdown("수집한 60건 어디에도 없는 제목입니다. 보류가 맞는 답입니다")
    for column, (name, row) in zip(st.columns(2), pair.items()):
        with column:
            st.subheader(name.upper())
            st.markdown(present.plain(row["actual_answer"]))
            with st.expander("답변에 쓴 관계"):
                st.text("\n".join(row["actual_path"].split("; ")) or "없음")
            st.caption(f"조회한 엣지 {int(row['edges_scanned']):,}개 · 생성 호출 {row['generation_calls']}회 · {int(row['latency_ms']) / 1000:.1f}초")
            judge_form(row)
            with st.expander("자동 비교 보기 (먼저 직접 판정해 보세요)"):
                st.markdown(present.plain(f"{row['auto_verdict']}" + (f" · {row['error_stage']}: {row['error_detail']}" if row["error_stage"] else "")))
    st.subheader("전후 비교")
    table = [{"구분": name, "자동 비교": f"{len(ids)}건 {', '.join(ids)}", "내 판정": f"{len(mine)}건 {', '.join(mine)}"}
             for (name, ids), mine in zip(verdicts.groups(rows).items(), verdicts.groups(rows, "human_verdict").values())]
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption("자동 비교는 코드가 기대한 ID와 관계를 대조한 결과입니다. 여기서는 문서 검색을 끄고 그래프만 비교합니다.")
    service_file = verdicts.OUT / "service-results.csv"
    if service_file.exists():
        with service_file.open(encoding="utf-8-sig", newline="") as f:
            extra = [{"문항": r["id"], "그래프": r["graph_version"].upper(), "상태": present.STATUS[r["status"]], "도구": r["tool"], "답에 나온 기대 이름": r["expected_names_in_answer"], "기대하지 않은 이름": r["unexpected_names"],
                      "시간(초)": round(int(r["latency_ms"]) / 1000, 1)} for r in csv.DictReader(f)]
        with st.expander("참고: 문서 검색까지 쓴 서비스 결과"):
            st.dataframe(extra, hide_index=True, width="stretch")


def search_tab(documents):
    st.caption("검색 방식의 점수는 문항 24개에서 정답 근거가 상위 5개 안에 들었는지로 쟀습니다.")
    table = []
    for v, name in (("v1", "V1 벡터 검색"), ("v2", "V2 문서 구조 보강"), ("v3", "V3 단어 검색 결합")):
        if result := saved(f"output/eval/{v}-retrieval.json"):
            s = result["summary"]["전체"]
            table.append({"방식": name, "근거를 찾은 문항": f"{s['evidence_hits']}/{s['count']}", "근거 순위 점수(MRR)": s["evidence_mrr"]})
    if result := saved("output/eval/v4-retrieval.json"):
        s = result["conditions"]["둘 다 켬"]["summary"]["단독"]
        table.append({"방식": "V4 리랭커", "근거를 찾은 문항": f"{s['final_hits_5']}/{s['count']}", "근거 순위 점수(MRR)": s["evidence_mrr"]})
    st.dataframe(table, hide_index=True, width="stretch")
    with st.form("search", border=False):
        text = st.text_input("비교할 질문", value="빈부 격차를 다룬 영화는?")
        go = st.form_submit_button("검색 비교하기")
    if go and text.strip():
        clean = names.normalize(text.strip(), names.load_aliases(ROOT))
        results = []
        with st.spinner("네 가지 방식으로 검색하고 있습니다"):
            for v, name in (("v1", "V1 벡터"), ("v2", "V2 구조 보강"), ("v3", "V3 결합"), ("v4", "V4 리랭커")):
                index, clock = search.load("v4" if v == "v4" else v, ROOT), time.perf_counter()
                hits = search.search_v4(index, text, True)[0] if v == "v4" else search.search(v, index, text)
                results.append((name, [h["chunk_id"] for h in hits], time.perf_counter() - clock))
            clock = time.perf_counter()
            found = ga.plan(graph("g1"), clean, service.get_agent("g1").titles)
            results.append(("그래프 조회", [ga.shown(r) for r in found["rows"]] or [found["reason"]], time.perf_counter() - clock))
        st.session_state["compared"] = text, results
    if "compared" in st.session_state:
        text, results = st.session_state["compared"]
        st.markdown(f"**질문** {present.plain(text)}")
        for column, (name, found, seconds) in zip(st.columns(len(results)), results):
            column.markdown(f"**{name}**")
            column.caption(f"{seconds * 1000:,.0f}ms")
            for i, x in enumerate(found[:5], 1):
                column.markdown(present.plain(f"{i}) {x}"))
        st.caption("답변을 만들지 않고 찾은 것만 비교합니다. V4의 첫 실행 시간에는 리랭커를 읽는 시간이 들어 있습니다.")


def log_tab():
    path = ROOT / "output/runs/v9.jsonl"
    if not path.exists():
        st.info("아직 실행 기록이 없습니다. 첫 탭에서 질문해 보세요.")
        return
    records = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()][::-1][:50]
    r = st.selectbox("최근 실행 50건", records, format_func=lambda r: f"{r['time'][5:16].replace('T', ' ')} · {r['question']} · {present.STATUS[r['status']]}")
    st.markdown(f"의도 `{r['intent']}` · 도구 `{r['strategy'] or '없음'}` · 상태 `{r['status']}` · 재검색 {r['retry_count']}회")
    for name, text in (("경로를 고른 이유", r["route_note"]), ("계획을 정한 방법", r["plan_source"]), ("멈추거나 바꾼 이유", r["reason"])):
        if text:
            st.markdown(f"{name}: {present.plain(text)}")
    short = lambda x: (x if isinstance(x, str) else json.dumps(x, ensure_ascii=False))[:300]
    rows = [{"순서": i, "실행 노드": t["node"], "도구": t.get("tool", ""), "입력": short(t.get("input", t.get("steps", ""))),
             "결과": short(t.get("output", t.get("why", ""))), "시간(ms)": t["ms"]} for i, t in enumerate(r["tool_trace"], 1)]
    st.dataframe(rows, hide_index=True, width="stretch")
    if r["dropped"]:
        st.markdown("**검증에서 뺀 문장**")
        for line in r["dropped"]:
            st.text(line)
    st.caption(f"실행 ID {r['run_id']} · 인용한 근거 {len(r['citations'])}개")


def main():
    st.title("CineGraph AI")
    manifest = saved("data/manifest.json")
    ready, text = model_state()
    a, b, c = st.columns(3)
    a.markdown(f"**자료** 실제 데이터 · 한국어 위키백과 {manifest['count']}건")
    b.markdown(f"**그래프** G0 {graph('g0').number_of_edges():,}개 관계 · G1 {graph('g1').number_of_edges():,}개 관계")
    c.markdown(f"**모델** {'🟢' if ready else '🟠'} {present.plain(text)}")
    tabs = st.tabs(["질문과 근거", "G0/G1 비교", "문항 평가", "검색 비교", "실행 기록"])
    for tab, draw in zip(tabs, (lambda: ask_tab(manifest["count"]), compare_tab, check_tab, lambda: search_tab(manifest["count"]), log_tab)):
        with tab:
            draw()


main()
