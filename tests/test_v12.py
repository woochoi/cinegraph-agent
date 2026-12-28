"""보고서가 사람이 쓴 글과 판정을 지키는지, 새 환경에서 점검이 막히지 않는지 본다."""
import json
import re
import shutil
from pathlib import Path

import pytest

from cinegraph import doctor
from cinegraph.agent.service import Agent
from cinegraph.evaluation import report, verdicts
from cinegraph.ingestion import extract

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def copy(tmp_path):
    for name in ("data", "docs", "output"):
        shutil.copytree(ROOT / name, tmp_path / name, ignore=shutil.ignore_patterns("docs", "index", "human-verdicts.jsonl") if name == "data" else shutil.ignore_patterns("index", "human-verdicts.jsonl"))
    for name in ("README.md", "app.py", "requirements.txt"):
        shutil.copy(ROOT / name, tmp_path)
    return tmp_path


def states(checks):
    return {c[1].split(" (")[0]: c[2] for c in checks}


@pytest.mark.data
def test_report_keeps_reflection_and_human_verdicts(copy):
    first = report.write(copy)
    assert states(first)["답변을 직접 판정"] == states(first)["회고 작성"] == "미충족"
    file = copy / "REPORT.md"
    file.write_text(file.read_text(encoding="utf-8").replace(report.EMPTY, "직접 쓴 회고 | 두 번째"), encoding="utf-8")
    for r in verdicts.read(copy / "output"):
        verdicts.save(verdicts.key(r), "일부 맞음", "직접 읽음", copy / "output")
    saved = (copy / "output/human-verdicts.jsonl").read_bytes()
    second = report.write(copy)
    text = file.read_text(encoding="utf-8")
    assert "직접 쓴 회고 | 두 번째" in text and "일부 맞음 → 일부 맞음" in text and "판정 대기" not in text
    assert states(second)["답변을 직접 판정"] == states(second)["회고 작성"] == "충족"
    assert (copy / "output/human-verdicts.jsonl").read_bytes() == saved
    assert report.broken_links(text, copy) == []


@pytest.mark.data
def test_report_shows_the_same_rag_tables_as_readme(copy):
    report.write(copy)
    text = (copy / "REPORT.md").read_text(encoding="utf-8")
    tables = report.rag_tables(copy)
    assert [t.count("\n") - 1 for t in tables] == [9, 18, 10]
    assert all(t in text for t in tables)


@pytest.mark.data
def test_flow_diagram_names_every_node_in_the_code(copy):
    """그림은 손으로 그렸다. 코드에 노드를 더하거나 이름을 바꾸면 그림과 설명도 고치도록 알린다."""
    source = (ROOT / "cinegraph/agent/service.py").read_text(encoding="utf-8")
    nodes = set(re.findall(r'add_(?:conditional_)?edges?\("(\w+)"', source))
    picture = (ROOT / "docs/diagrams/agent-flow.html").read_text(encoding="utf-8")
    report.write(copy)
    section = (copy / "REPORT.md").read_text(encoding="utf-8").split("## 4. ")[1].split("### ")[0]
    assert len(nodes) == 13
    assert {n for n in nodes if n not in picture} == set()
    assert all(n in section for n in nodes)


def test_detailed_diagram_has_every_connection_in_the_code():
    """상세 그림의 선은 실행 그래프의 연결과 하나도 다르지 않아야 한다."""
    picture = (ROOT / "docs/diagrams/agent-flow-detail.html").read_text(encoding="utf-8")
    drawn = re.findall(r'data-from="(\w+)" data-to="(\w+)"', picture)
    real = {(e.source, e.target) for e in Agent().app.get_graph().edges}
    assert len(drawn) == len(set(drawn)) == 26
    assert set(drawn) == real


@pytest.mark.data
def test_triple_id_is_computed_from_its_content():
    """README와 보고서의 설명대로, 저장된 ID는 내용으로 다시 계산해도 같다."""
    rows = json.loads((ROOT / "data/triples/triples.json").read_text(encoding="utf-8"))
    fields = ("h", "head_type", "r", "t", "props", "source_doc", "evidence", "origin")
    assert [r["triple_id"] for r in rows if extract.make_row(*(r[k] for k in fields))["triple_id"] != r["triple_id"]] == []
    assert len({r["triple_id"] for r in rows}) == len(rows)
    for name in ("README.md", "REPORT.md"):
        assert report.SAMPLE_TRIPLE in (ROOT / name).read_text(encoding="utf-8")


def test_missing_rag_tables_stop_the_report(tmp_path):
    (tmp_path / "README.md").write_text("## 사용한 RAG 방식\n\n표 없음\n", encoding="utf-8")
    with pytest.raises(ValueError, match="RAG"):
        report.rag_tables(tmp_path)


def test_broken_markers_stop_the_overwrite(tmp_path):
    file = tmp_path / "REPORT.md"
    file.write_text("사용자가 표시를 지우고 쓴 글", encoding="utf-8")
    with pytest.raises(ValueError, match="회고 표시"):
        report.reflection(file)


@pytest.mark.data
@pytest.mark.parametrize("name", ["README.md", "REPORT.md"])
def test_links_point_to_real_files(name):
    assert report.broken_links((ROOT / name).read_text(encoding="utf-8"), ROOT) == []


def test_missing_key_or_reranker_does_not_fail_doctor(capsys):
    absent = lambda: (False, "없음", "설치 방법")
    assert doctor.run([("유료 API 키", absent), ("리랭커", absent)]) == 0
    assert "[선택]" in capsys.readouterr().out
    assert doctor.run([("원문", absent)]) == 1


def test_reranker_is_found_without_its_readme(tmp_path, monkeypatch):
    """모델을 쓰면서 받은 폴더에는 README 같은 파일이 없다. 필요한 파일만 있으면 설치된 것이다."""
    from huggingface_hub import constants
    from cinegraph.retrieval import reranker
    monkeypatch.delenv("RERANK_MODEL", raising=False)
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    assert not doctor.check_reranker()[0]
    folder = tmp_path / "models--BAAI--bge-reranker-v2-m3/snapshots" / reranker.DEFAULT_REVISION
    folder.mkdir(parents=True)
    (folder / "config.json").write_text("{}")
    assert not doctor.check_reranker()[0]
    (folder / "model.safetensors").write_text("")
    assert doctor.check_reranker()[0]
