# 작업 히스토리

작업을 한 순서대로 적는다. 현재 상태는 [PROGRESS.md](PROGRESS.md)에서 본다.

- 작업을 시작할 때 번호, 시작 시각, 요청, 할 일을 적고 상태를 `진행 중`으로 둔다.
- 작업을 끝낼 때 같은 항목에 종료 시각, 한 일, 결과, 변경 파일, 남은 일을 채우고 상태를 바꾼다.
- 상태는 `진행 중`, `완료`, `중단`, `실패` 중 하나다. 끝난 항목은 고치지 않고, 바로잡을 내용은 새 항목에 적는다.
- 1~6번은 2026-12-28 14:35 이후에 대화 기록과 파일 시각을 보고 한꺼번에 정리했다. 시작은 요청 시각, 종료는 마지막 응답 시각이다.

## 1. 문서 4종 비교 검토

- 상태: 완료 · 2026-12-28 12:27 ~ 12:28
- 요청: 교안 PDF와 전략, 가이드, 플레이북 문서를 먼저 비교하고 검토한다.
- 한 일: 네 문서를 비교하고 문서 속 예제 코드를 점검했다.
- 결과: 문서끼리 내용이 다르면 플레이북을 구현 기준으로 삼는다.
- 변경 파일: 없음

## 2. 임베딩 모델 검토

- 상태: 완료 · 2026-12-28 12:37 ~ 12:40
- 요청: 설치된 embeddinggemma로 bge-m3를 대신할 수 있는지, 두 모델의 차이는 무엇인지 묻는 질문 2건.
- 결과: embeddinggemma로 대체할 수 있다고 답했다. 직접 만든 질문 6개 중 5개에서 정답 문장이 1위였다. 실제 60건 문서로는 아직 평가하지 않았다.
- 변경 파일: 없음

## 3. 데이터 방향 변경과 문서 정리

- 상태: 완료 · 2026-12-28 12:42 ~ 13:01
- 요청: 제공 ZIP과 삼중항 파일을 쓰지 않고, 위키백과에서 원문과 삼중항을 새로 만든다. 이에 맞춰 기존 문서를 정리한다.
- 결정: FULL 모드로 구현한다. 임베딩은 embeddinggemma, 간단한 작업은 로컬 모델, 삼중항 추출은 유료 API를 쓴다.
- 한 일: 원본 문서 3개를 백업하고 새 방향에 맞게 고쳤다.
- 결과: 예제 코드 점검을 수정 후에도 통과했다.
- 변경 파일: `CineGraph-AI-Strategy.md`, `CineGraph-AI-Guide.md`, `CineGraph-Claude-Code-Playbook.md`, `_backup_2026-12-28/`

## 4. 환경 준비와 위키백과 60건 수집 (P00, P01-A)

- 상태: 완료 · 2026-12-28 14:07 ~ 14:19
- 요청: 수집 시작.
- 한 일: 가상환경, 환경 점검 명령(`doctor`), 수집 명령(`collect`)을 만들고 실행했다.
- 결과: 시드 20건과 2홉 40건, 모두 60건을 저장했다. 영화 23건, 그 밖의 문서 37건이다. 800자 미만 2건은 제외했다. 테스트 20개를 통과했다.
- 문제와 해결: 위키백과의 요청 제한(HTTP 429)에 걸려 대기, 재시도, 응답 캐시를 넣었다. 잘못된 시드 제목 3개를 고쳤다. `qwen3:4b` 답변에 추론문이 섞이는데도 정상으로 판정하던 점검을 고쳤다.
- 변경 파일: `cinegraph/`, `tests/`, `data/docs/`, `data/manifest.json`, `data/collection-log.json`, `data/ATTRIBUTION.md`, `CLAUDE.md`, `docs/PROGRESS.md`, 설정 파일

## 5. 삼중항 3건 시험 추출 (P01-B 일부)

- 상태: 완료 · 2026-12-28 14:23 ~ 14:32
- 요청: 3건 시험 추출.
- 한 일: 추출기와 검사 코드를 만들고 마더, 최우식, 백상예술대상 문서를 모델 4종으로 추출해 비교했다.
- 결과: 유료 모델 3종이 정답 65개를 모두 찾았다. 유료 호출 9회, 0.2122달러를 썼다. 60건 예상 비용은 `gpt-5.6-luna` 0.27~0.41달러, `claude-haiku-5-5` 0.25~0.40달러, `claude-opus-5-6` 5.43~8.46달러다. 테스트 29개를 통과했다.
- 문제: 로컬 `qwen3.5:9b-mlx`는 빈 목록을 내거나 드라마를 영화로 넣었고, 마더 문서는 4분 안에 끝나지 않아 중단했다.
- 추천: `gpt-5.6-luna`. 사용자의 선택은 아직 없다.
- 변경 파일: `cinegraph/ingestion/extract.py`, `cinegraph/__main__.py`, `tests/test_extract.py`, `requirements.in`, `requirements.txt`, `output/extract-trial/`, `output/api-cost.jsonl`, `docs/PROGRESS.md`
- 남은 일: 모델 선택, 긴 문서 분할, 캐시, 60건 전체 추출, 이름 표기 통일

## 6. 작업 히스토리 기록 도입

- 상태: 완료 · 2026-12-28 14:35 ~ 14:36
- 요청: 작업을 시작하고 끝낼 때마다 순서대로 별도 md 파일에 저장하고, CLAUDE.md에 지침으로 추가한다.
- 한 일: 이 파일을 만들어 지금까지의 작업을 정리하고 `CLAUDE.md`에 기록 지침을 넣었다.
- 결과: 다음 작업부터 시작할 때와 끝낼 때 이 파일에 기록한다.
- 변경 파일: `docs/HISTORY.md`, `CLAUDE.md`

## 7. 삼중항 60건 전체 추출 (P01-B)

- 상태: 완료 · 2026-12-28 14:37 ~ 14:42
- 요청: gpt-5.6-luna로 60건 전체 추출을 진행한다.
- 할 일: 긴 문서 분할, 재실행용 캐시, 60건 추출, 표본을 원문과 대조, 이름 표기 통일
- 한 일: 긴 문서를 절 제목을 유지하며 81조각으로 나누고, 같은 입력이면 저장된 응답을 쓰게 했다. 비용 한도는 동시 호출분까지 미리 잡아 검사한다. 60건을 추출한 뒤 결과를 원문과 대조했다.
- 결과: 60건 모두 성공했다. 삼중항 2,495개(본문 2,063개, 분류 규칙 432개), 고유 사실 2,004개, 탈락 21개다. 비용은 0.2689달러, 프로젝트 누적은 0.4811달러다. 테스트 34개와 `doctor` 점검을 통과했다.
- 문제와 해결: 같은 인물이 `이정은`과 `이정은 (1970년)`처럼 두 이름으로 갈라져 문서 제목으로 통일했다. 저장된 응답으로 다시 만들어 추가 호출은 0회였다.
- 변경 파일: `cinegraph/ingestion/extract.py`, `cinegraph/__main__.py`, `tests/test_extract.py`, `data/triples/`, `output/api-cost.jsonl`, `docs/PROGRESS.md`
- 남은 일: P01-C 데이터 감사와 정답 문항 작성, 동명 영화 `선물` 구분

## 8. 데이터 감사와 정답 고정 (P01-C)

- 상태: 완료 · 2026-12-28 14:46 ~ 14:51
- 요청: P01-C 시작.
- 할 일: 동명 영화 구분, `audit` 명령, 관계별 표본 대조, 과제용 8문항, 검색 평가 문항
- 한 일: 이름을 합치고 나누는 규칙을 `data/aliases.json`에 이유와 함께 적고, 저장된 응답으로 삼중항을 다시 만들었다. `python -m cinegraph audit`을 만들어 `docs/DATA.md`에 기준값을 남겼다. 표본 80행을 원문과 대조했다. 과제용 8문항과 검색 평가 16문항을 원문에서 만들고, 정답과 근거가 원문에 있는지 테스트로 확인했다.
- 결과: 삼중항 2,491행, 고유 사실 1,956개, 문제 행 0개다. 표본 80행 중 76행이 맞고 4행이 애매하다. 추가 유료 호출은 0회다. 테스트 45개와 `doctor` 점검을 통과했다.
- 결정: `선물`은 2001년과 2009년 영화로 나눴다. 근거가 "각색"뿐인 WROTE 4행은 각본으로 보지 않고 뺐다. Q7은 역할이 명시된 봉준호 영화의 공동 각본가로 정했다.
- 변경 파일: `data/aliases.json`, `data/audit-review.json`, `data/checks.csv`, `data/retrieval-checks.json`, `data/triples/`, `cinegraph/ingestion/audit.py`, `cinegraph/ingestion/extract.py`, `cinegraph/__main__.py`, `tests/`, `docs/DATA.md`, `docs/PROGRESS.md`, `output/data-audit.json`
- 남은 일: 《조용한 가족》의 수상 1건이 추출에서 빠져 있어 지금 자료로는 Q3을 완전히 맞힐 수 없다. 검색 문항 R16은 원문이 모호해 검증 대기다. 다음 단계는 P02다.

## 9. V1 기본 벡터 검색 (P02)

- 상태: 완료 · 2026-12-28 14:58 ~ 15:10
- 요청: P02를 진행한 다음 멈춘다.
- 할 일: 문서 분할, embeddinggemma 색인, Top 5 검색, 근거를 붙인 답변 생성, 질문별 실행 기록, 검색 평가 문항으로 측정
- 한 일: 문서 60건을 800자 청크 456개로 나눠 색인하고, 검색·답변 생성·실행 기록·검색 평가 명령을 만들었다. 지시된 질문 3개와 문항 8개를 실제 로컬 모델로 실행하고 틀린 답의 최초 실패 단계를 기록했다.
- 결과: 검색 평가 12문항은 정답 문서와 근거 문장이 모두 Top 5 안에 있다. 실행한 11개 답변은 맞음 2, 일부 맞음 2, 올바른 보류 3, 틀림 4다. 테스트 55개와 `doctor` 점검을 통과했고 유료 호출은 0회다.
- 문제와 해결: 3건을 동시에 실행했더니 대기 시간이 길어져 3건이 시간 초과됐다. 제한을 늘리고 한 건씩 다시 실행했다. 실패한 호출도 로그에 남도록 고쳤다.
- 변경 파일: `cinegraph/ingestion/chunker.py`, `cinegraph/retrieval/`, `cinegraph/evaluation/`, `cinegraph/__main__.py`, `cinegraph/doctor.py`, `prompts/answer.md`, `tests/test_v1.py`, `output/index/v1/`, `output/runs/v1.jsonl`, `output/eval/v1-retrieval.json`, `docs/PROGRESS.md`
- 남은 일: 검색 평가가 만점이라 V2·V3 비교에는 제목을 밝히지 않는 더 어려운 문항이 필요하다. 다음 단계는 P03이며 사용자 요청에 따라 여기서 멈춘다.

## 10. V2 문서 구조 보강과 V3 하이브리드 검색 (P03)

- 상태: 완료 · 2026-12-28 15:13 ~ 15:25
- 요청: P03을 진행한 다음 멈춘다.
- 할 일: 더 어려운 검색 평가 문항 추가, 제목·섹션을 붙인 V2, Kiwi·BM25·RRF를 더한 V3, 같은 질문으로 V1·V2·V3 순위 비교
- 한 일: 평가 문항 12개를 먼저 추가해 V1로 측정한 뒤, 제목·연도·절을 붙인 V2와 BM25·RRF를 더한 V3를 만들었다. 같은 24문항으로 세 버전을 비교하고 V2 5건, V3 6건의 답변을 실제 로컬 모델로 생성했다.
- 결과: 근거 문장이 Top 5 안에 든 문항은 V1 19개, V2 23개, V3 24개다. 이무영 각본작은 V2부터 맞았다. 넘버 3 관객 수는 V2가 바르게 보류했으나 V3는 틀렸다. 테스트 66개를 통과했고 유료 호출은 0회다. V1 색인과 실행 기록은 바뀌지 않았다.
- 변경 파일: `cinegraph/retrieval/`, `cinegraph/evaluation/retrieval.py`, `cinegraph/__main__.py`, `cinegraph/doctor.py`, `data/retrieval-checks.json`, `requirements.in`, `requirements.txt`, `tests/test_v2_v3.py`, `output/index/`, `output/runs/`, `output/eval/`, `docs/PROGRESS.md`
- 남은 일: 여러 문서를 모아야 하는 질문은 아직 못 푼다. 다음 단계는 P04이며 사용자 요청에 따라 여기서 멈춘다.

## 11. V4 쿼리 재작성과 리랭킹 (P04)

- 상태: 완료 · 2026-12-28 15:30 ~ 15:45
- 요청: P04를 진행한 다음 멈춘다.
- 할 일: 대화 맥락을 반영한 질문 재작성, 리랭커로 후보 재정렬, V3와 비교해 각각의 효과 측정
- 한 일: 대화 문항 12개를 먼저 만들고, 이전 대화로 질문을 고치는 재작성과 `BAAI/bge-reranker-v2-m3` 재정렬을 V3 위에 따로 켤 수 있게 붙였다. 네 조건을 같은 32문항으로 비교하고 답변 6건을 실행했다.
- 결과: 재작성은 대화 문항에서, 리랭킹은 순위에서 효과가 있었다. 둘 다 켜면 근거 문장이 단독 24문항과 대화 8문항 모두 Top 5 안에 들었다. MRR@5는 단독 0.760에서 0.927, 대화 0.625에서 0.938로 올랐다. 테스트 83개를 통과했고 유료 호출은 0회다.
- 문제와 해결: 모델이 부정 조건의 대상을 바꾼 재작성문을 처음 검사가 통과시켰다. 실패 테스트를 추가하고 검사를 강화했다. 단독 질문은 재작성이 뜻을 바꿀 수 있어 실제 답변에서는 건드리지 않게 했다.
- 새로 받은 것: `sentence-transformers`와 관련 패키지, 리랭커 모델 약 2.3GB(Hugging Face 캐시, 저장소 밖)
- 변경 파일: `cinegraph/retrieval/`, `cinegraph/evaluation/ablation.py`, `cinegraph/__main__.py`, `prompts/rewrite.md`, `data/dialog-checks.json`, `requirements.in`, `requirements.txt`, `.env.example`, `tests/test_v4.py`, `output/runs/v4.jsonl`, `output/eval/v4-retrieval.json`, `docs/PROGRESS.md`
- 남은 일: 여러 문서를 모아야 하는 질문은 재정렬로도 풀리지 않는다. 다음 단계는 P05이며 사용자 요청에 따라 여기서 멈춘다.

## 12. V5 원본 GraphRAG와 경로 탐색 (P05)

- 상태: 완료 · 2026-12-28 16:01 ~ 16:07
- 요청: P05를 진행한 다음 멈춘다.
- 할 일: 삼중항으로 원본 그래프 G0 생성, 관계·교집합·최단 경로 조회, 조회 결과로 답변, 과제 문항으로 확인
- 한 일: 삼중항에서 WROTE를 뺀 G0를 만들어 해시를 고정했다. 감독, 배우, 공통 작품, 수상, 협업 순위, 최단 경로 조회와 근거를 붙인 답변을 연결했다.
- 결과: 노드 1,381개, 엣지 2,436개. Q1, Q2, Q4가 기대값과 일치하고 Q3은 9/10이다. Q5~Q8은 각본 관계가 없어 보류한다. 테스트 110개를 통과했고 유료 호출은 0회다.
- 문제와 해결: 모르는 이름이 섞인 질문에서 그 이름을 무시할 수 있어, 처리하지 못한 말이 남으면 멈추게 했다. 수상 답변에 상의 근거가 빠져, 항목마다 관계별 근거를 요구하게 했다. 순위 답변에서 작품이 뒤바뀌는 경우도 막았다.
- 변경 파일: `cinegraph/graph/`, `cinegraph/evaluation/graph.py`, `cinegraph/__main__.py`, `tests/test_v5.py`, `output/graph/`, `output/runs/v5.jsonl`, `output/eval/v5-graph.json`, `docs/PROGRESS.md`
- 남은 일: 각본 관계와 협업 관계를 더한 G1은 P06에서 만든다. 사용자 요청에 따라 여기서 멈춘다.

## 13. V6 스키마 변경과 검증 (P06)

- 상태: 완료 · 2026-12-28 16:12 ~ 16:16
- 요청: P06을 진행한 다음 멈춘다.
- 할 일: 변경안을 docs/SCHEMA.md에 먼저 작성, G0를 보존하고 G1 생성(WORKED_WITH, CO_STARRED_WITH, WROTE), 상위 5쌍 원문 대조, G0·G1 비교
- 한 일: 변경안을 `docs/SCHEMA.md`에 먼저 적고, G0를 바탕으로 협업·공동 출연·각본 관계를 더한 G1을 만들었다. 각본 질문 조회를 추가하고 G0와 G1의 답과 탐색량을 비교했다.
- 결과: 엣지는 2,436개에서 13,173개가 됐다. Q5~Q8이 모두 기대값과 일치하고 Q3은 9/10 그대로다. 협업 상위 5쌍의 작품이 원문과 일치한다. 테스트 128개를 통과했고 유료 호출은 0회다.
- 문제와 해결: 관계 종류를 확인하는 코드가 매번 전체 엣지를 훑어 G1이 더 느리게 측정됐다. 한 번만 확인하도록 고치고 다시 쟀다.
- 변경 파일: `docs/SCHEMA.md`, `cinegraph/graph/`, `cinegraph/evaluation/graph.py`, `cinegraph/evaluation/schema.py`, `cinegraph/__main__.py`, `tests/test_v6.py`, `output/graph/g1.json`, `output/graph/g1-stats.json`, `output/eval/`, `output/runs/v6.jsonl`, `docs/PROGRESS.md`
- 남은 일: 질문 종류를 판단하는 라우터와 LangGraph 실행은 P07이다. 사용자 요청에 따라 여기서 멈춘다.

## 14. V7 Adaptive Router와 LangGraph 실행 (P07)

- 상태: 완료 · 2026-12-28 16:18 ~ 16:26
- 요청: P07을 진행한 다음 멈춘다.
- 할 일: 질문 종류를 판단하는 라우터, 문서 검색과 그래프 조회를 고르는 LangGraph 실행, 경로 선택 측정
- 한 일: 라우터 평가 문항 36개를 먼저 정하고, 규칙과 로컬 모델을 함께 쓰는 라우터를 LangGraph로 연결했다. 그래프 조회와 문서 검색을 질문에 따라 골라 쓰고, 이어지는 대화와 근거 보기를 지원한다.
- 결과: 36문항 중 첫 측정 34개, 고친 뒤 36개가 기대한 의도로 갔다. 바꿔 쓴 31문항은 첫 측정 29개다. 과제 8문항 중 7개가 일치한다. 테스트 162개를 통과했고 유료 호출은 0회다.
- 문제와 해결: 모델이 질문에 없는 수상 조건을 붙이거나 지침 문장을 답변에 옮겨 쓰는 문제를 막았다. "봉준호 영화에 출연한 배우"를 잘못 해석하던 V5부터의 문제도 고쳤다.
- 변경 파일: `cinegraph/agent/`, `cinegraph/graph/answer.py`, `cinegraph/graph/query.py`, `cinegraph/evaluation/router.py`, `cinegraph/__main__.py`, `prompts/router.md`, `data/router-checks.json`, `data/router-heldout.json`, `docs/AGENT.md`, `tests/test_v7.py`, `output/runs/v7.jsonl`, `output/eval/`, `docs/PROGRESS.md`
- 남은 일: 근거가 모자랄 때의 재검색과 복합 질문 계획은 P08이다. 사용자 요청에 따라 여기서 멈춘다.

## 15. V8 교정과 V9 Agentic GraphRAG (P08)

- 상태: 완료 · 2026-12-28 16:29 ~ 17:15
- 요청: P08을 진행한 다음 멈춘다.
- 할 일: 근거 상태 구분, 최대 한 번의 재검색, 출력 전 검증, 복합 질문 계획과 실행, 상황별 종료 상태와 호출 횟수 측정
- 한 일: 답 없는 질문과 복합 질문을 먼저 정하고 원문과 대조했다. 근거가 모자라면 한 번만 다시 찾는 흐름, 출력 전 검증, 모델이 제안하고 코드가 검사하는 복합 질문 계획을 만들었다.
- 결과: 복합 질문 8개는 첫 측정 5개, 고친 뒤 완전한 답 7개와 부분 답 1개다. 답 없는 질문 11개는 첫 측정 10개, 고친 뒤 11개를 보류했다. 테스트 203개를 통과했고 이전 버전 점수와 그래프 해시는 그대로다. 유료 호출은 0회다.
- 문제와 해결: 모델이 문서 ID를 잘못 옮겨 맞는 답이 보류되어 짧은 번호를 쓰게 했다. 없는 사실을 단정하는 답과, 일부만 찾은 답을 통째로 버리는 문제도 고쳤다.
- 변경 파일: `cinegraph/agent/`, `cinegraph/graph/answer.py`, `cinegraph/graph/query.py`, `cinegraph/retrieval/hybrid.py`, `cinegraph/evaluation/agent.py`, `cinegraph/evaluation/router.py`, `cinegraph/__main__.py`, `prompts/planner.md`, `data/no-answer-checks.json`, `data/complex-checks.json`, `docs/AGENT.md`, `docs/PROGRESS.md`, `tests/test_v7.py`, `tests/test_v8_v9.py`, `output/runs/`, `output/eval/`
- 남은 일: 실제 질문에서 재검색이 답을 찾아낸 사례는 아직 없다. 사용자 요청에 따라 여기서 멈춘다.

## 16. Streamlit 데모와 PyVis 시각화 (P09)

- 상태: 완료 · 2026-12-28 17:17 ~ 17:27
- 요청: P09를 진행한 다음 멈춘다.
- 할 일: 질문 화면, 근거 그래프, G0·G1 비교, 평가 판정 화면을 만들고 브라우저에서 확인
- 한 일: 다섯 탭(질문과 근거, G0/G1 비교, 문항 평가, 검색 비교, 실행 기록)의 데모를 만들고, 봉준호 주변의 전후 그래프와 통계를 저장했다. 실제 브라우저에서 조작하고 화면을 찍었다.
- 결과: 테스트 217개를 통과했다. 화면 노드는 G0 27개, G1 30개다. 없는 제목은 모델 호출 0회로 끝난다. 그래프 해시와 V1 고정 파일은 그대로다. 유료 호출은 0회다.
- 문제와 해결: 숨은 탭에서 그래프가 화면 밖으로 밀리는 문제와 두 그림의 배율이 다른 문제를 고쳤다.
- 변경 파일: `app.py`, `cinegraph/visualization/`, `cinegraph/__main__.py`, `tests/test_view.py`, `tests/test_app.py`, `.streamlit/config.toml`, `.claude/launch.json`, `output/before.html`, `output/after.html`, `output/graph-stats.csv`, `output/before.png`, `output/after.png`, `output/demo.png`, `output/runs/v9.jsonl`, `docs/PROGRESS.md`
- 남은 일: 처음 계획한 사람 판정 저장은 P10의 평가 하네스와 함께 만든다. 사용자 요청에 따라 여기서 멈춘다.

## 17. V10 평가 하네스와 8문항 전후 비교 (P10)

- 상태: 완료 · 2026-12-28 17:28 ~ 17:39
- 요청: P10을 진행한 다음 멈춘다.
- 할 일: 8문항을 G0와 G1에서 같은 조건으로 실행한 16행 저장, 자동 비교, 사람 판정 저장 화면, 재검토 표시
- 한 일: 8문항을 G0와 G1에서 문서 검색 없이 같은 조건으로 실행해 16행을 저장했다. 문서 검색까지 쓴 서비스 결과는 따로 쟀다. 기대값, 원문, 두 답변을 함께 보며 판정을 저장하는 화면을 만들었다.
- 결과: 자동 비교로 둘 다 맞음 3건, 새로 맞힘 4건, 오히려 틀림 0건, 변화 없이 일부 맞음 1건이다. 사람 판정은 16건 모두 대기 중이다. 테스트 236개를 통과했고 유료 호출은 0회다.
- 문제와 해결: 서비스가 G0에서 Q8의 각본 조건을 버리고 4편을 답하던 버그를 고쳤다. P09에서 모델의 오타로 적었던 "철없는 아내과"는 원문 표기여서 PROGRESS.md를 바로잡았다.
- 변경 파일: `cinegraph/evaluation/harness.py`, `cinegraph/evaluation/verdicts.py`, `cinegraph/graph/answer.py`, `cinegraph/__main__.py`, `app.py`, `tests/test_v10.py`, `tests/test_app.py`, `output/schema-results.csv`, `output/service-results.csv`, `output/runs/`, `output/eval/v7-router-checks.json`, `docs/PROGRESS.md`
- 남은 일: 사용자가 16개 답변을 직접 판정한다. 사용자 요청에 따라 여기서 멈춘다.

## 18. 성능 비교와 회귀 테스트 (P11)

- 상태: 완료 · 2026-12-28 17:39 ~ 17:57
- 요청: P11을 진행한 다음 멈춘다.
- 할 일: V1~V4 검색 성능표(Recall@5, Hit@5, MRR), 답 없는 질문의 보류율, V5~V9 유형별 평가, 예열 시간 분리, 실패 분류와 재현 테스트 연결, 단위·통합 테스트 분리, 권장 기본값 선택
- 한 일: V1~V4를 문서와 근거 문장 기준으로 비교하고, V5~V9를 유형별 집합, 경로, 인용, 라우팅, 보류로 평가하는 명령을 만들었다. 실패 17건을 7가지로 분류해 재현 테스트와 연결하고, 단위 테스트와 실제 모델 테스트를 나눴다.
- 결과: 근거 문장 적중은 V1 19, V2 23, V3 24, V4 24(24문항)이고 근거 MRR은 0.5917, 0.8069, 0.7604, 0.9271이다. 권장 기본값은 V9, G1, V4 검색으로 지금과 같다. 테스트 245개 통과, 4개 건너뜀, 1개 알려진 실패이고 통합 테스트 4개도 통과했다. 유료 호출은 0회다.
- 문제와 해결: 실패 기록에 연결한 테스트 두 개가 그 실패를 재현하지 않아 새로 썼다. 그 과정에서 다른 영화의 수치를 인용한 문장이 검사를 통과하는 문제(F11)를 찾았고, 고치지 않고 알려진 실패로 남겼다.
- 변경 파일: `cinegraph/evaluation/performance.py`, `cinegraph/evaluation/agent.py`, `cinegraph/__main__.py`, `data/failures.json`, `pytest.ini`, `tests/conftest.py`, `tests/test_v11.py`, `tests/test_integration.py`, `tests/test_collect.py`, `tests/test_checks.py`, `tests/test_v8_v9.py`, `tests/test_v10.py`, `tests/test_app.py`, `output/eval/`, `output/runs/`, `docs/PROGRESS.md`
- 남은 일: F11(다른 영화의 문장 인용)과 F15(문서로 만든 목록의 완전성). 사람 판정 16건. 사용자 요청에 따라 여기서 멈춘다.

## 19. 최종 종합 (P12)

- 상태: 완료 · 2026-12-28 18:26 ~ 18:34
- 요청: P12를 진행한 다음 멈춘다.
- 할 일: README, `python -m cinegraph report`로 만드는 REPORT.md, 과제 요구사항 대조, 새 환경 재현 확인, 전체 검증
- 한 일: README와 보고서 생성 명령을 만들고 REPORT.md를 썼다. 저장소를 임시로 복제해 새 가상환경에서 설치부터 데모까지 README 순서대로 실행했다. 평가 기준을 조건별로 점검했다.
- 결과: 테스트 251개 통과, 4개 건너뜀, 1개 알려진 실패이고 통합 테스트 4개도 통과했다. 그래프 해시와 V1 고정 파일은 그대로다. 유료 호출은 0회다.
- 문제와 해결: 유료 키가 없으면 `doctor`가 실패하던 문제, 리랭커 누락을 알리지 않던 문제, 새 점검이 설치된 리랭커를 없다고 하던 문제를 고쳤다.
- 변경 파일: `README.md`, `REPORT.md`, `cinegraph/evaluation/report.py`, `cinegraph/__main__.py`, `cinegraph/doctor.py`, `cinegraph/retrieval/reranker.py`, `.gitignore`, `tests/test_v12.py`, `output/runs/`, `docs/PROGRESS.md`
- 남은 일: 사용자가 답변 16건을 판정하고 회고를 쓴 뒤 `report`를 다시 실행한다. GitHub 공개와 제출도 사용자가 한다. 사용자 요청에 따라 여기서 멈춘다.

## 20. Q1~Q8 다시 실행

- 상태: 완료 · 2026-12-28 19:11 ~ 19:11
- 요청: Q1~Q8을 다시 진행한다.
- 할 일: 8문항을 G0와 G1에서 다시 실행하고, 이전 답변과 사람 판정이 유지되는지 비교
- 한 일: `evaluate --suite schema`로 8문항을 G0와 G1에서 다시 실행하고 이전 결과와 비교했다.
- 결과: 답변 16개와 자동 비교가 모두 이전과 같다. 사용자가 18:50~19:04에 저장한 판정 16건은 모두 확정 상태로 유지됐다. 유료 호출은 0회다.
- 변경 파일: `output/schema-results.csv`, `output/runs/schema.jsonl`, `docs/HISTORY.md`, `docs/PROGRESS.md`
- 남은 일: 판정을 REPORT.md에 반영, 회고 작성, GitHub 공개와 제출.

## 21. 보고서 갱신

- 상태: 완료 · 2026-12-28 19:18 ~ 19:18
- 요청: 보고서를 갱신한다.
- 할 일: 사람 판정 16건을 REPORT.md에 반영하고 평가 기준 점검표와 링크 확인
- 한 일: `python -m cinegraph report`로 사람 판정 16건을 REPORT.md에 반영하고 이전 보고서와 비교했다.
- 결과: "직접 판정"이 0/16 미충족에서 16/16 충족으로 바뀌었다. 판정과 관계없는 내용은 그대로다. 없는 파일을 가리키는 링크는 없다.
- 변경 파일: `REPORT.md`, `docs/HISTORY.md`, `docs/PROGRESS.md`
- 남은 일: 회고 작성, GitHub 공개와 제출.

## 22. 회고 반영

- 상태: 완료 · 2026-12-28 19:23 ~ 19:23
- 요청: 회고 초안을 그대로 REPORT.md에 넣는다.
- 할 일: 회고를 표시 줄 사이에 넣고 보고서를 다시 만들어 유지되는지 확인
- 한 일: Claude가 작업 기록으로 초안을 쓰고 사용자가 그대로 넣도록 승인한 회고를 REPORT.md에 넣었다.
- 결과: 보고서를 다시 만들어도 회고가 유지된다. 평가 기준 점검표에서 GitHub 저장소(미확인)를 뺀 모든 조건이 충족이다.
- 변경 파일: `REPORT.md`, `docs/HISTORY.md`, `docs/PROGRESS.md`
- 남은 일: GitHub 공개와 제출.

## 23. Git 저장소 만들기

- 상태: 완료 · 2026-12-28 19:23 ~ 19:24
- 요청: 저장소를 만든다.
- 할 일: 이 컴퓨터 안에 Git 저장소를 만들고, 올라갈 파일을 검사한 뒤 첫 커밋
- 한 일: `main` 브랜치로 저장소를 만들고 파일 216개를 검사한 뒤 첫 커밋을 했다. GitHub에는 올리지 않았다.
- 결과: `.env`, 교안 PDF, 백업, 가상환경은 빠졌다. 키 값, 개인 경로, 이메일은 찾지 못했다.
- 변경 파일: `.git/`, `docs/HISTORY.md`, `docs/PROGRESS.md`
- 남은 일: GitHub 저장소 이름과 공개 여부를 정해 올리고, 사용자가 주소를 제출한다.

## 24. GitHub 공개

- 상태: 완료 · 2026-12-28 19:25 ~ 19:26
- 요청: 공개 저장소로 올린다.
- 할 일: `woochoi/cinegraph-agent` 공개 저장소를 만들어 올리고, 로그인 없이 열리는지와 그림이 보이는지 확인
- 한 일: 공개 저장소 https://github.com/woochoi/cinegraph-agent 를 만들어 올렸다. 로그인 정보 없이 복제하고 GitHub 화면에서 보고서를 확인했다.
- 결과: 파일 216개가 복제됐다. 보고서의 그림 3개, 표, 흐름도, 회고가 보인다.
- 문제와 해결: 어두운 화면에서 흐름도 글자가 바탕과 비슷해 읽기 어려웠다. 글자색을 어둡게 고정했다. README에 복제 명령을 더하고 점검표에 공개 확인 결과를 넣어 다시 올렸다.
- 변경 파일: `cinegraph/agent/service.py`, `cinegraph/evaluation/report.py`, `output/publish-check.json`, `README.md`, `REPORT.md`, `docs/`
- 남은 일: 사용자가 과제 페이지에 주소를 제출한다.

## 25. README에 RAG 타입 정리 추가

- 상태: 완료 · 2026-12-28 19:37 ~ 19:40
- 요청: RAG 타입 종합표와 버전별 표를 질문과 예문을 넣어 README에 추가한다.
- 할 일: 예문을 실제로 실행해 답변을 확인하고 README에 넣기
- 한 일: README에 질문별 예문, RAG 타입 종합표, 버전별 발전 과정을 넣었다. 질문별 예문은 V9로 실행한 답변이고, 버전 비교는 저장된 검색 결과와 대조했다.
- 결과: 예문 9개의 답변을 모두 확인했다. 표의 칸 수와 README 링크에 문제가 없다. 유료 호출은 0회다.
- 변경 파일: `README.md`, `output/runs/v9.jsonl`, `docs/HISTORY.md`
- 남은 일: 커밋하고 GitHub에 올리기(사용자 확인 후).

## 26. README 변경을 GitHub에 올리기

- 상태: 완료 · 2026-12-28 19:41 ~ 19:41
- 요청: 커밋하고 올린다.
- 할 일: 비밀 정보 검사 후 커밋하고 올리기
- 한 일: 25번에서 바꾼 README와 실행 기록을 검사하고 커밋해 올렸다. 이 항목도 같은 커밋에 넣으려고 올리기 직전에 적었다.
- 결과: 올라간 커밋은 git 기록에서 확인한다.
- 변경 파일: `docs/HISTORY.md`
- 남은 일: 사용자가 과제 페이지에 주소를 제출한다.

## 27. REPORT.md에 RAG 방식 표 추가

- 상태: 완료 · 2026-12-28 19:43 ~ 19:44
- 요청: REPORT.md에도 RAG 방식 표를 넣는다.
- 할 일: 보고서 생성 코드가 README의 표를 가져오게 하고 다시 만들기
- 한 일: 보고서 4장에 "사용한 RAG 방식"을 더했다. 표 세 개는 README에서 가져오므로 README만 고치고 `report`를 실행하면 두 문서가 같아진다.
- 결과: 보고서의 기존 내용과 회고는 바뀌지 않았다. 새 테스트 2개를 먼저 실패로 확인한 뒤 통과시켰다.
- 변경 파일: `cinegraph/evaluation/report.py`, `tests/test_v12.py`, `REPORT.md`, `docs/HISTORY.md`
- 남은 일: 커밋하고 GitHub에 올리기(사용자 확인 후).

## 28. REPORT.md 변경을 GitHub에 올리기

- 상태: 완료 · 2026-12-28 19:44 ~ 19:44
- 요청: 커밋하고 올린다.
- 할 일: 비밀 정보 검사 후 커밋하고 올리기
- 한 일: 27번에서 바꾼 보고서, 생성 코드, 테스트를 검사하고 커밋해 올렸다. 이 항목도 같은 커밋에 넣으려고 올리기 직전에 적었다.
- 결과: 올라간 커밋은 git 기록에서 확인한다.
- 변경 파일: `docs/HISTORY.md`
- 남은 일: 사용자가 과제 페이지에 주소를 제출한다.

## 29. diagram-design 스킬 전역 설치

- 상태: 완료 · 2026-12-28 19:51 ~ 19:51
- 요청: https://github.com/cathrynlavery/diagram-design 를 전역으로 설치한다.
- 할 일: 임시 폴더에 받아 내용을 살펴본 뒤 설치하고 확인
- 한 일: 저장소를 임시 폴더에 받아 스크립트와 지침을 살펴본 뒤, Claude Code 플러그인으로 전역(user) 설치했다.
- 결과: 2.6.286 버전이 켜져 있다. 설치된 스킬은 살펴본 내용과 같고, 예제 하나가 자체 점검을 통과했다. PNG와 PDF로 내보내려면 Playwright가 더 필요하다(설치하지 않음).
- 변경 파일: `docs/HISTORY.md` (프로젝트의 다른 파일은 그대로)
- 남은 일: 없음.

## 30. REPORT.md 4장 흐름도 다시 그리기

- 상태: 완료 · 2026-12-28 19:55 ~ 20:06
- 요청: diagram-design 스킬로 4장 에이전트 구조에 가장 알맞은 그림 종류를 골라 고친다.
- 할 일: 실제 흐름을 코드로 확인하고, 그림 종류를 정해 그린 뒤 보고서 생성 코드에 반영
- 한 일: 판단에 따라 길이 갈리는 과정이라 Flowchart를 골라 노드 9개, 선 9개로 다시 그렸다. 사용자가 비교하도록 기본 디자인과 graphite 디자인을 모두 만들고, 보고서에는 우선 기본 디자인을 넣었다. 코드에서 뽑은 원래 그림은 `docs/AGENT.md`에 있다.
- 결과: 스킬의 점검 두 가지를 통과했고 렌더링한 그림을 눈으로 확인했다. 그림과 설명에 코드의 노드 이름이 모두 있는지 보는 테스트를 더했다. 전체 테스트 254개 통과.
- 변경 파일: `docs/diagrams/`, `cinegraph/evaluation/report.py`, `tests/test_v12.py`, `REPORT.md`, `docs/HISTORY.md`
- 남은 일: 사용자가 디자인을 고른 뒤 커밋하고 GitHub에 올리기.

## 31. 흐름도 디자인 확정과 GitHub에 올리기

- 상태: 완료 · 2026-12-28 20:47 ~ 20:48
- 요청: 기본 디자인을 올리고 나머지는 삭제한다.
- 할 일: graphite 그림을 지우고, 비밀 정보 검사 후 커밋하고 올리기
- 한 일: `docs/diagrams/`에서 graphite의 HTML과 PNG를 지웠다. 29번과 30번의 변경을 함께 커밋해 올렸다. 이 항목도 같은 커밋에 넣으려고 올리기 직전에 적었다.
- 결과: 올라간 커밋은 git 기록에서 확인한다.
- 변경 파일: `docs/diagrams/`, `docs/HISTORY.md`
- 남은 일: 사용자가 과제 페이지에 주소를 제출한다.

## 32. README에 흐름도 추가

- 상태: 완료 · 2026-12-28 20:48 ~ 20:49
- 요청: README.md에도 흐름도를 넣는다.
- 할 일: "사용한 RAG 방식" 첫머리에 보고서와 같은 그림을 넣기
- 한 일: "질문을 처리하는 과정" 절을 만들어 `docs/diagrams/agent-flow.png`와 설명을 넣었다.
- 결과: 링크 점검과 전체 테스트를 통과했고 보고서 내용은 그대로다.
- 변경 파일: `README.md`, `docs/HISTORY.md`
- 남은 일: 커밋하고 GitHub에 올리기(사용자 확인 후).

## 33. README 흐름도를 GitHub에 올리기

- 상태: 완료 · 2026-12-28 20:49 ~ 20:49
- 요청: 커밋하고 올린다.
- 할 일: 비밀 정보 검사 후 커밋하고 올리기
- 한 일: 32번에서 바꾼 README를 검사하고 커밋해 올렸다. 이 항목도 같은 커밋에 넣으려고 올리기 직전에 적었다.
- 결과: 올라간 커밋은 git 기록에서 확인한다.
- 변경 파일: `docs/HISTORY.md`
- 남은 일: 사용자가 과제 페이지에 주소를 제출한다.
