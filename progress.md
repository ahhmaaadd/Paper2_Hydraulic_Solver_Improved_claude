# progress.md — session journal

Decisions and the reasoning behind them. `README.md` says what exists; this file
says why it is the way it is, what was tried and rejected, and what is still
open. Newest session first.

---

## 2026-08-04 — the run that scored 1/22, and what was actually wrong

**Starting point:** `runs/20260804-003954`, a full live run of all 22 benchmark
problems. One validated design (b08). The previous review
(`ARCHITECTURE_REVIEW.md`, 2026-07-31) had fixed three modelling faults and set
out a five-stage plan; Stage 1 had not been built.

**Headline finding, and it changes how the remaining work should be read:**
*most of the 21 failures were not design failures.* They were deterministic
scoring bugs, physics-model errors, and one unbounded agent veto — each of which
marked a **correct** design as wrong. Only b14 and b20 looked like genuine design
or catalog limits. The pipeline was not bad at hydraulics; it was bad at
recognising its own successes.

Every diagnosis below is a number read out of a saved artifact, not an inference.

### What was wrong

**1. Every system-pressure criterion bound to the wrong metric.** (b07 b15 b16
b19 b20 b21 b22)

`run_sizing` published four metrics with `kind: "pressure"` and no scope: the
design pressure, the relief setting, the relief *override*, and the relief-limited
ceiling. An unscoped "working pressure" criterion matched all four and aggregated
them.

- b19, `aggregation: mean`: mean(250, 275, 1.698, 276.698) = **200.849** — exactly
  the achieved value the run reported, for a machine designed at exactly the
  250 bar asked for.
- b16, `mean`: mean(200, 220, 0.497, 220.497) = **160.248** — the reported value.
- b15/b20/b21/b22, `max`: always the relief ceiling, never the working pressure.

The override is a pressure *difference*. Averaging a 1.7 bar valve drop into a
set of pressure levels is what produced the absurd numbers.

**Fix:** metrics carry a `role` (`nominal` / `ceiling`), the override is
published as `kind: "pressure_drop"` so it is never a candidate, and a criterion
declares which role it means through its own metric name. Rejected: hard-coding
"working pressure means `system.design_pressure_bar`" — that works for the
benchmark phrasing and fails on the next prompt.

**2. No `length` metric existed anywhere in the engine.** (b04 b05 b12 b17,
contributing to b19 b20)

Confirmed by grep: `"kind": "length"` appeared in zero files. So *every* stroke or
travel acceptance criterion on *every* machine resolved to `not_evaluated`,
permanently. Both numbers were already computed in `run_sizing`.

**3. The sizing reviewer could veto forever.** (b04 b05 b12 b17)

The deterministic gate correctly excludes `not_evaluated` from its failure set,
so these four reached the LLM reviewer with a *clean* deterministic result. The
reviewer then returned `invalid` citing exactly those `not_evaluated` checks —
e.g. b05: *"ac_full_force_dwell did not pass: dwell force was assigned to
simulation and is not evaluated at sizing stage"*. That is the criterion working
as designed. Topology already bounds a reviewer-only veto with
`MAX_REVIEWER_ONLY_ROUNDS`; sizing had no such bound, so it burned its budget and
ended as `blocked_sizing` with no deterministic error to report — the "unknown"
rows in the summary.

**Fix:** the same bound at sizing, `not_evaluated` checks moved out of the
reviewer's payload into a clearly-labelled "deferred" list, and `design_issues`
added to the blocking reasons so a reviewer veto can never print as "unknown"
again.

**4. `SM-HELD` demanded a function hold itself.** (b01)

`held_functions` was chosen by naive substring of the function id against the
free prose of `step.precondition`. b01 has one function, `clamp`, and
preconditions like *"Workpiece is loaded and ready to be clamped."* — so the rule
demanded `cyl_clamp` appear in `held_actuator_ids` of the clamp's **own** phases,
which `SM-PHASE-FIELDS` forbids. Mutually unsatisfiable. The plan contract never
passed and b01 solved **zero phases** across its whole budget.

**Fix:** `held_functions -= active_functions`, and a dedicated `is_hold` phase on
the actuator counts as satisfying the precondition. Genuine cross-actuator
interlocks (b08's clamp-then-drill, the one problem that passed) still fire.

**5. Power-loss drift was computed from the whole machine.** (b02 b06 b12)

`transient.py` summed the leakage of *every* cylinder, pilot check and
counterbalance valve in the design, then divided by *one* actuator's bore. b12's
two identical platform cylinders each reported 0.815 mm — exactly double the
correct figure — because each was charged with both.

Two further errors in the same expression:
- A zero-leak element **in series** was ignored. b02 and b06 both have a
  leak-free pilot check on the load-carrying port; the counterbalance behind it
  cannot drain the cylinder, yet its 0.3 mL/min was summed in.
- Cylinder cross-port leakage was counted even when **both** ports are sealed.
  With both chambers blocked and fluid incompressible,
  `A_cap·x + A_ann·(L−x) = const` forces `(A_cap − A_ann)·dx = 0`, i.e. **dx = 0**.
  Cross-piston leakage produces no drift; only leakage *out of* the held chamber
  does.

**Fix:** a per-actuator leak path — the cartridges on this cylinder's chamber
nets (using the same net test `compile_network` uses for `holding_at_actuator`,
so the two can never disagree), series chains governed by their tightest member,
cylinder leakage counted only when the opposite chamber can dump. b02 and b06
now pass at 0.0 and 0.16 mm. **b12 still fails, honestly:** its cylinders have
only a counterbalance on the load side and its pilot check is not
actuator-mounted, which is exactly the defect the repair text has always
described.

**6. A metering valve could not be an orifice in reverse.** (b01 b03 b09)

b03's `part_eject_pusher_extend_sweep` reported `infeasible` while hitting
0.399997 m/s against a 0.4 m/s target — `speed_ratio_vs_target: 1.0`. The
residual sat on the idle retract line: a flow-control valve bounded at `q ≥ 0`
alongside a parallel bypass check that needed ~0.5 bar more drop than the node
pair could provide. A throttle meters in one direction and is a plain orifice in
the other; it is not a one-way element. The existing complementarity form already
yields `dp = k·q·|q|` for `q < 0`, so **only the bound had to change**.

*This was the most useful moment of the session.* The plan called for relaxing
the convergence tolerance to "physical units", on the theory that 0.002 was
solver dust. It was not dust — it was a model gap, and loosening the tolerance
would have hidden it while leaving the physics wrong. **Rejected: the physical
convergence tolerance.** Reading the residual by name first is what found the
real cause.

**7. A catalog flow rating was used as a hard bound.** (b09)

b09's retract phases had no speed target, so they ran open and pinned the servo
valve's flow variable at its 100 L/min rating; the residual could not clear and
the phase read `infeasible`. But passing 105 L/min through a 100 L/min cartridge
costs extra pressure drop — it does not make the circuit unsolvable. The orifice
law already limits flow; whether the part is adequate is the catalog check's
question, asked with the solved flow in hand. Bounds widened to 4× the rating,
which still regularises the solve.

**8. A cylinder sized for one direction only.** (b09)

The sizing plan gave `cyl_injection` an extend case and no retract. On retract the
cap side discharges *more* than the annulus takes in, so the valve saturated on
the return. The mirror case is fixed geometry at the same speed — derivation, not
assumption — and only ever widens a line envelope, never pump duty.

**9. No feasibility triage, no parallel units.** (b07 b10 b11 b13 b18)
`ARCHITECTURE_REVIEW.md` Stage 1, approved 2026-07-31, never built.

**10. A stated working pressure was read as a ceiling.** (b20 b22)

The requirements extractor files a stated system pressure under
`max_system_pressure` whichever it means, and says which in its own prose. The
autofix clamped to `0.9 × ceiling`, so "working pressure is around 300 bar"
became a 270 bar design — and then the acceptance criterion failed the machine on
the 300 bar the user asked for. The pipeline was fighting itself.

**Fix:** classify on the user's own words (`raw_text` + `qualifier`): "working
pressure is about 250 bar" is a duty point, "must stay at or below 160 bar" is a
limit. **Rejected: reading the `notes` field** — it is extractor commentary that
routinely says what the value is *not* ("not a final overpressure relief
setting"), and no substring test reads that correctly. My first attempt tried to
scan for negation near the limiting word and got b20 and b22 backwards.

**11. A total capacity was judged by its worst single actuator.** (b13)

b13's *total* 400 t rating bound to one of four lift points and read 202 t. The
schema had no `sum` aggregation for the extractor to use.

### What was built

| Area | Change |
|---|---|
| `hydraulic_engine/criteria.py` | role-based pressure binding; stroke vs geometry length roles; `capability` kind; `approx` tolerance floor; `sum` aggregation; an uncomputable dimension is `not_evaluated`, never `error` |
| `hydraulic_engine/units.py` | `boolean`, `%`, `deg`, `rad` dimensions |
| `hydraulic_engine/feasibility.py` | **new** — pre-design pressure search, catalog ceiling, per-axis bore/flow, required architecture |
| `hydraulic_engine/transient.py` | per-actuator leak path; series chains; sealed-chamber physics |
| `hydraulic_engine/network.py` | metering valve bidirectional; flow rating is a restriction, not a wall |
| `sizing_engine.py` | stroke and capability metrics; metric roles; mirror-direction line envelope; parallel unit selection |
| `pipeline_validation.py` | `SM-HELD` self-hold exclusion |
| `gate_preflight.py` | working pressure vs ceiling; stale relief setting cleared |
| `graph.py` | feasibility computed and fed to both planners; sizing reviewer veto bounded; `design_issues` reported |
| `prompts.py`, `schema.py` | reviewer told deferred criteria are not its remit; `sum` and `capability` added |
| `scripts/replay_run.py` | **new** — offline re-judgement of a saved run |
| `tests/test_scoring_and_feasibility.py` | **new** — 33 tests anchored to the reported numbers |

### Evidence

Replaying `runs/20260804-003954` through the fixed engine
(`python scripts/replay_run.py`): **18 of 22 clean** through every deterministic
gate, from 1 live. Tests 198 → 229, all passing.

b13 is the clearest single demonstration of the feasibility triage. Its planner
invented a 630 bar design pressure for a catalog whose best part is rated 350,
producing 30 "no catalog part fits" errors *after* a topology had been built and
reviewed. Substituting the triage's recommendation:

```
saved plan design pressure: 630.0 bar     ->  30 selection errors
triage recommendation:      210.0 bar     ->   0 selection errors, 0 acceptance failures
(catalog ceiling reported to the planner: 350 bar)
```

### Honest limits of that evidence

The replay re-runs everything below the language model against **one run's**
saved artifacts. It cannot show any effect that depends on an agent reacting
differently — the saved sizing plan is replayed as written. So:

- b13's 30 → 0 is shown by *substituting* the triage pressure, not by an agent
  choosing it. Live, the triage now appears in both planner prompts with the
  ceiling as a hard fact, but the agent still has to use it.
- Clearing one gate exposes the next. Expect some problems to move to a *later*
  failure rather than validate.
- A realistic live target is 15–18 of 22, not 22.

### Open questions

- **b11** — 7 phases still infeasible (deep-drawing press, prefill + multi-actuator).
  Not investigated in depth; the sizing and acceptance gates are clean, so
  whatever is wrong is in the circuit or the phase framing.
- **b12** — both cylinders solve at ~0 m/s with 72 mm of synchronisation drift
  against a 5 mm tolerance, through a flow divider on a small pump flow. Looks
  like a real design problem and deserves its own investigation.
- **b14** — the builder shorts the same logic valve for 7 rounds. The structural
  check catches it and the repair text is specific; the agent does not act on it.
  An autofix that deletes the shorting edge is plausible and was not attempted.
- **b20** — genuinely outside the catalog (5,000 mm stroke, 1,748 kN). The triage
  now says so before anything is built. Whether the right end state is a blocked
  design or a recorded `catalog_gap` with a partial design is a product question.
- The `FLOW_BOUND_HEADROOM = 4.0` and `WORKING_PRESSURE_CEILING_FACTOR = 1.15`
  constants are judgement, not derivation. They are defensible and commented, but
  a live run may argue with them.

### Still to do from `ARCHITECTURE_REVIEW.md`

Stage 2 (move derivable artifacts into code — delete the design brief node,
promote the simulation plan to a builder, shrink `SizingPlan` to its judgment
fields), Stage 3 (one rule registry; delete `rule_extraction.py`), Stage 4 (retry
hygiene: stall signature coverage, round resets, explicit `recursion_limit`),
Stage 5 (requirements-derived coverage modes).

---

## Before 2026-08-04

See `ARCHITECTURE_REVIEW.md` (2026-07-31) for the review that set the current
plan and the three modelling faults fixed in that session: a load-holding
cartridge that could only conduct one way, a topology gate that checked
declarations rather than connectivity, and acceptance criteria that could not
cross dimensions. `CHANGES_PHYSICS_ROUND.md`, `CHANGES_THIS_ROUND.md`,
`CHANGES_PREVIOUS_ROUND.md` and `IMPROVEMENTS.md` cover the rounds before that.
