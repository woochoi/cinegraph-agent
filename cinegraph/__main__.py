"""python -m cinegraph <명령>"""
import argparse


def main():
    parser = argparse.ArgumentParser(prog="cinegraph")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="환경, 데이터, 모델, API 키 유무 확인")
    commands.add_parser("collect", help="위키백과 원문 60건 수집")
    commands.add_parser("report", help="저장된 결과와 사람 판정으로 REPORT.md 갱신")
    commands.add_parser("audit", help="데이터 감사 결과를 docs/DATA.md에 기록")
    extract = commands.add_parser("extract", help="전체 문서 추출. --docs를 주면 그 문서만 시험 추출")
    extract.add_argument("--docs", nargs="+", help="시험할 문서 제목")
    extract.add_argument("--models", nargs="+", required=True, help="전체 추출은 하나만 지정")
    for name, text in (("index", "문서 색인 생성"), ("ask", "질문에 답하기"), ("evaluate", "평가 문항으로 측정")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--version", choices=["v1", "v2", "v3", "v4"] + ([] if name == "index" else ["v5", "v6", "v7", "v8", "v9"]), default=None if name == "evaluate" else "v1",
                             **({"nargs": "+"} if name == "evaluate" else {}))
        if name == "ask":
            command.add_argument("question", nargs="+", help="여러 개를 주면 이어지는 대화로 처리(V4)")
            command.add_argument("--rewrite", action="store_true", help="V4: 이전 대화로 질문을 고친다")
            command.add_argument("--rerank", action="store_true", help="V4: 리랭커로 순서를 다시 매긴다")
        if name == "evaluate":
            command.add_argument("--suite", choices=["retrieval", "agent", "schema", "service"],
                                 help="retrieval: V1~V4 검색 비교, agent: V5~V9 유형별 비교, schema: 8문항을 G0와 G1에서 문서 검색 없이 비교, service: 문서 검색까지 쓴 결과")
    graph = commands.add_parser("graph", help="영화 그래프 만들기")
    graph.add_argument("action", choices=["build", "draw"], help="draw: before.html, after.html, graph-stats.csv 저장")
    graph.add_argument("--graph", choices=["g0", "g1"], default="g0")
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv()
    if args.command == "doctor":
        from cinegraph.doctor import run
        raise SystemExit(run())
    if args.command == "collect":
        from cinegraph.ingestion.collect import collect
        collect()
    if args.command == "report":
        from cinegraph.evaluation.report import write
        write()
    if args.command == "audit":
        from cinegraph.ingestion.audit import audit
        raise SystemExit(audit())
    if args.command == "index":
        from cinegraph.retrieval.search import build
        index = build(args.version)
        print(f"{'재사용' if index['reused'] else '생성'}: 청크 {len(index['chunks'])}개, "
              f"{index['dimension']}차원, 입력 {index['input_tokens']:,}토큰")
    if args.command == "ask":
        from cinegraph.retrieval.answer import ask, show
        if args.version in ("v7", "v8", "v9"):
            from cinegraph.agent.service import invoke, show as show_agent
            session = {}
            for question in args.question:
                record = invoke(question, session, version=args.version)
                show_agent(record)
                session = record["session"]
            return
        if args.version != "v4" and (args.rewrite or args.rerank or len(args.question) > 1):
            parser.error("--rewrite, --rerank와 여러 질문은 --version v4에서만 씁니다.")
        if args.version in ("v5", "v6"):
            from cinegraph.graph import answer as graph_answer
            graph_answer.show(graph_answer.ask(args.question[0], version=args.version))
            return
        state = {}
        for question in args.question:
            record = ask(question, version=args.version, rewrite=args.rewrite, rerank=args.rerank, state=state)
            show(record)
            state = record.get("next_state", {})
    if args.command == "evaluate" and args.suite:
        if args.version:
            parser.error("--suite와 --version은 함께 쓰지 않습니다.")
        from cinegraph.evaluation import harness, performance
        {"retrieval": performance.retrieval, "agent": performance.agent, "schema": harness.run, "service": harness.service}[args.suite]()
        return
    if args.command == "evaluate":
        from cinegraph.evaluation.retrieval import compare
        chosen = args.version or ["v1"]
        if "v4" in chosen:
            from cinegraph.evaluation.ablation import run
            run()
        if "v7" in chosen:
            from cinegraph.evaluation.router import evaluate as evaluate_router
            evaluate_router()
        for version in (v for v in chosen if v in ("v8", "v9")):
            from cinegraph.evaluation.agent import evaluate as evaluate_agent
            evaluate_agent(version)
            if version == "v8":
                from cinegraph.evaluation.agent import answerable
                answerable()
        for version in (v for v in chosen if v in ("v5", "v6")):
            from cinegraph.evaluation.graph import evaluate as evaluate_graph
            evaluate_graph(version=version)
        if rest := [v for v in chosen if v not in ("v4", "v5", "v6", "v7", "v8", "v9")]:
            compare(rest)
    if args.command == "graph" and args.action == "draw":
        from cinegraph.visualization.graph_view import save
        save()
        return
    if args.command == "graph":
        from cinegraph.graph.build import build as build_graph, show as show_graph
        show_graph(build_graph(args.graph))
    if args.command == "extract":
        from cinegraph.ingestion.extract import extract_all, trial
        if args.docs:
            trial(args.docs, args.models)
        elif len(args.models) == 1:
            extract_all(args.models[0])
        else:
            parser.error("전체 추출은 모델을 하나만 지정합니다.")


if __name__ == "__main__":
    main()
