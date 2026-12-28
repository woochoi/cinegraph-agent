"""검색 전에 이름 표기를 맞춘다. 규칙은 data/aliases.json에 있고, 애매한 이름은 합치지 않고 알린다."""
import json
import re
import unicodedata
from pathlib import Path


def load_aliases(root):
    return json.loads((Path(root) / "data/aliases.json").read_text(encoding="utf-8"))


def normalize(text, aliases):
    """NFC로 바꾸고 영화 별칭을 대표 제목으로 바꾼다."""
    text = unicodedata.normalize("NFC", text)
    for old, (new, _) in aliases["movies"].items():
        # 별칭이 대표 제목의 앞부분이면 이미 맞는 표기는 건드리지 않는다
        rest = new[len(old):] if new.startswith(old) else ""
        text = re.sub(re.escape(old) + (f"(?!{re.escape(rest)})" if rest else ""), lambda _: new, text)
    return text


def release_year(categories):
    return next((m[1] for c in categories if (m := re.fullmatch(r"(\d{4})년 영화", c.strip()))), None)


def heading(title, categories, section):
    """검색 텍스트 앞에 붙일 '제목 (연도) > 절'."""
    year = release_year(categories)
    return (title if not year or year in title else f"{title} ({year}년 영화)") + f" > {section}"


def ambiguous(question, aliases):
    """같은 제목의 영화가 둘 이상인데 질문에 연도가 없으면 후보를 돌려준다."""
    found = {}
    for name, by_doc in aliases["split_movies"].items():
        candidates = sorted({new for new, _ in by_doc.values()})
        mentioned = re.search(rf"(?<![가-힣]){re.escape(name)}(?=(?:의|을|를|은|는|이|가|에|에서|과|와)?(?![가-힣]))", question)
        if mentioned and not any(re.search(r"\d{4}", c)[0] in question for c in candidates):
            found[name] = candidates
    return found
