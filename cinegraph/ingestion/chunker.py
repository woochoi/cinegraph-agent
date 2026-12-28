"""원문을 청크로 나눈다. 크기는 토큰이 아니라 글자 수다."""
import re
from pathlib import Path

from langchain_text_splitters import RecursiveCharacterTextSplitter

from cinegraph.ingestion.extract import read_document

CHUNK_SIZE, CHUNK_OVERLAP = 800, 100
SEPARATORS = ["\n\n", "\n", ". ", " ", ""]
HEADING = re.compile(r"^(=+) *(.+?) *\1 *$", re.M)


def section_at(body, position):
    """position이 속한 절 경로. 예: '생애 > 데뷔'."""
    path = {}
    for m in HEADING.finditer(body):
        if m.start() > position:
            break
        level = len(m[1])
        path = {k: name for k, name in path.items() if k < level} | {level: m[2]}
    return " > ".join(path.values()) or "머리말"


def chunk_text(title, body, size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    splitter = RecursiveCharacterTextSplitter(chunk_size=size, chunk_overlap=overlap, separators=SEPARATORS,
                                              add_start_index=True)
    chunks = []
    for piece in splitter.create_documents([body]):
        start, text = piece.metadata["start_index"], piece.page_content
        if start < 0:
            raise ValueError(f"{title}: 청크 위치를 원문에서 찾지 못했습니다")
        if text.strip():
            chunks.append({"chunk_id": f"{title}#{len(chunks)}", "doc": title,
                           "section": section_at(body, start), "start": start, "text": text})
    return chunks


def chunk_documents(docs_dir):
    chunks = []
    for path in sorted(Path(docs_dir).glob("*.md")):
        title, _, body = read_document(path)
        chunks += chunk_text(title, body)
    return chunks
