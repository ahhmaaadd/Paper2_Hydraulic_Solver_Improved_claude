from __future__ import annotations

from typing import Any

from .types import CheckStatus
from .units import slug


CAPABILITY_COMPONENTS = {
    "load_holding": {"pilot_check_valve", "counterbalance_valve", "hose_rupture_valve"},
    "counterbalance_overrunning": {"counterbalance_valve", "hose_rupture_valve"},
    "regeneration_fast_approach": {"dcv", "logic_valve"},
    "energy_storage_peak_flow": {"accumulator"},
    "synchronization": {"flow_divider_combiner", "servo_valve", "proportional_dcv"},
    "pressure_compensation_load_independence": {"pressure_comp_flow_control", "servo_valve", "proportional_dcv"},
    "flow_priority_sharing": {"priority_valve"},
    "two_speed_force_switching": {
        "unloading_valve", "sequence_valve", "logic_valve", "proportional_dcv", "servo_valve"
    },
    "pressure_limiting_stall": {"relief_valve"},
    "controlled_decompression": {"decompression_valve", "logic_valve"},
    "stored_energy_isolation": {"accumulator_safety_block"},
    "filtration": {"filter"},
    "float_mode": {"dcv", "proportional_dcv"},
    "safety_interlock": {"safety_controller", "controller"},
}


def required_capabilities(requirements: dict) -> set[str]:
    result = {x.get("capability") for x in requirements.get("derived_design_drivers", []) or [] if x.get("capability")}
    for fn in requirements.get("functions", []) or []:
        if (fn.get("holding") or {}).get("must_hold_position"): result.add("load_holding")
        if fn.get("speed_load_independent"): result.add("pressure_compensation_load_independence")
        for mode in fn.get("special_modes", []) or []:
            token = slug(mode)
            if "float" in token: result.add("float_mode")
            if "regen" in token or "fast_approach" in token: result.add("regeneration_fast_approach")
            if "decompress" in token: result.add("controlled_decompression")
    logic = requirements.get("operational_logic") or {}
    if logic.get("interlocks"): result.add("safety_interlock")
    constraints = requirements.get("global_constraints") or {}
    if constraints.get("fluid_cleanliness"): result.add("filtration")
    return result


def assess(topology: dict, sizing: dict, requirements: dict) -> dict[str, Any]:
    components = topology.get("components", []) or []
    by_id = {c.get("id"): c for c in components}
    types = {c.get("comp_type") for c in components}
    selected = {c.get("component_id"): c for c in sizing.get("components", []) or []}
    checks = []
    for capability in sorted(required_capabilities(requirements)):
        expected = CAPABILITY_COMPONENTS.get(capability, set())
        present = sorted(types & expected)
        status = CheckStatus.PASS if present else CheckStatus.UNSUPPORTED if not expected else CheckStatus.FAIL
        detail = f"present component classes: {present}" if present else f"requires one or more of {sorted(expected)}"
        if capability == "load_holding":
            target_functions = {
                fn.get("id") for fn in requirements.get("functions", []) or []
                if any(
                    (fn.get("holding") or {}).get(key)
                    for key in ("must_hold_position", "no_creep", "hold_on_power_loss", "retain_on_hose_burst")
                )
            }
            target_functions.update(
                fid
                for driver in requirements.get("derived_design_drivers", []) or []
                if driver.get("capability") == "load_holding"
                for fid in driver.get("related_function_ids", []) or []
            )
            protected: dict[str, bool] = {}
            for actuator in components:
                if (
                    actuator.get("comp_type") != "cylinder"
                    or actuator.get("function_id") not in target_functions
                ):
                    continue
                aid = actuator.get("id")
                adjacent = False
                for connection in topology.get("connections", []) or []:
                    endpoints = (
                        (
                            connection.get("from_component"),
                            connection.get("to_component"),
                            connection.get("to_port"),
                        ),
                        (
                            connection.get("to_component"),
                            connection.get("from_component"),
                            connection.get("from_port"),
                        ),
                    )
                    if any(
                        left == aid
                        and by_id.get(right, {}).get("comp_type") in expected
                        and right_port == "C"
                        for left, right, right_port in endpoints
                    ):
                        adjacent = True
                        break
                protected[str(aid)] = adjacent
            status = (
                CheckStatus.PASS
                if protected and all(protected.values())
                else CheckStatus.FAIL
            )
            detail = f"actuator-side protection by required function: {protected}"
        if capability == "energy_storage_peak_flow" and "accumulator" in types and "accumulator_safety_block" not in types:
            status = CheckStatus.FAIL
            detail += "; stored-energy isolation is also missing"
        if capability == "safety_interlock":
            sensors = types & {"pressure_switch", "pressure_sensor", "position_sensor", "limit_switch"}
            if present and not sensors:
                status = CheckStatus.FAIL; detail += "; no monitored sensor/input element"
        checks.append({"capability": capability, "status": status.value, "detail": detail,
                       "required_component_types": sorted(expected), "present_component_types": present})
    verdict = "fail" if any(x["status"] in {"fail", "error"} for x in checks) else \
              "incomplete" if any(x["status"] in {"not_evaluated", "unsupported"} for x in checks) else "pass"
    return {"verdict": verdict, "checks": checks}
