# Paper 2 — an end-to-end hydraulic circuit designer

Give it a machine described in prose. It returns a hydraulic circuit: a component
plan, a netlist, catalog part selections with the arithmetic behind them, a
solved simulation of every operating phase, and a verdict against the acceptance
criteria it extracted from the prose in the first place.

The design work is split deliberately. Language models do the things that are
judgment — reading a requirement, choosing an architecture, framing which phases
must be proven. Everything that is arithmetic or physics is done by deterministic
code, and every artifact an agent produces is checked by a gate before the next
agent sees it. No agent is ever asked to compute a pressure, a flow or a time.

```bash
python -m pytest -q                        # 229 tests + 188 subtests
python run_design.py --deterministic all   # physics only, no API key needed
python run_design.py --query "..."         # design a machine from a description
python run_design.py --benchmark all       # the 22 benchmark problems (~2 h, live API)
python scripts/replay_run.py <run-dir>     # re-judge a saved run offline, free
```

---

## How a design is produced

| Stage | Who | Output |
|---|---|---|
| Requirements | agent + `requirements_lint.py` | functions, motions, safety needs, acceptance criteria |
| **Feasibility triage** | `hydraulic_engine/feasibility.py` | design pressure, catalog ceiling, per-axis bore and flow |
| Research | agent | circuit patterns, component-class evidence, standards |
| Component plan | agent + `pipeline_validation.py` | what parts the circuit needs and why |
| Topology | agent + structural checks on the compiled graph | the netlist |
| Sizing plan | agent + `gate_preflight.autofix_sizing_plan` | operating cases and judgment inputs |
| Sizing | `sizing_engine.py` | catalog selections, achieved values, metrics |
| Simulation plan | agent + contract checks | the phases and scenarios to prove |
| Simulation | `solver_model.py` + `hydraulic_engine/` | solved pressures, flows, speeds, times, safety scenarios |
| Verdict | `hydraulic_engine/criteria.py` | every acceptance criterion, passed or not, with the metric it bound to |

The physics is a complementarity formulation of the flow network
(`hydraulic_engine/network.py` compiles it, `steady.py` solves it), so relief
valves, check valves, counterbalance cartridges and metering valves each switch
between their own regimes as part of the solve rather than being decided in
advance.

---

## Implementation status

### Working

- **Requirements extraction and linting**, with clarification rounds bounded.
- **Feasibility triage** — design pressure is derived from the requirements and
  the catalog before any component is placed, along with the highest pressure the
  catalog can serve and the flow one work line can carry. When no pressure serves
  every axis, the machine is reported infeasible *with the architecture it would
  need* (regeneration, prefill, hi/lo pumps, accumulator, split stages).
- **Structural validation on the compiled graph**, not on the document: an
  actuator short-circuit and a dump-port-in-series are caught as flow-path facts.
- **Catalog selection**, including **N units in parallel** when a flow demand
  exceeds the largest single part. Pressure shortfalls still block, because
  parallel valves do not raise a pressure rating.
- **Steady-state physics** for every phase, with per-phase diagnostics.
- **Safety scenarios** — power-loss hold drift, hose-burst retention, emergency
  stop, decompression, accumulator discharge.
- **Acceptance criteria** bound by quantity kind, scope and role, across
  bridged dimensions (mass ↔ force) and dimensionless targets (boolean, %, deg).
- **Bounded agent authority** — a semantic reviewer that rejects a design every
  deterministic gate has cleared is overruled after two rounds, at topology and
  at sizing, with its objections recorded.

### Verified

229 tests and 188 subtests pass. `scripts/replay_run.py` re-runs every
deterministic layer against a saved run's artifacts, which is how engine changes
are judged without spending an API budget.

Against the artifacts of `runs/20260804-003954` (the run that scored 1/22 live),
**18 of 22 problems now pass every deterministic gate**. See `progress.md` for
what each fix was and the evidence behind it.

### Not done

- **Live confirmation.** The 18/22 figure is an offline replay of one run's
  artifacts. A live `--benchmark all` run has not been made since the fixes.
  Some problems will move to a *later* failure rather than validating, because
  clearing one gate exposes the next.
- **b11** — 7 simulation phases still do not converge (deep-drawing press,
  multi-actuator with a prefill path).
- **b12** — a two-cylinder synchronised lift whose flow divider leaves both
  cylinders at ~0 m/s and 72 mm of synchronisation drift against a 5 mm
  tolerance. A genuine circuit problem, not a scoring one.
- **b14** — the topology builder keeps shorting a logic valve in the
  regenerative circuit, across 7 rebuild rounds. An agent-quality problem.
- **b20** — needs a 5,000 mm stroke; no catalog cylinder that can also make the
  force offers more than 3,000 mm. The feasibility triage now says so up front,
  which is the right answer, but it is still a blocked design.
- The validation-layer consolidation (`ARCHITECTURE_REVIEW.md` Stage 3): one
  rule registry in place of the six places a rule is currently written.
- Requirements-derived coverage modes (Stage 5), so the benchmark coverage gate
  also runs on non-benchmark prompts.

---

## Layout

| Path | What it is |
|---|---|
| `hydraulic_engine/` | the physics: network compilation, steady solve, transients, safety, criteria, units, feasibility |
| `sizing_engine.py` | operating-case sizing and catalog selection |
| `solver_model.py` | drives the engine over a simulation plan |
| `component_catalog.py`, `catalog_extensions.py` | the parts |
| `graph.py` | the LangGraph pipeline: nodes, routing, retry budgets |
| `pipeline_validation.py`, `gate_preflight.py`, `design_rules.py` | the gates, their auto-repairs and the rule text agents are coached with |
| `prompts.py`, `schema.py` | what each agent is asked for and the shape of its answer |
| `run_design.py` | the CLI |
| `scripts/replay_run.py` | offline re-judgement of a saved run |
| `tests/` | 229 tests, most anchored to a failure a real run produced |
| `runs/` | saved artifacts, one directory per run |

`hydraulic_engine/benchmarks.py` holds the 22 benchmark profiles and is
deliberately frozen: generalisation to arbitrary prompts must be additive.

## Records

- **`README.md`** (this file) — what exists and what does not.
- **`progress.md`** — the reasoning: decisions, evidence, things tried and
  rejected, open questions.
- `ARCHITECTURE_REVIEW.md` — the 2026-07-31 review that set the current plan.
- `CHANGES_*.md`, `SOLVER_ARCHITECTURE.md`, `IMPROVEMENTS.md` — earlier rounds.
