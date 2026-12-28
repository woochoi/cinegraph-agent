"""실행 환경을 항목별로 점검한다. 비밀 값은 존재 여부만 출력한다."""
import json
import os
import sys
import urllib.request
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from cinegraph.ingestion.collect import TARGET

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ["numpy", "ollama", "langchain-text-splitters", "networkx", "pyvis",
            "streamlit", "langgraph", "pydantic", "pytest", "kiwipiepy", "rank-bm25",
            "sentence-transformers"]


def ollama_call(path, payload=None, timeout=300):
    host = os.getenv("OLLAMA_HOST") or "http://localhost:11434"
    if "://" not in host:
        host = "http://" + host
    data = json.dumps(payload).encode() if payload else None
    request = urllib.request.Request(host.rstrip("/") + path, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def check_python():
    ok = sys.version_info[:2] == (3, 12) and sys.prefix != sys.base_prefix
    return ok, sys.version.split()[0], "python3.12 -m venv .venv 후 .venv/bin/python으로 실행"


def check_packages():
    missing = []
    for name in PACKAGES:
        try:
            version(name)
        except PackageNotFoundError:
            missing.append(name)
    return not missing, f"누락 {missing}" if missing else f"{len(PACKAGES)}개 설치됨", \
        ".venv/bin/python -m pip install -r requirements.txt"


def check_documents(root=ROOT):
    path = root / "data" / "manifest.json"
    if not path.exists():
        return False, "manifest.json 없음", "python -m cinegraph collect"
    count = json.loads(path.read_text(encoding="utf-8"))["count"]
    files = len(list((root / "data" / "docs").glob("*.md")))
    return count == files == TARGET, f"manifest {count}건, 파일 {files}건", "python -m cinegraph collect"


def check_triples(root=ROOT):
    ok = (root / "data" / "triples" / "triples.json").exists()
    return ok, "있음" if ok else "없음", "삼중항 추출(P01-B)이 필요합니다"


def check_embedding(call=ollama_call):
    model = os.getenv("EMBED_MODEL") or "embeddinggemma"
    vector = call("/api/embed", {"model": model, "input": "task: search result | query: 봉준호"})["embeddings"][0]
    return len(vector) > 0, f"{model}, {len(vector)}차원", f"ollama serve 실행 후 ollama pull {model}"


def check_chat(call=ollama_call):
    model = os.getenv("CHAT_MODEL") or "qwen3:4b"
    reply = call("/api/chat", {"model": model, "stream": False, "think": True,
                               "options": {"num_predict": 3000, "temperature": 0},
                               "messages": [{"role": "user", "content": "대한민국의 수도는 어디인가요? 도시 이름만 한국어로 답하세요."}]})
    text = reply["message"]["content"].strip()
    # 추론을 끈 qwen3:4b는 영어 추론문을 답변에 섞는다. 한국어 정답만 정상으로 본다.
    ok = "서울" in text and len(text) < 40
    return ok, f"{model}: {text[:40]!r}", f"ollama pull {model}, 추론문이 답변에 섞이는지 확인"


def check_api_key():
    found = [k for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY") if os.getenv(k)]
    return bool(found), "설정됨 " + ", ".join(found) if found else "없음. 저장된 삼중항을 쓰면 필요 없음", "삼중항을 다시 추출할 때만 .env에 입력"



def check_reranker():
    from huggingface_hub import constants, try_to_load_from_cache
    from cinegraph.retrieval import reranker
    name = reranker.model_name()
    revision = reranker.DEFAULT_REVISION if name == reranker.DEFAULT_MODEL else None
    if Path(name).is_dir() or all(isinstance(try_to_load_from_cache(name, f, constants.HF_HUB_CACHE, revision), str)
                                  for f in ("config.json", "model.safetensors")):
        return True, name, ""
    return False, f"{name} 없음. V3 순서로 검색하고, 관련 없는 문서를 거르는 기준은 꺼짐", reranker.install_command()


OPTIONAL = ("유료 API 키", "리랭커")
CHECKS = [("Python", check_python), ("의존성", check_packages), ("원문", check_documents),
          ("삼중항", check_triples), ("임베딩 모델", check_embedding),
          ("생성 모델", check_chat), ("리랭커", check_reranker), ("유료 API 키", check_api_key)]


def run(checks=None):
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    failed = 0
    for name, check in checks or CHECKS:
        try:
            ok, detail, fix = check()
        except Exception as error:
            ok, detail, fix = False, f"연결 또는 실행 실패: {type(error).__name__}", "Ollama 실행 상태와 모델 이름 확인"
        failed += not ok and name not in OPTIONAL
        print(f"[{'정상' if ok else '선택' if name in OPTIONAL else '확인 필요'}] {name}: {detail}" + ("" if ok else f"\n    → {fix}"))
    return 1 if failed else 0
