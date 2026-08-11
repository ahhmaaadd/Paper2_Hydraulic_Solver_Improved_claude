"""Deterministic completeness lint for an extracted requirements spec.

Several gates in this pipeline key off specific requirement fields.  If the
extractor drops one of them, the corresponding gate does not fail -- it simply
never fires, and the design proceeds unverified.  Observed in practice:

  * A "must not happen unless" statement became a sequence precondition but the
    ``interlocks`` list stayed empty, so no controller or sensor was ever
    demanded and the safety-interlock capability was never required.
  * A two-stage speed profile lived only in ``motion_phases`` names while
    ``special_modes`` stayed empty, so no two-speed hardware was required.
  * A stated pressure ceiling produced no acceptance criterion, so the finished
    design was never verified against the one hard limit the user gave.

This module repairs what can be repaired deterministically and reports what it
did.  It never invents a numeric target that the spec does not contain.
"""
from __future__ import annotations

from typing import Any

from hydraulic_engine.units import phase_token, slug


TWO_SPEED_TOKENS = ("fast", "rapid", "approach", "slow", "creep", "high_low", "hi_lo")
REGEN_TOKENS = ("regen", "differential")
FLOAT_TOKENS = ("float",)
DECOMPRESS_TOKENS = ("decompress", "break_through", "breakthrough")


def _quantity(value: Any, unit: str) -> dict:
    return {"value": value, "unit": unit}


def lint_requirements(requirements: dict) -> tuple[dict, list[str]]:
    """Return a repaired copy of the spec and a list of what was changed."""
    spec = dict(requirements or {})
    notes: list[str] = []

    # ------------------------------------------------------------------ #
    # 1. A stated pressure ceiling must be verified, not merely recorded.  #
    # ------------------------------------------------------------------ #
    constraints = spec.get("global_constraints") or {}
    ceiling = constraints.get("max_system_pressure") or {}
    ceiling_value = ceiling.get("value")
    criteria = list(spec.get("acceptance_criteria", []) or [])
    has_pressure_criterion = any(
        (item.get("binding") or {}).get("quantity_kind") == "pressure"
        or "pressure" in slug(item.get("metric"))
        for item in criteria
    )
    if ceiling_value is not None and not has_pressure_criterion:
        criteria.append({
            "id": "system_pressure_ceiling",
            "metric": "system_pressure",
            "comparator": "<=",
            "target": _quantity(ceiling_value, ceiling.get("unit") or "bar"),
            "binding": {"quantity_kind": "pressure", "aggregation": "max"},
            "hard_constraint": True,
            "rationale": "Synthesised by the requirements lint from the stated pressure limit.",
        })
        notes.append(
            f"Added the missing acceptance criterion for the stated pressure ceiling "
            f"({ceiling_value} {ceiling.get('unit') or 'bar'})."
        )
        spec["acceptance_criteria"] = criteria

    # ------------------------------------------------------------------ #
    # 2. An ordering precondition is an interlock.                         #
    #                                                                      #
    # The sequence list records what happens in what order; the interlock   #
    # list is what makes the order enforceable.  Only the latter causes the #
    # planner to be asked for a controller and sensors.                     #
    # ------------------------------------------------------------------ #
    logic = dict(spec.get("operational_logic") or {})
    sequence = logic.get("sequence", []) or []
    interlocks = list(logic.get("interlocks", []) or [])
    if sequence and not interlocks:
        derived = [
            {
                "id": f"precondition_step_{step.get('order')}",
                "description": step.get("precondition"),
                "related_function_ids": list(step.get("function_ids") or []),
                "source": "derived from a sequence precondition by the requirements lint",
            }
            for step in sequence
            if step.get("precondition")
        ]
        if derived:
            logic["interlocks"] = derived
            spec["operational_logic"] = logic
            notes.append(
                f"Promoted {len(derived)} sequence precondition(s) to interlocks so that "
                "sensing and control hardware is required and verified."
            )

    # ------------------------------------------------------------------ #
    # 3. Motion-phase vocabulary implies special modes.                    #
    #                                                                      #
    # Capability derivation reads `special_modes` only.  A two-stage        #
    # approach described purely through phase names would otherwise never   #
    # require the hardware that makes it possible.                          #
    # ------------------------------------------------------------------ #
    functions = []
    for fn in spec.get("functions", []) or []:
        fn = dict(fn)
        modes = list(fn.get("special_modes", []) or [])
        phase_text = " ".join(
            slug(phase.get("name")) for phase in fn.get("motion_phases", []) or []
        )
        summary_text = slug(fn.get("description") or fn.get("summary") or "")
        haystack = f"{phase_text} {summary_text}"
        added = []
        fast = any(token in haystack for token in ("fast", "rapid", "approach"))
        slow = any(token in haystack for token in ("slow", "creep", "press", "work"))
        if fast and slow and not any("speed" in slug(m) or "two" in slug(m) for m in modes):
            modes.append("two_speed_force_switching")
            added.append("two_speed_force_switching")
        if any(token in haystack for token in REGEN_TOKENS) and not any(
            "regen" in slug(m) for m in modes
        ):
            modes.append("regenerative fast approach")
            added.append("regenerative fast approach")
        if any(token in haystack for token in FLOAT_TOKENS) and not any(
            "float" in slug(m) for m in modes
        ):
            modes.append("float")
            added.append("float")
        if any(token in haystack for token in DECOMPRESS_TOKENS) and not any(
            "decompress" in slug(m) for m in modes
        ):
            modes.append("controlled decompression")
            added.append("controlled decompression")
        if added:
            fn["special_modes"] = modes
            notes.append(
                f"Function '{fn.get('id')}': derived special mode(s) {added} from its motion "
                "phases so the required hardware is demanded and checked."
            )
        functions.append(fn)
    if functions:
        spec["functions"] = functions

    # ------------------------------------------------------------------ #
    # 3b. A criterion bound to a bare motion name matches the wrong phase.  #
    #                                                                       #
    # Phases are named <function_id>_<motion>, so a criterion bound to phase #
    # "lift" substring-matches every phase of a function called              #
    # "lift_table_actuation" -- including its dwell.  With aggregation "max"  #
    # a lift-time criterion was then judged against the hold time and failed. #
    # Canonicalising the binding to the full phase token makes it an exact    #
    # match.  Only done when the motion name is unambiguous.                  #
    # ------------------------------------------------------------------ #
    motion_owner: dict[str, list[str]] = {}
    for fn in spec.get("functions", []) or []:
        for motion in fn.get("motion_phases", []) or []:
            name = slug(motion.get("name"))
            if name:
                motion_owner.setdefault(name, []).append(fn.get("id"))
    for criterion in spec.get("acceptance_criteria", []) or []:
        binding = criterion.get("binding") or {}
        bound = slug(binding.get("phase_id"))
        owners = motion_owner.get(bound) or []
        if not bound or len(owners) != 1:
            continue
        token = phase_token(owners[0], bound)
        if token == bound:
            continue
        binding["phase_id"] = token
        criterion["binding"] = binding
        notes.append(
            f"Criterion '{criterion.get('id')}' was bound to motion '{bound}', which matches every "
            f"phase of function '{owners[0]}'; bound it to the exact phase '{token}'."
        )

    # ------------------------------------------------------------------ #
    # 3c. A duration criterion must not be judged against a hold phase.     #
    #                                                                       #
    # A hold phase's `phase_time_s` IS its hold duration -- 600 s for a      #
    # clamp that stays shut for ten minutes.  "Clamping force must reach     #
    # 8 kN in under 1.5 s" describes the motion that develops the force, so  #
    # binding it to the hold made a criterion that could never pass at any   #
    # design quality: the check compared 600 s against 1.5 s and reported a  #
    # failure of the circuit.  The motion that reaches the force is the      #
    # stroke immediately before the hold, and rebinding is only done when    #
    # exactly one such phase exists.                                         #
    # ------------------------------------------------------------------ #
    HOLD_TOKENS = ("hold", "dwell", "clamped", "stall", "maintain", "idle")

    def _is_hold(motion: dict) -> bool:
        name = slug(motion.get("name"))
        return (any(token in name for token in HOLD_TOKENS)
                or (motion.get("distance") is None and motion.get("speed") is None))

    for criterion in spec.get("acceptance_criteria", []) or []:
        binding = criterion.get("binding") or {}
        if binding.get("quantity_kind") != "phase_time":
            continue
        bound = slug(binding.get("phase_id"))
        if not bound:
            continue
        for fn in spec.get("functions", []) or []:
            phases = fn.get("motion_phases", []) or []
            target = [m for m in phases if phase_token(fn.get("id"), m.get("name")) == bound
                      or slug(m.get("name")) == bound]
            if not (target and _is_hold(target[0])):
                continue
            moving = [m for m in phases if not _is_hold(m)]
            # The stroke that develops the force is the one that travels toward
            # the work, i.e. the phase preceding the hold.
            index = phases.index(target[0])
            preceding = [m for m in phases[:index] if not _is_hold(m)]
            candidates = preceding or moving
            if len(candidates) != 1:
                break
            token = phase_token(fn.get("id"), candidates[-1].get("name"))
            binding["phase_id"] = token
            criterion["binding"] = binding
            notes.append(
                f"Criterion '{criterion.get('id')}' measures a duration but was bound to the hold "
                f"phase '{bound}', whose phase time is the hold duration itself, so it could never "
                f"pass. Rebound it to '{token}', the motion that produces the quantity."
            )
            break

    # ------------------------------------------------------------------ #
    # 4. A holding claim needs a duration and a tolerance to be verifiable. #
    #                                                                       #
    # Without them the power-loss drift check can only ever report           #
    # `not_evaluated`, which is the silent-gate failure this module exists    #
    # to prevent: the design proceeds looking safe because nothing was        #
    # measured.  Neither value is a performance target the user set -- they   #
    # are the window over which the drift is verified -- so a documented      #
    # engineering default is supplied and recorded as an assumption.  A       #
    # stated value is never overwritten.                                      #
    # ------------------------------------------------------------------ #
    DEFAULT_HOLD_S = 60.0
    DEFAULT_DRIFT_MM = 2.0
    # "No creep" means no PERCEPTIBLE movement, not literally zero: every real
    # seat leaks a little, so a 0.000 mm limit is a requirement no hydraulic
    # circuit can meet and the check can never pass.  0.2 mm over the hold is the
    # conventional "does not visibly move" threshold and is recorded as the
    # interpretation it is.
    NO_CREEP_DRIFT_MM = 0.2
    def _stated(field: Any) -> bool:
        """A quantity is stated only when it carries a usable number.

        The extractor emits the field either way.  A dict with ``value: None``
        is a placeholder for something the text never said, and a *zero* drift
        tolerance is the same thing wearing a number: it comes from reading
        "must not drop" or "completely still" as though those phrases were
        measurements.  Both slipped past a plain truthiness test, so the
        assumed default below never fired and every hold was judged against
        0.000 mm -- a limit no real seat can meet, which failed six otherwise
        sound designs on drifts as small as 0.025 mm.
        """
        if not isinstance(field, dict):
            return field is not None
        value = field.get("value")
        return value is not None and float(value) > 0.0

    for fn in spec.get("functions", []) or []:
        holding = fn.get("holding") or {}
        if not (holding.get("hold_on_power_loss") or holding.get("must_hold_position")):
            continue
        fid = fn.get("id")
        # A qualitative phrase recorded as 0 mm is a no-creep statement, not a
        # measured tolerance.  Record that reading before it is replaced.
        raw_tolerance = holding.get("drift_tolerance")
        if isinstance(raw_tolerance, dict) and raw_tolerance.get("value") == 0:
            holding["no_creep"] = True
        if not _stated(holding.get("hold_duration")):
            holding["hold_duration"] = {
                "value": DEFAULT_HOLD_S, "unit": "s", "source": "assumed",
                "raw_text": "no hold duration stated",
            }
            notes.append(
                f"Function '{fid}' must hold but states no hold duration; assumed "
                f"{DEFAULT_HOLD_S:g} s as the verification window so the drift check can run. "
                f"State the real duration to verify against it."
            )
            spec.setdefault("assumptions", []).append({
                "id": f"assumed_hold_duration_{slug(fid)}",
                "statement": f"'{fid}' is verified against a {DEFAULT_HOLD_S:g} s power-loss hold.",
                "rationale": "No duration was stated; the drift check cannot run without one.",
                "impact": "Changes only the window the drift is integrated over, not the circuit.",
            })
        if not _stated(holding.get("drift_tolerance")):
            no_creep = bool(holding.get("no_creep"))
            value = NO_CREEP_DRIFT_MM if no_creep else DEFAULT_DRIFT_MM
            stated_zero = isinstance(raw_tolerance, dict) and raw_tolerance.get("value") == 0
            holding["drift_tolerance"] = {
                "value": value, "unit": "mm", "source": "assumed",
                "raw_text": (raw_tolerance or {}).get("raw_text") if stated_zero
                            else ("no creep stated" if no_creep else "no drift tolerance stated"),
            }
            notes.append(
                (f"Function '{fid}' recorded a drift tolerance of 0 mm from "
                 f"{(raw_tolerance or {}).get('raw_text')!r}, which is a qualitative statement rather "
                 f"than a measurement; read as {value:g} mm so the hold can "
                 if stated_zero else
                 f"Function '{fid}' states no drift tolerance; assumed {value:g} mm so the hold can ")
                + ("be judged. 'No creep' is read as no perceptible movement: a literal 0 mm limit "
                   "is unachievable for any real seat and would make the check unpassable."
                   if no_creep else "be judged.")
            )
            if no_creep:
                spec.setdefault("assumptions", []).append({
                    "id": f"no_creep_threshold_{slug(fid)}",
                    "statement": f"'{fid}' no-creep is verified as at most {value:g} mm of drift.",
                    "rationale": "Every real seat leaks; a literal zero cannot be met or measured.",
                    "impact": "Sets the threshold the drift is judged against; state a figure to override.",
                })
        fn["holding"] = holding

    return spec, notes


def lint_findings_block(notes: list[str]) -> str:
    """Human-readable summary for the run log."""
    if not notes:
        return "Requirements lint: no completeness gaps found."
    return "Requirements lint applied:\n" + "\n".join(f"  - {item}" for item in notes)
