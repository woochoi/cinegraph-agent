"""V3 하이브리드 검색. V2 벡터 순위와 BM25 순위를 RRF로 합친다."""
import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from kiwipiepy import Kiwi, __version__ as KIWI_VERSION
from rank_bm25 import BM25Okapi

from cinegraph.doctor import ollama_call
from cinegraph.ingestion.extract import base_name
from cinegraph.retrieval import vector

CANDIDATES, RRF_K = 20, 60
KEEP = ("NNG", "NNP", "SL", "SN", "SH", "XR", "VV", "VA")  # 명사, 외국어, 숫자, 한자, 어근, 동사, 형용사
squash = lambda text: re.sub(r"\s+", "", text)


@lru_cache(1)
def kiwi():
    return Kiwi()


def known_names(chunks):
    """문서 제목과 《》 안의 작품명. 띄어쓰기를 없앤 3글자 이상만 쓴다."""
    found = {squash(base_name(c["doc"])) for c in chunks}
    for c in chunks:
        found |= {squash(x) for x in re.findall(r"《([^《》\n]+)》", c["text"])}
    return sorted(n for n in found if len(n) >= 3)


def tokenize(text, names):
    """형태소와 함께 이름 전체도 토큰으로 남긴다. '올드 보이'와 '올드보이'가 같은 토큰을 갖는다."""
    joined = squash(text)
    return [t.form.lower() for t in kiwi().tokenize(text) if t.tag.split("-")[0] in KEEP] + [n for n in names if n in joined]


def fingerprint(base):
    return base["fingerprint"] | {"version": "v3", "tokenizer": f"kiwi {KIWI_VERSION}", "tags": list(KEEP)}


def attach(base, tokens, names):
    return base | {"fingerprint": fingerprint(base), "tokens": tokens, "names": names, "bm25": BM25Okapi(tokens)}


def load_index(root=vector.ROOT):
    base = vector.load_index(root, "v2")
    path = Path(root) / "output/index/v3/tokens.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if saved.get("fingerprint") != fingerprint(base):
        raise RuntimeError("색인이 없거나 원문·설정과 다릅니다. python -m cinegraph index --version v3을 실행하세요.")
    return attach(base, saved["tokens"], saved["names"])


def build_index(root=vector.ROOT, call=ollama_call):
    base = vector.build_index(root, call, "v2")
    try:
        return load_index(root) | {"reused": True}
    except (RuntimeError, ValueError):
        pass
    names = known_names(base["chunks"])
    tokens = [tokenize(c["search_text"], names) for c in base["chunks"]]
    path = Path(root) / "output/index/v3/tokens.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"fingerprint": fingerprint(base), "names": names, "tokens": tokens}, ensure_ascii=False),
                    encoding="utf-8")
    return attach(base, tokens, names) | {"reused": False}


def bm25(index, question, k=CANDIDATES):
    """청크 번호를 점수순으로. 질문과 겹치는 단어가 없는 청크는 뺀다."""
    words = tokenize(question, index["names"])
    scores = index["bm25"].get_scores(words)
    matched = [i for i, tokens in enumerate(index["tokens"]) if set(words) & set(tokens)]
    return sorted(matched, key=lambda i: (-scores[i], i))[:k]


def rrf(rankings, k=RRF_K):
    """순위마다 1/(k+순위)를 더한다. 순위는 1부터, 한 목록 안의 중복은 한 번만, 동점은 키 순서."""
    scores = defaultdict(float)
    for ranking in rankings:
        for rank, key in enumerate(dict.fromkeys(ranking), 1):
            scores[key] += 1 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def search(index, question, k=vector.TOP_K, call=ollama_call, only=None):
    """only에 청크 번호를 주면 그 안에서만 찾는다."""
    position = {c["chunk_id"]: i for i, c in enumerate(index["chunks"])}
    wide = CANDIDATES if only is None else len(index["chunks"])
    keep = lambda found: [i for i in found if only is None or i in only][:CANDIDATES]
    by_vector = keep([position[h["chunk_id"]] for h in vector.search(index, question, wide, call)])
    by_word = keep(bm25(index, question, wide))
    rank = lambda ranking, i: ranking.index(i) + 1 if i in ranking else None
    return [index["chunks"][i] | {"score": score, "vector_rank": rank(by_vector, i), "bm25_rank": rank(by_word, i)}
            for i, score in rrf([by_vector, by_word])[:k]]
