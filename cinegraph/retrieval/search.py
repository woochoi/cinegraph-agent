"""버전 이름으로 색인과 검색 함수를 고른다. ask와 evaluate가 함께 쓴다."""
from cinegraph.doctor import ollama_call
from cinegraph.retrieval import hybrid, names, reranker, vector

VERSIONS = ["v1", "v2", "v3", "v4"]  # V4는 V3 색인을 그대로 쓴다


def build(version, root=vector.ROOT, call=ollama_call):
    return hybrid.build_index(root, call) if version in ("v3", "v4") else vector.build_index(root, call, version)


def load(version, root=vector.ROOT):
    return hybrid.load_index(root) if version in ("v3", "v4") else vector.load_index(root, version)


def search(version, index, question, k=vector.TOP_K, call=ollama_call, root=vector.ROOT):
    """V1은 질문을 그대로 쓰고, V2부터 표기를 맞춘다."""
    if version != "v1":
        question = names.normalize(question, names.load_aliases(root))
    return (hybrid if version == "v3" else vector).search(index, question, k, call)


def search_v4(index, question, rerank, k=vector.TOP_K, call=ollama_call, root=vector.ROOT):
    """V3로 후보 20개를 뽑고, rerank를 켜면 순서를 다시 매겨 k개를 고른다."""
    question = names.normalize(question, names.load_aliases(root))
    candidates = hybrid.search(index, question, hybrid.CANDIDATES, call)
    hits, info = reranker.rerank(question, candidates, k) if rerank else (candidates[:k], None)
    return hits, {"rerank": info, "candidates": [c["chunk_id"] for c in candidates]}
