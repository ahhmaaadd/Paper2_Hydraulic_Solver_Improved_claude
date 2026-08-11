# Paper 2 Hydraulic Design Engine

This update replaces the original ordered-path calculation with an operating-case sizing engine,
an explicit port/net compiler, a bounded nonlinear steady-state solver, transient safety checks,
and deterministic compliance evidence screening.

## What changed

| Area | New behavior |
|---|---|
| Units | Converts compatible quantities and rejects dimension mismatches. |
| Requirements | Acceptance criteria can bind to a phase, component, scenario, quantity kind, and aggregation. |
| Stage gates | Requirements, topology, sizing, and simulation are hard gates. An invalid upstream stage stops downstream execution and the root result cannot say `ready=true`. |
| Coverage | Every declared function must retain a function-scoped actuator, directional control, ledger entry, connected supply/return path, and required actuator-side holding hardware. |
| Sizing | Selects cylinders against every extend/retract case, uses one physical stroke per actuator, aggregates segmented motion correctly, uses actual pump speed, sizes line ID from velocity, separates working/maximum/relief pressure, and sizes accumulator peak-flow duty. |
| Network | Compiles component ports and connections into hydraulic pressure nets; signal and mechanical links remain outside the hydraulic continuity equations. |
| Steady solve | Solves node pressures, branch flows, and cylinder velocity together with bounded nonlinear least squares. |
| Valves | Supports state-dependent DCVs and nonlinear loss, relief, check, sequence, counterbalance, flow-control, priority, divider, decompression, and accumulator-safety elements. |
| Multi-axis | Checks aggregate simultaneous demand against pump capacity and evaluates synchronization tolerance against active/passive control evidence. |
| Held axes | `held_actuator_ids` represents concurrency such as injection motion while the clamp remains locked; the solver verifies the held actuator independently. |
| Transients/faults | Integrates accumulator discharge and checks power-loss drift, hose-burst retention, load-independent speed, and synchronization evidence. |
| Controls | Checks sequence ordering plus explicit sensor-to-controller-to-valve signal structure. |
| Results | Uses `pass`, `fail`, `not_evaluated`, `unsupported`, and `error`; an unknown metric can never pass. A failed phase makes cycle time unavailable. |
| Standards | Screens design evidence for ISO 4413, ISO 1219-2, and ISO 13849-1 while explicitly refusing to claim certification. |
| Cost/latency | Research is capped, deduplicated and cached; per-task LLM distillation is optional; planning uses a compact catalog envelope; deterministic failures skip semantic reviewer calls. |

## Governing model

For each hydraulic net, continuity is enforced as

\[
\sum_j Q_j = 0.
\]

For a double-acting cylinder,

\[
Q_A=A_A v,\qquad Q_B=-A_B v,
\]

and the phase force balance is

\[
s(P_A A_A-P_B A_B)-F_L=0,
\]

where `s` changes sign between extension and retraction. Loss elements use linear or quadratic
relations, such as \(\Delta p=KQ|Q|\). Relief, check, sequence, and counterbalance opening are
represented with complementarity conditions using the Fischer-Burmeister residual. The complete,
scaled residual vector is solved with SciPy's bounded trust-region least-squares method.

Accumulator discharge uses a polytropic gas law,

\[
pV^n=\text{constant},
\]

integrated over the requested high-flow interval with an implicit Radau integrator. Gauge inputs
are converted to absolute pressure for the gas calculation.

## Running it

Everything runs from the terminal and prints what each agent was asked and what
it answered:

```bash
python run_design.py --benchmark 6        # one problem, end to end
python run_design.py --benchmark all      # all 22, then a scoreboard
python run_design.py --benchmark 9 -vv    # full prompts and full JSON
python run_design.py --deterministic all  # physics only, no API key needed
```

See `run.txt` for every flag and where artifacts land.

## Module map

| Module | Responsibility |
|---|---|
| `run_design.py` | The terminal runner: problem selection, clarification handling, artifacts, scoreboard. |
| `observability/` | The tracer. `TracedAgent` captures each agent's exact prompt and parsed answer; renderers turn each artifact into a table. |
| `graph.py` | LangGraph wiring, retry budgets, routing and escalation. |
| `design_rules.py` | The per-agent contract card, rendered from the same constants the checks import. |
| `rule_extraction.py` | Parses every blocking error string out of `pipeline_validation.py` so the cards cannot drift from the checks. |
| `gate_preflight.py` | Runs the gates before the next agent call; deterministic auto-repairs; error → actionable repair. |
| `pipeline_validation.py` | The authority on whether the pipeline may advance. |
| `sizing_engine.py`, `solver_model.py`, `hydraulic_engine/` | The deterministic core. |
| `catalog_extensions.py` | Parts added so the large benchmark machines are physically sizable. |

## Core API

```python
from sizing_engine import run_sizing
from solver_model import run_simulation, verify_acceptance

sizing = run_sizing(topology, sizing_plan, requirements)
simulation = run_simulation(topology, sizing, simulation_plan, requirements)
checks = verify_acceptance(requirements, simulation)
```

`sizing_plan.actuator_strokes_mm` is the source of truth for physical end-to-end travel.
`sizing_plan.operating_cases` defines direction, load, phase segment, speed/time, regeneration,
and concurrency. `simulation_plan.phases` sets component states, held axes, and fault scenarios.
When a prompt is one of the attached benchmark problems, set `benchmark_problem_id` from 1 to 22
in the requirements/simulation plan to obtain the capability-and-analysis coverage gate.

## Benchmark-family coverage

All 22 attached problems have profiles in `hydraulic_engine/benchmarks.py`. They are grouped by
the analysis that must be present, rather than by a canned circuit answer.

| Problems | Required analysis families |
|---|---|
| 1–3 | Single-axis force, speed, cycle, holding, relief, duty |
| 4–5, 9–11, 14, 21 | Hybrid sequence, high/low or regenerative motion, stall/decompression/control logic |
| 6–7, 15 | Overrunning/load holding, loss of power, leakage, hose-failure behavior |
| 8, 21–22 | Ordered state machine and sensed safety interlocks |
| 12–13, 22 | Multi-cylinder synchronization, shared pump capacity, passive-divider error or closed-loop control |
| 16 | Accumulator peak flow, recharge duty, pressure window, stored-energy isolation |
| 17–20 | Concurrent mobile functions, priority/load-independent control, counterbalance and hose-burst behavior |

Profiles 13, 17, 19, and 20 deliberately return `clarification_required` until geometry/load
distribution, speed/power envelope, and application-standard inputs needed for responsible sizing
are supplied.

The analysis modes `transient` (problem 5), `emergency_stop` (21) and `leakage_transient` (15, 22)
had no producer anywhere in the engine, so those four problems failed their coverage gate however
good the design was. `hydraulic_engine/safety.py` now implements all three:

| Analysis | What it computes |
|---|---|
| `evaluate_leakage_transient` | Pressure decay of the trapped column, `dp/dt = -beta*Q_leak/V`, with accumulator make-up down to whichever is higher of the precharge or the pressure the holding force needs. Fails when the line falls below that pressure inside the required hold time. |
| `evaluate_decompression_transient` | Stored compression energy `E = V*dp^2/(2*beta)` and released volume `V*dp/beta`, metered through the decompression or logic element. Fails when the release is fast enough to shock the frame, or when no element meters it. |
| `evaluate_emergency_stop` | Sensed stop into a safety controller, de-energised spool centring on every directional valve, actuator-side holding on every axis, and the coasting distance at the fastest commanded motion. |

## Standards claim boundary

The compliance result is a **design-rule screening only; it is not certification or a declaration
of conformity**. The code checks evidence that can be obtained from the model: pressure limiting,
component ratings, actuator-side load retention, accumulator isolation/discharge, explicit ports,
filtration intent, and control architecture.

The official ISO pages identify ISO 4413:2010 and ISO 1219-2:2012 as current publications, and ISO
13849-1:2023 as the current Part 1 methodology:

- <https://www.iso.org/standard/44781.html>
- <https://www.iso.org/standard/51200.html>
- <https://www.iso.org/standard/73481.html>
- <https://www.iso.org/standard/68000.html> (ISO 20430:2020 for injection-moulding machines;
  confirmed current in 2025)

Before an engineering release, replace every `model_only` entry with a manufacturer part and add
its ratings, leakage/accuracy curves, environmental suitability, and failure data. ISO 13849
Performance Level needs the machine risk assessment and PLr, category, MTTFd, DCavg, CCF, PFHd,
software validation, and test evidence. The applicable machine type-C standard and jurisdiction
must also be identified for lifts, presses, forklifts, cranes, and mobile machinery.


## Deterministic guards added after benchmark and trace analysis

These behaviours were added because an end-to-end exercise of the 22 benchmark
families, plus a captured LangSmith run of problem 9, showed the pipeline could
fail or pass for reasons unrelated to the design under test.

| Guard | Why it exists |
|---|---|
| Relief override margin | A relief valve solves at `setting + k*Q^2`. Setting it at the hard ceiling made every stall and every relieving phase exceed the limit, so a correct design failed its own pressure criterion. The setting now leaves room for the cartridge's own override, and an impossible pressure window is declared instead of hidden. |
| Leakage propagation | `assumed_leakage_lpm` existed in the schema but never reached `computed_requirements`, and no catalog part carried a leakage figure, so power-loss drift was permanently `not_evaluated`. Both paths are now connected and seat-type descriptors resolve to zero. |
| Flow-on-demand bias | Concurrent axes and load-independent speed cannot be served by a fixed pump; the solver reported an unsatisfiable supply that no re-sizing could repair. Such designs now bias pump selection to variable displacement. |
| Commanded proportional valves | Proportional and servo valves were compiled as fixed orifices, so an axis ran at whatever the supply pushed through it. Under closed-loop command they are metering elements and are compiled as such. |
| Concurrent supply sharing | Each axis was solved against the full pump flow, then failed an aggregate check. Supply is now apportioned by demand and the valves of axes not being solved are centred. |
| Line-scoped component flow | Valves were sized for their function's worst case regardless of which line they sat on, so a rod-side valve inherited cap-side regenerative flow. Components are attributed to the cap side, rod side or shared supply by walking the connection graph. |
| Prefill sizing rule | Without a prefill class, a large-bore clamp closing quickly sized to a physically absurd pump. Prefill-fed approach cases are excluded from pump duty. |
| Supply and speed guards | A phase with an unsized pump used to "converge" with a stroke lasting days. Phases are refused when supply sizing failed; a phase below half its intended speed fails; one above twice it is reported as unmetered. |
| Scale-aware relief detection | A fixed absolute flow threshold reported reliefs as open at a small fraction of their setting on large circuits. |
| Polish restarts | A trust-region solve on a complementarity system often stops on `ftol` with a residual worth a fraction of a bar, which was reported as a failed phase. Restarting from the incumbent completes the descent without relaxing the accepted tolerance. |
| Exact scope binding | Criteria bound to phase `lift` also matched `lift1` and `lifting`. Exact matches now win; a loose match is used only when nothing binds exactly and is labelled in the detail line. |
| Stall containment routing | A stall phase is excluded from the cycle, so a failed containment vanished unless a pressure criterion happened to bind. It is now an explicit safety failure. |
| Declaration is not analysis | `duty_cycle` and `emergency_manual` were satisfied by writing a string into the plan. Both are now computed, and any declared scenario no check consumed is reported as `declared_not_evaluated` and never credited by the benchmark gate. |

## Pipeline guards added on the language-model side

The captured trace blocked in topology after four repair rounds without ever
reaching sizing. The cause was upstream of the physics entirely.

| Guard | Why it exists |
|---|---|
| Connection-intent orientation check | The planner emitted a hydraulically inverted holding-valve intent (`dcv.A -> cbv.C`, `cbv.V -> cylinder`). Every faithful wiring of it failed the structural rule, and the builder invented a second cartridge to satisfy both. The orientation rule is checkable before any netlist exists, so this is now rejected in one cheap planning round. |
| Deterministic auto-repair | A dangling pilot port and a reversed V/C pair each have exactly one correct fix. They are repaired in code before an LLM round is spent. |
| Unplanned-component detection | `restore_planned_components` covered omissions but nothing detected inventions, so a duplicate cartridge became a permanent occupant the validator then demanded be completed. |
| Softened repair instruction | "Fix exactly these, keep everything else" forbade the correct fix. The builder may now remove or re-orient hardware it added itself, but never a planned component. |
| Escalation on repeated failure | An identical error set two rounds running means the builder cannot fix it by wiring; control returns to the planner, which is allowed to change what is being built. |
| Requirements completeness lint | Extraction dropped an interlock list, a two-speed mode and the pressure ceiling criterion. Each loss disarmed a different gate silently. The lint repairs what is deterministically repairable and reports every change; it never invents an absent numeric target. |
| Caller-supplied benchmark id | `benchmark_problem_id` was left to the model and came back `None` even when the prompt was benchmark text verbatim, so the coverage gate never ran. Benchmark runs now inject it; inference from prose is still refused. |

## Honest limitations

The engine is a design and verification framework, not a CFD package or certified functional-
safety tool. It does not yet model line compressibility/water hammer, valve-spool dynamics,
thermal balance, structural stability/load charts, flexible machine geometry, detailed pump maps,
or validated PLC code. When one of these is required, the result must remain `not_evaluated`,
`unsupported`, or `clarification_required`; it must not be converted to a pass by an LLM review.

## Pipeline status contract

The final state exposes:

- `ready`: all executable engineering stages passed.
- `release_ready`: `ready` plus no outstanding standards/manufacturer evidence.
- `pipeline_status`: `validated`, `validated_with_release_actions`, or `blocked_<stage>`.
- `blocking_stage` and `blocking_reasons`: the authoritative reason downstream work stopped.
- `execution_stats`: attempts, skipped downstream stages, and semantic calls avoided by preflight.

An incomplete compliance screen may produce `validated_with_release_actions`. A failed rule,
missing function, zero-case sizing, non-converged phase, or failed safety scenario blocks the
design.

## Runtime controls

Retry budgets live in one table, `graph.BUDGETS`, and every router reads it through `_budget()`;
they used to be scattered literals that disagreed with each other. `*_inner` budgets are retries
inside a node, which cost one model call; the rest are graph rounds, which cost a whole
downstream stage. The default chat payload uses `max_research_tasks=6` and
`research_distillation=false`; `run_design.py --no-research` skips the fan-out entirely. Set `research_distillation=true` only when per-query LLM
distillation is worth the extra calls. Topology, sizing, and simulation retry budgets are enforced
before a feedback edge is taken, so a repair cannot silently exceed its configured maximum.

## Coaching, preflight and repair

The gates are the authority, but they were invisible to the agents that had to
satisfy them: `pipeline_validation.py` emits 58 distinct blocking errors and the
prompts named almost none of them.

- `design_rules.py` renders a per-agent **contract card** from the same
  constants the checks import, scoped to the machine at hand, and injected as a
  second system message.
- `rule_extraction.py` parses every blocking error string out of the checks;
  `tests/test_design_rules.py` fails if one is not documented by a rule, so the
  card cannot fall behind the check.
- `gate_preflight.py` runs the relevant checks as soon as an artifact exists,
  auto-repairs anything with exactly one correct answer, and converts what is
  left into an instruction naming the component, the port and the change. Each
  design node retries inside itself with that instruction before spending a
  graph round.

`units.phase_token` is the single definition of the token that joins a sizing
operating case to its solved phase; both producers and the repair suggestion use
it, so the join cannot drift.

## Tests

Run:

```bash
python -m pytest -q
```

150 tests plus 173 subtests. They cover dimensional safety, typed and function-scoped acceptance checks,
strict pressure limits, load-table timing and overspeed detection, incomplete-cycle handling,
rod-side sizing, accumulator-pressure exhaustion, complete 1–22 benchmark profile registration,
three-function injection-molding coverage, topology component preservation, zero-case sizing
rejection, segmented-stroke aggregation, and concurrent clamp holding during injection.

Added this round: design-rule coverage of every blocking error string (AST-extracted from
`pipeline_validation.py`, so an undocumented check fails the suite), one-rule-per-error
resolution, card scoping and size budget, every deterministic auto-repair against the netlist
that triggered it in a live run, proof that preflight never invents a load, a holding valve or a
phase, catalog envelope per component class against the worst benchmark demand, the
`Comparator` enum regression, and the three new safety analyses in both their passing and
failing directions.

If `pytest` is not installed, the core tests are also standard-library compatible:

```bash
python -m unittest tests.test_hydraulic_engine tests.test_pipeline_validation -v
```
