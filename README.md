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

## 사용한 RAG 방식

지식 그래프 조회를 중심으로 하이브리드 문서 검색을 더한 **Agentic GraphRAG**입니다. LangGraph 에이전트가 질문에 맞는 방법을 고르고, 근거를 확인한 뒤 답합니다.

### 질문을 처리하는 과정

![질문을 정리해 답할 수 있는지 판단하고, 그래프 조회, 근거 재확인, 문서 검색, 나눠서 찾기 가운데 맞는 방법으로 근거를 찾은 뒤, 충분하면 대조한 답변을 내고 모자라면 한 번 더 찾거나 보류하는 흐름도](docs/diagrams/agent-flow.png)

작은 글자는 코드의 노드 이름이고 13개가 모두 있습니다. 점선은 필요할 때만 지나는 길입니다. 재검색(`retry`)은 한 번만 허용합니다. 노드 사이의 모든 연결은 코드에서 뽑은 [docs/AGENT.md](docs/AGENT.md)의 그림에 있습니다.

### 질문별 예문

V9를 실제로 실행한 결과입니다. 답변은 핵심만 줄였습니다.

| 질문 | 쓰는 방식 | 찾는 방법 | 답변 |
|---|---|---|---|
| 봉준호와 송강호가 함께한 영화는? | GraphRAG | 두 사람의 작품을 그래프에서 비교 | 《괴물》, 《기생충》, 《살인의 추억》, 《설국열차》 4편 |
| 배두나와 이병헌은 어떻게 연결돼? | GraphRAG | 최단 경로 | 배두나 - 《괴물》 - 권혁풍 - 《내부자들》 - 이병헌 |
| 봉준호와 가장 많이 작업한 배우는? | GraphRAG | 작품 수 집계 | 김뢰하, 변희봉, 송강호가 각 4편으로 공동 1위 |
| 이무영이 각본을 쓴 영화는 무엇인가? | GraphRAG | V6에서 더한 각본 관계 | 《3인조》, 《공동경비구역 JSA》 등 6편 |
| 《설국열차》의 음악을 맡은 작곡가는 누구인가? | Hybrid RAG, 리랭커 | 문서 검색 | 마르코 벨트라미 |
| **두 번에 나눠 묻기**<br>① 기생충의 감독은?<br>② 그 사람이 송강호와 함께 만든 영화는? | Conversational RAG | ②의 "그 사람"을 ①의 답인 봉준호로 바꿔 그래프 조회 | ① 봉준호<br>② 《괴물》, 《기생충》, 《살인의 추억》, 《설국열차》 4편 |
| 봉준호가 감독한 영화 중 빈부 격차를 다룬 것은? | Agentic RAG | 그래프로 감독 작품을 찾고 그 문서를 검색 | 《설국열차》, 《기생충》 |
| 송강호의 혈액형은 무엇인가? | Corrective RAG | 다시 찾아도 근거가 모자라 보류 | 제공된 자료에서 확인할 수 없습니다 |
| 영화 《TEST-NOT-FOUND-001》의 감독은 누구인가? | 답변 보류 | 그래프에 없는 제목이라 모델을 부르지 않음 | 제공된 자료에서 확인할 수 없습니다 |

이어지는 질문은 한 번에 하나씩 묻습니다. 데모에서는 ①을 입력해 답이 나온 뒤, ②를 입력하고 **"앞 답변에 이어서 묻기"를 켠 다음** 질문합니다. 이 칸을 켜지 않거나, ②만 묻거나, 두 질문을 한 칸에 함께 넣으면 "그 사람"이 누구인지 알 수 없어 답을 보류합니다.

명령으로 실행할 때는 질문마다 따옴표로 묶어 차례로 적습니다.

```bash
python -m cinegraph ask --version v9 "기생충의 감독은?" "그 사람이 송강호와 함께 만든 영화는?"
```

### RAG 타입 종합표

RAG 타입에는 공식 목록이 없고 서로 겹치기도 합니다. 쓰지 않은 타입의 예문은 이해를 돕기 위한 것이며, 이 프로그램이 답하는 질문이 아닙니다.

| 구분 | RAG 타입 | 한 줄 설명 | 사용 | 이 프로젝트에서 | 예문 |
|---|---|---|---|---|---|
| 기본 | Naive RAG | 필요한 정보를 찾는다 | 비교용 | V1. 벡터 검색 | 《설국열차》의 음악을 맡은 작곡가는? |
| 검색 개선 | Advanced RAG | 더 정확하게 찾는다 | 사용 | V2 제목과 절 정보, V4 질문 재작성과 리랭커 | 배두나가 유태희 역으로 나온 영화는? |
| 검색 개선 | Hybrid RAG | 여러 검색 방법을 결합한다 | 사용 | V3. 벡터 검색과 단어 검색(BM25) | 판문점 총격 사건을 중립국 장교가 수사하는 영화는? |
| 검색 개선 | RAG-Fusion | 질문을 여러 개로 바꿔 찾고 합친다 | 일부 | V3. 순위를 합치는 방법(RRF)만 사용 | "봉준호 대표작"을 "봉준호 수상작", "봉준호 흥행작"으로 나눠 검색 |
| 검색 개선 | HyDE | 가상의 답을 쓰고 그것으로 찾는다 | 쓰지 않음 | | "빙하기 열차 영화는?"에 가상의 줄거리를 써서 검색 |
| 대화 | Conversational RAG | 앞 대화를 이어서 이해한다 | 사용 | V4. 대명사를 실제 이름으로 바꿈 | ① 기생충의 감독은?<br>② 그 사람이 송강호와 함께 만든 영화는? |
| 자료 구조 | **GraphRAG** (지식 그래프 조회) | 정보 사이의 관계를 찾는다 | **중심** | V5 원본 그래프, V6 각본·협업·공동 출연 추가 | 봉준호와 송강호가 함께한 영화는? |
| 자료 구조 | GraphRAG (Microsoft 방식) | 그래프를 무리로 나눠 요약한다 | 쓰지 않음 | | 한국 영화계에는 어떤 협업 집단이 있나? |
| 자료 구조 | RAPTOR | 문서를 여러 단계로 요약해 찾는다 | 쓰지 않음 | | 이 책 전체의 주제는 무엇인가? |
| 자료 구조 | Multimodal RAG | 이미지, 표, 영상까지 찾는다 | 쓰지 않음 | | 이 포스터는 어떤 영화인가? |
| 판단 | **Adaptive RAG** | 질문에 맞는 방법을 고른다 | 사용 | V7. 그래프, 문서, 보류 중 선택 | 편수를 물으면 그래프, 줄거리를 물으면 문서 |
| 판단 | Corrective RAG | 잘못 찾았다면 다시 찾는다 | 사용 | V8. 근거가 모자라면 한 번 더 검색 | 송강호의 혈액형은 무엇인가? |
| 판단 | Self-RAG | 검색과 답변을 스스로 평가한다 | 일부 | V8. 코드로 인용, 숫자, 이름을 대조 | 자료에 없는 "제작비 900억"이 들어간 문장을 뺌 |
| 판단 | **Agentic RAG** | 찾는 순서를 스스로 계획한다 | 사용 | V9. 복합 질문을 나눠 실행 | 봉준호가 감독한 영화 중 빈부 격차를 다룬 것은? |
| 협업 | Multi-Agent RAG | 여러 에이전트가 협력한다 | 쓰지 않음 | 에이전트 하나로 처리 | 조사 담당과 검증 담당이 나눠 답하기 |
| 구성 | Modular RAG | 기능을 부품처럼 조합한다 | 사용 | 전체 구조. V1~V9를 바꿔 가며 비교 | `--version v1`과 `--version v9`에 같은 질문하기 |
| 운영 | AI Agent Harness | 과정이 안정적으로 실행되게 관리한다 | 일부 | V10 평가, 재시도 제한, 실행 기록 | 8문항을 G0와 G1에 넣어 비교 |
| 대안 | CAG | 검색 없이 자료를 미리 모두 넣는다 | 쓰지 않음 | | 짧은 안내문 전체를 넣고 질문하기 |

- AI Agent Harness는 RAG를 실행하고 관리하는 틀이고, CAG는 RAG를 대신하는 방법입니다.
- Self-RAG는 학습한 모델이 스스로 평가하는 방식입니다. 여기서는 학습 없이 Python 코드로 대조하며, 문장의 뜻까지 확인하지는 못합니다.
- 재검색으로 답을 찾아낸 경우는 모의 테스트에서만 확인했습니다. 실제 질문에서는 아직 없습니다.

### 버전별 발전 과정

| 버전 | 추가한 것 | 해당 타입 | 달라진 점을 보여 주는 질문 |
|---|---|---|---|
| V1 | 벡터 검색 | Naive | 《설국열차》의 음악을 맡은 작곡가는 누구인가? |
| V2 | 제목과 절 정보 | Advanced | 배두나가 유태희 역으로 나온 영화는 무엇인가? V1은 근거 문장을 상위 5개 안에서 놓치고 V2는 찾음 |
| V3 | 단어 검색 결합 | Hybrid | 판문점 경계초소 총격 사건의 진실을 중립국 장교가 수사하는 영화는 무엇인가? V1은 찾았지만 V2가 놓쳤고, V3이 다시 찾음 |
| V4 | 질문 재작성, 리랭커 | Advanced, Conversational | ① 기생충의 감독은?<br>② 그 사람이 송강호와 함께 만든 영화는? |
| V5 | 영화 그래프 조회 | GraphRAG | 봉준호와 송강호가 함께한 영화는? |
| V6 | 각본, 협업, 공동 출연 관계 | GraphRAG | 이무영이 각본을 쓴 영화는 무엇인가? V5는 답하지 못함 |
| V7 | 질문에 맞는 도구 선택 | Adaptive | 그래프 질문과 문서 질문을 구별해 처리 |
| V8 | 재검색과 답변 대조 | Corrective, Self-RAG 응용 | 송강호의 혈액형은 무엇인가? |
| V9 | 복합 질문 계획 | Agentic | 봉준호가 감독한 영화 중 빈부 격차를 다룬 것은? |
| V10 | 평가 하네스 | Harness | 과제 8문항을 G0와 G1에서 비교 |

버전별 측정값은 [docs/PROGRESS.md](docs/PROGRESS.md)에 있습니다.

## 삼중항 ID

삼중항은 "봉준호 → 감독 → 괴물"처럼 두 대상과 그 관계를 적은 한 줄입니다. 줄마다 `t:35cab03f1f4e039a` 같은 ID가 있습니다. 순서대로 붙인 번호가 아니라 **내용으로 계산한 값**이라, 내용이 같으면 언제나 같은 ID가 나옵니다.

| 부분 | 뜻 |
|---|---|
| `t:` | 삼중항(triple) 표시. `person:`, `movie:` 같은 다른 ID와 구별합니다 |
| `35cab03f1f4e039a` | 인물, 관계, 작품, 출처 문서, 근거 문장 등을 합쳐 SHA-256으로 계산한 값의 앞 16자리 |

이 ID가 가리키는 내용은 다음과 같습니다.

```text
봉준호 → DIRECTED(감독) → 괴물 (2006년 영화)
출처 문서: 괴물 (2006년 영화)
```

순서 번호를 쓰지 않은 이유는 세 가지입니다.

- **다시 만들어도 그대로입니다.** 문서를 더해도 기존 ID가 밀리지 않아, 저장한 답변의 근거가 엉뚱한 줄을 가리키지 않습니다.
- **바뀐 것을 알아챌 수 있습니다.** 근거 문장이 한 글자만 달라져도 다시 계산한 값이 ID와 달라집니다.
- **같은 사실도 근거별로 구별합니다.** 위 사실은 근거가 다른 세 줄로 저장되어 ID도 세 개입니다. 편수는 영화 ID로 세므로 중복되지 않습니다.

답변에는 긴 ID 대신 `[T1]`, `[T2]`처럼 짧은 번호를 보여 줍니다. 짧은 번호는 답변마다 새로 붙습니다. 계산하는 코드는 [cinegraph/ingestion/extract.py](cinegraph/ingestion/extract.py)의 `make_row`입니다.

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
