# Architecture review — why the pipeline does not design end to end

Based on `runs/20260731-180724` (all 22 benchmark problems, 1 validated, ~2.2 h of wall clock).

## Verdict

The deterministic core is sound and small. The failure is not that the engine
cannot do hydraulics — it is that **the wrong work is being asked of the language
model, and the gates that police it check declarations rather than hydraulics.**

| Layer | Lines | Assessment |
|---|---|---|
| `hydraulic_engine/` (units, network, steady, transient, safety, criteria, …) | ~2,350 | Lean, correct in shape, worth keeping |
| `sizing_engine.py`, `solver_model.py` | ~1,230 | Sound, missing a feasibility stage |
| `component_catalog.py` + `catalog_extensions.py` | ~2,280 | Fine as data; envelope too narrow (see R4) |
| **`graph.py` + `pipeline_validation.py` + `gate_preflight.py` + `design_rules.py` + `rule_extraction.py` + `requirements_lint.py` + `prompts.py`** | **~6,200** | **The problem.** Scaffolding to make an LLM emit ~240 schema fields, then repair what it emits |

The LLM is asked to fill about **240 distinct schema fields** across five
artifacts — several hundred values for a two-cylinder machine. Roughly 3,300
lines then exist to check, coach and repair those values. Most of the fields are
deterministic functions of upstream data.

## What actually blocked the run

Clustered from `summary.json` blocking reasons (a problem can appear twice):

| Cluster | Problems | Root cause |
|---|---|---|
| Phase infeasible | 3, 4, 6, 15, 17, 18, 19, 20, 22 | Mostly downstream of R1 and R2 below |
| Acceptance criterion could not bind | 2, 3, 7, 12, 18, 20 | R3 — a `kg` target could never be compared to anything |
| Catalog envelope exceeded | 5, 7, 9, 11, 13, 17 | R4 — no feasibility triage before sizing |
| Power-loss drift fail | 6, 18, 19, 20, 21, 22 | Partly R1; leakage defaults need review |
| Holding valve blocks its own direction | 4, 6, 17, 18 | R1 — a modelling bug |
| Benchmark coverage gate | 14, 18, 19, 20 | R6 |
| Bypass / short-circuit around actuator | 3, 4 | R2 — invisible to the topology gate |

Retries did not rescue any of it: b22 spent 6 builds and 1,078 s and still
failed; b04 5 builds; b20 4 builds. Most problems failed on the *first* build and
every later round reproduced it.

---

## R1 — A load-holding cartridge could only conduct one way

`network.py` compiled a counterbalance / pilot-check / hose-rupture valve as a
**single** branch and guessed its direction from a hop-count heuristic
(`_return_depth`). If the guess came out "return-facing", the cartridge could
pass **no flow at all** in the powered direction.

A counterbalance on the cap side of a lift therefore blocked the raise stroke as
well as the lower stroke. That is b06's `['..._raise=infeasible',
'..._lower=infeasible']` — a model artefact indistinguishable, to every layer
above it, from a genuinely undersized circuit. The pipeline then spent LLM rounds
"repairing" a correct design.

**Fixed in this session.** Each cartridge now compiles as the two internal paths
it physically has — free flow `V→C` through the integral check, load-holding flow
`C→V` — on disjoint halves of the flow axis, so the complementarity conditions
decide which conducts. The 35-line facing heuristic is deleted.

## R2 — The topology gate checks declarations, not connectivity

b03's netlist wired the work lines correctly *and then wired them again,
reversed*:

```
dcv_pusher A -> fcv_pusher_cap P      cyl_pusher A -> dcv_pusher B
fcv_pusher_cap A -> cyl_pusher A      cyl_pusher B -> dcv_pusher A
```

`P→A` now reaches `B→T` without crossing the piston. The topology validator
returned `"verdict": "valid"`, `"structural_errors": []`, and the LLM reviewer
called the circuit *"correct… all structural, control, and safety logic
requirements satisfied"*. The fault surfaced 200 s later as an infeasible phase.

The 1,181-line validator checks that components are declared, that ports are
connected, that ledger entries exist — but never that **oil can reach the
actuator**. Every one of the ~58 blocking errors is a statement about the
document, not about the flow path.

**Fixed in this session** — two structural rules on the compiled net graph:

- a cylinder is short-circuited if one directional work port reaches **both** its
  A and its B port (catches b03);
- a relief / unloading / decompression valve is a *tap*, so its `T` port must
  reach the tank; in series in a work line it blocks that line (catches b06,
  where a normally-closed decompression valve sat inside the only supply path).

Verified against all 14 saved topologies from the run: fires on exactly b03 and
b06, no false positives, including on the one design that validated.

## R3 — Acceptance criteria could not cross dimensions

`criteria.evaluate` discarded any metric whose unit dimension differed from the
target's, then reported `"candidate metrics have incompatible dimensions"`. A
requirement of *"payload capacity ≥ 500 kg"* is dimension `mass`; every force the
engine computes is `N`. **No such criterion could ever pass**, on any machine.
That is 6 of the 22 problems, and it would hit any real prompt that states a load
in kg or tonnes — the normal way to state one.

**Fixed in this session.** `units.bridged()` converts across dimensions a load
requirement treats as equivalent (mass ↔ force under gravity) and still returns
`None` for genuinely unrelated pairs. The error message now names the units it
actually found instead of asserting incompatibility.

## R4 — Nothing checks feasibility before committing to a design

`_select_cylinder` picks the smallest bore that satisfies the **worst force
case** at the design pressure. The **fastest speed case** is then applied to that
same bore. Nothing checks the product.

b09: a 1.5 MN clamp at 175 bar forces a ~370 mm bore; the 0.31 m/s approach then
demands **2,337 L/min**. Eight component classes reported "no catalog part fits",
and the implied hydraulic power is ~5.8 MW for a machine whose clamping duty is
about 4.5 kW. b05 asked 648 L/min, b07 398, b11 869.

The design pressure — the single number that decides this — is left to LLM
judgment, and the failure is only discovered after the catalog is searched, at
which point the advice given back is prose.

**Not fixed; recommended (Stage 2).** A `feasibility.py` (~150 lines) computed
from requirements alone, *before* any topology exists:

```
A_req = F_max · margin / p          Q_req = A_req · v_max        P_hyd = p·Q/600
```

sweep `p` over the pressure classes the catalog actually offers and report either
(a) a feasible design pressure, or (b) the architecture the machine *requires* —
regeneration, prefill, high/low pumps, accumulator boost, or split rapid/force
stages — with the numbers that force the choice. That is a one-dimensional search
no LLM should be performing, and it generalises to any machine.

Paired with it: when demand still exceeds the largest catalog part, select **N
units in parallel** rather than blocking, which is what a designer does with two
400 L/min valves.

## R5 — One rule, expressed in six places

The split is deliberate and *test-enforced*: `rule_extraction.py` AST-parses
`pipeline_validation.py` for error f-strings and `test_design_rules.py` fails if
any is not claimed by a `Rule` in `design_rules.py`. So every check must also be
written as prompt-card text, as a repair sentence, and often as an autofix.

The load-holding rule alone appears in `pipeline_validation.py` (three checks,
two auto-repairs), `gate_preflight.py` (a relocator plus repair text),
`design_rules.py` (three rules plus helpers), `prompts.py` (six passages),
`graph.py`, and `capabilities.py`.

This session's evidence of the cost: adding **two** genuinely important
structural rules required registering two `Rule` objects, and then overflowed the
netlist builder's 6,000-character prompt-card budget — the card was silently
truncated, which *drops rules the output is still judged against*. The truncation
arithmetic was also wrong (it reserved 40 characters for a 48-character suffix,
returning a card longer than the limit it was given).

Both are fixed, and there is now a test that fails if any card is truncated at
all. But the underlying signal is the important one: **the coaching layer is
full.** The system cannot express more rules to the LLM than it already does.

## R6 — Behaviour differs between benchmark and real input

`benchmarks.PROFILES` hardcodes all 22 problems, and `gate_preflight.autofix_scenarios`
imports that table to **mutate live design artifacts**. When
`benchmark_problem_id` is `None` — which is every non-benchmark prompt — the
coverage gate silently never runs.

Per your instruction the table stays as it is and benchmark behaviour is
unchanged. The generalisation should therefore be **additive**: extend the
existing `capabilities.required_capabilities(requirements)` to also derive
required *analysis modes* from the requirements themselves (a hold with a drift
limit ⇒ `power_loss`; a suspended load ⇒ `hose_burst`; a stated cycle rate ⇒
`duty_cycle`; declared interlocks ⇒ `control_logic`), and use the union of the
derived set and the profile set. Non-benchmark prompts then get the same gate,
and no benchmark result changes.

---

## Changed in this session

All 198 tests pass (196 at baseline, plus 2 new; one renamed).

| File | Change |
|---|---|
| `hydraulic_engine/network.py` | Cartridges compile as both internal paths; 35-line facing heuristic deleted; `is_stall` carried on the compiled network |
| `hydraulic_engine/steady.py` | A pilot line may tap a net carrying no branch this phase (was a hard `KeyError` that aborted a whole axis); a stall no longer includes an unsatisfiable force residual that distorted every solved pressure |
| `hydraulic_engine/units.py` | `bridged()` — mass ↔ force under gravity |
| `hydraulic_engine/criteria.py` | Criteria bind across bridged dimensions; the failure message names the units found |
| `pipeline_validation.py` | Two structural checks: actuator short-circuit, dump-port-in-series |
| `design_rules.py` | Two rules registered; truncation arithmetic fixed; card budget 6,000 → 7,000 |
| `solver_model.py` | Stall pressure judged with a physical tolerance, not 1e-6 bar of solver dust |
| `tests/` | Cartridge bidirectionality (both directions), no-silent-truncation |

**Not attempted:** the feasibility stage (R4), parallel unit selection, the
validation-layer rewrite, and the requirements-derived coverage modes (R6).
Those are the plan below.

## Recommended plan

**Stage 1 — feasibility before design (R4).** New `feasibility.py`. Runs after
requirements, before the component planner. Emits design pressure and any
required architecture as *inputs* to the planner. Add parallel-unit selection to
`sizing_engine._select_capacity`. Expected to unblock problems 5, 7, 9, 11, 13, 17.

**Stage 2 — move derivable artifacts into code.** In descending order of
confidence:

- `design_brief` (1.1 KB of restatement; its prompt says "restate") — delete the node.
- The simulation plan — `gate_preflight.autofix_simulation_plan` already
  reconstructs most of it from the sizing cases and the requirements sequence.
  Promote it to a builder; the LLM contributes only `component_states`
  exceptions. This removes an agent, a schema, a retry loop, a budget and a set
  of rules.
- Sizing plan mechanical fields (strokes, speeds, times, phase ids, relief and
  max pressure) — already derived by `autofix_sizing_plan`. Leave the LLM the
  judgment fields only: design pressure input, `loaded_side`, `force_margin`,
  `mode`, concurrency. `SizingPlan` shrinks from ~49 fields to ~10.
- Collapse the three reviewer agents into one non-gating post-hoc review. They
  are skipped whenever a deterministic gate fires and overruled after two rounds
  anyway.

**Stage 3 — one rule registry (R5).** A single object per rule holding
`{id, check, error template, card text, repair, optional autofix}`.
`pipeline_validation` becomes a runner over the registry; `design_rules` renders
from it; `gate_preflight` applies autofixes from it; **`rule_extraction.py` is
deleted** — nothing needs to AST-parse f-strings out of source once the check and
its card are the same object. Target: ~3,300 lines → ~1,200.

**Stage 4 — retry hygiene.** The stall signature covers only the deterministic
preflight report, so sizing-acceptance and solver failures never trip it and the
loops burn to budget. Include them; reset `topology_round` / `sizing_round` /
`simulation_round` when control returns upstream; set an explicit
`recursion_limit` (LangGraph's default 25 is currently the real backstop, and it
would surface as an opaque `GraphRecursionError`, not a `blocked_*` status).

**Stage 5 — coverage modes from requirements (R6),** additive as described above.

## Verification

```bash
python -m pytest -q                      # 198 tests + 173 subtests
python run_design.py --deterministic all # physics only, no API key
python run_design.py --benchmark all     # full run, compare to runs/20260731-180724
```

To confirm R1–R3 against the recorded failures without spending API calls, replay
the saved artifacts through the engine:

```python
s = json.load(open("runs/20260731-180724/b06/state.json"))
netlist_structural_check(s["topology"])          # now reports the series decompression valve
run_simulation(s["topology"], s["sizing"], s["simulation_plan"], s["requirements"])
```

## One caveat on scope

R1–R3 remove three causes that were masking design quality; they do not by
themselves make the pipeline design well end to end. b06, for instance, had *two*
independent defects — the cartridge model and a decompression valve wired in
series — and only the second is a real design error. Expect the next full run to
move failures earlier and make them more honest, not to validate 22 of 22. The
sizing feasibility stage (Stage 1) is the change most likely to move the count.
