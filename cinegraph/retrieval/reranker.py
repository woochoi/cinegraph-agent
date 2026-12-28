"""질문과 청크를 함께 읽어 후보 순서를 다시 매긴다. 후보에 없던 청크를 새로 찾지는 못한다."""
import os
import time
from functools import lru_cache


DEFAULT_MODEL = "BAAI/bge-reranker-v2-m3"
DEFAULT_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"


def model_name():
    return os.getenv("RERANK_MODEL") or DEFAULT_MODEL


def install_command():
    return f"hf download {model_name()}" + (f" --revision {DEFAULT_REVISION}" if model_name() == DEFAULT_MODEL else "")


@lru_cache(1)
def load():
    """프로세스마다 한 번만 읽는다. 실행 중에 큰 모델을 몰래 내려받지 않도록 저장된 파일만 쓴다."""
    from sentence_transformers import CrossEncoder
    return CrossEncoder(model_name(), max_length=1024, local_files_only=True,
                        revision=DEFAULT_REVISION if model_name() == DEFAULT_MODEL else None)


def rerank(question, hits, limit=5):
    """(상위 청크, 실행 정보). 실패하면 원래 순서의 상위 청크를 돌려주고 이유를 남긴다."""
    if not hits:
        return [], {"used": False, "reason": "후보 없음"}
    start = time.perf_counter()
    try:
        scores = load().predict([(question, h["search_text"]) for h in hits], batch_size=8, show_progress_bar=False)
    except Exception as error:
        return hits[:limit], {"used": False, "model": model_name(),
                              "reason": f"{type(error).__name__}: 리랭커를 쓰지 못해 V3 순서를 사용. "
                                        f"설치: {install_command()}"}
    order = sorted(range(len(hits)), key=lambda i: (-float(scores[i]), i))[:limit]
    return [hits[i] | {"fusion_rank": i + 1, "rerank_score": float(scores[i])} for i in order], \
        {"used": True, "model": model_name(), "ms": round((time.perf_counter() - start) * 1000)}
