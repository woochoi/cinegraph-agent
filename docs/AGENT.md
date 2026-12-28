# 에이전트 실행 구조 (V7~V9)

`cinegraph/agent/service.py`의 `Agent.compile()`이 LangGraph `StateGraph`를 만든다. CLI와 앞으로 만들 UI는 모두 `invoke(question, session)`을 부른다.

![질문 분석부터 답변이나 보류까지 노드 13개와 연결 26개를 조건과 함께 그린 상세 흐름도](diagrams/agent-flow-detail.png)

노드 13개와 연결 26개를 모두 그렸다. 선 옆의 글은 그 길로 가는 조건이고, 괄호나 영문은 코드의 `status` 값이다. 재검색을 한 뒤에도 근거가 모자라면 `check`가 다음처럼 정한다.

- 문서 검색: `empty`로 보류한다.
- 나눠서 찾기: 일부라도 찾았으면 `ok`로 답하고 못 찾은 부분을 알린다. 모두 못 찾았으면 `empty`로 보류한다.
- 그래프 조회: 원문에서 근거를 확인하지 못하면 `unverified`로 보류한다.

아래는 컴파일한 그래프에서 자동으로 뽑은 그림이다. 위 그림이 코드와 같은지는 `tests/test_v12.py`가 확인한다.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	parse(parse)
	resolve(resolve)
	route(route)
	graph_search(graph_search)
	text_search(text_search)
	evidence_lookup(evidence_lookup)
	make_plan(make_plan)
	run_plan(run_plan)
	check(check)
	retry(retry)
	compose(compose)
	verify(verify)
	hold(hold)
	__end__([<p>__end__</p>]):::last
	__start__ --> parse;
	check -.-> compose;
	check -.-> hold;
	check -.-> retry;
	compose --> verify;
	evidence_lookup --> check;
	graph_search -.-> check;
	graph_search -.-> evidence_lookup;
	make_plan -.-> run_plan;
	make_plan -.-> text_search;
	parse --> resolve;
	resolve --> route;
	retry -.-> evidence_lookup;
	retry -.-> hold;
	retry -.-> run_plan;
	retry -.-> text_search;
	route -.-> evidence_lookup;
	route -.-> graph_search;
	route -.-> hold;
	route -.-> make_plan;
	route -.-> text_search;
	run_plan --> check;
	text_search --> check;
	verify -.-> __end__;
	verify -.-> hold;
	hold --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2,color:#1f2328
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc,color:#1f2328
```

## 두 그래프의 차이

| | LangGraph 실행 그래프 | 영화 그래프 |
|---|---|---|
| 노드 | 실행 함수: `parse`, `resolve`, `route` 등 | 데이터: 인물, 영화, 상 |
| 만드는 곳 | `Agent.compile()`의 `flow.add_node` | `cinegraph/graph/build.py`의 `add_row()` |
| 엣지 | 다음에 실행할 함수 | 감독, 출연, 각본 같은 사실 |

State가 둘을 잇는다. `resolve`가 질문 속 이름을 영화 그래프의 ID로 바꿔 `entities`에 넣는다. `graph_search`는 그 ID로 영화 그래프를 조회해 작품 ID를 `movie_ids`에, 근거를 `triples`에 넣는다. `verify`는 답변 초안을 이 값과 대조한다.

## 의도와 도구

| 의도 | 도구 | 답을 정하는 방법 |
|---|---|---|
| FACT | graph_lookup | 관계 한 단계 조회 |
| PATH | shortest_path | 감독·출연 관계의 최단 경로 |
| RANK | rank_actors | 고유 영화 수로 센 순위 |
| INTERSECTION | common_movies | 두 사람 작품의 교집합 |
| COMPOSITE | 조회 → evidence_lookup | 작품이 직접 받은 상이나 각본 조건을 더하고 원문과 대조 |
| SEMANTIC | hybrid_search | V4 검색(V3 후보 20개를 리랭커로 재정렬). 문서로 답하며 전체 편수는 말하지 않는다 |
| VERIFY | evidence_lookup | 삼중항의 근거 구절을 원문에서 다시 찾아 보여 준다 |
| CLARIFY, UNSUPPORTED | 없음 | 되묻거나 이유를 밝히고 멈춘다. 모델을 부르지 않는다 |

## 라우팅 순서

1. 앞 대화를 가리키는 말은 코드가 푼다. 가리키는 대상이 한 명이 아니면 되묻는다.
2. 규칙으로 정할 수 있으면 모델을 부르지 않는다.
3. 규칙으로 정하지 못한 질문만 `prompts/router.md`로 모델에 묻는다. 출력은 `RouterPlan`(Pydantic)으로 검사하고, 모델이 제안한 의도에 맞는 조회는 코드가 고른다.
4. 질문에 읽지 못한 명사나 조건이 있으면 모델이 그래프 조회를 제안해도 따르지 않는다. 그 조건을 빠뜨린 답이 되기 때문이다.

라우터가 낸 `steps`는 허용 목록으로 검사하지만 실행 순서로 쓰지는 않는다. 모델이 순서를 정하는 것은 아래 복합 질문뿐이다.

## 근거 상태와 재검색 (V8)

`ask --version v7`은 경로 선택만, `v8`은 재검색과 출력 전 검증까지, `v9`는 복합 질문 계획까지 한다.

| 상태 | 뜻 | 답변 모델 호출 |
|---|---|---|
| ok | 근거가 충분하고 검증을 통과했다 | 0회(근거 보기) 또는 1회 |
| partial | 처음에는 재검색 신호다. 최종 상태로 나오면 확인된 부분만 보여 준 답이다 | 0~1회 |
| empty | 자료에서 답을 찾지 못했다 | 검색에서 멈추면 0회, 모델이 문서를 읽고 답이 없다고 하면 1회 |
| ambiguous | 이름이나 가리키는 대상이 여럿이다. 후보를 보여 준다 | 0회 |
| error | 모델이나 도구가 실패했다. 자료가 없다는 뜻이 아니다 | 실패한 호출만 |
| unverified | 결과나 초안이 근거와 맞지 않아 보류했다 | 0~1회 |

- 문서가 모자란다고 보는 때: 리랭커 최고 점수가 0.36보다 낮거나, 질문의 인물과 작품이 찾은 문서에 나오지 않을 때. 기준값을 정한 과정은 `output/eval/v8-threshold.json`에 있다.
- 재검색은 `retry` 노드가 `retry_count`로 한 번만 허용한다. 검색어와 범위를 바꾸고, 앞과 같은 요청이면 하지 않는다. `parse`를 다시 거치지 않으므로 횟수가 초기화되지 않는다.
- 삼중항의 근거 구절이 원문에 없으면 같은 사실의 다른 근거로 바꾼다. 바꿀 근거가 없으면 그 항목을 뺀다.

## 출력 전 검증

- 조회 결과: 항목 중복, 편수와 공동 순위(감독·출연 관계에서 다시 센다), 경로의 엣지가 실제로 이어지는지 확인한다(`audit`).
- 문서 답변: 줄마다 인용 ID가 찾은 문서에 속하는지, 숫자와 작품명과 인물명이 인용한 문서에 있는지 확인하고 어긋난 줄은 뺀다(`screen`).
- 확인하지 못하는 것: 문장의 뜻이 원문과 같은지는 코드로 검사하지 않는다. 검증용 모델도 쓰지 않는다.

이 방식은 Self-RAG의 자기 검증 아이디어를 응용한 것이다. 성찰 토큰을 학습하는 논문의 방법을 구현한 것은 아니다.

## 복합 질문 계획 (V9)

그래프 조회와 문서 내용이 둘 다 필요한 질문만 계획한다. 해당하는지는 규칙이 정한다.

1. `make_plan`: 로컬 모델이 도구 순서를 제안한다(`prompts/planner.md`).
2. `planner.problem`: 단계 4개 이하, 앞 단계만 기다리기, 질문에 있는 개체·관계·낱말만 쓰기, 조건 누락을 검사한다. 어긋나면 규칙으로 만든 계획을 쓰고 `plan_source`에 이유를 남긴다.
3. `run_plan`: 앞 단계의 작품 ID가 필요한 검색은 차례로, 서로 상관없는 문서 검색은 동시에 실행한다. 리랭커와 로컬 모델은 한 번에 하나씩 처리하므로 시간이 절반으로 줄지는 않는다.
4. 그래프 결과는 Python 문장으로 보여 주고, 모델은 문서에서 찾은 내용만 쓴다.
