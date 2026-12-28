"""기본 실행은 과금도 외부 접속도 없다. 실제 모델 테스트는 --integration을 줄 때만 돈다."""
import socket
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NEEDED = ("data/manifest.json", "data/triples/triples.json", "output/graph/g0.json", "output/graph/g1.json", "output/index/v3/tokens.json")
LOCAL = ("127.0.0.1", "localhost", "::1")


def pytest_addoption(parser):
    parser.addoption("--integration", action="store_true", help="로컬 모델을 실제로 부르는 테스트도 실행")


def pytest_collection_modifyitems(config, items):
    missing = [n for n in NEEDED if not (ROOT / n).exists()]
    for item in items:
        if "model" in item.keywords and not config.getoption("--integration"):
            item.add_marker(pytest.mark.skip(reason="로컬 모델 통합 테스트. 실행하려면 --integration"))
        elif missing and {"data", "model"} & set(item.keywords):
            item.add_marker(pytest.mark.skip(reason=f"실제 자료 없음: {', '.join(missing)}"))


@pytest.fixture(autouse=True)
def no_paid_calls(monkeypatch):
    """유료 키를 지우고 이 컴퓨터 밖으로 나가는 연결을 막는다."""
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    connect = socket.socket.connect

    def guarded(self, address):
        if self.family != socket.AF_UNIX and address[0] not in LOCAL:
            raise RuntimeError(f"테스트에서 외부 연결을 막음: {address[0]}")
        return connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", guarded)
