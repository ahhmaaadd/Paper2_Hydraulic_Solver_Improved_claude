# What changed this round

The brief was: the system rarely produced a good design, the solvers usually
never ran, and there was no way to see why. This round makes the run legible,
tells the agents the rules they are graded on, repairs in code what has exactly
one correct answer, and closes the physics and catalog gaps that made four
benchmarks unwinnable regardless of design quality.

(The previous round's notes are in `CHANGES_PREVIOUS_ROUND.md`.)

---

## 1. You can now watch a run

`run_design.py` is the entry point. It drives any benchmark problem or free-text
query, prints every agent's input and output as it happens, and writes each
stage to disk.

```
python run_design.py --benchmark 6            # one problem
python run_design.py --benchmark all          # all 22, then a scoreboard
python run_design.py --benchmark 9 -vv        # dump full prompts and JSON
python run_design.py --deterministic all      # physics only, no API key
python run_design.py --query "design a ..." --interactive
```

`observability/` holds the tracer. `TracedAgent` wraps each structured-output
runnable, so the exact `SystemMessage`/`HumanMessage` pair and the parsed answer
are captured without a single node body knowing about it. Per-stage renderers
turn each artifact into a table rather than a JSON dump; gate verdicts print the
errors *and* the fix.

Artifacts per problem: `transcript.log` (the whole run, colour-free),
`agent_calls.json` (every prompt and answer), one JSON per stage, `report.md`,
and `summary.md`/`summary.json` for a batch.

Two related fixes: the runner sets `benchmark_problem_id`, which no caller ever
did, so the coverage gate in `hydraulic_engine/benchmarks.py` now actually runs
on a live design; and `utils.make_llm` reads the deployment from `.env` instead
of hard-coding it in the URL, with `scripts/check_models.py` to discover which
deployments the gateway serves and which support strict structured output.

---

## 2. The agents are told the rules they are graded on

`pipeline_validation.py` can emit **58 distinct blocking errors**. The prompts
mentioned almost none of them, so the model was graded on a rulebook it had
never read.

`design_rules.py` renders a per-agent **contract card** from the same constants
the checks import (`ACTUATOR_TYPES`, `HOLDING_TYPES`, `CAPABILITY_COMPONENTS`,
`PORTS_BY_TYPE`, …), scoped to the machine at hand — the planner is told which
functions need a holding valve *by name*, not that holding valves exist. Cards
are injected as a second `SystemMessage`, so they stay prompt-cacheable.

`rule_extraction.py` parses `pipeline_validation.py` for every string it can
append to `errors`, and `tests/test_design_rules.py` asserts that each one is
claimed by a rule. Adding a check without documenting it now fails the suite.

### Prompt contradictions removed

| Was | Now |
|---|---|
| `COMPONENT_PLANNER_PROMPT`: "KEEP IT SIMPLE … do NOT add an accumulator or extra valves" — while `component_plan_check` hard-errors when a derived capability has no realizing component | "Build the mandatory set first, then trim only what is discretionary." Simplicity is a tie-breaker between compliant circuits. |
| `NETLIST_BUILDER_PROMPT` repair mode: "ADD that component" — while `unplanned_components()` then rejected it | An explicit amendment protocol: the builder declares additions in `plan_amendments`; plumbing and capability hardware is auto-approved, architecture (cylinder, pump, tank) escalates to the planner. |
| `restore_planned_components` silently re-injected components unwired | The prompt explains why they are unwired and that wiring them is the expected repair. |
| The `phase_id` ↔ phase-name join was undocumented | Stated on both the sizing and simulation cards, with one shared definition in `units.phase_token`. |
| "do not calculate anything" next to "convert mass with × 9.81" | Replaced with what the framer does and does not compute. |
| Scenario vocabulary open-ended | Closed list, generated from what the engine actually evaluates. |
| `TOPOLOGY_DESIGNER_PROMPT` (dead code) | Removed. |

Two worked reference circuits — a suspended-load axis and a three-axis machine
with one axis held while another moves — are now shown to the planner and
builder as *illustrations*, lifted from the verified fixtures in `scripts/`.

---

## 3. Failures come back as repairs, and the obvious ones are fixed in code

`gate_preflight.py` runs every applicable check as soon as an artifact exists —
before the next agent call, not after the next stage — and returns a
`GateReport` with an actionable repair per error, the stage that can fix it, and
a failure signature that is stable against numeric jitter.

Each design node now retries **inside itself** up to twice with the repair text
attached. A planner call is far cheaper than a graph round that also costs a
builder call and a validator call.

Deterministic auto-repairs (each has exactly one correct answer):

| Repair | Why |
|---|---|
| Relocate a valve wedged between a holding valve's `C` port and the cylinder onto the `V` side, preserving its flow direction | Observed live: the builder put a decompression valve on the work line and six repair rounds could not undo it. Now zero. |
| Wire the power-pack edges when there is exactly one pump and one tank | `relief.P`, `relief.T`, `dcv.T`, pump suction |
| Synthesize `function_implementations` | Pure bookkeeping over ids the model already chose |
| Fill a missing `actuator_strokes` entry from the declared total travel | |
| Fill a missing speed/time target from the declared motion phase | |
| Clamp a design pressure above the hard ceiling instead of rejecting the plan | |
| Rename sizing cases onto the declared motion-phase names, and simulation phases onto their sizing cases | The two gates join on these tokens; a mismatch blocked designs for a naming reason |
| Drop an actuator listed as both moving and held in one phase | |
| Write `held_actuator_ids` from a declared sequence precondition | The check already derives the expected set |
| Declare the scenarios the requirements already state | Omitting one does not make the design safer; it means the proof never runs |
| Complete an unambiguous sensor → controller → valve signal chain | |
| Reorder simulation phases onto the declared operating sequence | A clamp-and-drill cell whose phases came back drill-first failed the sequence check with every phase correct. Applied, verified against the check, and reverted if it did not help. |

Scenario failures become design instructions too. "power_loss_hold: fail" now
reads: *"predicted drift 2.57 mm against a 2.0 mm limit; drift is leak volume
over piston area, so either increase the area (lower the design pressure so a
larger bore is selected) or hold with a leak-free pilot check valve."*

**A phase that does not solve now says why, from the flows the solver produced.**
"phase 'lift' is infeasible" is not actionable; the branch flows are. When the
pump delivers and the actuator receives almost none of it, something is carrying
the difference to tank, and naming that branch turns the failure into a wiring
instruction. On benchmark 2 the planner had added a decompression valve nothing
required and the builder wired it from the work line straight to tank, so it
swallowed the whole 6.6 L/min and the table never moved. The diagnosis now reads:

> Phase 'lift_table_lift' cannot move the actuator: 'dcv_dec'
> (decompression_valve) is carrying 6.6 L/min to tank while the cylinder receives
> 7.9e-05 L/min. It is wired as a permanently open bypass around the actuator.
> Either remove it — if no requirement demands it — or take its inlet from the
> pump pressure line rather than from the work line.

A relief valve is deliberately never blamed: when the actuator cannot move, the
pump flow goes over the relief *by definition*, so blaming it reports the symptom
and hides the cause. A holding valve passing nothing while the actuator receives
nothing is reported as blocking that direction. Slow, runaway, cavitating and
stalled phases each get their own lever named.

Acceptance failures name the lever by what they measure — force is area ×
pressure, speed is flow ÷ area, drift is leak volume ÷ area — rather than
repeating one generic sentence.

**Over-declared analyses were making designs fail proofs nobody asked for.**
Deriving `leakage_transient` from any long hold made every ordinary clamp — which
holds with the pump running — fail a stored-energy proof; it now needs a *stated*
power-loss hold, not the verification window the lint supplies. `synchronization`
was derived from having two actuators, which demanded closed-loop position
hardware of a clamp-and-drill station that needs its axes *sequenced*, not
levelled; it now needs a synchronisation driver or a drift criterion.
`decompression_transient` was derived from the component being present rather
than from the requirement asking for it. Conversely `duty_cycle` was never
declared at all, so problems 3, 4 and 16 could not pass their coverage gate; it
is now declared from a stated cycle time.

**One capability set, not two.** `component_plan_check` derived required
capabilities from `derived_design_drivers` alone, while the simulation stage also
derived them from function flags such as `speed_load_independent`, `special_modes`,
interlocks and cleanliness class. So a capability could be enforced at the last
gate having never been asked of the planner — which is exactly how benchmark 1
failed `pressure_compensation_load_independence`. Both now call
`capabilities.required_capabilities()`.

**A missing motion is caught where it was made.** A declared motion phase with no
operating case was only detected at the simulation gate — benchmark 6's plan had
no lowering case at all, and nobody noticed the lift table could not come down
until two stages and several model calls later. `sizing_plan_errors` now requires
one case per declared motion, and the repair names the exact token to add
(`lift_hold_lowering`), so the sizing planner corrects it in its own retry.

### Routing and budgets

- One `BUDGETS` table. The planner used to be gated on the topology budget in
  one router and the plan budget in another; `max_sizing_rounds` defaulted to 3
  in one place and 2 in another.
- Warnings no longer make a design "fixable". A successful auto-repair left a
  note, the note was a warning, the warning counted as work, and the builder was
  asked to "fix" the sentence describing a repair — whose only available action
  was to undo it. Auto-repair notes are now a separate state key and are shown
  as "already applied, keep them".
- `route_after_simulation` checked the *topology* budget before returning to the
  *component planner*.
- Stall detection compares rule-and-target signatures at every stage, not raw
  strings at one.
- Owner-directed escalation: a failure only the planner can fix routes to the
  planner, not back to the builder.

### The semantic reviewer no longer has an unlimited veto

`pipeline_validation.py` says of itself that it "is the authority for whether
the pipeline may advance". The topology reviewer was overriding that: it only
runs *after* every deterministic check has passed, yet it was being asked to
re-check exactly those things, so its objections were false by construction. A
live run on benchmark 2 was blocked by four of them, including *"relief valve
'relief1' is not directly in the pressure line from the pump"* about a netlist
whose `pump1.P -> relief1.P` edge had just been placed deterministically.

Three changes: the reviewer is now told, explicitly and in detail, what has
already been proven and must not be re-litigated (and that connections marked
`auto-repaired` are correct); it is given the requirements to judge against and
told to reserve `error` for a named requirement the circuit will fail, with
`warning` for anything it merely prefers; and its veto is bounded — after
`MAX_REVIEWER_ONLY_ROUNDS` rounds where the gates were clean and only the
reviewer objected, the design proceeds with the objections recorded in
`auto_repairs` and surfaced in the result. A blocking `catalog_gap` is never
overruled this way, and a real structural error still blocks without limit.

The **simulation** reviewer had the same problem in a different form: on
benchmark 1 it raised an error because the clamp-force criterion was reported
`not_evaluated` at the simulation stage — when that criterion's own binding
assigns it to the *sizing* stage, where it had already passed. It is now told
that `not_evaluated` is never an error (the engine is deliberately honest about
what it did not measure, and a scenario reported that way is missing an *input*,
not a component), and its veto is bounded the same way.

### "No creep" read as an engineering statement, not a literal zero

`no_creep` was being turned into a 0.000 mm drift limit. Every real seat leaks a
little, so that is a requirement no hydraulic circuit can meet and the drift
check could never pass however good the design was — benchmark 1 failed on
0.637 mm against a limit of exactly zero. It is now read as *no perceptible
movement* and verified at 0.2 mm, tighter than the 2 mm ordinary hold, recorded
as an explicit assumption, and overridden by any stated tolerance. The design
that fails it still fails: the repair tells the planner to hold the clamp with a
leak-free pilot-operated check valve rather than the counterbalance cartridge.

### The dominant cause of an unsolvable circuit: two directional valves in series

A failure histogram over all 22 problems put `phase infeasible` far ahead of
everything else -- 23 occurrences across 12 problems. The root cause in most of
them was the same: the planner gave a function a system-wide proportional or
servo valve **and** a per-function DCV, so the supply ran P->A through the first
and B->T through the second and the actuator never saw the oil. On benchmark 12
the pump delivered 9.4 L/min, half went over the relief, and the cylinders
received 0.00014 L/min.

`component_plan_check` now errors when a function has more than one directional
element on its path (a `"system"`-scoped one counts, because it sits on every
function's path), the planner card states that a proportional valve REPLACES the
DCV rather than feeding it, and the phase diagnosis names both valves when it
happens anyway.

### The requirements critic cannot block a design forever either

The critic keeps finding new questions each round. Benchmark 11 answered six of
them across three rounds and was *still* refused at the requirements stage, so
nothing was ever designed. Once the clarification budget is spent **and** every
question actually asked has been answered, the design proceeds with the
outstanding questions carried into `open_questions` and a note on the record. An
unanswered critic still blocks, and a budget with rounds left still blocks — this
only stops the loop where answers were given and ignored.

### One missing input, supplied as a recorded assumption

`power_loss_hold` was reporting `not_evaluated` on every clamp because no
function stated a hold duration — the exact silent-gate failure
`requirements_lint.py` exists to prevent, and it was only *reporting* it. The
lint now supplies a 60 s verification window and a 2 mm drift tolerance when a
holding function states neither, records both as explicit `assumptions`, and
never overwrites a stated value. Neither is a performance target the user set;
they are the window the drift is integrated over, and without them nothing is
measured at all.

### One more persistence bug

An approved `plan_amendment` was merged into the component plan in place but
never written back to graph state, so the builder was asked to justify the same
addition on every round. `topology_validator_node` now returns the updated plan.

---

## 4. Physics and catalog gaps

**A comparator bug that failed every live design.** `Comparator` is a
`(str, Enum)`, and `str(Comparator.ge)` is `"Comparator.ge"`, not `">="`. A
criterion extracted by the live pipeline carries the enum member, so
`_compare()` matched no branch and **every acceptance check failed regardless of
the design**. Fixture tests never caught it because they pass literal strings.
Fixed in `hydraulic_engine/criteria.py` with a regression test.

**Three analyses that had no producer.** `benchmarks.PROFILES` demands
`transient` (problem 5), `emergency_stop` (21) and `leakage_transient` (15, 22).
Nothing ever emitted them, so those four failed their coverage gate however good
the design was. `hydraulic_engine/safety.py` implements them properly:

- `evaluate_leakage_transient` — pressure decay of the trapped column,
  `dp/dt = -β·Q_leak/V`, plus accumulator make-up down to whichever is higher of
  the precharge or the pressure the holding force needs.
- `evaluate_decompression_transient` — stored compression energy
  `E = V·Δp²/2β` and released volume `V·Δp/β`, metered through the decompression
  element; fails when the release is fast enough to shock the frame.
- `evaluate_emergency_stop` — sensed stop, de-energised spool centring on every
  directional valve, actuator-side holding on every axis, and a coasting
  distance from the fastest commanded motion.

**Catalog envelope.** The old catalog could not physically serve the large
machines: the largest line was 12.7 mm ID (~30 L/min at 4 m/s), the sequence
valve 60 L/min, the largest real pump 138 L/min, every real cylinder 250 bar,
and the minimum cylinder stroke 100 mm — which excluded every ordinary clamp.
`catalog_extensions.py` adds 65 parts (136 total): hoses and pipes to 51 mm ID,
NG16/NG25 directional and proportional valves, high-flow counterbalance,
sequence, flow-control and reducing valves, a 320 bar cylinder family and bores
to 500 mm, A4VSO-class pumps to 489 L/min, 160–1000 L reservoirs, 20–200 L
accumulators, and the cooler's missing heat-rejection rating (without which the
duty-cycle check could only ever return `not_evaluated`). Minimum strokes are
now 25 mm. Nothing existing was edited except the cooler rating and the stroke
minima; a test asserts extensions never shadow an original part.

This alone fixed benchmark 14's sizing, which had been failing on
`seq: flow capacity 60 < 159 L/min`.

A live run then showed three more machines above the extended envelope -- the
C-frame press, the injection clamp and the refuse packer need 589, 707 and
617 L/min at the ram -- so a top tier was added (A4VSO500/750 pumps, NG32
directional and proportional valves and relief, 1600-4000 L reservoirs, a
700 L/min over-centre cartridge and an 800 L/min decompression valve). All three
now size to `complete` with no unselectable component.

---

## 5. Tests

52 → **150 tests plus 173 subtests**. New coverage:

- every blocking error string is claimed by a design rule (AST-extracted);
- every rule produces a usable repair, and an error resolves to exactly one rule;
- cards are scoped, within budget, and silent when they do not apply;
- each auto-repair, including the C-port relocation, on the netlist that
  actually triggered it live;
- preflight never invents a load, a holding valve or a phase;
- catalog envelope per component class against the worst benchmark demand;
- the comparator-enum regression;
- the three new analyses, pass and fail, plus "declared but not evaluated is not
  credited";
- routing: warnings never cost a repair round, a planner-owned failure reaches
  the planner, the reviewer's veto is bounded but a blocking catalog gap is
  never overruled, and a stalled stage stops instead of looping.

## Honest limitations

Unchanged from before: no line compressibility or water hammer, no valve-spool
dynamics, no thermal balance, no structural stability or load charts, no
validated PLC code. The compliance screen remains a design-rule screening, not
certification. Profiles 13, 17, 19 and 20 still return `clarification_required`
by design — geometry, load distribution and the governing application standard
are genuinely required before responsible sizing, and the pipeline reports that
rather than inventing them.

The new catalog parts use published size-class figures for the named series;
every one carries a note that the exact order code and curves must be confirmed
against the current data sheet, and anything without a real series keeps the
`MODEL_` prefix that the compliance screen reports as an outstanding action.
