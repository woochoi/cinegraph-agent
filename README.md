# CineGraph AI

한국 영화인의 협업 편수, 함께한 작품, 연결 경로를 위키백과 근거와 함께 보여 주는 LangGraph 에이전트입니다.

- "봉준호와 송강호가 함께한 영화는?"
- "배두나와 이병헌은 어떻게 연결돼?"
- "이무영이 각본을 쓴 영화는 무엇인가?"

![데모 화면](output/demo.png)

과제 보고서는 [REPORT.md](REPORT.md)에 있습니다.

## 빠른 실행

원문, 삼중항, 그래프, 검색 색인이 저장소에 들어 있습니다. **유료 API 키는 필요 없습니다.**

준비물: Python 3.12, [Ollama](https://ollama.com). 확인한 환경은 macOS(Apple Silicon, 메모리 24GB)이고, Windows와 Linux에서는 실행해 보지 않았습니다.

```bash
git clone https://github.com/woochoi/cinegraph-agent.git
cd cinegraph-agent
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

모델을 받습니다. Ollama가 켜져 있어야 합니다.

```bash
ollama pull embeddinggemma
ollama pull qwen3:4b
hf download BAAI/bge-reranker-v2-m3 --revision 953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e
```

`embeddinggemma`는 0.6GB, `qwen3:4b`는 2.5GB, 리랭커는 2GB가 넘습니다. 모두 없어도 그래프로 답하는 질문은 동작합니다. 리랭커가 없으면 문서 질문의 정확도가 떨어지고, 관련 없는 문서를 거르는 기준이 꺼집니다.

점검하고 데모를 엽니다.

```bash
python -m cinegraph doctor
streamlit run app.py
```

브라우저에서 http://localhost:8501 을 엽니다. 예시 질문을 누르면 답변, 조회한 삼중항, 그 부분만 그린 그래프가 나옵니다.

## 명령

| 하는 일 | 명령 |
|---|---|
| 질문하기 | `python -m cinegraph ask --version v9 "봉준호와 송강호가 함께한 영화는?"` |
| 검색 색인 | `python -m cinegraph index --version v3` |
| 그래프 만들기 | `python -m cinegraph graph build --graph g0`, `--graph g1` |
| 전후 그림과 개수 | `python -m cinegraph graph draw` |
| 8문항 전후 비교 | `python -m cinegraph evaluate --suite schema` |
| 문서 검색까지 쓴 비교 | `python -m cinegraph evaluate --suite service` |
| 검색 방식 비교 | `python -m cinegraph evaluate --suite retrieval` |
| 경로, 인용, 라우팅 평가 | `python -m cinegraph evaluate --suite agent` |
| 보고서 갱신 | `python -m cinegraph report` |

원문과 설정이 같으면 `index`와 `graph build`는 이미 있는 파일을 그대로 씁니다.

## 테스트

```bash
python -m pytest
python -m pytest --integration tests/test_integration.py
```

첫 명령은 모델을 부르지 않습니다. 유료 키를 지우고 외부 연결도 막습니다. 둘째 명령은 로컬 모델을 실제로 부릅니다.

## 답변 판정과 보고서

1. 데모의 "문항 평가" 탭에서 기대값, 원문, 두 답변을 읽고 맞음, 일부 맞음, 틀림을 고릅니다.
2. 판정은 `output/human-verdicts.jsonl`에 쌓입니다. 평가를 다시 실행해도 지워지지 않고, 답변이 바뀐 문항은 재검토로 표시됩니다.
3. [REPORT.md](REPORT.md)의 "회고" 아래 표시 줄 사이에 직접 씁니다.
4. `python -m cinegraph report`를 실행합니다. 회고와 판정은 그대로 두고 나머지를 갱신합니다.

## 자료를 처음부터 다시 만들기

평소에는 필요 없습니다. 위키백과가 바뀌었으면 결과가 달라집니다.

1. `python -m cinegraph collect`: 한국어 위키백과에서 60건을 모읍니다.
2. `.env`에 `OPENAI_API_KEY`를 넣고 `python -m cinegraph extract --models gpt-5.6-luna`: 삼중항을 뽑습니다. **유료입니다.** 지난 실행은 0.27달러였고, `PAID_API_BUDGET_USD`(기본 5달러)를 넘으면 멈춥니다.
3. `python -m cinegraph audit`: 자료를 점검해 [docs/DATA.md](docs/DATA.md)를 만듭니다.
4. 색인, G0, G1, 그림, 평가, 보고서 순서로 위 명령을 실행합니다.

보고서의 수치를 만든 파일의 SHA-256입니다.

| 파일 | 앞 16자리 |
|---|---|
| `data/triples/triples.json` | `f8617a98290feb1a` |
| `output/graph/g0.json` | `47998441b29f0fa7` |
| `output/graph/g1.json` | `88b913cdfd3abf06` |

## 폴더

| 위치 | 내용 |
|---|---|
| `app.py` | Streamlit 데모 |
| `cinegraph/agent/` | LangGraph 에이전트 |
| `cinegraph/graph/` | 그래프 생성, 조회, 경로, 집계 |
| `cinegraph/retrieval/` | 문서 검색 |
| `cinegraph/evaluation/` | 평가와 보고서 |
| `data/` | 원문, 삼중항, 평가 문항 |
| `output/` | 그래프, 그림, 색인, 실행 기록 |
| `docs/` | [데이터](docs/DATA.md), [스키마](docs/SCHEMA.md), [에이전트](docs/AGENT.md), [진행 상태](docs/PROGRESS.md), [작업 기록](docs/HISTORY.md) |

## 한계

- 수집한 60건에 적힌 작품만 셉니다. 실제 전체 협업 편수와 다릅니다.
- 문서로 답한 문장은 인용, 숫자, 이름만 대조합니다. 문장의 뜻까지 보증하지 않습니다.
- 인터넷에 공개해 여러 사람이 쓰는 용도로 만들지 않았습니다.

## 출처

`data/docs`의 글은 한국어 위키백과에서 가져왔고 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/deed.ko)을 따릅니다. 문서별 주소, 판 번호, 바꾼 내용은 [data/ATTRIBUTION.md](data/ATTRIBUTION.md)에 있습니다.
