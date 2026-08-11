"""Port-aware nonlinear network simulation and deterministic verification."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from hydraulic_engine.compliance import evaluate_compliance
from hydraulic_engine.capabilities import assess as assess_capabilities
from hydraulic_engine.benchmarks import assess_profile
from hydraulic_engine.criteria import evaluate as evaluate_criteria
from hydraulic_engine.duty import declared_but_not_evaluated, evaluate_duty_cycle
from hydraulic_engine.control import verify_control_logic
from hydraulic_engine.network import compile_network
from hydraulic_engine.steady import solve_steady
from hydraulic_engine.transient import safety_scenarios
from hydraulic_engine.types import CheckStatus, SolveStatus
from hydraulic_engine.units import slug


SUCCESS = {SolveStatus.CONVERGED.value}


def _case_for_phase(sizing: dict, phase: dict, actuator_id: str | None = None) -> dict | None:
    name = slug(phase.get("name"))
    actuator_id = actuator_id or phase.get("actuator_id")
    candidates = []
    for case in sizing.get("operating_cases", []) or []:
        if actuator_id and case.get("actuator_id") != actuator_id: continue
        if slug(case.get("phase_id")) == name or slug(case.get("id")) == name:
            return case
        candidates.append(case)
    return candidates[0] if len(candidates) == 1 else None


def _enrich_phase(sizing: dict, phase: dict, actuator_id: str | None = None) -> dict:
    out = deepcopy(phase)
    if actuator_id: out["actuator_id"] = actuator_id
    case = _case_for_phase(sizing, out, actuator_id)
    if case:
        out.setdefault("target_flow_lpm", case.get("required_inlet_flow_lpm"))
        out.setdefault("target_speed_m_s", case.get("target_speed_m_s"))
        if not out.get("stroke_mm"): out["stroke_mm"] = case.get("stroke_mm", 0.0)
        if out.get("load_N") is None: out["load_N"] = case.get("load_N", 0.0)
    return out


def build_phase(topology: dict, sizing: dict, spec: dict, requirements: dict | None = None) -> dict:
    """Compatibility entry point: compile a phase into a serializable network summary."""
    net = compile_network(topology, sizing, _enrich_phase(sizing, spec), requirements or {})
    return {
        "compiled_network": net,
        "name": spec.get("name"),
        "actuator_id": net.cylinder_id,
        "branch_ids": [b.id for b in net.branches],
        "reference_nets": sorted(net.reference_nets),
        "port_net": net.port_net,
    }


def _solve_one(topology: dict, sizing: dict, spec: dict, requirements: dict) -> dict:
    phase = _enrich_phase(sizing, spec)
    if phase.get("is_hold"):
        duration = phase.get("duration_s")
        try:
            net = compile_network(topology, sizing, phase, requirements)
        except Exception as exc:
            return {
                "name": phase.get("name"),
                "actuator_id": phase.get("actuator_id"),
                "status": SolveStatus.CLARIFICATION_REQUIRED.value,
                "velocity_m_s": None,
                "phase_time_s": None,
                "system_pressure_bar": None,
                "cycle_complete": False,
                "controlled": False,
                "runaway_risk": True,
                "diagnostics": {"converged": False, "message": str(exc)},
            }
        if not net.holding_at_actuator:
            return {
                "name": phase.get("name"),
                "actuator_id": phase.get("actuator_id"),
                "status": SolveStatus.INFEASIBLE.value,
                "velocity_m_s": None,
                "phase_time_s": None,
                "system_pressure_bar": None,
                "cycle_complete": False,
                "controlled": False,
                "runaway_risk": True,
                "detail": {"hold": True, "duration_s": duration},
                "diagnostics": {
                    "converged": False,
                    "message": "hold phase has no actuator-mounted load/position holding valve",
                },
            }
        return {
            "name": phase.get("name"), "status": SolveStatus.CONVERGED.value,
            "actuator_id": phase.get("actuator_id"),
            "velocity_m_s": 0.0, "phase_time_s": float(duration) if duration is not None else 0.0,
            "system_pressure_bar": None, "relief_open": False, "overrunning": False,
            "controlled": True, "runaway_risk": False, "cycle_complete": True,
            "detail": {"hold": True, "duration_s": duration}, "diagnostics": {"converged": True},
        }
    for held_id in phase.get("held_actuator_ids", []) or []:
        held_phase = {
            "name": f"{phase.get('name')}_held_{held_id}",
            "actuator_id": held_id,
            "driving_side": "cap",
            "load_N": 0.0,
            "stroke_mm": 0.0,
            "is_hold": True,
        }
        try:
            held_network = compile_network(topology, sizing, held_phase, requirements)
            protected = held_network.holding_at_actuator
        except Exception:
            protected = False
        if not protected:
            return {
                "name": phase.get("name"),
                "actuator_id": phase.get("actuator_id"),
                "status": SolveStatus.INFEASIBLE.value,
                "phase_time_s": None,
                "system_pressure_bar": None,
                "cycle_complete": False,
                "controlled": False,
                "runaway_risk": True,
                "diagnostics": {
                    "converged": False,
                    "message": (
                        f"concurrent held actuator '{held_id}' has no actuator-mounted "
                        "holding valve"
                    ),
                },
            }
    # A phase whose supply was never selected cannot produce a meaningful
    # answer: the pump becomes a zero-flow source and the solver happily
    # "converges" on a stroke lasting days.  Refuse the phase instead.
    supply_gap = _unsized_supply(sizing)
    if supply_gap:
        return {
            "name": phase.get("name"), "actuator_id": phase.get("actuator_id"),
            "status": SolveStatus.CLARIFICATION_REQUIRED.value,
            "phase_time_s": None, "system_pressure_bar": None, "cycle_complete": False,
            "diagnostics": {
                "converged": False,
                "message": f"supply component(s) {supply_gap} have no selected part; "
                           "the phase cannot be solved until sizing succeeds",
            },
        }
    try:
        net = compile_network(topology, sizing, phase, requirements)
        result = solve_steady(net)
    except ValueError as exc:
        return {"name": phase.get("name"), "status": SolveStatus.CLARIFICATION_REQUIRED.value,
                "phase_time_s": None, "system_pressure_bar": None, "cycle_complete": False,
                "diagnostics": {"converged": False, "message": str(exc)}, "notes": [str(exc)]}
    except Exception as exc:  # a phase failure is data, never a silent omission
        return {"name": phase.get("name"), "status": SolveStatus.SOLVER_ERROR.value,
                "phase_time_s": None, "system_pressure_bar": None, "cycle_complete": False,
                "diagnostics": {"converged": False, "message": f"{type(exc).__name__}: {exc}"}}
    result["name"] = phase.get("name")
    result["actuator_id"] = phase.get("actuator_id")
    result["held_actuator_ids"] = phase.get("held_actuator_ids", []) or []
    # A converged solve can still be far from what sizing intended.  Report the
    # deviation explicitly rather than letting a wildly slow or fast phase pass
    # as "converged" simply because no acceptance criterion happens to bind it.
    target_speed = phase.get("target_speed_m_s")
    achieved_speed = result.get("velocity_m_s")
    if target_speed and achieved_speed is not None and float(target_speed) > 0:
        ratio = float(achieved_speed) / float(target_speed)
        result["speed_ratio_vs_target"] = round(ratio, 4)
        # Slower and faster are not symmetric.  A phase that cannot reach half
        # its intended speed means the circuit does not deliver the motion that
        # was sized for, which is a failure.  A phase that runs faster than
        # intended still completes; it usually means the motion is unmetered.
        # That is reported so a reviewer sees it, and any real limit is
        # enforced by the acceptance criteria that bind it, but it does not by
        # itself invalidate the phase.
        if ratio < 0.5:
            result["off_target"] = True
            result.setdefault("notes", []).append(
                f"achieved speed {achieved_speed:.4g} m/s is less than half the sizing target "
                f"{float(target_speed):.4g} m/s; the circuit cannot deliver the intended motion"
            )
            if result.get("status") == SolveStatus.CONVERGED.value:
                result["status"] = SolveStatus.INFEASIBLE.value
                result["cycle_complete"] = False
        elif ratio > 2.0:
            result["off_target"] = True
            result["uncontrolled_overspeed"] = True
            result.setdefault("notes", []).append(
                f"achieved speed {achieved_speed:.4g} m/s is more than twice the sizing target "
                f"{float(target_speed):.4g} m/s; this motion is effectively unmetered"
            )
    if phase.get("is_stall"):
        # The limit is a physical ceiling, so it is judged with a physical
        # tolerance.  At 1e-6 bar the verdict turned on solver dust: a
        # dead-headed circuit settles a few thousandths of a bar either side of
        # the relief setting depending on which branches happen to carry
        # rounding-level flow, and a correct design failed or passed on that.
        slack = max(0.05, 0.001 * float(net.pressure_limit_bar))
        expected = bool(result.get("relief_open")) and result.get("system_pressure_bar") is not None and result["system_pressure_bar"] <= net.pressure_limit_bar + slack
        result["expected_stall_test"] = True
        result["stall_pressure_limited"] = expected
        result["cycle_complete"] = expected
        result["phase_time_s"] = 0.0
        if expected: result["status"] = SolveStatus.CONVERGED.value
    return result


DIRECTIONAL_TYPES = {"dcv", "proportional_dcv", "servo_valve"}
SUPPLY_TYPES = {"pump", "cylinder"}


def _unsized_supply(sizing: dict) -> list[str]:
    """Supply/actuator components that sizing could not select a part for."""
    return [
        str(item.get("component_id"))
        for item in sizing.get("components", []) or []
        if item.get("comp_type") in SUPPLY_TYPES and not item.get("ok")
    ]


def _valves_of_other_axes(topology: dict, active_id: str, actuator_ids: list) -> list[str]:
    """Directional valves that serve a concurrent axis other than `active_id`."""
    components = {c.get("id"): c for c in topology.get("components", []) or []}
    active_function = components.get(active_id, {}).get("function_id")
    other_functions = {
        components.get(cid, {}).get("function_id")
        for cid in actuator_ids
        if cid and cid != active_id
    } - {None, active_function}
    return [
        cid for cid, comp in components.items()
        if comp.get("comp_type") in DIRECTIONAL_TYPES
        and comp.get("function_id") in other_functions
    ]


def _solve_multi(topology: dict, sizing: dict, spec: dict, requirements: dict) -> dict:
    actuator_ids = spec.get("actuator_ids") or [spec.get("actuator_id")]
    # Each axis is solved on its own copy of the network, so the shared pump
    # would otherwise appear in full in every branch and each axis would run as
    # if it owned the whole supply.  Apportion the supply by the axes' demands
    # before solving, then check the aggregate against real pump capacity.
    demands = {}
    for cid in actuator_ids:
        probe = deepcopy(spec)
        probe["actuator_id"] = cid
        case = _case_for_phase(sizing, probe, cid)
        demands[cid] = float((case or {}).get("required_inlet_flow_lpm") or 0.0)
    total_demand = sum(demands.values())
    subresults = []
    for cid in actuator_ids:
        sub = deepcopy(spec)
        sub["actuator_id"] = cid
        sub["actuator_ids"] = []
        if (spec.get("loads_N") or {}).get(cid) is not None: sub["load_N"] = spec["loads_N"][cid]
        case = _case_for_phase(sizing, sub, cid)
        if case:
            sub["target_flow_lpm"] = case.get("required_inlet_flow_lpm")
            sub["target_speed_m_s"] = case.get("target_speed_m_s")
        if len(actuator_ids) > 1 and total_demand > 0:
            sub["supply_share"] = demands.get(cid, 0.0) / total_demand
        # Each sub-solve is a view of one axis's branch.  The directional valves
        # belonging to the *other* axes must be centred in that view, otherwise
        # they are compiled as commanded/open paths and draw flow into a
        # cylinder this network copy does not model, corrupting the solution.
        if len(actuator_ids) > 1:
            states = dict(sub.get("component_states") or {})
            for valve_id in _valves_of_other_axes(topology, cid, actuator_ids):
                states.setdefault(valve_id, "closed_centre")
            sub["component_states"] = states
        subresults.append(_solve_one(topology, sizing, sub, requirements))
    times = [r.get("phase_time_s") for r in subresults if r.get("phase_time_s") is not None]
    duration = max(times) if times else None
    speeds = [float(r.get("velocity_m_s") or 0.0) for r in subresults]
    # Synchronisation drift only means something once every axis actually moves.
    # A branch that stalls has phase_time = stroke / ~0, i.e. millions of
    # seconds, and multiplying that by the speed spread produced a reported
    # drift of 3.2e8 mm -- a number that told the reader nothing and hid the
    # real finding, which is that one cylinder never moved.  When any branch is
    # degenerate the drift is left unevaluated and the branch failure stands on
    # its own.
    moving = [r for r in subresults if r.get("stroke_mm")]
    stalled = [r for r in moving
               if not float(r.get("velocity_m_s") or 0.0)
               or r.get("status") != SolveStatus.CONVERGED.value]
    if stalled or duration is None:
        drift_mm = None
    else:
        drift_mm = (max(speeds) - min(speeds)) * float(duration) * 1_000.0 if speeds else None
    tolerance = spec.get("synchronization_tolerance_mm")
    strategy = spec.get("control_strategy") or "none"
    selected = {x.get("component_id"): x for x in sizing.get("components", []) or []}
    types = {c.get("comp_type") for c in topology.get("components", []) or []}
    strategy_present = (
        (strategy == "none" and tolerance is None)
        or (strategy == "flow_divider" and "flow_divider_combiner" in types)
        or (strategy == "closed_loop_position" and {"position_sensor", "controller"}.issubset(types)
            and bool(types & {"proportional_dcv", "servo_valve"}))
        or (strategy == "priority" and "priority_valve" in types)
        or (strategy == "load_sensing" and bool(types & {"proportional_dcv", "servo_valve"}))
    )
    if strategy == "flow_divider" and duration is not None:
        divider_errors = [
            float((selected.get(c.get("id"), {}).get("selected_params") or {}).get("nominal_division_error_percent") or 0.0)
            for c in topology.get("components", []) or [] if c.get("comp_type") == "flow_divider_combiner"
        ]
        if divider_errors:
            travel_mm = max(float(x.get("stroke_mm") or spec.get("stroke_mm") or 0.0) for x in subresults)
            conservative_error_drift = 2.0 * max(divider_errors) / 100.0 * travel_mm
            drift_mm = max(float(drift_mm or 0.0), conservative_error_drift)
    sync_ok = drift_mm is not None and tolerance is not None and drift_mm <= tolerance
    pump_capacity = max([
        float((x.get("achieved") or {}).get("capacity_flow_lpm") or (x.get("achieved") or {}).get("flow_lpm") or 0.0)
        for x in sizing.get("components", []) or [] if x.get("comp_type") == "pump"
    ] + [0.0])
    simultaneous_inlet_flow = sum(float(x.get("flow_into_cyl_lpm") or 0.0) for x in subresults)
    supply_ok = pump_capacity > 0.0 and simultaneous_inlet_flow <= pump_capacity + 1e-6
    complete = (all(r.get("cycle_complete") for r in subresults) and strategy_present and supply_ok
                and (sync_ok if tolerance is not None else True))
    failure_reasons = []
    if not strategy_present: failure_reasons.append(f"declared control strategy {strategy!r} is not realized by the topology")
    if not supply_ok: failure_reasons.append(f"simultaneous inlet demand {simultaneous_inlet_flow:.3f} L/min exceeds pump capacity {pump_capacity:.3f} L/min")
    if stalled:
        failure_reasons.append(
            "axis/axes " + ", ".join(sorted(str(r.get("actuator_id")) for r in stalled))
            + " did not move, so the axes cannot be compared for synchronisation; "
            "fix the branch failure first"
        )
    elif tolerance is not None and not sync_ok:
        failure_reasons.append(f"predicted/conservative drift {drift_mm} mm exceeds {tolerance} mm")
    return {
        "name": spec.get("name"), "status": SolveStatus.CONVERGED.value if complete else SolveStatus.INFEASIBLE.value,
        "actuator_ids": actuator_ids,
        "cycle_complete": complete, "phase_time_s": duration if complete else None,
        "system_pressure_bar": max((r.get("system_pressure_bar") or 0.0 for r in subresults), default=None),
        "velocity_m_s": min(speeds) if speeds else None, "synchronization_drift_mm": drift_mm,
        "synchronization_tolerance_mm": tolerance, "actuator_results": subresults,
        "simultaneous_inlet_flow_lpm": round(simultaneous_inlet_flow, 6),
        "pump_capacity_flow_lpm": round(pump_capacity, 6),
        "control_strategy": strategy,
        "diagnostics": {"converged": complete, "message": "multi-actuator branches solved, then checked for shared supply and positional divergence", "failure_reasons": failure_reasons},
        "relief_open": any(r.get("relief_open") for r in subresults),
        "runaway_risk": any(r.get("runaway_risk") for r in subresults),
        "controlled": all(r.get("controlled", False) for r in subresults),
    }


def run_simulation(topology: dict, sizing: dict, plan: dict, requirements: dict) -> dict:
    phases = []
    for spec in plan.get("phases", []) or []:
        actuator_ids = spec.get("actuator_ids") or []
        phases.append(_solve_multi(topology, sizing, spec, requirements) if len(actuator_ids) > 1 else _solve_one(topology, sizing, spec, requirements))
    planned = plan.get("phases", []) or []
    motion_phases = [
        r for r, spec in zip(phases, planned)
        if not spec.get("is_hold") and not spec.get("is_stall")
    ]
    required_cycle_phases = [
        r for r, spec in zip(phases, planned)
        if not spec.get("is_stall")
    ]
    cycle_complete = bool(motion_phases) and all(
        r.get("cycle_complete") and r.get("status") in SUCCESS
        for r in required_cycle_phases
    )
    if cycle_complete:
        cycle_time = sum(float(r.get("phase_time_s") or 0.0) for r in phases if not r.get("expected_stall_test"))
    else:
        cycle_time = None
    peak = max((float(r["system_pressure_bar"]) for r in phases if r.get("system_pressure_bar") is not None), default=None)
    # The decompression and stop analyses need the solved phases (peak pressure,
    # fastest commanded motion), so the solved state is handed to the scenarios.
    checks = safety_scenarios(
        topology, sizing, plan, requirements,
        simulation={"phases": phases, "peak_system_pressure_bar": peak, "cycle_time_s": cycle_time},
    )
    metrics: dict[str, dict[str, Any]] = {}
    actuator_functions = {
        item.get("id"): item.get("function_id")
        for item in topology.get("components", []) or []
        if item.get("comp_type") == "cylinder"
    }
    for r in phases:
        phase = slug(r.get("name"))
        result_actuators = r.get("actuator_ids") or [r.get("actuator_id")]
        result_functions = {
            actuator_functions.get(item) for item in result_actuators if item
        } - {None}
        scope = {
            "phase_id": r.get("name"),
            "component_id": r.get("actuator_id"),
            "function_id": next(iter(result_functions)) if len(result_functions) == 1 else None,
        }
        if r.get("velocity_m_s") is not None:
            metrics[f"phase.{phase}.speed_m_s"] = {
                "kind": "speed", "value": r["velocity_m_s"], "unit": "m/s", **scope
            }
        if r.get("phase_time_s") is not None:
            metrics[f"phase.{phase}.time_s"] = {
                "kind": "phase_time", "value": r["phase_time_s"], "unit": "s", **scope
            }
        if r.get("available_force_kN") is not None:
            metrics[f"phase.{phase}.force_kN"] = {
                "kind": "force", "value": r["available_force_kN"], "unit": "kN", **scope
            }
        if r.get("synchronization_drift_mm") is not None:
            metrics[f"phase.{phase}.drift_mm"] = {
                "kind": "drift", "value": r["synchronization_drift_mm"], "unit": "mm", **scope
            }
    if cycle_time is not None: metrics["system.cycle_time_s"] = {"kind": "cycle_time", "value": cycle_time, "unit": "s"}
    if peak is not None: metrics["system.peak_pressure_bar"] = {"kind": "pressure", "value": peak, "unit": "bar"}
    for check in checks:
        for actuator in check.get("actuators", []) or []:
            if actuator.get("predicted_drift_mm") is not None:
                metrics[f"scenario.{check['scenario']}.{actuator['actuator']}.drift_mm"] = {"kind": "drift", "value": actuator["predicted_drift_mm"], "unit": "mm"}
    failed_physics = [r for r in required_cycle_phases if not r.get("cycle_complete")]
    # A stall phase is excluded from the cycle (it is a test, not a motion), so
    # a failed containment would otherwise disappear unless a pressure
    # criterion happened to be bound.  Route it explicitly into safety.
    if "duty_cycle" in set(plan.get("scenarios", []) or []):
        checks.append(evaluate_duty_cycle(
            topology, sizing,
            {"cycle_time_s": cycle_time, "phases": phases},
            plan, requirements,
        ))
    # Any scenario the plan declared but no check consumed is reported as such,
    # so that writing a token into the plan can never be mistaken for analysis.
    evaluated_scenarios = {str(x.get("scenario")) for x in checks}
    evaluated_scenarios.update({"power_loss_hold", "runaway_on_hose_burst"}
                               & set(plan.get("scenarios", []) or []))
    if "runaway_on_hose_burst" in (plan.get("scenarios", []) or []):
        evaluated_scenarios.add("runaway_on_hose_burst")
    checks.extend(declared_but_not_evaluated(plan, evaluated_scenarios))

    failed_stalls = [
        r for r in phases
        if r.get("expected_stall_test") and not r.get("stall_pressure_limited")
    ]
    for item in failed_stalls:
        checks.append({
            "scenario": "stall_pressure_containment",
            "status": CheckStatus.FAIL.value,
            "detail": (
                f"phase '{item.get('name')}' stalled at "
                f"{item.get('system_pressure_bar')} bar without being capped by the relief valve "
                "within the pressure limit"
            ),
            "phase": item.get("name"),
        })
    failed_safety = [x for x in checks if x.get("status") == CheckStatus.FAIL.value]
    scenario_findings = [f"{x.get('scenario')}: {str(x.get('status')).upper()} -- {x.get('detail')}" for x in checks]
    incomplete_safety = [
        x for x in checks
        if x.get("status") in (
            CheckStatus.NOT_EVALUATED.value,
            CheckStatus.UNSUPPORTED.value,
            "declared_not_evaluated",
        )
    ]
    status = "failed" if failed_physics or failed_safety else "incomplete" if incomplete_safety or not cycle_complete else "complete"
    physics_status = "failed" if failed_physics else "incomplete" if not cycle_complete else "complete"
    simulation = {
        "phases": phases, "cycle_time_s": round(cycle_time, 6) if cycle_time is not None else None,
        "cycle_complete": cycle_complete, "peak_system_pressure_bar": round(peak, 6) if peak is not None else None,
        "any_stall": any(r.get("status") == SolveStatus.STALLED.value or r.get("relief_open") for r in phases),
        "scenario_findings": scenario_findings, "safety_checks": checks, "metrics": metrics,
        "status": status,
        "physics_status": physics_status,
        "notes": ["cycle time is reported only when every required motion and hold phase completes"],
    }
    simulation["capability_assessment"] = assess_capabilities(topology, sizing, requirements)
    if simulation["capability_assessment"]["verdict"] == "fail": simulation["status"] = "failed"
    elif simulation["capability_assessment"]["verdict"] == "incomplete" and simulation["status"] == "complete": simulation["status"] = "incomplete"
    simulation["control_assessment"] = verify_control_logic(topology, plan, requirements)
    if simulation["control_assessment"]["verdict"] == "fail": simulation["status"] = "failed"
    elif simulation["control_assessment"]["verdict"] == "incomplete" and simulation["status"] == "complete": simulation["status"] = "incomplete"
    simulation["compliance"] = evaluate_compliance(topology, sizing, simulation, requirements)
    if simulation["compliance"]["verdict"] == "fail": simulation["status"] = "failed"
    elif simulation["compliance"]["verdict"] == "incomplete" and simulation["status"] == "complete": simulation["status"] = "incomplete"
    if plan.get("benchmark_problem_id") is not None:
        simulation["benchmark_assessment"] = assess_profile(
            int(plan["benchmark_problem_id"]), topology, plan,
            evaluated_scenarios={
                str(x.get("scenario")) for x in checks
                if x.get("status") != "declared_not_evaluated"
            },
        )
        if simulation["benchmark_assessment"]["status"] == "fail": simulation["status"] = "failed"
        elif simulation["benchmark_assessment"]["status"] == "clarification_required" and simulation["status"] == "complete": simulation["status"] = "incomplete"
    return simulation


def verify_acceptance(requirements: dict, sim: dict) -> list[dict]:
    checks = evaluate_criteria(requirements or {}, sim.get("metrics", {}) or {}, "simulation")
    if not sim.get("cycle_complete"):
        for check in checks:
            if check.get("status") == CheckStatus.PASS.value and ("time" in slug(check.get("metric")) or "cycle" in slug(check.get("metric"))):
                check.update(status=CheckStatus.ERROR.value, passed=False, achieved=None,
                             detail="cycle is incomplete; time criteria cannot pass")
    return checks


def scenario_power_loss_hold(topology: dict, sizing: dict, requirements: dict) -> str:
    checks = safety_scenarios(topology, sizing, {"scenarios": ["power_loss_hold"]}, requirements)
    check = checks[0] if checks else {"status": "not_evaluated", "detail": "scenario was not constructed"}
    return f"power_loss_hold: {str(check['status']).upper()} -- {check['detail']}"


def scenario_runaway(sim_phases: list[dict]) -> str:
    bad = next((r for r in sim_phases if r.get("runaway_risk")), None)
    return f"runaway_on_hose_burst: {'FAIL' if bad else 'PASS'} -- " + (f"phase {bad.get('name')} is unprotected" if bad else "no solved phase reports runaway")
