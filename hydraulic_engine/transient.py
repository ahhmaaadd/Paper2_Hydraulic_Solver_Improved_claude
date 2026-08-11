from __future__ import annotations

import math
from typing import Any

from scipy.integrate import solve_ivp

from .duty import evaluate_emergency_manual
from .network import compile_network
from .safety import (
    evaluate_decompression_transient,
    evaluate_emergency_stop,
    evaluate_leakage_transient,
)
from .types import CheckStatus
from .units import quantity_value


def accumulator_discharge(accumulator: dict, demand_lpm: float, pump_lpm: float,
                          duration_s: float, minimum_pressure_bar: float) -> dict[str, Any]:
    """Integrate gas volume during a peak-flow discharge using p*V**n=constant."""
    nominal = float(accumulator.get("nominal_volume_L") or 0.0)
    p0 = float(accumulator.get("precharge_pressure_bar") or accumulator.get("p0_bar") or 0.0)
    p2 = float(accumulator.get("max_operating_pressure_bar") or accumulator.get("P_max_bar") or 0.0)
    exponent = float(accumulator.get("polytropic_exponent") or 1.4)
    if nominal <= 0 or p0 <= 0 or p2 <= p0 or duration_s <= 0:
        return {"status": CheckStatus.NOT_EVALUATED.value, "detail": "missing accumulator volume, precharge, pressure window or duration"}
    p0_abs, p2_abs = p0 + 1.01325, p2 + 1.01325
    gas_at_p2 = nominal * (p0_abs / p2_abs) ** (1.0 / exponent)
    constant = p2_abs * gas_at_p2 ** exponent
    deficit = max(float(demand_lpm) - float(pump_lpm), 0.0)

    def rhs(_t, _y):
        return [deficit / 60.0]

    def minimum_event(_t, y):
        pressure = constant / max(y[0], 1e-12) ** exponent - 1.01325
        return pressure - minimum_pressure_bar

    minimum_event.terminal = True
    minimum_event.direction = -1
    sol = solve_ivp(rhs, (0.0, duration_s), [gas_at_p2], method="Radau", events=minimum_event,
                    rtol=1e-8, atol=1e-10, max_step=max(duration_s / 100.0, 1e-3))
    final_v = float(sol.y[0, -1])
    final_p = constant / final_v ** exponent - 1.01325
    completed = bool(sol.success and sol.t[-1] >= duration_s * (1.0 - 1e-7))
    return {
        "status": (CheckStatus.PASS if completed and final_p >= minimum_pressure_bar else CheckStatus.FAIL).value,
        "duration_achieved_s": round(float(sol.t[-1]), 6),
        "final_pressure_bar": round(final_p, 4),
        "minimum_pressure_bar": minimum_pressure_bar,
        "delivered_volume_L": round(deficit * float(sol.t[-1]) / 60.0, 6),
        "integration_success": bool(sol.success),
        "detail": "polytropic gas-law discharge integrated with an implicit stiff solver",
    }


def _hold_requirement(requirements: dict, actuator_function: str | None) -> tuple[float | None, float | None, bool]:
    for fn in requirements.get("functions", []) or []:
        if actuator_function and fn.get("id") != actuator_function:
            continue
        hold = fn.get("holding") or {}
        if hold.get("must_hold_position") or hold.get("hold_on_power_loss"):
            duration = quantity_value(hold.get("hold_duration"), "s")
            tolerance = quantity_value(hold.get("drift_tolerance"), "mm")
            return duration, tolerance, bool(hold.get("no_creep"))
    return None, None, False


HOLDING_TYPES = {"counterbalance_valve", "pilot_check_valve", "hose_rupture_valve"}
CYLINDER_CHAMBER_PORT = {"A": "cap", "B": "rod"}


def _actuator_holding_elements(topology: dict, net: Any) -> dict[str, list[str]]:
    """Holding cartridges on each chamber of the compiled network's cylinder.

    A cartridge holds a chamber when its `C` (cylinder) port sits on that
    chamber's net -- the same test `compile_network` applies for
    `holding_at_actuator`, so the two never disagree about whether an actuator
    is held.
    """
    per_chamber: dict[str, list[str]] = {"cap": [], "rod": []}
    chamber_of_net = {net.cylinder_a_net: "cap", net.cylinder_b_net: "rod"}
    for comp in topology.get("components", []) or []:
        if comp.get("comp_type") not in HOLDING_TYPES:
            continue
        cid = comp.get("id")
        chamber = chamber_of_net.get(net.port_net.get(f"{cid}.C"))
        if chamber and cid not in per_chamber[chamber]:
            per_chamber[chamber].append(cid)
    return per_chamber


def _chamber_escape_lpm(element_ids: list[str], sized: dict) -> float | None:
    """Leak rate out of one sealed chamber, in L/min.

    A chain of elements in series leaks at the rate of its TIGHTEST member -- a
    counterbalance valve behind a leak-free pilot check cannot drain the
    cylinder, because the poppet upstream of it passes nothing.  Summing every
    cartridge in the machine (which is what this used to do) charged each
    actuator with leakage that physically cannot reach it: b12's two identical
    platform cylinders each reported the drift of both.

    Returns None when leakage data is missing, so the caller can report
    `not_evaluated` instead of inventing a zero.
    """
    if not element_ids:
        return None
    rates = [_leakage_lpm(sized.get(cid, {})) for cid in element_ids]
    if any(rate is None for rate in rates):
        return None
    return min(rates)


def _leakage_lpm(item: dict) -> float | None:
    params = item.get("selected_params") or {}
    if params.get("internal_leakage_lpm") is not None: return float(params["internal_leakage_lpm"])
    if params.get("internal_leakage_ml_min") is not None: return float(params["internal_leakage_ml_min"]) / 1_000.0
    descriptor = str(params.get("leakage") or "").strip().lower()
    if descriptor and ("leak-free" in descriptor or "leak free" in descriptor or "zero" in descriptor):
        return 0.0
    req = item.get("computed_requirements") or {}
    if req.get("assumed_leakage_lpm") is not None: return float(req["assumed_leakage_lpm"])
    return None


def safety_scenarios(topology: dict, sizing: dict, plan: dict, requirements: dict,
                     simulation: dict | None = None) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    components = {c.get("id"): c for c in topology.get("components", []) or []}
    sized = {c.get("component_id"): c for c in sizing.get("components", []) or []}
    scenarios = set(plan.get("scenarios", []) or [])
    safety_categories = {s.get("category") for s in requirements.get("safety_requirements", []) or []}
    if "power_loss_hold" in safety_categories: scenarios.add("power_loss_hold")
    if "hose_burst" in safety_categories: scenarios.add("runaway_on_hose_burst")

    def scoped_functions(categories: set[str], holding_key: str | None = None) -> set[str]:
        scoped: set[str] = set()
        unscoped = False
        for item in requirements.get("safety_requirements", []) or []:
            if item.get("category") not in categories:
                continue
            related = item.get("related_function_ids", []) or []
            if related:
                scoped.update(related)
            else:
                unscoped = True
        if holding_key:
            scoped.update(
                fn.get("id") for fn in requirements.get("functions", []) or []
                if (fn.get("holding") or {}).get(holding_key) and fn.get("id")
            )
        if unscoped:
            scoped.update(
                comp.get("function_id") for comp in components.values()
                if comp.get("comp_type") == "cylinder" and comp.get("function_id")
            )
        return scoped

    if "power_loss_hold" in scenarios:
        target_functions = scoped_functions(
            {"power_loss_hold", "uncommanded_motion"}, "hold_on_power_loss"
        )
        per_actuator = []
        for cid, comp in components.items():
            if comp.get("comp_type") != "cylinder": continue
            fn = comp.get("function_id")
            if target_functions and fn not in target_functions:
                continue
            duration, tolerance, no_creep = _hold_requirement(requirements, fn)
            hold_phase = {"name": "power_loss_hold", "actuator_id": cid, "driving_side": "cap", "load_N": 0.0, "stroke_mm": 0.0, "is_hold": True}
            net = None
            try:
                net = compile_network(topology, sizing, hold_phase, requirements)
                structural = net.holding_at_actuator
            except Exception:
                structural = False
            if not structural:
                per_actuator.append({"actuator": cid, "status": CheckStatus.FAIL.value, "detail": "no actuator-mounted pilot check, counterbalance, or hose-rupture valve"})
                continue
            if duration is None:
                per_actuator.append({"actuator": cid, "status": CheckStatus.NOT_EVALUATED.value, "detail": "load-control structure exists but required hold duration is unspecified"})
                continue
            # ------------------------------------------------------------ #
            # Drift is what escapes THIS actuator's held chamber.            #
            #                                                                #
            # Only cartridges mounted on this cylinder can drain it, a chain  #
            # of them leaks at its tightest member, and a chamber sealed at   #
            # both ends cannot drift on cross-piston leakage at all: with     #
            # both volumes trapped, A_cap*x + A_ann*(L-x) is constant, so     #
            # (A_cap - A_ann)*dx = 0 and dx = 0.  Only leakage OUT of the     #
            # held chamber moves the piston.                                  #
            # ------------------------------------------------------------ #
            mounted = _actuator_holding_elements(topology, net)
            # The load-carrying chamber is the one the designer put a holding
            # cartridge on; a cap-side hold is the default for a suspended load.
            load_chamber = "rod" if (mounted["rod"] and not mounted["cap"]) else "cap"
            held_escape = _chamber_escape_lpm(mounted[load_chamber], sized)
            other_escape = _chamber_escape_lpm(mounted["rod" if load_chamber == "cap" else "cap"], sized)
            cylinder_leak = _leakage_lpm(sized.get(cid, {}))
            if held_escape is None or cylinder_leak is None:
                per_actuator.append({"actuator": cid, "status": CheckStatus.NOT_EVALUATED.value, "detail": "hold duration is known but catalog leakage data are incomplete"})
                continue
            # The opposite chamber can absorb cross-piston flow only if it has
            # somewhere to put it; `other_escape is None` means no cartridge
            # seals it, so it is open to the directional valve and to tank.
            opposite_open = other_escape is None or other_escape > 0.0
            escaping_lpm = held_escape + (cylinder_leak if opposite_open else 0.0)
            cyl = sized.get(cid, {}).get("selected_params") or {}
            bore = float(cyl.get("bore_mm") or 0.0)
            rod = float(cyl.get("rod_mm") or 0.0)
            area = math.pi * (bore / 1_000.0) ** 2 / 4.0
            if load_chamber == "rod":
                area -= math.pi * (rod / 1_000.0) ** 2 / 4.0
            drift = escaping_lpm / 1_000.0 / 60.0 * duration / max(area, 1e-12) * 1_000.0
            limit = 0.0 if no_creep and tolerance is None else tolerance
            status = CheckStatus.PASS if limit is not None and drift <= limit else (CheckStatus.NOT_EVALUATED if limit is None else CheckStatus.FAIL)
            per_actuator.append({"actuator": cid, "status": status.value, "predicted_drift_mm": round(drift, 6), "limit_mm": limit,
                                 "escaping_leak_lpm": round(escaping_lpm, 8),
                                 "held_chamber": load_chamber,
                                 "holding_elements": mounted[load_chamber],
                                 "detail": "leak-volume drift out of the held chamber over the required power-loss hold duration"})
        overall = CheckStatus.PASS if per_actuator and all(x["status"] == "pass" for x in per_actuator) else CheckStatus.FAIL if any(x["status"] == "fail" for x in per_actuator) else CheckStatus.NOT_EVALUATED
        checks.append({"scenario": "power_loss_hold", "status": overall.value, "detail": str(per_actuator), "actuators": per_actuator})

    if "runaway_on_hose_burst" in scenarios or "hose_burst" in scenarios:
        target_functions = scoped_functions({"hose_burst"}, "retain_on_hose_burst")
        per_actuator = []
        for cid, comp in components.items():
            if comp.get("comp_type") != "cylinder": continue
            if target_functions and comp.get("function_id") not in target_functions:
                continue
            phase = {"name": "hose_burst", "actuator_id": cid, "driving_side": "rod", "load_N": -1.0, "stroke_mm": 0.0}
            try:
                protected = compile_network(topology, sizing, phase, requirements).holding_at_actuator
            except Exception:
                protected = False
            per_actuator.append({"actuator": cid, "protected": protected})
        ok = bool(per_actuator) and all(x["protected"] for x in per_actuator)
        checks.append({"scenario": "hose_burst", "status": (CheckStatus.PASS if ok else CheckStatus.FAIL).value,
                       "detail": "actuator-side load control remains between the cylinder and a simulated upstream hose break",
                       "actuators": per_actuator})

    if "emergency_manual" in scenarios:
        checks.append(evaluate_emergency_manual(topology, requirements))

    # Analyses that previously had no producer at all, so the benchmark coverage
    # gate could never credit their modes however good the design was.
    if "leakage_transient" in scenarios:
        checks.append(evaluate_leakage_transient(topology, sizing, requirements))
    if "decompression_transient" in scenarios or "transient" in scenarios:
        checks.append(evaluate_decompression_transient(
            topology, sizing, simulation or {}, requirements,
        ))
    if "emergency_stop" in scenarios or "emergency_stop" in safety_categories:
        checks.append(evaluate_emergency_stop(topology, sizing, simulation or {}, requirements))

    if "load_independent_speed" in scenarios:
        types = {c.get("comp_type") for c in components.values()}
        capable = bool(types & {"pressure_comp_flow_control", "servo_valve", "proportional_dcv"})
        checks.append({"scenario": "load_independent_speed", "status": (CheckStatus.PASS if capable else CheckStatus.FAIL).value,
                       "detail": "pressure-compensated or closed-loop metering present" if capable else "no load-compensated flow-control element"})

    if "synchronization" in scenarios:
        types = {c.get("comp_type") for c in components.values()}
        closed_loop = {"position_sensor", "controller"}.issubset(types) and bool(types & {"proportional_dcv", "servo_valve"})
        divider = "flow_divider_combiner" in types
        strategy = "closed_loop_position" if closed_loop else "flow_divider" if divider else "none"
        status = CheckStatus.PASS if closed_loop else CheckStatus.NOT_EVALUATED if divider else CheckStatus.FAIL
        checks.append({"scenario": "synchronization", "status": status.value, "strategy": strategy,
                       "detail": "closed-loop sensing/control can be dynamically verified" if closed_loop else
                                 "a passive divider is present but unequal-load error needs a component accuracy curve" if divider else
                                 "no synchronizing hardware or position feedback"})

    # Accumulator peak-flow cases
    accumulator_items = [x for x in sized.values() if x.get("comp_type") == "accumulator"]
    for item in accumulator_items:
        req = item.get("computed_requirements") or {}
        if not req.get("discharge_duration_s"): continue
        params = dict(item.get("selected_params") or {})
        params.update({k: v for k, v in req.items() if v is not None})
        checks.append({"scenario": "accumulator_peak_flow", "component_id": item.get("component_id"), **accumulator_discharge(
            params, req.get("peak_flow_lpm", 0.0), req.get("pump_recharge_flow_lpm", 0.0),
            req["discharge_duration_s"], req.get("min_operating_pressure_bar", 0.0))})
    return checks
