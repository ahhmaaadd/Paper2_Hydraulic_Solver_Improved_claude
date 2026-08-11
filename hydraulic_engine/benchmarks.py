"""Coverage profiles for the 22 Paper 2 benchmark problem families.

The profiles are requirements gates, not canned answers.  They let a generated
design declare which benchmark family it addresses and receive a deterministic
capability/analysis-mode coverage report.
"""
from __future__ import annotations

from typing import Any

from .capabilities import CAPABILITY_COMPONENTS
from .types import CheckStatus
from .units import slug


PROFILES: dict[int, dict[str, Any]] = {
    1: {"name": "CNC clamping fixture", "capabilities": ["load_holding", "pressure_limiting_stall"], "modes": ["steady_motion", "hold"]},
    2: {"name": "single-cylinder lift table", "capabilities": ["load_holding", "counterbalance_overrunning", "pressure_limiting_stall"], "modes": ["steady_motion", "power_loss", "hose_burst"]},
    3: {"name": "high-cycle horizontal pusher", "capabilities": ["pressure_limiting_stall"], "modes": ["steady_motion", "duty_cycle"]},
    4: {"name": "high-low log splitter", "capabilities": ["two_speed_force_switching", "pressure_limiting_stall"], "modes": ["hybrid_sequence", "duty_cycle"]},
    5: {"name": "C-frame forming press", "capabilities": ["two_speed_force_switching", "controlled_decompression", "pressure_limiting_stall"], "modes": ["hybrid_sequence", "transient"]},
    6: {"name": "suspended vertical load", "capabilities": ["load_holding", "counterbalance_overrunning"], "modes": ["steady_motion", "power_loss", "hose_burst"]},
    7: {"name": "forklift mast", "capabilities": ["load_holding", "pressure_compensation_load_independence", "filtration"], "modes": ["hybrid_sequence", "power_loss", "emergency_manual"]},
    8: {"name": "clamp-and-drill sequence", "capabilities": ["safety_interlock", "two_speed_force_switching"], "modes": ["control_logic", "hybrid_sequence"]},
    9: {"name": "injection-molding movements", "capabilities": ["safety_interlock", "two_speed_force_switching", "load_holding"], "modes": ["control_logic", "hybrid_sequence", "hold"]},
    10: {"name": "refuse-truck packing sequence", "capabilities": ["safety_interlock", "pressure_limiting_stall"], "modes": ["control_logic", "hybrid_sequence"]},
    11: {"name": "deep-drawing press", "capabilities": ["safety_interlock", "two_speed_force_switching", "controlled_decompression"], "modes": ["control_logic", "hybrid_sequence"]},
    12: {"name": "two-cylinder platform lift", "capabilities": ["synchronization", "load_holding", "counterbalance_overrunning"], "modes": ["multi_actuator", "power_loss"]},
    13: {"name": "four-point synchronized heavy lift", "capabilities": ["synchronization", "load_holding", "counterbalance_overrunning"], "modes": ["multi_actuator", "hose_burst", "closed_loop"], "clarifications": ["support geometry and actuator mounting", "load distribution at each lift point", "allowable working pressure and governing lifting standard"]},
    14: {"name": "regenerative press approach", "capabilities": ["regeneration_fast_approach", "two_speed_force_switching", "pressure_limiting_stall"], "modes": ["hybrid_sequence", "regeneration"]},
    15: {"name": "power-loss clamp", "capabilities": ["load_holding", "energy_storage_peak_flow", "stored_energy_isolation"], "modes": ["power_loss", "leakage_transient"]},
    16: {"name": "accumulator peak-flow station", "capabilities": ["energy_storage_peak_flow", "stored_energy_isolation"], "modes": ["accumulator_transient", "duty_cycle"]},
    17: {"name": "excavator front functions", "capabilities": ["flow_priority_sharing", "pressure_compensation_load_independence", "load_holding", "counterbalance_overrunning"], "modes": ["multi_actuator", "hose_burst"], "clarifications": ["boom, arm and bucket geometry", "load cases and required speeds", "pump/engine power envelope"]},
    18: {"name": "multi-function forklift", "capabilities": ["flow_priority_sharing", "pressure_compensation_load_independence", "load_holding"], "modes": ["multi_actuator", "emergency_manual"]},
    19: {"name": "telehandler boom", "capabilities": ["pressure_compensation_load_independence", "load_holding", "counterbalance_overrunning", "float_mode"], "modes": ["multi_actuator", "hose_burst", "float"], "clarifications": ["boom geometry and load moment envelope", "function speeds and pump power"]},
    20: {"name": "mobile telescopic crane", "capabilities": ["pressure_compensation_load_independence", "load_holding", "counterbalance_overrunning"], "modes": ["multi_actuator", "hose_burst"], "clarifications": ["luffing and telescope geometry", "load chart and stability envelope", "jurisdiction and applicable crane standard edition"]},
    21: {"name": "automatic vertical baler", "capabilities": ["safety_interlock", "pressure_limiting_stall", "load_holding"], "modes": ["control_logic", "hybrid_sequence", "emergency_stop"]},
    22: {"name": "automatic die change and clamping", "capabilities": ["synchronization", "safety_interlock", "load_holding", "energy_storage_peak_flow", "stored_energy_isolation"], "modes": ["multi_actuator", "control_logic", "power_loss", "leakage_transient"]},
}


# Modes that a plan can only claim by declaring a string.  They are credited
# only when a deterministic check actually evaluated them, which the caller
# supplies as `evaluated_scenarios`.  Without this, a planner could satisfy the
# coverage gate by writing tokens it never had to justify.
DECLARATION_BACKED_MODES = {
    "duty_cycle", "emergency_manual", "emergency_stop", "leakage_transient",
    "float", "closed_loop", "regeneration", "transient", "decompression_transient",
}

# Scenario names the engine evaluates, mapped to the analysis-mode vocabulary
# the profiles are written in.  `decompression_transient` is the scenario the
# solver runs; `transient` is what problem 5's profile asks for.
SCENARIO_MODE_ALIASES = {
    "power_loss_hold": "power_loss",
    "runaway_on_hose_burst": "hose_burst",
    "decompression_transient": "transient",
    "accumulator_peak_flow": "accumulator_transient",
}


def _present_modes(plan: dict, topology: dict,
                   evaluated_scenarios: set[str] | None = None) -> set[str]:
    phases = plan.get("phases", []) or []
    declared = {slug(x) for x in plan.get("scenarios", []) or []}
    evaluated = {slug(x) for x in (evaluated_scenarios or set())}
    # A declared scenario counts only if something evaluated it.  Declarations
    # with no backing check are dropped here and surfaced separately.
    scenarios = {
        name for name in declared
        if name not in DECLARATION_BACKED_MODES or name in evaluated
    }
    modes = set(scenarios)
    # An analysis that actually ran is evidence in its own right, whatever the
    # plan called it.  Aliases are applied only to scenarios that survived the
    # declaration filter or were genuinely evaluated, so a mode can never be
    # credited by writing a token.
    for scenario, mode in SCENARIO_MODE_ALIASES.items():
        if scenario in modes or scenario in evaluated:
            modes.add(mode)
    if phases: modes.add("steady_motion")
    if len(phases) > 1: modes.add("hybrid_sequence")
    if any(len(p.get("actuator_ids") or []) > 1 for p in phases): modes.add("multi_actuator")
    if any(p.get("is_hold") for p in phases): modes.add("hold")
    if any((p.get("component_states") or {}).get(k) in {"regen", "regenerative"} for p in phases for k in (p.get("component_states") or {})): modes.add("regeneration")
    if any(p.get("control_strategy") == "closed_loop_position" for p in phases): modes.add("closed_loop")
    if any((p.get("component_states") or {}).get(k) in {"float", "float_centre"}
           for p in phases for k in (p.get("component_states") or {})):
        modes.add("float")
    types = {c.get("comp_type") for c in topology.get("components", []) or []}
    if types & {"controller", "safety_controller"}: modes.add("control_logic")
    if "accumulator" in types: modes.add("accumulator_transient")
    return modes


def assess_profile(problem_id: int, topology: dict, plan: dict,
                   evaluated_scenarios: set[str] | None = None) -> dict[str, Any]:
    if problem_id not in PROFILES:
        return {"problem_id": problem_id, "status": CheckStatus.UNSUPPORTED.value,
                "detail": "unknown Paper 2 benchmark problem id"}
    profile = PROFILES[problem_id]
    types = {c.get("comp_type") for c in topology.get("components", []) or []}
    missing_capabilities = []
    capability_evidence = []
    for capability in profile["capabilities"]:
        expected = CAPABILITY_COMPONENTS.get(capability, set())
        present = sorted(types & expected)
        capability_evidence.append({"capability": capability, "present": present,
                                    "expected": sorted(expected)})
        if not present: missing_capabilities.append(capability)
    present_modes = _present_modes(plan, topology, evaluated_scenarios)
    missing_modes = sorted(set(profile["modes"]) - present_modes)
    declared_only = sorted(
        {slug(x) for x in plan.get("scenarios", []) or []}
        & set(profile["modes"])
        & DECLARATION_BACKED_MODES
        - {slug(x) for x in (evaluated_scenarios or set())}
    )
    status = CheckStatus.FAIL if missing_capabilities or missing_modes else CheckStatus.PASS
    workflow_status = "clarification_required" if profile.get("clarifications") and status != CheckStatus.FAIL else status.value
    return {
        "problem_id": problem_id, "name": profile["name"], "status": workflow_status,
        "missing_capabilities": missing_capabilities, "missing_analysis_modes": missing_modes,
        "capability_evidence": capability_evidence,
        "declared_but_unevaluated_modes": declared_only,
        "required_clarifications": profile.get("clarifications", []),
        "detail": "profile gates coverage; it does not certify the resulting machine",
    }
