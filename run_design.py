"""Run the hydraulic design pipeline from the terminal, and watch it work.

The pipeline is a chain of language-model agents wrapped in deterministic gates.
When it fails, the useful question is never "what is the final JSON" but "what
was this agent asked, and what did it answer".  This runner prints exactly that
as the run happens, then writes every stage to disk.

    python run_design.py --benchmark 6
    python run_design.py --benchmark all
    python run_design.py --benchmark 4,9,14 --out runs/experiment-1
    python run_design.py --query "design a ..." --interactive
    python run_design.py --benchmark 9 -vv --no-research
    python run_design.py --deterministic all        # physics only, no API key needed
"""
from __future__ import annotations

import argparse
import json
import time
import traceback
from pathlib import Path
from typing import Any

import benchmarks_text
import observability as obs

ARTIFACT_STAGES = [
    ("01_requirements", "requirements"),
    ("02_research", "research_synthesis"),
    ("03_design_brief", "design_brief"),
    ("04_component_plan", "component_plan"),
    ("05_topology", "topology"),
    ("06_topology_validation", "topology_validation"),
    ("07_sizing_plan", "sizing_plan"),
    ("08_sizing", "sizing"),
    ("09_sizing_validation", "sizing_validation"),
    ("10_simulation_plan", "simulation_plan"),
    ("11_simulation", "simulation"),
    ("12_simulation_validation", "simulation_validation"),
]


def _plain(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(x) for x in obj]
    return obj


# --------------------------------------------------------------------------- #
# clarification handling                                                       #
# --------------------------------------------------------------------------- #
def answer_interactively(tracer, questions: list[dict]) -> list[str]:
    answers = []
    for question in questions:
        tracer.write()
        tracer.write(tracer.c.paint(f"  [{question.get('id')}] {question.get('question')}", "yellow", "bold"))
        if question.get("why_it_matters"):
            tracer.note(f"why it matters: {question['why_it_matters']}", indent=4)
        answers.append(f"{question.get('id')}: {input('  > ')}")
    return answers


def answer_from_assumptions(tracer, questions: list[dict]) -> list[str]:
    """Stand in for the customer with documented engineering defaults.

    A 22-problem batch cannot stop for a human at every critic question, but
    silently skipping the questions would let the design proceed on unstated
    values.  An explicit assumption, printed and recorded, is the honest middle.
    """
    from langchain_core.messages import HumanMessage, SystemMessage

    from graph import agent
    from prompts import ASSUMPTION_PROMPT

    payload = "Blocking questions:\n" + json.dumps(questions, indent=2, default=str)
    try:
        response = agent("assumptions").invoke(
            [SystemMessage(ASSUMPTION_PROMPT), HumanMessage(payload)]
        )
        content = getattr(response, "content", response)
        text = content if isinstance(content, str) else str(content)
        lines = [line.strip(" -*\t") for line in text.splitlines() if line.strip()]
        answers = [line for line in lines if line]
    except Exception as exc:
        tracer.warn(f"assumption agent unavailable ({type(exc).__name__}); using generic defaults")
        answers = []

    if len(answers) < len(questions):
        answers += [
            f"{q.get('id')}: not stated; adopt the conservative standard-practice value and record "
            f"it as an assumption."
            for q in questions[len(answers):]
        ]
    answers = answers[: len(questions)]

    tracer.write("  " + tracer.c.paint("clarifications answered from engineering assumptions:", "yellow"))
    for question, answer in zip(questions, answers):
        tracer.write("    " + tracer.c.paint(f"Q [{question.get('id')}] {question.get('question')}", "grey"))
        tracer.write("    " + tracer.c.paint(f"A {answer}", "cyan"))
    return answers


# --------------------------------------------------------------------------- #
# one problem, end to end                                                      #
# --------------------------------------------------------------------------- #
def run_one(query: str, *, label: str, benchmark_id: int | None, out_dir: Path | None,
            args: argparse.Namespace) -> dict:
    from langgraph.types import Command

    from graph import build_graph

    tracer = obs.configure(
        verbosity=args.verbosity,
        colour=not args.plain,
        log_path=(out_dir / "transcript.log") if out_dir else None,
        width=args.width,
    )
    obs.reset_transcript()
    tracer.banner(f"DESIGN RUN: {label}", query)

    graph = build_graph()
    thread = {"configurable": {"thread_id": f"{label}-{int(time.time())}"}}
    payload = {
        "user_query": query,
        "clarification_answers": [],
        "round": 0,
        "max_rounds": args.max_clarification_rounds,
        # The one line that arms the benchmark coverage gate.  It was declared in
        # the state and honoured by `finalize_node`, but no caller ever set it.
        "benchmark_problem_id": benchmark_id,
        "max_research_tasks": 1 if args.no_research else args.research_tasks,
        "skip_research": bool(args.no_research),
        "research_distillation": args.research_distillation,
        "semantic_reviews_skipped": 0,
        "inner_retries": 0,
        "topology_round": 0,
        "component_plan_round": 0,
        "sizing_round": 0,
        "simulation_round": 0,
    }
    for name, value in (("component_plan", args.max_plan_rounds), ("topology", args.max_topology_rounds),
                        ("sizing", args.max_sizing_rounds), ("simulation", args.max_simulation_rounds)):
        if value is not None:
            payload[f"max_{name}_rounds"] = value

    started = time.perf_counter()
    error = None
    error_detail = None
    try:
        state = graph.invoke(payload, thread)
        snapshot = graph.get_state(thread)
        guard = 0
        while snapshot.next and guard < args.max_clarification_rounds + 2:
            guard += 1
            pending = snapshot.tasks[0].interrupts[0].value if snapshot.tasks else None
            questions = (pending or {}).get("questions", [])
            if not questions:
                break
            with tracer.node("clarification", kind="io"):
                answers = (answer_interactively(tracer, questions) if args.interactive
                           else answer_from_assumptions(tracer, questions))
            state = graph.invoke(Command(resume=answers), thread)
            snapshot = graph.get_state(thread)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        # The traceback is the only thing that says WHERE a crash happened, and a
        # batch run is exactly when nobody is watching the terminal.  Keeping it
        # for the terminal alone meant `error.txt` recorded "'str' object has no
        # attribute 'get'" with no file, no line and no node -- a message that
        # cannot be acted on.  It is always captured now; the terminal still only
        # shows it at -vv.
        error_detail = traceback.format_exc()
        tracer.bad(f"run failed: {error}")
        if args.verbosity >= obs.VERBOSITY_FULL:
            tracer.note(error_detail)
        state = {}

    seconds = time.perf_counter() - started
    if state:
        obs.render_final(tracer, state)
    tracer.write(tracer.c.paint(
        f"  {label} finished in {seconds:.0f}s   "
        f"{tracer.stats['llm_calls']} agent calls, {tracer.stats['llm_seconds']:.0f}s in the model",
        "grey",
    ))

    if out_dir:
        write_artifacts(out_dir, state, error, error_detail)
        tracer.write(tracer.c.paint(f"  artifacts: {out_dir}", "grey"))
    tracer.close()
    return {"id": benchmark_id, "name": label, "query": query, "state": _plain(state),
            "seconds": seconds, "error": error}


def write_artifacts(out_dir: Path, state: dict, error: str | None,
                    error_detail: str | None = None) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for filename, key in ARTIFACT_STAGES:
        value = state.get(key)
        if value is None:
            continue
        (out_dir / f"{filename}.json").write_text(
            json.dumps(_plain(value), indent=2, default=str), encoding="utf-8"
        )
    (out_dir / "state.json").write_text(
        json.dumps(_plain(state), indent=2, default=str), encoding="utf-8"
    )
    # The exact prompt and answer of every agent call, which is what a failure
    # investigation actually needs.
    (out_dir / "agent_calls.json").write_text(
        json.dumps(obs.transcript(), indent=2, default=str), encoding="utf-8"
    )
    if error:
        (out_dir / "error.txt").write_text(
            error_detail or error, encoding="utf-8"
        )
    try:
        from chat_backend.result_formatter import format_design_result

        report = format_design_result(state)
        (out_dir / "report.md").write_text(report.report_markdown or "", encoding="utf-8")
    except Exception as exc:  # the report is a convenience, never a blocker
        (out_dir / "report_error.txt").write_text(f"{type(exc).__name__}: {exc}", encoding="utf-8")


# --------------------------------------------------------------------------- #
# deterministic mode                                                           #
# --------------------------------------------------------------------------- #
def run_deterministic(selection: str, args: argparse.Namespace) -> int:
    """Physics only, from the hand-built fixtures. No API key, no model calls."""
    from scripts import bench_harness

    bench_harness.PRINT = False   # the CLI renders these artifacts itself
    tracer = obs.configure(verbosity=args.verbosity, colour=not args.plain, width=args.width)
    tracer.banner("DETERMINISTIC CORE", "hand-built fixtures through sizing, solving and acceptance")
    available = bench_harness.FIXTURES
    wanted = (list(available) if selection.strip().lower() in {"all", "*"}
              else [int(x) for x in selection.replace(" ", "").split(",")])
    missing = [n for n in wanted if n not in available]
    if missing:
        tracer.bad(f"no deterministic fixture for problem(s) {missing}; available: {sorted(available)}")
    failures = 0
    for number in wanted:
        if number not in available:
            continue
        with tracer.node(f"benchmark {number}: {benchmarks_text.title(number)}", kind="engine"):
            result = available[number]()
            obs.render_sizing(tracer, result["sizing"])
            obs.render_simulation(tracer, result["simulation"])
            obs.render_acceptance(tracer, result["acceptance"])
            if result["simulation"].get("status") == "failed":
                failures += 1
    tracer.write()
    tracer.write(tracer.c.paint(
        f"  {len(wanted) - failures}/{len(wanted)} fixtures solved without a safety or physics failure",
        "green" if not failures else "yellow", "bold"))
    tracer.close()
    return 0 if not failures else 1


# --------------------------------------------------------------------------- #
# scoreboard                                                                   #
# --------------------------------------------------------------------------- #
def write_summary(out_root: Path, results: list[dict]) -> None:
    out_root.mkdir(parents=True, exist_ok=True)
    rows = []
    for result in results:
        state = result.get("state") or {}
        rows.append({
            "id": result.get("id"),
            "name": result.get("name"),
            "pipeline_status": state.get("pipeline_status") or ("error" if result.get("error") else None),
            "ready": bool(state.get("ready")),
            "release_ready": bool(state.get("release_ready")),
            "requirements_ready": bool(state.get("requirements_ready")),
            "topology_ready": bool(state.get("topology_ready")),
            "sizing_ready": bool(state.get("sizing_ready")),
            "simulation_ready": bool(state.get("simulation_ready")),
            "blocking_stage": state.get("blocking_stage"),
            "blocking_reasons": state.get("blocking_reasons", []),
            "blocking_repairs": state.get("blocking_repairs", []),
            "execution_stats": state.get("execution_stats", {}),
            "seconds": round(result.get("seconds", 0.0), 1),
            "error": result.get("error"),
        })
    (out_root / "summary.json").write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")

    passed = sum(1 for r in rows if r["ready"])
    lines = [
        f"# Benchmark run summary", "",
        f"**{passed}/{len(rows)} problems reached a validated design.**", "",
        "| # | problem | req | topo | size | sim | status | time | builds |",
        "|---|---------|-----|------|------|-----|--------|------|--------|",
    ]
    mark = {True: "ok", False: "--"}
    for row in rows:
        stats = row["execution_stats"] or {}
        lines.append(
            f"| {row['id']} | {row['name']} | {mark[row['requirements_ready']]} | "
            f"{mark[row['topology_ready']]} | {mark[row['sizing_ready']]} | "
            f"{mark[row['simulation_ready']]} | {row['pipeline_status']} | {row['seconds']:.0f}s | "
            f"{stats.get('topology_build_attempts', '-')} |"
        )
    blocked = [r for r in rows if not r["ready"]]
    if blocked:
        lines += ["", "## Blocked problems", ""]
        for row in blocked:
            lines.append(f"### {row['id']} - {row['name']} ({row['pipeline_status']})")
            for reason in (row["blocking_reasons"] or [row["error"] or "unknown"])[:8]:
                lines.append(f"- {reason}")
            for repair in (row["blocking_repairs"] or [])[:8]:
                lines.append(f"  - fix: {repair}")
            lines.append("")
    (out_root / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- #
# entry point                                                                  #
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_design.py", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--benchmark", metavar="SEL",
                        help="benchmark problem(s): 'all', '6', '4,9,14' or '1-5'")
    source.add_argument("--query", metavar="TEXT", help="a free-text machine description")
    source.add_argument("--deterministic", metavar="SEL",
                        help="run the hand-built physics fixtures only; no model calls")

    parser.add_argument("-v", "--verbose", dest="verbosity", action="count", default=1,
                        help="-v prints node I/O summaries (default), -vv dumps full prompts and JSON")
    parser.add_argument("-q", "--quiet", dest="quiet", action="store_true",
                        help="stage headings and the final result only")
    parser.add_argument("--plain", action="store_true", help="disable colour")
    parser.add_argument("--width", type=int, default=100, help="terminal width to format for")
    parser.add_argument("--out", metavar="DIR", default=None,
                        help="artifact directory (default: runs/<timestamp>)")
    parser.add_argument("--no-artifacts", action="store_true", help="do not write any files")
    parser.add_argument("--interactive", action="store_true",
                        help="answer the critic's blocking questions yourself instead of assuming")
    parser.add_argument("--no-research", action="store_true",
                        help="skip the web-research fan-out (faster, fewer external calls)")
    parser.add_argument("--research-tasks", type=int, default=6)
    parser.add_argument("--research-distillation", action="store_true")
    parser.add_argument("--max-clarification-rounds", type=int, default=3)
    parser.add_argument("--max-plan-rounds", type=int, default=None)
    parser.add_argument("--max-topology-rounds", type=int, default=None)
    parser.add_argument("--max-sizing-rounds", type=int, default=None)
    parser.add_argument("--max-simulation-rounds", type=int, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.quiet:
        args.verbosity = obs.VERBOSITY_QUIET
    args.verbosity = min(args.verbosity, obs.VERBOSITY_FULL)

    if args.deterministic:
        return run_deterministic(args.deterministic, args)

    out_root: Path | None = None
    if not args.no_artifacts:
        out_root = Path(args.out) if args.out else Path("runs") / time.strftime("%Y%m%d-%H%M%S")

    if args.query:
        result = run_one(args.query, label="query", benchmark_id=None,
                         out_dir=(out_root / "query") if out_root else None, args=args)
        return 0 if (result.get("state") or {}).get("ready") else 1

    numbers = benchmarks_text.parse_selection(args.benchmark)
    results = []
    for number in numbers:
        results.append(run_one(
            benchmarks_text.problem(number),
            label=f"b{number:02d} {benchmarks_text.title(number)}",
            benchmark_id=number,
            out_dir=(out_root / f"b{number:02d}") if out_root else None,
            args=args,
        ))

    tracer = obs.configure(verbosity=max(args.verbosity, obs.VERBOSITY_NORMAL),
                           colour=not args.plain, width=args.width)
    obs.render_scoreboard(tracer, results)
    if out_root:
        write_summary(out_root, results)
        tracer.write(tracer.c.paint(f"\n  summary: {out_root / 'summary.md'}", "grey"))
    tracer.close()
    return 0 if all((r.get("state") or {}).get("ready") for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
