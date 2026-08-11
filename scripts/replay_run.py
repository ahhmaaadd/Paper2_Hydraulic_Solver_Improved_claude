"""Replay a saved benchmark run through the current deterministic engine.

    python scripts/replay_run.py [RUN_DIRECTORY_NAME]

Every stage below the language model -- the sizing-plan autofix, the sizing
engine, the acceptance checks, the simulation-plan contract and the physics
solver -- is re-run against the artifacts a previous live run recorded, and the
surviving failures are printed per problem.  No API calls, no cost, seconds
rather than hours.

This is how a change to the deterministic layers is judged before a live run is
spent on it.  What it CANNOT show is any effect that depends on an agent
reacting differently: the saved sizing plan is replayed as written, so a change
that only improves the advice given to an agent looks like no change at all
here.  Those have to be confirmed by a live `--benchmark` run.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gate_preflight import autofix_sizing_plan  # noqa: E402
from pipeline_validation import simulation_plan_contract_check  # noqa: E402
from sizing_engine import check_acceptance, run_sizing  # noqa: E402
from solver_model import run_simulation  # noqa: E402


def main(run_name: str) -> int:
    run_dir = ROOT / "runs" / run_name
    if not run_dir.is_dir():
        print(f"no such run: {run_dir}")
        return 1
    print(f"replaying {run_dir.name} through the current engine\n")
    print(f"{'':4} {'sel':>4} {'ac':>4} {'plan':>4} {'sim':>4}  detail")
    clean = total = 0
    for path in sorted(run_dir.glob("b*/state.json")):
        problem = path.parent.name
        state = json.loads(path.read_text(encoding="utf-8"))
        if not (state.get("topology") and state.get("sizing_plan")):
            print(f"{problem:4} {'-':>4} {'-':>4} {'-':>4} {'-':>4}  (no saved topology or sizing plan)")
            continue
        total += 1
        plan = json.loads(json.dumps(state["sizing_plan"]))
        autofix_sizing_plan(state["topology"], plan, state["requirements"])
        sizing = run_sizing(state["topology"], plan, state["requirements"])
        selection = [c["component_id"] for c in sizing["components"] if not c.get("ok")]
        acceptance = [
            f"{c['criterion_id']}({c.get('achieved')})"
            for c in check_acceptance(state["requirements"], sizing)
            if c["status"] in ("fail", "error")
        ]
        plan_errors, phases, detail = "-", "-", ""
        if state.get("simulation_plan"):
            plan_errors = len(simulation_plan_contract_check(
                state["topology"], plan, state["simulation_plan"], state["requirements"]))
            try:
                result = run_simulation(
                    state["topology"], sizing, state["simulation_plan"], state["requirements"])
                bad = [f"{p.get('name')}={p.get('status')}"
                       for p in result["phases"] if p.get("status") != "converged"]
                phases, detail = len(bad), "; ".join(bad[:2])
            except Exception as exc:                      # a crash is a result too
                phases, detail = "ERR", f"{type(exc).__name__}: {exc}"
        if not selection and not acceptance and plan_errors in ("-", 0) and phases in ("-", 0):
            clean += 1
        head = ", ".join(selection[:2]) + " | " if selection else ""
        head += ", ".join(acceptance[:2]) + " | " if acceptance else ""
        print(f"{problem:4} {len(selection):>4} {len(acceptance):>4} {str(plan_errors):>4} "
              f"{str(phases):>4}  {head}{detail[:60]}")
    print(f"\n{clean}/{total} clean through every deterministic gate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "20260804-003954"))
