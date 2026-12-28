"""화면을 Streamlit AppTest로 돌린다. 실제 그래프를 쓰고 답변 모델만 끈다."""
import pytest
from streamlit.testing.v1 import AppTest

from cinegraph.agent import service
from cinegraph.evaluation import harness, verdicts
from cinegraph.graph import build
from cinegraph.visualization import present

pytestmark = pytest.mark.data


@pytest.fixture
def app(monkeypatch, tmp_path):
    def off(*_, **__):
        raise ConnectionError
    calls = []

    def invoke(question, session=None, graph_version="g1", rerank=True, question_id=None, version="v9"):
        s = service.Agent(graph_version, call=off, version=version).invoke(question, session)
        calls.append((question, graph_version, bool(session)))
        return s | {"run_id": str(len(calls))}
    monkeypatch.setattr(service, "invoke", invoke)
    monkeypatch.setattr(verdicts, "OUT", tmp_path)  # 사용자의 실제 판정을 건드리지 않는다
    harness.run(call=off)
    t = AppTest.from_file(str(build.ROOT / "app.py"), default_timeout=60).run()
    t.calls = calls
    return t


def body(t):
    return " ".join(str(x.value) for kind in ("markdown", "caption", "info", "error", "subheader") for x in getattr(t, kind)).replace("\\", "")


def ask(t, question, graph=None, follow=False):
    t.text_input(key="question").set_value(question)
    if graph:
        t.radio(key="graph_choice").set_value(graph)
    box = next(c for c in t.checkbox)
    box.set_value(follow)
    next(b for b in t.button if b.label == "질문하기").click()
    return t.run()


def test_first_screen(app):
    assert not app.exception
    assert [t.label for t in app.tabs] == ["질문과 근거", "G0/G1 비교", "문항 평가", "검색 비교", "실행 기록"]
    assert "실제 데이터" in body(app) and "G1" in body(app)


def test_answer_then_pick_a_movie(app):
    t = ask(app, "봉준호와 송강호가 함께한 영화는?")
    assert not t.exception and "위키백과 60건 기준" in body(t) and "총 4편" in body(t)
    box = next(s for s in t.selectbox if s.label.startswith("작품이나"))
    box.set_value("movie:기생충 (영화)").run()
    assert not t.exception and len(t.calls) == 1  # 작품을 골라도 다시 질문하지 않는다
    assert "봉준호 -감독→ 기생충" in body(t) and "괴물 (" not in str(t.dataframe[0].value["대상"].tolist())


def test_missing_title_then_rerun(app):
    t = ask(app, "영화 《TEST-NOT-FOUND-001》의 감독은 누구인가?")
    assert "자료에서 확인할 수 없" in body(t) and "모델 호출 0회" in body(t)
    t = ask(t, "영화 《기생충》의 감독은 누구인가?")
    assert "봉준호" in body(t) and len(t.calls) == 2


def test_switching_graph_changes_the_answer(app):
    t = ask(app, "이무영이 각본을 쓴 영화는 무엇인가?", "G0 (처음 추출한 관계)")
    assert t.calls[-1][1] == "g0" and "text_search" in body(t)  # 각본 관계가 없으면 문서 검색으로 넘어간다(여기서는 모델을 꺼서 실패)
    t = ask(t, "이무영이 각본을 쓴 영화는 무엇인가?", "G1 (각본·협업·공동 출연 추가)")
    assert "총 6편" in body(t)


def test_follow_up_uses_the_last_answer(app):
    t = ask(app, "봉준호와 송강호가 함께한 영화는?")
    t = ask(t, "그중 상을 받은 작품은?", follow=True)
    assert t.calls[-1][2] and "이렇게 이해했습니다" in body(t)


def test_example_button(app):
    next(b for b in app.button if b.label.startswith("배두나")).click()
    t = app.run()
    assert not t.exception and "엣지 4개" in body(t)


def test_document_text_is_not_rendered_as_markup():
    text = present.plain("![x](http://a.b/c.png) <script> :red[위험] $x$")
    assert "![" not in text and "<script" not in text.replace("\\<", "") and "](" not in text and ":red[" not in text


def judge(t, label, note=""):
    t.radio[1].set_value(label)
    next(x for x in t.text_input if x.label.startswith("메모")).set_value(note)
    next(b for b in t.button if b.label == "판정 저장").click()
    return t.run()


def test_save_a_verdict_and_reopen(app):
    t = judge(app, "맞음", "머리말 확인")
    assert not t.exception and verdicts.latest()["Q1-g0"]["human_verdict"] == "맞음"
    assert "Q1 ✅⬜ · Q2 ⬜⬜" in body(t)  # 저장하자마자 문항 상태도 바뀐다
    harness.run(call=lambda *_, **__: (_ for _ in ()).throw(ConnectionError()))
    again = AppTest.from_file(str(build.ROOT / "app.py"), default_timeout=60).run()
    assert "저장된 판정: 맞음" in body(again) and again.radio[1].value == "맞음"


def test_save_needs_a_choice(app):
    next(b for b in app.button if b.label == "판정 저장").click()
    t = app.run()
    assert "먼저 골라" in body(t) and not verdicts.latest()


def test_changed_answer_is_marked_for_review(app):
    row = next(r for r in verdicts.read() if verdicts.key(r) == "Q1-g0")
    verdicts.append(row | {"answer_hash": "old"}, "맞음", "")
    assert "바뀌었습니다" in " ".join(w.value for w in app.run().warning)
