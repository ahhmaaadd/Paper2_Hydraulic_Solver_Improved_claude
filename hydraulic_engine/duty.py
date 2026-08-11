"""Deterministic evaluation of duty-cycle and emergency-operation scenarios.

These two scenarios used to be satisfied by the presence of a string in the
simulation plan.  Declaring a mode is not evidence that the mode was analysed,
so both are computed here from data the pipeline already has.  Anything that
still cannot be computed is reported as ``declared_not_evaluated`` rather than
silently counting as coverage.
"""
from __future__ import annotations

from typing import Any

from .types import CheckStatus


# Continuous power that a plain (unassisted) reservoir can reject, expressed as
# a fraction of the input power.  A steel tank of the usual 3x-flow size sheds
# roughly this much through its walls in still air; anything beyond it needs a
# cooler.  This is a screening figure, not a thermal design.
TANK_REJECTION_FRACTION = 0.25


def evaluate_duty_cycle(topology: dict, sizing: dict, simulation: dict,
                        plan: dict, requirements: dict) -> dict[str, Any]:
    """Average power dissipated over a repeated cycle against cooling capacity.

    The heat load is the shaft power that is not delivered to the load: relief
    spill, metering losses and idle circulation.  A screening estimate is the
    input power multiplied by the fraction of the cycle spent relieving or
    metering, which is what the phase results already record.
    """
    cycle_time = simulation.get("cycle_time_s")
    shaft_power_kw = sizing.get("shaft_power_kw")
    if not cycle_time or not shaft_power_kw:
        return {
            "scenario": "duty_cycle",
            "status": CheckStatus.NOT_EVALUATED.value,
            "detail": "a complete cycle time and a shaft power are required to estimate heat load",
        }

    phases = simulation.get("phases", []) or []
    dissipating_time = 0.0
    for phase in phases:
        duration = phase.get("phase_time_s")
        if duration is None:
            continue
        # Relief spill converts the whole delivery to heat; metered phases
        # dissipate the throttled fraction.  Both are treated as dissipating
        # for this screening estimate.
        if phase.get("relief_open") or phase.get("metered"):
            dissipating_time += float(duration)
    duty_fraction = dissipating_time / float(cycle_time) if cycle_time else 0.0
    heat_load_kw = float(shaft_power_kw) * duty_fraction

    types = {c.get("comp_type") for c in topology.get("components", []) or []}
    tank_items = [
        item for item in sizing.get("components", []) or []
        if item.get("comp_type") == "tank" and item.get("ok")
    ]
    tank_capacity_kw = float(shaft_power_kw) * TANK_REJECTION_FRACTION if tank_items else 0.0
    has_cooler = "cooler" in types
    cooler_capacity_kw = None
    for item in sizing.get("components", []) or []:
        if item.get("comp_type") != "cooler":
            continue
        params = item.get("selected_params") or {}
        rating = params.get("heat_rejection_kw") or params.get("cooling_capacity_kw")
        if rating is not None:
            cooler_capacity_kw = float(rating)

    detail = (
        f"cycle {float(cycle_time):.3g} s, {duty_fraction * 100:.0f}% of it dissipating; "
        f"estimated heat load {heat_load_kw:.3f} kW"
    )
    if heat_load_kw <= tank_capacity_kw:
        return {
            "scenario": "duty_cycle", "status": CheckStatus.PASS.value,
            "heat_load_kw": round(heat_load_kw, 4),
            "reservoir_rejection_kw": round(tank_capacity_kw, 4),
            "detail": detail + "; within the screening reservoir rejection estimate",
        }
    if has_cooler and cooler_capacity_kw is None:
        return {
            "scenario": "duty_cycle", "status": CheckStatus.NOT_EVALUATED.value,
            "heat_load_kw": round(heat_load_kw, 4),
            "detail": detail + "; a cooler is fitted but its catalog entry states no heat-rejection rating",
        }
    if has_cooler and cooler_capacity_kw is not None:
        ok = heat_load_kw <= tank_capacity_kw + cooler_capacity_kw
        return {
            "scenario": "duty_cycle",
            "status": (CheckStatus.PASS if ok else CheckStatus.FAIL).value,
            "heat_load_kw": round(heat_load_kw, 4),
            "reservoir_rejection_kw": round(tank_capacity_kw, 4),
            "cooler_rejection_kw": cooler_capacity_kw,
            "detail": detail + f"; cooling capacity {tank_capacity_kw + cooler_capacity_kw:.3f} kW",
        }
    return {
        "scenario": "duty_cycle", "status": CheckStatus.FAIL.value,
        "heat_load_kw": round(heat_load_kw, 4),
        "reservoir_rejection_kw": round(tank_capacity_kw, 4),
        "detail": detail + "; exceeds unassisted reservoir rejection and no cooler is fitted",
    }


def evaluate_emergency_manual(topology: dict, requirements: dict) -> dict[str, Any]:
    """A gravity/manual path must exist for lowering with the prime mover off.

    The operator needs a route from the load-carrying side back to tank that
    does not depend on pump flow or on powered solenoids: a manual override, a
    manually piloted holding valve, or a hand-operated bleed valve.
    """
    components = topology.get("components", []) or []
    evidence = []
    for comp in components:
        role = f"{comp.get('role') or ''} {comp.get('rationale') or ''}".lower()
        config = " ".join(str(x) for x in (comp.get("config") or [])).lower()
        text = f"{role} {config}"
        manual_tokens = ("manual", "hand", "emergency", "gravity", "override", "lever")
        if any(token in text for token in manual_tokens):
            evidence.append({"component_id": comp.get("id"), "comp_type": comp.get("comp_type"),
                             "evidence": text.strip()[:120]})
    if evidence:
        return {
            "scenario": "emergency_manual", "status": CheckStatus.PASS.value,
            "components": evidence,
            "detail": "a manually actuated lowering/override path is declared in the topology",
        }
    return {
        "scenario": "emergency_manual", "status": CheckStatus.FAIL.value,
        "detail": (
            "no manually actuated element provides a gravity-lowering path with the prime "
            "mover stopped; a powered solenoid valve alone does not satisfy this"
        ),
    }


# Scenarios that the plan may declare but that this engine does not compute.
# They are reported explicitly so a declaration can never be mistaken for
# analysis.
DECLARATION_ONLY_SCENARIOS = {
    "thermal_steady_state": "requires a thermal model of the reservoir, lines and ambient conditions",
    "noise": "outside the hydraulic network model",
    "efficiency_map": "requires manufacturer pump/motor efficiency maps",
}


def declared_but_not_evaluated(plan: dict, evaluated: set[str]) -> list[dict[str, Any]]:
    """Report plan scenarios that no deterministic check consumed."""
    declared = {str(x) for x in plan.get("scenarios", []) or []}
    unconsumed = sorted(declared - evaluated)
    return [
        {
            "scenario": name,
            "status": "declared_not_evaluated",
            "detail": DECLARATION_ONLY_SCENARIOS.get(
                name, "the plan declared this scenario but no deterministic check evaluates it"
            ),
        }
        for name in unconsumed
    ]
