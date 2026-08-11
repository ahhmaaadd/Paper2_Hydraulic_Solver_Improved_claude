# Changes in this round

Every change below was driven by an observed failure, either from an end-to-end
exercise of the deterministic core across the benchmark families, or from a
captured LangSmith run of benchmark 9. Nothing here was changed speculatively.

## How the problems were found

Two instruments, both included in the package:

* `tools/bench_harness.py` builds topologies the way the planner prompts
  describe and pushes them through `run_sizing -> run_simulation ->
  verify_acceptance` for benchmarks 1, 6, 12, 14 and 16.
* `tools/probe_trace.py` exercises the multi-actuator and injection-moulding
  paths and replays the captured trace artifacts through the new guards.

The existing 26-test suite passed before and after every defect below. The
defects lived in the interactions between components, which unit tests of the
components in isolation could not see. `tests/test_improvements.py` now covers
them: 23 new tests, 49 in total.

## Deterministic engine

**Relief override margin.** `run_sizing` computed `min(1.1 * p_work, p_max)`,
which for every benchmark landed at the hard ceiling. But the solver correctly
models relief override, so pressure at flow is `setting + k*Q^2` — above the
limit, failing the hard criterion. Reproduced on three benchmarks: B1 stalled at
160.054 against 160 bar, B6 lifted at 250.148 against 250, B4 stalled at 210.64
against 210. The setting is now placed so that `setting + override <= p_max`,
using the same loss law as the solver so the two cannot diverge, and an
impossible pressure window is declared rather than silently produced.
*After: B1 stalls at exactly 160.0 and passes; B6 peaks at 249.07 and passes.*

**Leakage propagation.** The power-loss drift check needs a leakage figure. No
catalog part had one, the pilot checks carried an unparseable string, and
`assumed_leakage_lpm` existed in the schema but was never copied into
`computed_requirements`. Every hold verification returned `not_evaluated`
forever. All three paths are now connected: the planner's assumption flows
through, seat descriptors resolve to zero, and 14 parts carry explicit
`model_only` figures marked for replacement before release.

**Multi-axis concurrency.** Four coupled defects made simultaneous motion
unsolvable. Pump selection always chose the smallest passing part, which at
these flows is a fixed gear pump, with no way to express the flow-on-demand
requirement the prompts themselves ask for. Proportional and servo valves — the
exact hardware the synchronisation gates demand — were compiled as fixed
orifices. Each axis was solved against the full pump flow and then failed an
aggregate check no re-sizing could repair. And the inactive axis's valve stayed
open in each sub-solve, drawing flow into a cylinder that view did not model.
All four are fixed.
*Before: both axes ran at 0.204 m/s against a 0.08 target and the phase was
permanently infeasible. After: both converge at exactly 0.0800 m/s.*

**Line-scoped flow envelopes.** Components were sized for their function's worst
case regardless of which line they sat on, so a rod-side sequence valve was
required to pass 301.6 L/min of cap-side regenerative flow it will never see —
more than the catalog contains. A graph walk now attributes each component to
the cap side, rod side or shared supply. *Requirement dropped to 159.0 L/min.*
Multi-pump circuits also split duty per pump instead of sizing every pump for
full system flow.

**Simulation plausibility.** With sizing failed, the pump became a zero-flow
source and phases "converged" with stroke times of 1.3 million seconds. Phases
are now refused when supply sizing failed. A phase below half its sizing target
fails; above twice it is reported as unmetered but not failed, because running
faster still completes the motion and any real limit is enforced by the
criterion that binds it.

**Solver reporting.** Relief detection used a fixed 1e-4 L/min threshold that
reported open reliefs at 8 bar against a 250 bar setting; it is now scaled to
the problem and requires the node to have reached the setting. Trust-region
solves that stall on `ftol` at a residual worth ~0.15 bar were reported as
failed phases; polish restarts complete the descent without relaxing the
accepted 1e-5 tolerance.

**Scope binding.** Criteria matched phases by substring, so one bound to `lift`
also captured `lift1` and `lifting`. Exact matches now win; a loose match is
used only when nothing binds exactly, and says so in the detail line.

**Stall containment.** A stall phase is excluded from the cycle, so a failed
containment disappeared unless a pressure criterion happened to bind. It is now
an explicit safety failure.

**Declaration is not analysis.** `duty_cycle`, `emergency_manual` and four other
modes were satisfied by writing a string into the plan; no code evaluated them.
For a system whose claim is that profiles gate *required analysis*, this was a
validity threat. Duty cycle now estimates dissipated power against cooling
capacity; emergency manual requires an actual non-powered lowering path. Any
declared scenario no check consumed is reported as `declared_not_evaluated` and
is never credited by the benchmark gate.

**Catalog.** Added a DN100 prefill valve with a two-stage sizing rule (large
presses and injection clamps otherwise size to ~2,260 L/min and ~900 kW), a
400 L/min check valve, and a 350-bar cylinder for the 300-bar crane case.

## Language-model pipeline

The captured trace never reached sizing. It spent four topology rounds and died
on `Holding valve 'cbv2' has no connected pilot port X`, and the cause was three
stages upstream.

**Connection-intent orientation.** The plan specified `dcv1.A -> cbv1.C` and
`cbv1.V -> cylinder1.B`, which is backwards. The validator requires a holding
valve's C port on the cylinder, so every faithful wiring failed, and the builder
invented a second cartridge chained V-to-V to satisfy both instructions. The
orientation rule is checkable against the hints before a netlist exists, so this
is now rejected in one cheap planning round.
*Verified against the real trace: all three defects caught at plan time.*

**Deterministic auto-repair.** A dangling pilot and a reversed V/C pair each
have exactly one correct fix. Both are repaired in code before an LLM round is
spent. *Verified: the auto-repair resolves the exact error that ended the run,
with zero model calls, after which the contract check returns clean.*

**Unplanned-component detection.** Nothing detected components the builder
invented, so `cbv2` entered a blind spot and the validator demanded it be
completed rather than questioning its existence. *Now flagged.*

**Repair prompt.** "Fix EXACTLY these, keep everything else" forbade the correct
fix. The builder may now delete or re-orient hardware it added itself, never a
planned component, and is told the holding-valve orientation rule explicitly.

**Escalation.** There was no feedback edge from topology validation back to the
planner, so a poisoned plan could never be revised and four rounds of churn were
structurally guaranteed. An identical error set two rounds running now returns
control to the planner.

**Requirements lint.** Extraction quietly dropped three things, each disarming a
different gate: the interlocks list stayed empty so no controller or sensor was
ever demanded; the two-speed profile lived only in phase names while
`special_modes` stayed empty so no two-speed hardware was required; and only one
acceptance criterion was extracted, omitting the 200 bar ceiling. Defence in
depth collapsed in a single run. The lint repairs what is deterministically
repairable and reports every change. It never invents an absent numeric target.
*Verified against the real trace: pressure criterion added, four preconditions
promoted to interlocks, two-speed mode derived.*

**Benchmark id.** Left to the model it came back `None` even though the prompt
was benchmark text verbatim, so the coverage gate never ran at all. Runs now
inject it from the caller; inference from prose is still refused, since that
would let similar-sounding prompts claim a profile they were not evaluated
against.

## What was deliberately not changed

The honesty architecture is the strongest part of this system and every change
preserves it: hard gates still block, `not_evaluated` still cannot become a
pass, and the standards screening still refuses to claim certification. The
fixes make the system fail for the right reasons rather than its own defaults.

## Known remaining limitations

* Component flow envelopes are line-scoped but not phase-scoped. A valve that
  only conducts in one phase is still sized for the worst flow on its line
  across all phases. Conservative, occasionally over-conservative.
* Duty-cycle heat rejection uses a screening fraction of input power, not a
  thermal model. It is reported as screening and no catalog cooler currently
  carries a heat-rejection rating, so a fitted cooler yields `not_evaluated`.
* Profiles 13, 17, 19 and 20 still return `clarification_required` by design.
  This is defensible but should be stated as a result, not discovered by a
  reviewer.
* The prefill path models the fill as a low-loss check. Decompression dynamics
  and cushioning are not modelled.
* The language-model changes are verified against captured artifacts, not a live
  run. A fresh trace on benchmarks 9 and 17 would confirm the repair loop and
  the sizing planner's use of `relief_setting_bar`.

## Structured-output schema compatibility (follow-up fix)

A live run failed before the model was called because strict structured outputs
cannot represent the arbitrary-key `actuator_strokes_mm` mapping.

The same issue also affected `SimulationPlan.phases[].loads_N` and
`SimulationPlan.phases[].component_states`. All three model-facing maps are now
explicit pair lists:

| Model | Previous field | Model-facing replacement |
|---|---|---|
| `SizingPlan` | `actuator_strokes_mm` | `actuator_strokes` |
| `SimulationPlan` | `phases[].loads_N` | `phases[].loads_per_actuator` |
| `SimulationPlan` | `phases[].component_states` | `phases[].component_state_list` |

`schema.normalize_plan_maps()` converts the pair lists back to the dictionaries
used by the deterministic engine at the two LLM-to-engine boundaries. A schema
regression test now audits all thirteen response models for arbitrary-key maps.
