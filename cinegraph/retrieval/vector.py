"""벡터 검색. V1은 본문만, V2는 제목과 절을 붙여 임베딩하고 NumPy 내적으로 상위 청크를 고른다."""
import hashlib
import json
import os
from pathlib import Path

import numpy as np

from cinegraph.doctor import ollama_call
from cinegraph.ingestion.chunker import CHUNK_OVERLAP, CHUNK_SIZE, SEPARATORS, chunk_documents
from cinegraph.ingestion.extract import read_document
from cinegraph.retrieval import names

ROOT = Path(__file__).resolve().parents[2]
BATCH, TOP_K = 16, 5
DOC_PREFIX, QUERY_PREFIX = "title: none | text: ", "task: search result | query: "


def embed_model():
    return os.getenv("EMBED_MODEL") or "embeddinggemma"


def normalize(vectors):
    a = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(a, axis=1, keepdims=True)
    if not np.isfinite(a).all() or (norms == 0).any():
        raise ValueError("0벡터이거나 숫자가 아닌 임베딩이 있습니다")
    return a / norms


def embed(texts, call=ollama_call):
    """truncate=False: 토큰 한도를 넘으면 잘라내지 않고 오류를 낸다."""
    reply = call("/api/embed", {"model": embed_model(), "input": texts, "truncate": False})
    if len(reply["embeddings"]) != len(texts):
        raise ValueError("입력과 임베딩의 개수가 다릅니다")
    return normalize(reply["embeddings"]), reply.get("prompt_eval_count", 0)


def add_headings(chunks, root):
    """V2 검색 텍스트를 따로 만든다. text는 원문 그대로 둔다."""
    aliases = names.load_aliases(root)
    categories = {title: c for title, c, _ in map(read_document, (Path(root) / "data/docs").glob("*.md"))}
    return [c | {"search_text": names.normalize(
        names.heading(c["doc"], categories[c["doc"]], c["section"]) + "\n" + c["text"], aliases)} for c in chunks]


def embedding_input(chunk, version):
    return DOC_PREFIX + chunk["text"] if version == "v1" else f"title: {chunk['doc']} | text: {chunk['search_text']}"


def fingerprint(root, version="v1"):
    """이 값이 같으면 색인을 다시 만들지 않는다."""
    digest = hashlib.sha256()
    for path in sorted((Path(root) / "data/docs").glob("*.md")):
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    extra = {} if version == "v1" else {
        "document_prefix": "title: 제목 | text: ", "heading": "제목 (연도) > 절",
        "aliases_sha256": hashlib.sha256((Path(root) / "data/aliases.json").read_bytes()).hexdigest()}
    return {"version": version, "model": embed_model(), "docs_sha256": digest.hexdigest(),
            "chunk_size": CHUNK_SIZE, "chunk_overlap": CHUNK_OVERLAP, "separators": SEPARATORS,
            "document_prefix": DOC_PREFIX} | extra


def load_index(root=ROOT, version="v1"):
    folder = Path(root) / "output/index" / version
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8")) if (folder / "meta.json").exists() else {}
    if meta.get("fingerprint") != fingerprint(root, version):
        raise RuntimeError("색인이 없거나 원문·설정과 다릅니다. "
                           f"python -m cinegraph index --version {version}을 실행하세요.")
    vectors = np.load(folder / "vectors.npy")
    if vectors.shape != (len(meta["chunks"]), meta["dimension"]):
        raise ValueError("색인의 벡터 수나 차원이 청크 정보와 다릅니다")
    return meta | {"vectors": vectors}


def build_index(root=ROOT, call=ollama_call, version="v1"):
    try:
        return load_index(root, version) | {"reused": True}
    except (RuntimeError, ValueError, OSError):
        pass
    chunks = chunk_documents(Path(root) / "data/docs")
    if not chunks:
        raise RuntimeError("색인할 본문이 없습니다. python -m cinegraph collect를 먼저 실행하세요.")
    if version != "v1":
        chunks = add_headings(chunks, root)
    parts, tokens = [], 0
    for i in range(0, len(chunks), BATCH):
        vectors, used = embed([embedding_input(c, version) for c in chunks[i:i + BATCH]], call)
        parts.append(vectors)
        tokens += used
    matrix = np.vstack(parts)
    meta = {"fingerprint": fingerprint(root, version), "dimension": matrix.shape[1], "input_tokens": tokens, "chunks": chunks}
    folder = Path(root) / "output/index" / version
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.json").unlink(missing_ok=True)  # 벡터만 바뀐 채 중단돼도 옛 색인으로 읽히지 않게 한다
    np.save(folder / "vectors.npy", matrix)
    (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return meta | {"vectors": matrix, "reused": False}


def search(index, question, k=TOP_K, call=ollama_call):
    query, _ = embed([QUERY_PREFIX + question], call)
    if query.shape[1] != index["dimension"]:
        raise ValueError(f"차원이 다릅니다: 질문 {query.shape[1]}, 색인 {index['dimension']}")
    scores = index["vectors"] @ query[0]
    order = np.argsort(-scores, kind="stable")[:k]  # 동점이면 청크 순서
    return [index["chunks"][i] | {"score": float(scores[i])} for i in order]
