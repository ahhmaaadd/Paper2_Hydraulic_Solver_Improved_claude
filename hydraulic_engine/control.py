"""Structural validation for hydraulic sequence and safety-control intent.

This does not execute PLC code or calculate ISO 13849 Performance Level.  It
checks that a proposed phase plan respects the declared sequence and that
preconditions/interlocks have explicit sensing, logic and signal connections.
"""
from __future__ import annotations

from typing import Any

from .types import CheckStatus


SENSOR_TYPES = {"pressure_switch", "pressure_sensor", "position_sensor", "limit_switch"}
CONTROLLER_TYPES = {"controller", "safety_controller"}
ACTUATED_TYPES = {"dcv", "proportional_dcv", "servo_valve", "unloading_valve", "logic_valve"}


def verify_control_logic(topology: dict, plan: dict, requirements: dict) -> dict[str, Any]:
    components = {c.get("id"): c for c in topology.get("components", []) or []}
    types = {c.get("comp_type") for c in components.values()}
    signal_connections = [c for c in topology.get("connections", []) or [] if c.get("line") == "signal"]
    controllers = {cid for cid, c in components.items() if c.get("comp_type") in CONTROLLER_TYPES}
    sensors = {cid for cid, c in components.items() if c.get("comp_type") in SENSOR_TYPES}
    sensor_to_logic = {
        c.get("from_component") for c in signal_connections
        if c.get("from_component") in sensors and c.get("to_component") in controllers
    } | {
        c.get("to_component") for c in signal_connections
        if c.get("to_component") in sensors and c.get("from_component") in controllers
    }
    logic_to_actuator = {
        c.get("to_component") for c in signal_connections
        if c.get("from_component") in controllers and components.get(c.get("to_component"), {}).get("comp_type") in ACTUATED_TYPES
    } | {
        c.get("from_component") for c in signal_connections
        if c.get("to_component") in controllers and components.get(c.get("from_component"), {}).get("comp_type") in ACTUATED_TYPES
    }

    logic = requirements.get("operational_logic") or {}
    sequence = sorted(logic.get("sequence", []) or [], key=lambda x: x.get("order", 0))
    interlocks = logic.get("interlocks", []) or []
    safety = requirements.get("safety_requirements", []) or []
    needs_safety_logic = bool(interlocks or any(x.get("category") == "emergency_stop" for x in safety))
    checks = []

    phase_functions = []
    for phase in plan.get("phases", []) or []:
        ids = phase.get("actuator_ids") or [phase.get("actuator_id")]
        phase_functions.append({components.get(cid, {}).get("function_id") for cid in ids if cid})

    if sequence:
        # A declared cycle is not a phase list.  It describes what the machine
        # does, and much of that is not motion: "system receives signal to push
        # part", "wait for the operator", "part detected".  Consuming one phase
        # per step made those steps eat the real motions and pushed everything
        # after them out of position -- a three-step cycle with one signalling
        # step failed against a perfectly correct two-phase simulation.
        #
        # So the check verifies ORDER, which is what the requirement actually
        # constrains, rather than one-to-one coverage.  An inversion is
        # unambiguous: two steps where the later one's motions all happen before
        # the earlier one's.  A step with no phase at all is reported separately
        # and does not block, because it is usually a control event.
        step_phases: list[tuple[dict, set[str], list[int]]] = []
        for step in sequence:
            required = set(step.get("function_ids") or [])
            indices = [i for i, functions in enumerate(phase_functions)
                       if required and required <= functions]
            step_phases.append((step, required, indices))

        inversions = []
        for a in range(len(step_phases)):
            for b in range(a + 1, len(step_phases)):
                earlier, _, earlier_idx = step_phases[a]
                later, _, later_idx = step_phases[b]
                if not (earlier_idx and later_idx):
                    continue
                if max(later_idx) < min(earlier_idx):
                    inversions.append({
                        "declared_first": earlier.get("order"),
                        "declared_second": later.get("order"),
                        "detail": (f"every simulated phase for step {later.get('order')} runs before "
                                   f"every phase for step {earlier.get('order')}"),
                    })
        unsimulated = [
            {"order": step.get("order"), "functions": sorted(required)}
            for step, required, indices in step_phases if required and not indices
        ]
        checks.append({
            "check": "declared_sequence_order",
            "status": (CheckStatus.PASS if not inversions else CheckStatus.FAIL).value,
            "detail": ("simulation phases preserve the declared function order"
                       if not inversions else f"steps simulated out of order: {inversions}"),
        })
        if unsimulated:
            checks.append({
                "check": "sequence_steps_without_a_phase",
                "status": CheckStatus.NOT_EVALUATED.value,
                "detail": (f"no simulated phase corresponds to {unsimulated}; this is expected for a "
                           "signalling, waiting or detection step, and is only a gap if one of these "
                           "describes an actuator motion the simulation omits"),
            })
        preconditions = [x for x in sequence if x.get("precondition")]
        if preconditions:
            checks.append({
                "check": "sequence_precondition_feedback",
                "status": (CheckStatus.PASS if sensor_to_logic else CheckStatus.FAIL).value,
                "detail": f"preconditions={len(preconditions)}, sensors connected to logic={sorted(sensor_to_logic)}",
            })

    if needs_safety_logic:
        structural = bool(controllers and sensors and sensor_to_logic and logic_to_actuator)
        checks.append({
            "check": "safety_interlock_architecture",
            "status": (CheckStatus.PASS if structural else CheckStatus.FAIL).value,
            "detail": f"controllers={sorted(controllers)}, sensors={sorted(sensors)}, monitored sensors={sorted(sensor_to_logic)}, controlled valves={sorted(logic_to_actuator)}",
        })
        checks.append({
            "check": "safety_control_performance_level",
            "status": CheckStatus.NOT_EVALUATED.value,
            "detail": "PLr/category/MTTFd/DCavg/CCF/PFHd and validated safety software are outside the hydraulic netlist",
        })

    verdict = "fail" if any(c["status"] == "fail" for c in checks) else \
              "incomplete" if any(c["status"] in {"not_evaluated", "unsupported"} for c in checks) else "pass"
    return {"verdict": verdict, "checks": checks}
