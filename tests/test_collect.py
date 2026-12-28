import json
import urllib.error

import pytest

from cinegraph.ingestion import collect as c


def test_body_links_ignores_comments_and_normalizes():
    text = "[[송강호|송]] [[괴물_(2006년 영화)#줄거리]] <!-- [[숨김]] --> [[:분류:영화]]"
    assert c.body_links(text) == {"송강호", "괴물 (2006년 영화)", "분류:영화"}


@pytest.mark.parametrize("title,excluded", [
    ("2003년", True), ("1980년대", True), ("5월 18일", True), ("2003년 영화", True),
    ("대한민국의 영화 목록", True), ("기생충 (동음이의)", True),
    ("1987 (2017년 영화)", False), ("기생충 (영화)", False)])
def test_excluded_titles(title, excluded):
    assert c.is_excluded(title) is excluded


def test_excluded_namespace_and_disambiguation():
    assert c.is_excluded("영화", namespace=14)
    assert c.is_excluded("괴물", disambiguation=True)


def test_continue_is_followed_and_cached(tmp_path):
    calls = []

    def fetch(params):
        calls.append(params)
        if "clcontinue" not in params:
            return {"continue": {"clcontinue": "x", "continue": "||"}, "query": {"n": 1}}
        return {"query": {"n": 2}}

    wiki = c.Wiki(tmp_path, fetch, pause=0)
    assert [q["n"] for q in wiki.query(titles="A")] == [1, 2]
    assert [q["n"] for q in wiki.query(titles="A")] == [1, 2]
    assert len(calls) == 2


def test_user_agent_is_ascii():
    assert c.USER_AGENT.isascii()


class FakeWiki:
    """S1과 S2가 시드다. B는 둘 다, A·짧은글·다른분류는 하나만 가리킨다."""
    text = {"S1": "[[B]] [[A]] [[짧은글]] [[2003년]] [[다른분류]]", "S2": "[[비]]"}
    cats = {"다른분류": ["음식"]}

    def query(self, **p):
        titles = p["titles"].split("|")
        pages = []
        for t in titles:
            real = "B" if t == "비" else t
            page = {"title": real, "ns": 0}
            if t.startswith("없음"):
                page["missing"] = True
            if "categories" in p["prop"]:
                page["categories"] = [{"title": "분류:" + x} for x in self.cats.get(real, ["영화"])]
            elif "extracts" in p["prop"]:
                page |= {"extract": "가" * (799 if real == "짧은글" else 800), "revisions": [{"revid": 7}]}
            else:
                page["revisions"] = [{"slots": {"main": {"content": self.text[real]}}}]
            pages.append(page)
        yield {"pages": pages, "redirects": [{"from": "비", "to": "B"}] if "비" in titles else []}


def test_collect_selects_ranks_and_writes(tmp_path):
    saved = c.collect(tmp_path, ["S1", "S2"], 4, FakeWiki())
    assert [r["title"] for r in saved] == ["S1", "S2", "B", "A"]
    assert saved[2]["pointed_by"] == ["S1", "S2"]
    assert (tmp_path / "data/docs/B.md").read_text().split("\n")[:3] == ["# B", "분류: 영화", "가" * 800]
    assert json.loads((tmp_path / "data/manifest.json").read_text()) == {
        "seeds": ["S1", "S2"], "titles": ["S1", "S2", "B", "A"], "count": 4}


def test_short_documents_are_dropped_and_shortage_is_reported(tmp_path):
    with pytest.raises(SystemExit, match="1건이 부족"):
        c.collect(tmp_path, ["S1", "S2"], 5, FakeWiki())
    log = json.loads((tmp_path / "data/collection-log.json").read_text())
    assert log["too_short"] == [{"title": "짧은글", "chars": 799, "hop": 2}]
    assert log["rejected"] == {"2003년": "제외 유형", "다른분류": "공유 분류 없음"}


def test_missing_seed_is_an_error(tmp_path):
    with pytest.raises(SystemExit, match="없음1"):
        c.collect(tmp_path, ["S1", "없음1"], 1, FakeWiki())


def test_rate_limit_waits_and_tries_again(monkeypatch):
    """P01에서 수집을 멈추게 한 HTTP 429. Retry-After보다 1초 더 기다렸다가 다시 부른다."""
    import email.message
    import io
    waits, answers = [], [urllib.error.HTTPError("", 429, "", email.message.Message(), None), io.BytesIO(b'{"n": 1}')]
    answers[0].headers["Retry-After"] = "7"

    def urlopen(*_, **__):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(c.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(c.time, "sleep", waits.append)
    assert c.http_get({"titles": "A"}) == {"n": 1} and waits == [8]
