# The physics round: why good circuits were failing

Diagnosis started from `runs/20260729-141332`, a full 22-problem run that reached
**1/22**. Bucketing every failure produced one dominant finding:

> **29 of the 30 non-converged simulation phases were solver artefacts, not design
> failures.** Several of those circuits were reaching 99% of their target speed.

A phase that does not converge is reported as `infeasible`, which reads as "this
circuit cannot do the job". The agents were then sent to repair circuits that were
already correct, burned their repair rounds, and the run ended blocked. Four
independent modelling faults produced that, and each one failed *silently* — the
phase came back with no diagnostic at all.

Everything below is verified against the captured artifacts of that run, not
against fixtures. `tests/test_network_physics.py` holds the regressions.

---

## The four modelling faults

### 1. An idle axis's valve was modelled wide open

`hydraulic_engine/network.py`

A directional valve with no entry in the phase's `component_states` defaulted to
the phase direction — fully open. Every simulation plan names only the valve of
the axis that moves, which is correct, so on a multi-axis machine every *other*
valve was passing supply into a cylinder the phase does not drive. The surplus
had nowhere to go, KCL could not balance, and no phase could solve.

An uncommanded spool is centred. A valve now follows the phase direction only when
it serves an actuator that actually moves in that phase — decided by `function_id`,
falling back to a walk from the cylinder through the elements that legitimately sit
on a work line. `held_actuator_ids` are deliberately excluded: a held axis is held,
not driven.

Affected b10, b11, b12, b18, b20, b22 — every multi-actuator problem.
**b20 went from 4 non-converged phases to 6/6 converged.**

### 2. A metering element was modelled as a flow source

`hydraulic_engine/steady.py`

`kind="meter"` had the residual `q - q_set = 0`. That does not limit flow, it
*forces* it: a flow-control valve, a commanded proportional spool or a priority
valve became a flow source in the middle of the circuit, so any line that had to
carry something other than the valve's setting made the system over-determined and
unsolvable.

A real metering element has two regimes and exactly one is active: below the
setting it is wide open and behaves as an orifice (`dp = k·q|q|`); at the setting
it regulates and absorbs the surplus pressure (`dp ≥ k·q|q|`). That is the
complementarity `(q_set − q) ≥ 0`, `(dp − k·q|q|) ≥ 0`, one of them zero — the same
Fischer-Burmeister form already used for the relief and check valves.

Affected b02, b03, b04, b05, b16, b18, b22.

### 3. Only the holding valve bolted to the cylinder counted as facing the return

`hydraulic_engine/network.py`

Facing was decided by `n_c == returning_net` — identity with the cylinder's return
node. A pilot check for a leak-free hold *plus* a counterbalance for controlled
lowering is ordinary practice, and in that pair the outer valve is one node further
out. It was read as forward-facing, allowed no reverse flow, and silently blocked
the entire return: the circuit solved with the actuator stationary and the whole
supply going over the relief.

Facing is relative position, not identity. A breadth-first hop count from the
cylinder's return node outward now decides it: the valve faces the return when its
C side is nearer the cylinder than its V side.

**b06 and b21 went from a blocked lowering stroke to all phases converged.**

### 4. Components shorted across a single node

`pipeline_validation.py` (new gate), `gate_preflight.py` (auto-repair)

Three separate times in one run, the builder wired an element in series *and* left
the original direct edge in place, so both of the element's ports landed on one
node. It then regulated nothing — flow took the bypass — and the phase failed to
solve with no hint that wiring was the cause.

The gate names the component and the repair says which edge to delete. The
auto-repair removes the bypass only when the element sits unambiguously between one
upstream component and one downstream component; when both ports land on the same
neighbour there is no single correct removal, so it is left to the builder with the
gate reporting it. A relief valve sharing the pump node is never touched.

Affected b03, b09, b12.

---

## Requirements that no circuit could satisfy

### A qualitative phrase recorded as a number

`requirements_lint.py`

The extractor turned "must not drop", "completely still" and "no drift" into
`drift_tolerance = 0.0 mm` with `source: explicit`. The lint only filled *absent*
values, so a literal zero sailed through and the power-loss hold was judged against
0.000 mm — a limit no real seat can meet. Benchmark 21 was failed on **0.025 mm** of
drift over a 60-second hold, which is an excellent hold.

A zero tolerance is now read as the no-creep statement it is and replaced with the
0.2 mm "does not visibly move" threshold, recorded as an assumption with the
original wording preserved. The same fix covers a `hold_duration` present with
`value: null`, which passed the old truthiness test just as easily.

Affected b01, b02, b06, b16, b20, b21.

### A duration criterion bound to a hold phase

`requirements_lint.py`

"Clamping force must reach 8 kN in less than 1.5 s" was bound to the *hold* phase,
whose `phase_time_s` is the hold duration itself — 600 s. The check compared 600
against 1.5 and reported the circuit at fault. Unpassable at any design quality.

A `phase_time` criterion bound to a hold phase is rebound to the stroke that
produces the quantity, and only when exactly one candidate exists.

Affected b01 in both runs.

### A cycle description is not a phase list

`hydraulic_engine/control.py`

`declared_sequence_order` consumed one simulated phase per declared step. Real cycle
descriptions contain steps that are not motions — "system receives signal to push
part", "part detected on conveyor". Those steps ate the real motions and pushed
everything after them out of position, so a correct two-phase simulation failed a
three-step cycle.

The check now verifies **order**, which is what the requirement constrains, rather
than one-to-one coverage. An inversion is unambiguous: two steps where every phase
of the later one runs before every phase of the earlier one. A step with no phase is
reported separately and does not block.

Across both full runs this went from **5 blocking failures to 1**, and the one that
remains (b22) is a genuine inversion.

---

## Sizing and design errors now caught

### The return flow was dropped whenever a case gave a time instead of a speed

`sizing_engine.py`

`return_flow_lpm` was computed only from a speed; with a time target it became
`None` and everything on the discharge line was sized on the inlet flow alone. On
retract the cap side pushes out *more* than the annulus takes in, so a 40 L/min DCV
was selected for a line that had to pass 40.5. The flow variable pinned at its bound
and the phase reported `infeasible`.

The ratio is fixed geometry, so it is now derived rather than dropped.

### Cylinders on one axis fed from opposing work ports

`pipeline_validation.py`

A two-cylinder platform lift had one cylinder's cap side on the valve's A port and
the other's on B, so "raise" extended one and retracted the other. They fought, one
cavitated, the other stalled, and the phase reported `infeasible`. New blocking gate
plus rule `NB-SYNC-SIDES`. The walk passes through the holding valves, because the
directional valve is never on the cylinder's own node once a counterbalance sits
between them.

### A rapid stroke carrying the full process force

`gate_preflight.py`, rule `SZ-RAPID-LOAD`

Benchmark 9 asked a 1500 kN clamp to close at 0.15 m/s *at full tonnage*. Force sets
the piston area and area × speed sets the flow, so that sizes the supply for the
product of the two: **1432 L/min**, and every component in the circuit came back "no
catalog part fits" — a catalog complaint standing in for a sizing mistake. Real
presses and moulding machines close fast at near-zero force and build force
afterwards, which is precisely why the two phases are described separately.

Advisory rather than blocking: a suspended load is heavy whatever speed it rises at,
and that is the designer's call. Rapid is decided by speed and direction, not by the
case name, because every case of one actuator repeats the function name — a
name-based test misses exactly the case that matters. It fires on b09 alone across
all 44 captured sizing plans.

### Synchronisation drift of 3.2×10⁸ mm

`solver_model.py`

A stalled branch has `phase_time = stroke / ~0`, i.e. millions of seconds.
Multiplying that by the speed spread produced a reported drift of 324,814,382 mm,
which told the reader nothing and buried the real finding: one cylinder never moved.
Drift is now left unevaluated when any branch is degenerate, and the branch failure
is named on its own.

---

## Gates that no netlist could pass

### A position sensor had nothing that could drive it

`tools.py`, `hydraulic_engine/network.py`, `gate_preflight.py`

The interlock gate demands a monitored input onto the sensor — a non-signal edge
onto its `P` or `MECH` port. A `position_sensor`'s input port is `MECH`, and
`cylinder` had only `A` and `B`. **No component in the model had anything that
could connect to a MECH port**, so an interlock realized with a position sensor or
limit switch was unsatisfiable. Benchmarks 11, 13 and 22 spent all six build rounds
failing it.

`cylinder.MECH` now exists as the mechanical mounting point. It carries
`line='mechanical'`, is excluded from every flow calculation, and is optional so an
unmonitored cylinder is not flagged. The auto-repair wires it when exactly one
cylinder is the obvious subject, and the controller→valve edge is now chosen from
the interlock's own `related_function_ids` rather than only when the machine has a
single valve — which is why it never fired on a real multi-axis machine.

b11 and b22 clear the gate. b13 does not, and correctly so: one position sensor for
four synchronized cylinders is genuinely ambiguous, and the synchronisation repair
already says it needs one per axis.

### A decompression valve was a permanent hole in the work line

`hydraulic_engine/network.py`

A decompression valve is *commanded* — opened for the controlled release at the top
of the cycle, shut otherwise. It was compiled as a live relief in every phase. In
benchmark 2 the selected part cracks at **20 bar** and sat on a line that needs
50 bar to lift its load, so it passed the entire pump flow straight to tank and the
table could never rise. It now contributes a branch only when the phase names it
open. An unloading valve genuinely is pressure-triggered and keeps relief
behaviour, but now defaults to the system setting instead of an arbitrary 50 bar.

Re-simulating b02's captured design: all three phases converge, lifting at
0.139 m/s where it had stalled at 0.

### Supply taken from a dump port

`pipeline_validation.py`, rule `NB-SUPPLY-PORT`

Benchmark 16 fed a proportional valve's `P` from an accumulator safety block's `T`
— the port that exists to bleed the accumulator to tank. Component connectivity is
satisfied, so the "no path to a pump" check passed, but no branch carries flow that
way and the axis silently never moved. A `T` port is a destination; nothing
downstream is supplied from one.

---

## Measured effect

### End to end

A full live run on the fixed build is `runs/v2`:

| | before (`runs/20260729-141332`) | after (`runs/v2`) |
|---|---|---|
| validated designs | **1 / 22** | **5 / 22** |
| reached sizing | 15 | 17 |
| reached simulation | 13 | 15 |
| non-converged phases | 30 | 14 |
| — of those, solver artefacts | 29 | 9 |
| blocking `declared_sequence_order` | 5 | 1 |

The validated set changed as well as grew: b01, b04, b08, b15 and b21 pass where
only b07 did before. No single failure class dominates any more — the remaining
17 spread across wiring, catalog envelope, drift, and coverage roughly evenly.

`runs/v3` was started on the build that also contains the interlock, decompression
and supply-port fixes above, but **every problem errored at the first model call**:
the Aalto gateway returned `403 Caller IP address is not allowed`, i.e. the VPN had
dropped. That run measures nothing and its directory should be ignored. The three
fixes are verified against the captured `runs/v2` artifacts and by
`tests/test_network_physics.py`, but **they have not yet been measured end to end.**

### Per problem

Re-simulating the captured artifacts of `runs/20260729-141332` with the fixed
engine, counting only problems that reached simulation:

| | before | after |
|---|---|---|
| b02 | 2 phases infeasible | 3/3 converged |
| b04 | 1 infeasible | 3/3 converged |
| b06 | lowering stroke blocked | 3/3 converged |
| b16 | 1 infeasible | 2/2 converged |
| b20 | 4 infeasible | 6/6 converged |
| b21 | retract blocked | 3/3 converged |
| b22 | 1 infeasible | 2/2 converged |

b05's remaining failures became *honest*: the phases converge, and the circuit is
reported as unable to reach the approach speed because the pump is too small — which
is true, and which the repair text already says how to fix.

Test suite: **179 passing**, up from 150.

---

## What this does not fix

- **b11, b18, b19** never produced a valid netlist; their cylinders are unwired, so
  nothing downstream is meaningful. They fail at the topology gate, which is correct.
- **The catalog envelope** genuinely does not reach b13's 5000 kN cylinder.
- **Power-loss drift** still fails on b02, b06, b20, b22 — but now against a
  reachable 0.2 mm rather than an impossible 0.0 mm, and the repair names the fix
  (a leak-free pilot-operated check on the load-carrying port). That is a real
  design finding the agents can now act on.
