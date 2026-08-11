"""Operating-case hydraulic sizing and catalog selection.

This module retains the original ``run_sizing`` and ``check_acceptance`` API,
but all selection is now evaluated across explicit operating cases instead of
one unscoped governing force/speed per component.
"""
from __future__ import annotations

import math
from typing import Any

from component_catalog import CATALOG
from hydraulic_engine.criteria import evaluate as evaluate_criteria
from hydraulic_engine.units import quantity_value, slug


FLOW_TYPES = {
    "dcv", "proportional_dcv", "servo_valve", "flow_control_valve",
    "pressure_comp_flow_control", "counterbalance_valve", "pilot_check_valve",
    "hose_rupture_valve", "pressure_reducing_valve", "sequence_valve", "prefill_valve",
    "unloading_valve", "priority_valve", "flow_divider_combiner", "filter",
    "cooler", "decompression_valve", "check_valve", "logic_valve",
    "accumulator_safety_block",
}
LOGIC_TYPES = {"pressure_switch", "pressure_sensor", "position_sensor", "limit_switch", "controller", "safety_controller"}
# Beyond this many identical cartridges on one line, the manifold is the design
# problem and the machine needs a different architecture, not more valves.
MAX_PARALLEL_UNITS = 4
# Element classes whose presence on a line makes that motion's speed adjustable.
ADJUSTABLE_FLOW_TYPES = {
    "flow_control_valve", "pressure_comp_flow_control", "proportional_dcv",
    "servo_valve", "flow_divider_combiner",
}


def _parts(comp_type: str) -> list[tuple[str, dict]]:
    return [(k, v) for k, v in CATALOG.items() if v.get("type") == comp_type]


def _rating(params: dict) -> float | None:
    for key in ("P_cont_bar", "P_max_bar", "P_max_primary_bar", "WP_bar"):
        if isinstance(params.get(key), (int, float)): return float(params[key])
    return None


def _flow_capacity(comp_type: str, params: dict, rpm: float = 1450.0) -> float | None:
    if comp_type == "pump" and params.get("displacement_cc_rev"):
        return float(params["displacement_cc_rev"]) * rpm * float(params.get("volumetric_eff", 0.9)) / 1_000.0
    for key in ("max_flow_lpm", "max_pump_flow_lpm", "flow_at_1450rpm_lpm"):
        if isinstance(params.get(key), (int, float)): return float(params[key])
    return None


def _area_cm2(bore_mm: float, rod_mm: float = 0.0, side: str = "cap") -> float:
    cap = math.pi * (bore_mm / 10.0) ** 2 / 4.0
    return cap if side == "cap" else cap - math.pi * (rod_mm / 10.0) ** 2 / 4.0


def _speed(case: dict) -> float | None:
    if case.get("target_speed_m_s") is not None: return float(case["target_speed_m_s"])
    if case.get("target_time_s") and case.get("stroke_mm") is not None:
        return float(case["stroke_mm"]) / 1_000.0 / float(case["target_time_s"])
    return None


def _max_pressure(requirements: dict, plan: dict) -> float | None:
    if plan.get("max_system_pressure_bar") is not None: return float(plan["max_system_pressure_bar"])
    return quantity_value(((requirements or {}).get("global_constraints") or {}).get("max_system_pressure"), "bar")


def _derive_cases(topology: dict, plan: dict, requirements: dict) -> list[dict]:
    cases = [dict(x) for x in plan.get("operating_cases", []) or []]
    if cases: return cases
    inputs = {x.get("component_id"): x for x in plan.get("components", []) or []}
    for comp in topology.get("components", []) or []:
        if comp.get("comp_type") != "cylinder": continue
        cid = comp["id"]
        item = inputs.get(cid, {})
        side = item.get("loaded_side") or "cap"
        cases.append({
            "id": f"{cid}_governing", "phase_id": f"{cid}_governing", "actuator_id": cid,
            "function_id": comp.get("function_id") or item.get("function_id"),
            "direction": "retract" if side == "rod" else "extend",
            "load_N": float(item.get("governing_force_kN") or 0.0) * 1_000.0,
            "force_margin": float(item.get("force_margin") or 1.25),
            "stroke_mm": 0.0, "target_speed_m_s": item.get("governing_speed_m_s"),
            "mode": "normal", "simultaneous_group": None,
        })
    return cases


def _required_actuator_stroke_mm(cases: list[dict]) -> float:
    """Derive physical stroke from sequential phase segments, not one phase.

    Multiple extend segments (rapid approach + work) share one cylinder stroke;
    extend and retract describe the same travel and must not be added together.
    """
    by_direction: dict[str, float] = {}
    for case in cases:
        direction = str(case.get("direction") or "extend")
        if direction in {"hold", "float"}:
            continue
        by_direction[direction] = by_direction.get(direction, 0.0) + float(
            case.get("stroke_mm") or 0.0
        )
    return max(by_direction.values(), default=0.0)


def _select_cylinder(cases: list[dict], pressure_bar: float, required_stroke_mm: float) -> dict:
    candidates = []
    reasons = []
    for key, part in _parts("cylinder"):
        p = part.get("params") or {}
        if (_rating(p) or -1) < pressure_bar: continue
        cap, ann = _area_cm2(p["bore_mm"], p.get("rod_mm", 0.0), "cap"), _area_cm2(p["bore_mm"], p.get("rod_mm", 0.0), "rod")
        misses = []
        for case in cases:
            direction = case.get("direction", "extend")
            area = ann if direction == "retract" else cap
            required = abs(float(case.get("load_N", 0.0))) * float(case.get("force_margin", 1.25)) / 1_000.0
            capacity = pressure_bar * area / 100.0
            if capacity + 1e-9 < required: misses.append(f"{case.get('id')}: {capacity:.2f} < {required:.2f} kN")
        stroke_range = p.get("stroke_range_mm")
        if (
            required_stroke_mm
            and stroke_range
            and not (
                float(stroke_range[0])
                <= required_stroke_mm
                <= float(stroke_range[1])
            )
        ):
            misses.append(
                f"physical stroke {required_stroke_mm:g} mm outside {stroke_range}"
            )
        if not misses: candidates.append((float(p["bore_mm"]), key, p))
        else: reasons.extend(misses)
    if not candidates:
        return {"ok": False, "key": None, "params": {}, "shortfalls": sorted(set(reasons))[:8] or ["no catalog cylinder meets all load cases"]}
    _, key, params = min(candidates)
    return {"ok": True, "key": key, "params": params, "shortfalls": [], "alternatives": [x[1] for x in sorted(candidates)[1:4]]}


def _prefers_variable_displacement(plan: dict, requirements: dict) -> bool:
    """True when the circuit cannot be served correctly by a fixed pump.

    Concurrent axes and load-independent speed both require the supply to
    follow demand.  A fixed pump forces the full displacement into whichever
    branch is open, which the solver correctly reports as over-speed or as a
    supply conflict; no amount of re-sizing repairs it.
    """
    if plan.get("prefer_variable_displacement") is not None:
        return bool(plan["prefer_variable_displacement"])
    if plan.get("simultaneous_functions") or plan.get("concurrency_groups"):
        return True
    if any(case.get("simultaneous_group") for case in plan.get("operating_cases", []) or []):
        return True
    for fn in (requirements or {}).get("functions", []) or []:
        if fn.get("speed_load_independent"):
            return True
    for driver in (requirements or {}).get("derived_design_drivers", []) or []:
        if driver.get("capability") in {
            "pressure_compensation_load_independence", "flow_priority_sharing"
        }:
            return True
    return False


def _select_capacity(comp_type: str, pressure_bar: float, flow_lpm: float | None, rpm: float = 1450.0,
                     volume_L: float | None = None, diameter_mm: float | None = None,
                     prefer_variable: bool = False) -> dict:
    passing = []
    flow_only = []          # everything satisfied EXCEPT the flow capacity
    closest = []
    for key, part in _parts(comp_type):
        p = part.get("params") or {}
        miss = []
        flow_short = False
        rating = _rating(p)
        if pressure_bar and (rating is None or rating < pressure_bar): miss.append(f"pressure rating {rating} < {pressure_bar} bar")
        cap = _flow_capacity(comp_type, p, rpm)
        if flow_lpm is not None and cap is not None and cap < flow_lpm:
            miss.append(f"flow capacity {cap:.3f} < {flow_lpm:.3f} L/min")
            flow_short = True
        if flow_lpm is not None and cap is None and comp_type in FLOW_TYPES | {"pump", "tank"}: miss.append("catalog flow capacity missing")
        actual_volume = p.get("nominal_volume_L") or p.get("volume_L")
        if volume_L is not None and (actual_volume is None or actual_volume < volume_L): miss.append(f"volume {actual_volume} < {volume_L:.3f} L")
        actual_d = p.get("pipe_diameter_mm")
        if diameter_mm is not None and (actual_d is None or actual_d < diameter_mm): miss.append(f"ID {actual_d} < {diameter_mm:.3f} mm")
        if not miss:
            metric = actual_volume if volume_L is not None else actual_d if diameter_mm is not None else cap if cap is not None else 0.0
            # A preferred class sorts ahead of an equally capable alternative
            # without ever overriding a hard capacity requirement.
            rank = 0 if (prefer_variable and p.get("variable_displacement")) else 1
            passing.append((rank, float(metric), key, p, cap))
        else:
            if flow_short and len(miss) == 1 and cap:
                flow_only.append((float(cap), key, p))
            closest.extend(miss)
    if not passing:
        # -------------------------------------------------------------- #
        # Parallel units.                                                  #
        #                                                                  #
        # A designer facing 736 L/min with 600 L/min as the largest         #
        # cartridge fits two of them, manifolded in parallel; they do not   #
        # abandon the machine.  Blocking instead cost b07, b10, b11 and     #
        # b18 their whole run.  This applies to FLOW shortfalls only: two   #
        # valves in parallel double the flow they can pass and do nothing   #
        # whatever for the pressure rating, so a pressure shortfall still   #
        # blocks and is reported as the catalog limit it is.                #
        # -------------------------------------------------------------- #
        if flow_only and flow_lpm:
            capacity, key, params = max(flow_only)
            units = math.ceil(float(flow_lpm) / capacity - 1e-9)
            if units <= MAX_PARALLEL_UNITS:
                return {
                    "ok": True, "key": key, "params": params, "units": units,
                    "capacity_flow_lpm": capacity * units, "unit_capacity_flow_lpm": capacity,
                    "shortfalls": [],
                    "notes": [
                        f"{units} x '{key}' in parallel: {flow_lpm:.1f} L/min exceeds the "
                        f"{capacity:.1f} L/min of the largest single {comp_type} in the catalog"
                    ],
                    "alternatives": [x[1] for x in sorted(flow_only, reverse=True)[1:4]],
                }
            closest.append(
                f"{flow_lpm:.1f} L/min needs {units} parallel units of the largest "
                f"{comp_type} ({capacity:.1f} L/min), above the {MAX_PARALLEL_UNITS}-unit limit"
            )
        return {"ok": False, "key": None, "params": {}, "shortfalls": sorted(set(closest))[:8] or [f"no {comp_type} catalog entries"]}
    _, _, key, params, cap = min(passing)
    return {"ok": True, "key": key, "params": params, "units": 1, "capacity_flow_lpm": cap, "shortfalls": [],
            "alternatives": [x[2] for x in sorted(passing)[1:4]]}


def _prefill_protected_actuators(topology: dict) -> set[str]:
    """Cylinders whose working side is fed by a prefill valve C port."""
    components = {c.get("id"): c for c in topology.get("components", []) or []}
    served: set[str] = set()
    for conn in topology.get("connections", []) or []:
        if conn.get("line") in {"signal", "mechanical"}:
            continue
        for near, near_port, far in (
            (conn.get("from_component"), conn.get("from_port"), conn.get("to_component")),
            (conn.get("to_component"), conn.get("to_port"), conn.get("from_component")),
        ):
            if (
                components.get(near, {}).get("comp_type") == "prefill_valve"
                and str(near_port) == "C"
                and components.get(far, {}).get("comp_type") == "cylinder"
            ):
                served.add(far)
    return served


def _catalog_leakage_lpm(params: dict) -> float | None:
    """Internal leakage in L/min from catalog data, if it can be established.

    Seat-sealing elements are described qualitatively ("leak-free seat").  That
    is a real engineering statement -- a seated poppet has no designed leakage
    path -- so it resolves to zero rather than to unknown.  Anything genuinely
    unknown stays None so the drift check reports `not_evaluated` instead of
    inventing a number.
    """
    if params.get("internal_leakage_lpm") is not None:
        return float(params["internal_leakage_lpm"])
    if params.get("internal_leakage_ml_min") is not None:
        return float(params["internal_leakage_ml_min"]) / 1_000.0
    descriptor = str(params.get("leakage") or "").strip().lower()
    if descriptor and ("leak-free" in descriptor or "leak free" in descriptor or "zero" in descriptor):
        return 0.0
    return None


CYLINDER_SIDE_PORT = {"A": "cap", "B": "rod"}


def _line_scopes(topology: dict) -> dict[str, dict]:
    """Attribute each flow component to the cylinder line it belongs to.

    A breadth-first walk starts at every cylinder port and spreads across
    hydraulic (non-signal, non-mechanical) connections until it reaches a
    directional valve, which is where the cap and rod lines merge into the
    shared supply.  Components reached from exactly one side belong to that
    side; anything reached from both, or from none, is treated as shared.
    """
    components = {c.get("id"): c for c in topology.get("components", []) or []}
    adjacency: dict[str, set[str]] = {cid: set() for cid in components}
    for conn in topology.get("connections", []) or []:
        if conn.get("line") in {"signal", "mechanical"}:
            continue
        a, b = conn.get("from_component"), conn.get("to_component")
        if a in adjacency and b in adjacency:
            adjacency[a].add(b)
            adjacency[b].add(a)
    # A directional valve terminates the walk: past it, the line is shared.
    barriers = {
        cid for cid, comp in components.items()
        if comp.get("comp_type") in {"dcv", "proportional_dcv", "servo_valve"}
    }
    reached: dict[str, set[str]] = {cid: set() for cid in components}
    for cid, comp in components.items():
        if comp.get("comp_type") != "cylinder":
            continue
        for conn in topology.get("connections", []) or []:
            if conn.get("line") in {"signal", "mechanical"}:
                continue
            for near, near_port, far in (
                (conn.get("from_component"), conn.get("from_port"), conn.get("to_component")),
                (conn.get("to_component"), conn.get("to_port"), conn.get("from_component")),
            ):
                if near != cid:
                    continue
                side = CYLINDER_SIDE_PORT.get(str(near_port))
                if not side or far not in components:
                    continue
                queue, seen = [far], {cid, far}
                while queue:
                    node = queue.pop(0)
                    reached[node].add(side)
                    if node in barriers:
                        continue
                    for nxt in adjacency.get(node, set()):
                        if nxt not in seen and components.get(nxt, {}).get("comp_type") != "cylinder":
                            seen.add(nxt)
                            queue.append(nxt)
    scopes: dict[str, dict] = {}
    for cid, sides in reached.items():
        scopes[cid] = {"side": next(iter(sides)) if len(sides) == 1 else None,
                       "sides": sorted(sides)}
    return scopes


def _line_flow(cases: list[dict], side: str | None, fallback_lpm: float) -> float:
    """Worst-case flow seen on one cylinder line across the given cases."""
    if not cases:
        return fallback_lpm
    flows = []
    for case in cases:
        inlet = float(case.get("required_inlet_flow_lpm") or 0.0)
        outlet = float(case.get("return_flow_lpm") or 0.0)
        direction = str(case.get("direction") or "extend")
        if side is None:
            flows.append(max(inlet, outlet, float(case.get("required_pump_flow_lpm") or 0.0)))
            continue
        # On extension the cap side is the inlet and the rod side the return.
        if side == "cap":
            flows.append(inlet if direction == "extend" else outlet)
        else:
            flows.append(outlet if direction == "extend" else inlet)
    return max(flows + [0.0])


def _relief_override_bar(params: dict, flow_lpm: float) -> float:
    """Pressure rise above the nameplate setting when the valve passes `flow_lpm`.

    This mirrors the quadratic loss law used by the steady solver
    (``hydraulic_engine.network._k``) so that the setting chosen here and the
    pressure computed there are consistent.  If the two ever diverge, a design
    that sizing believes is inside the limit will solve outside it.
    """
    q_rated = params.get("max_flow_lpm") or params.get("q_nom_lpm_at_dp10") or 100.0
    dp_rated = params.get("rated_flow_DP_bar") or params.get("dp_nom_per_edge_bar") or 3.0
    k = float(dp_rated) / max(float(q_rated) ** 2, 1e-12)
    return k * float(flow_lpm) ** 2


def _accumulator_volume(delta_v_L: float, p1_bar: float, p2_bar: float, p0_bar: float, exponent: float = 1.4) -> float:
    # absolute pressure is essential when the lower pressure is not very high
    p0, p1, p2 = p0_bar + 1.01325, p1_bar + 1.01325, p2_bar + 1.01325
    denominator = (p0 / p1) ** (1.0 / exponent) - (p0 / p2) ** (1.0 / exponent)
    return delta_v_L / denominator if denominator > 0 else math.inf


def run_sizing(topology: dict, plan: dict, requirements: dict | None = None) -> dict:
    requirements = requirements or {}
    p_work = float(plan.get("system_design_pressure_bar") or 0.0)
    p_max = _max_pressure(requirements, plan) or p_work
    rpm = float(plan.get("pump_speed_rpm") or 1450.0)
    if p_work <= 0 or p_max <= 0:
        return {"system_design_pressure_bar": p_work, "max_system_pressure_bar": p_max,
                "system_flow_lpm": None, "shaft_power_kw": None, "components": [], "operating_cases": [],
                "metrics": {}, "notes": ["positive working and maximum pressure are required"], "status": "clarification_required"}
    if p_work > p_max:
        p_work = p_max
    explicit_cases = [dict(x) for x in plan.get("operating_cases", []) or []]
    cases = _derive_cases(topology, plan, requirements)
    inputs = {x.get("component_id"): x for x in plan.get("components", []) or []}
    components = topology.get("components", []) or []
    sized: dict[str, dict] = {}
    case_results: list[dict] = []
    # `role` says WHICH system pressure this is.  An acceptance criterion for a
    # stated working pressure must not bind to the relief ceiling, and vice
    # versa; see `criteria._pressure_role`.
    metrics: dict[str, dict[str, Any]] = {
        "system.design_pressure_bar": {"kind": "pressure", "value": p_work, "unit": "bar", "role": "nominal"},
        "system.max_pressure_bar": {"kind": "pressure", "value": p_max, "unit": "bar", "role": "ceiling"},
    }
    notes: list[str] = []
    has_cylinders = any(c.get("comp_type") == "cylinder" for c in components)
    missing_explicit_cases = has_cylinders and not explicit_cases
    if missing_explicit_cases:
        notes.append(
            "cylinders exist but the planner supplied no explicit operating cases; "
            "fallback calculations are diagnostic only"
        )

    def record(comp: dict, selection: dict, required: dict, achieved: dict | None = None) -> None:
        # Carry the planner's hold/leakage assumptions through to the result so
        # the power-loss drift transient has data to work with.  Without this
        # the field exists in the schema but never reaches the check, and every
        # hold verification returns `not_evaluated` forever.
        item = inputs.get(comp["id"], {})
        for key in ("assumed_leakage_lpm", "required_hold_duration_s", "allowable_drift_mm"):
            if item.get(key) is not None and required.get(key) is None:
                required[key] = item[key]
        if required.get("assumed_leakage_lpm") is None:
            params = selection.get("params") or {}
            fallback = _catalog_leakage_lpm(params)
            if fallback is not None:
                required["assumed_leakage_lpm"] = fallback
                required["leakage_source"] = "catalog model_only figure"
        units = int(selection.get("units") or 1)
        params = dict(selection.get("params") or {})
        if units > 1:
            # The compiled network and every downstream flow check see one
            # element per component id, so the parallel bank is presented as the
            # single equivalent element it hydraulically is: n times the flow at
            # the same pressure rating and the same drop.
            for key in ("max_flow_lpm", "flow_at_1450rpm_lpm", "q_nom_lpm_at_dp10"):
                if isinstance(params.get(key), (int, float)):
                    params[key] = float(params[key]) * units
            notes.extend(selection.get("notes") or [])
        sized[comp["id"]] = {
            "component_id": comp["id"], "comp_type": comp["comp_type"], "selected_key": selection.get("key"),
            "parallel_units": units,
            "computed_requirements": required, "selected_params": params,
            "achieved": (achieved or {}) | ({"parallel_units": units} if units > 1 else {}),
            "ok": bool(selection.get("ok")), "shortfalls": selection.get("shortfalls") or [],
            "alternatives": selection.get("alternatives") or [],
        }

    # Cylinders are selected against every case belonging to them.
    for comp in components:
        if comp.get("comp_type") != "cylinder": continue
        related = [c for c in cases if c.get("actuator_id") == comp["id"]]
        if not related:
            record(comp, {"ok": False, "shortfalls": ["no operating case for cylinder"]}, {"design_pressure_bar": p_work})
            continue
        required_stroke = float(
            (plan.get("actuator_strokes_mm") or {}).get(comp["id"])
            or _required_actuator_stroke_mm(related)
        )
        selection = _select_cylinder(related, p_work, required_stroke)
        # ---------------------------------------------------------------- #
        # Stroke is published as a metric.                                   #
        #                                                                    #
        # No `length` metric existed anywhere in the engine, so EVERY stroke #
        # or travel acceptance criterion resolved to `not_evaluated` on      #
        # every machine, forever -- and the semantic reviewer then read that #
        # as an unverified requirement and rejected otherwise sound sizing.  #
        # Both numbers were already computed here.                           #
        # ---------------------------------------------------------------- #
        selected_stroke = (selection.get("params") or {}).get("stroke_mm")
        metrics[f"component.{comp['id']}.stroke_mm"] = {
            "kind": "length",
            "value": float(selected_stroke if selected_stroke is not None else required_stroke),
            "unit": "mm",
            "function_id": comp.get("function_id"),
            "component_id": comp["id"],
            "verification": "achieved" if selected_stroke is not None else "required",
            "role": "stroke",
        }
        achieved = {}
        if selection["ok"]:
            params = selection["params"]
            cap = _area_cm2(params["bore_mm"], params.get("rod_mm", 0.0), "cap")
            ann = _area_cm2(params["bore_mm"], params.get("rod_mm", 0.0), "rod")
            case_forces = []
            for case in related:
                speed = _speed(case)
                direction = case.get("direction", "extend")
                inlet_area, return_area = (ann, cap) if direction == "retract" else (cap, ann)
                inlet_flow = 6.0 * inlet_area * speed if speed is not None else case.get("target_flow_lpm")
                if speed is not None:
                    return_flow = 6.0 * return_area * speed
                elif inlet_flow and inlet_area:
                    # Without a speed the return flow was dropped entirely, which
                    # under-rates everything on the discharge line.  On retract the
                    # cap side pushes out MORE than the annulus takes in, so a valve
                    # sized on the inlet alone is too small: a 40 L/min DCV was
                    # selected for a line that had to pass 40.5, the flow variable
                    # pinned at its bound, and the phase came back `infeasible`.
                    # The ratio is fixed geometry, so this is derivation, not a guess.
                    return_flow = float(inlet_flow) * return_area / inlet_area
                else:
                    return_flow = None
                pump_flow = inlet_flow
                if case.get("mode") == "regenerative" and direction == "extend" and speed is not None:
                    pump_flow = 6.0 * (cap - ann) * speed
                capacity = p_work * inlet_area / 100.0
                result = dict(case)
                result.update({"target_speed_m_s": speed, "required_inlet_flow_lpm": inlet_flow,
                               "return_flow_lpm": return_flow, "required_pump_flow_lpm": pump_flow,
                               "available_force_kN": capacity, "cap_area_cm2": cap, "annulus_area_cm2": ann})
                case_results.append(result)
                case_forces.append(capacity)
                phase = slug(case.get("phase_id") or case.get("id"))
                scope = {
                    "phase_id": case.get("phase_id") or case.get("id"),
                    "function_id": case.get("function_id") or comp.get("function_id"),
                    "component_id": comp["id"],
                }
                metrics[f"phase.{phase}.{comp['id']}.force_kN"] = {
                    "kind": "force", "value": capacity, "unit": "kN", **scope
                }
                case_stroke = case.get("stroke_mm")
                # A hold phase travels nowhere, and its zero is not a stroke the
                # machine offers.  Published, it became the `min` of an unscoped
                # "usable stroke >= 1000 mm" criterion and failed a cylinder that
                # had exactly the stroke asked for.
                if case_stroke:
                    metrics[f"phase.{phase}.{comp['id']}.stroke_mm"] = {
                        "kind": "length", "value": float(case_stroke), "unit": "mm",
                        "role": "phase_stroke", **scope
                    }
                if pump_flow is not None:
                    metrics[f"phase.{phase}.{comp['id']}.required_flow_lpm"] = {
                        "kind": "flow",
                        "value": pump_flow,
                        "unit": "L/min",
                        "verification": "required",
                        **scope,
                    }
            achieved = {"force_kN": round(min(case_forces), 3), "cap_area_cm2": round(cap, 4), "annulus_area_cm2": round(ann, 4)}
        required_area = max((abs(float(c.get("load_N", 0.0))) / 1_000.0 * float(c.get("force_margin", 1.25)) * 100.0 / p_work for c in related), default=0.0)
        record(comp, selection, {"design_pressure_bar": p_work, "max_stroke_mm": required_stroke,
                                 "minimum_loaded_area_cm2": round(required_area, 4), "operating_case_ids": [c.get("id") for c in related]}, achieved)

    # ------------------------------------------------------------------ #
    # Prefill-assisted approach.                                           #
    #                                                                      #
    # When a prefill valve feeds the working side from tank during a rapid #
    # approach, the pump only has to supply the pressing flow.  Sizing the #
    # pump for the approach volume of a large-bore press produces a wholly #
    # unrealistic machine, so those cases are excluded from pump duty and  #
    # their flow is recorded as coming from the prefill path instead.      #
    # ------------------------------------------------------------------ #
    has_prefill = any(c.get("comp_type") == "prefill_valve" for c in components)
    prefill_actuators = set()
    if has_prefill:
        prefill_actuators = _prefill_protected_actuators(topology)
        for case in case_results:
            if case.get("mode") == "prefill" or (
                case.get("actuator_id") in prefill_actuators
                and str(case.get("segment") or case.get("phase_id") or "").lower().find("approach") >= 0
            ):
                case["supplied_by_prefill"] = True
                case["pump_flow_before_prefill_lpm"] = case.get("required_pump_flow_lpm")
                case["required_pump_flow_lpm"] = 0.0
                notes.append(
                    f"operating case '{case.get('id')}' is fed through the prefill valve; "
                    "the pump is sized for the pressing flow only"
                )

    demands = {str(c.get("id")): float(c.get("required_pump_flow_lpm") or 0.0) for c in case_results}
    group_demands = []
    explicit_groups = plan.get("concurrency_groups", []) or []
    if explicit_groups:
        for group in explicit_groups: group_demands.append(sum(demands.get(str(cid), 0.0) for cid in group))
    grouped: dict[str, float] = {}
    for case in case_results:
        if case.get("simultaneous_group"):
            grouped[str(case["simultaneous_group"])] = grouped.get(str(case["simultaneous_group"]), 0.0) + float(case.get("required_pump_flow_lpm") or 0.0)
    group_demands.extend(grouped.values())
    if plan.get("simultaneous_functions") and not group_demands:
        by_actuator: dict[str, float] = {}
        for case in case_results:
            by_actuator[case["actuator_id"]] = max(by_actuator.get(case["actuator_id"], 0.0), float(case.get("required_pump_flow_lpm") or 0.0))
        group_demands.append(sum(by_actuator.values()))
    system_flow = max(list(demands.values()) + group_demands + [0.0])
    # Stored energy may define the pump duty even when no cylinder operating
    # case is present (benchmark 16).  Size the pump for recharge/average flow,
    # never silently for the accumulator-assisted peak.
    accumulator_recharge_flows = []
    for comp in components:
        if comp.get("comp_type") != "accumulator": continue
        item = inputs.get(comp["id"], {})
        peak = float(item.get("peak_flow_lpm") or 0.0)
        discharge = float(item.get("discharge_duration_s") or 0.0)
        recharge = float(item.get("recharge_duration_s") or 0.0)
        if peak and discharge:
            accumulator_recharge_flows.append(peak * discharge / max(discharge + recharge, discharge))
    system_flow = max([system_flow] + accumulator_recharge_flows)

    # ------------------------------------------------------------------ #
    # Pump selection at the actual prime-mover speed.                      #
    #                                                                      #
    # Two behaviours matter here.  (1) A design that runs several axes at  #
    # once, or that requires load-independent speed, needs flow on demand: #
    # a fixed pump forces every branch to swallow full displacement, which #
    # the network solver then reports as an unsatisfiable supply.  Such a  #
    # design is biased to variable displacement.  (2) A multi-pump circuit #
    # (hi-lo, dedicated-axis) must split duty per pump instead of sizing   #
    # every pump for the whole system flow.                                #
    # ------------------------------------------------------------------ #
    pump_components = [c for c in components if c.get("comp_type") == "pump"]
    pump_duties = plan.get("pump_duty_lpm") or {}
    prefer_variable = _prefers_variable_displacement(plan, requirements)
    pump_capacity = None
    pump_capacities: dict[str, float] = {}
    for comp in pump_components:
        cid = comp.get("id")
        item = inputs.get(cid, {})
        duty = item.get("duty_flow_lpm")
        if duty is None:
            duty = pump_duties.get(cid)
        if duty is None and len(pump_components) > 1:
            # Without an explicit split each pump must still be able to carry the
            # largest single-branch demand; it must not be sized for the sum.
            duty = max([float(c.get("required_pump_flow_lpm") or 0.0) for c in case_results] + [0.0])
        required_flow = float(duty) if duty is not None else system_flow
        selection = _select_capacity("pump", p_work, required_flow, rpm,
                                     prefer_variable=prefer_variable)
        achieved = {}
        if selection["ok"]:
            capacity = float(selection.get("capacity_flow_lpm") or 0.0)
            pump_capacities[cid] = capacity
            pump_capacity = (pump_capacity or 0.0) + capacity
            variable = bool(selection["params"].get("variable_displacement"))
            achieved = {"flow_lpm": round(required_flow if variable else capacity, 4),
                        "capacity_flow_lpm": round(capacity, 4),
                        "duty_flow_lpm": round(required_flow, 4),
                        "speed_rpm": rpm, "variable_displacement": variable}
        record(comp, selection,
               {"min_pressure_bar": p_work, "min_flow_lpm": round(required_flow, 4),
                "speed_rpm": rpm, "prefer_variable_displacement": prefer_variable},
               achieved)
    if prefer_variable and pump_components and not any(
        (sized.get(c["id"], {}).get("selected_params") or {}).get("variable_displacement")
        for c in pump_components
    ):
        notes.append(
            "this design needs flow on demand (simultaneous functions or load-independent speed) "
            "but no variable-displacement pump was selected; concurrent branches will be "
            "flow-starved or over-supplied"
        )

    # ------------------------------------------------------------------ #
    # Relief setting.                                                      #
    #                                                                      #
    # A relief valve does not hold its nameplate setting while it passes   #
    # flow: the solved pressure is setting + override, where the override  #
    # is the quadratic loss k*Q^2 of the selected cartridge at the flow it #
    # actually spills.  Setting the valve AT the hard limit therefore      #
    # guarantees that every stall and every relieving phase solves ABOVE   #
    # the limit and fails the acceptance check.  The setting must be       #
    # placed so that setting + override <= p_max.                          #
    # ------------------------------------------------------------------ #
    relief_flow = float(pump_capacity or system_flow or 0.0)
    relief_selection_probe = _select_capacity("relief_valve", p_max, relief_flow, rpm)
    relief_override = 0.0
    if relief_selection_probe.get("ok"):
        relief_override = _relief_override_bar(relief_selection_probe.get("params") or {}, relief_flow)
    explicit_relief = plan.get("relief_setting_bar")
    ceiling = p_max - relief_override
    if explicit_relief is not None:
        relief_setting = float(explicit_relief)
    else:
        relief_setting = min(p_work * 1.10, ceiling)
    relief_setting = min(relief_setting, ceiling)
    if relief_setting < p_work:
        # The working pressure cannot be reached without lifting the relief.
        notes.append(
            f"relief setting {relief_setting:.2f} bar (max {p_max:g} bar minus {relief_override:.2f} bar "
            f"override at {relief_flow:.2f} L/min) is below the working pressure {p_work:.2f} bar; "
            "raise the pressure ceiling, lower the working pressure, or select a larger relief valve"
        )
        relief_infeasible = True
    else:
        relief_infeasible = False
    metrics["system.relief_setting_bar"] = {
        "kind": "pressure", "value": relief_setting, "unit": "bar", "role": "ceiling",
    }
    # The override is a pressure DIFFERENCE across the cartridge, not a pressure
    # the system runs at.  Publishing it as `pressure` put a ~2 bar number in the
    # candidate set of every unscoped pressure criterion; a `mean` aggregation
    # then reported the working pressure of a 200 bar machine as 160 bar.
    metrics["system.relief_override_bar"] = {
        "kind": "pressure_drop", "value": relief_override, "unit": "bar",
    }
    # The pressure the system actually reaches when the relief is wide open.
    metrics["system.relief_limited_pressure_bar"] = {
        "kind": "pressure", "value": relief_setting + relief_override, "unit": "bar",
        "verification": "required", "role": "ceiling",
    }
    for comp in components:
        if comp.get("comp_type") != "relief_valve": continue
        selection = _select_capacity("relief_valve", p_max, relief_flow, rpm)
        override = _relief_override_bar(selection.get("params") or {}, relief_flow) if selection.get("ok") else 0.0
        if selection.get("ok") and relief_infeasible:
            selection = dict(selection, ok=False, shortfalls=[
                f"no relief setting satisfies working {p_work:g} bar and maximum {p_max:g} bar "
                f"with a {override:.2f} bar override at {relief_flow:.2f} L/min"
            ])
        record(comp, selection,
               {"min_pressure_bar": p_max, "min_flow_lpm": relief_flow,
                "setting_bar": relief_setting, "pressure_ceiling_bar": p_max},
               {"setting_bar": relief_setting, "override_bar": round(override, 4),
                "relieving_pressure_bar": round(relief_setting + override, 4)})

    # ------------------------------------------------------------------ #
    # Branch components are sized for the flow on the LINE THEY SIT ON.    #
    #                                                                      #
    # Scoping only by function is too coarse: a rod-side valve was being   #
    # required to pass the cap-side regenerative inlet flow it will never  #
    # see, which can exceed the whole catalog.  `line_scope` walks the     #
    # connection graph to decide whether a component is on the cap side,   #
    # the rod side, or the shared supply of its actuator.                  #
    # ------------------------------------------------------------------ #
    cyl_function = {c["id"]: c.get("function_id") for c in components if c.get("comp_type") == "cylinder"}
    line_scopes = _line_scopes(topology)

    # ------------------------------------------------------------------ #
    # Capability metrics.                                                  #
    #                                                                      #
    # "Extend and retract speeds should be adjustable" is a real, checkable#
    # requirement, and it arrives as a boolean target.  Without a boolean   #
    # metric to bind to, `_metric_kind` classified it as a SPEED criterion  #
    # and the check reported that no speed metric was comparable with a     #
    # boolean -- an error message about the design, caused by the absence   #
    # of a metric.  Speed adjustability is structural: it is true when a    #
    # metering element sits on that function's lines.                       #
    # ------------------------------------------------------------------ #
    for cyl_id, fn in cyl_function.items():
        if not fn:
            continue
        adjustable = any(
            c.get("comp_type") in ADJUSTABLE_FLOW_TYPES
            and (c.get("function_id") == fn or cyl_function.get(c.get("function_id")) == fn)
            for c in components
        )
        metrics[f"capability.{fn}.speed_adjustable"] = {
            "kind": "capability", "value": 1.0 if adjustable else 0.0, "unit": "boolean",
            "function_id": fn, "component_id": cyl_id,
        }
    # ------------------------------------------------------------------ #
    # Mirror-direction line envelope.                                      #
    #                                                                      #
    # A cylinder sized for one direction only still has to come back, and  #
    # the simulation frames that motion whether or not the plan named it.  #
    # On retract the CAP side discharges cap_area*v -- more than the       #
    # annulus takes in -- so a valve sized from the extend cases alone     #
    # saturates on the return: b09's injection servo was pinned at its     #
    # 100 L/min bound and the retract phase came back `infeasible`.  The   #
    # mirror case is fixed geometry at the same speed, so this is          #
    # derivation, not a new assumption, and it only ever widens a line     #
    # envelope; pump duty is untouched because the reverse inlet flow is   #
    # always the smaller one.                                              #
    # ------------------------------------------------------------------ #
    line_cases = list(case_results)
    for cyl_id in cyl_function:
        owned = [c for c in case_results if c.get("actuator_id") == cyl_id]
        directions = {str(c.get("direction") or "extend") for c in owned}
        if len(directions) != 1:
            continue
        for case in owned:
            speed = case.get("target_speed_m_s")
            cap, ann = case.get("cap_area_cm2"), case.get("annulus_area_cm2")
            if not speed or not cap or not ann:
                continue
            reverse = "retract" if str(case.get("direction") or "extend") == "extend" else "extend"
            inlet_area, return_area = (ann, cap) if reverse == "retract" else (cap, ann)
            line_cases.append(dict(
                case,
                id=f"{case.get('id')}_mirror",
                direction=reverse,
                derived_mirror=True,
                required_inlet_flow_lpm=6.0 * inlet_area * speed,
                return_flow_lpm=6.0 * return_area * speed,
                required_pump_flow_lpm=6.0 * inlet_area * speed,
            ))

    for comp in components:
        typ, cid = comp.get("comp_type"), comp.get("id")
        if typ not in FLOW_TYPES: continue
        fn = comp.get("function_id")
        related = [c for c in line_cases if fn and (c.get("function_id") == fn or cyl_function.get(c.get("actuator_id")) == fn)]
        scope = line_scopes.get(cid, {})
        side = scope.get("side")
        branch_flow = _line_flow(related, side, system_flow)
        pressure_requirement = 20.0 if typ == "cooler" or (typ == "filter" and "return" in str(comp.get("role") or "").lower()) else p_max
        selection = _select_capacity(typ, pressure_requirement, branch_flow, rpm)
        achieved = {}
        required = {"min_pressure_bar": pressure_requirement, "min_flow_lpm": round(branch_flow, 4),
                    "line_side": side or "shared", "operating_case_ids": [c.get("id") for c in related]}
        if typ == "counterbalance_valve" and selection["ok"]:
            load_pressures = []
            for case in related:
                cyl = sized.get(case.get("actuator_id"), {}).get("selected_params") or {}
                area = _area_cm2(cyl.get("bore_mm", 0.0), cyl.get("rod_mm", 0.0), "cap" if case.get("direction") == "extend" else "rod")
                if area > 0: load_pressures.append(abs(float(case.get("load_N", 0.0))) / 1_000.0 * 100.0 / area)
            setting = 1.3 * max(load_pressures or [0.0])
            required["max_load_induced_pressure_bar"] = round(max(load_pressures or [0.0]), 4)
            achieved["setting_bar"] = round(setting, 4)
        record(comp, selection, required, achieved)

    # Lines are selected by calculated inner diameter, not pressure alone.
    pressure_velocity = float(plan.get("line_velocity_pressure_m_s") or 4.0)
    return_velocity = float(plan.get("line_velocity_return_m_s") or 2.5)
    for comp in components:
        if comp.get("comp_type") != "pipe": continue
        line = str(comp.get("role") or "").lower()
        velocity = return_velocity if "return" in line else pressure_velocity
        diameter = math.sqrt(4.0 * (system_flow / 60_000.0) / (math.pi * velocity)) * 1_000.0 if system_flow > 0 else 0.0
        selection = _select_capacity("pipe", p_max, None, rpm, diameter_mm=diameter)
        record(comp, selection, {"min_pressure_bar": p_max, "design_flow_lpm": system_flow,
                                 "max_velocity_m_s": velocity, "min_id_mm": round(diameter, 4)})

    # Accumulators: peak deficit, pressure window, and recharge balance.
    for comp in components:
        if comp.get("comp_type") != "accumulator": continue
        item = inputs.get(comp["id"], {})
        peak = float(item.get("peak_flow_lpm") or 0.0)
        discharge = float(item.get("discharge_duration_s") or 0.0)
        recharge = float(item.get("recharge_duration_s") or 0.0)
        p1 = float(item.get("min_operating_pressure_bar") or p_work * 0.85)
        p2 = float(item.get("max_operating_pressure_bar") or p_max)
        p0 = float(item.get("precharge_pressure_bar") or 0.9 * p1)
        average_pump = peak * discharge / max(discharge + recharge, discharge, 1e-9) if peak and discharge else 0.0
        deficit = max(peak - average_pump, 0.0)
        delta_v = deficit * discharge / 60.0
        volume = _accumulator_volume(delta_v, p1, p2, p0) if delta_v else 0.0
        selection = _select_capacity("accumulator", p_max, None, rpm, volume_L=volume)
        required = {"peak_flow_lpm": peak, "discharge_duration_s": discharge, "recharge_duration_s": recharge,
                    "pump_recharge_flow_lpm": round(average_pump, 6), "required_fluid_volume_L": round(delta_v, 6),
                    "required_nominal_volume_L": round(volume, 6), "min_operating_pressure_bar": p1,
                    "max_operating_pressure_bar": p2, "precharge_pressure_bar": p0, "polytropic_exponent": 1.4}
        if selection["ok"]: selection["params"] = dict(selection["params"], precharge_pressure_bar=p0,
                                                        min_operating_pressure_bar=p1, max_operating_pressure_bar=p2,
                                                        polytropic_exponent=1.4)
        record(comp, selection, required, {"nominal_volume_L": selection.get("params", {}).get("nominal_volume_L")})

    # Reservoir and non-hydraulic logic elements.
    for comp in components:
        if comp.get("comp_type") == "tank":
            volume = 3.0 * (pump_capacity or system_flow)
            selection = _select_capacity("tank", 0.0, pump_capacity or system_flow, rpm, volume_L=volume)
            record(comp, selection, {"min_volume_L": round(volume, 4), "min_pump_flow_lpm": pump_capacity or system_flow})
        elif comp.get("comp_type") in LOGIC_TYPES:
            typ = comp.get("comp_type")
            selection = _select_capacity(typ, p_max if typ in {"pressure_switch", "pressure_sensor"} else 0.0, None, rpm)
            record(comp, selection, {"selection_note": "generic model only; select and validate the safety/control hardware before release"})

    known_ids = set(sized)
    for comp in components:
        if comp["id"] in known_ids: continue
        record(comp, {"ok": False, "shortfalls": [f"no sizing model/catalog selector for {comp.get('comp_type')}"]}, {})

    power_flow = system_flow
    shaft_power = p_work * power_flow / 600.0 / 0.8 if power_flow else 0.0
    failed = [x for x in sized.values() if not x.get("ok")]
    if failed: notes.append(f"{len(failed)} component(s) have catalog/model gaps; no valid end-to-end claim is permitted")
    notes.append("pump flow is the worst operating/concurrency case; individual valves and lines use scoped flow envelopes")
    return {
        "system_design_pressure_bar": round(p_work, 4), "max_system_pressure_bar": round(p_max, 4),
        "relief_setting_bar": round(relief_setting, 4), "system_flow_lpm": round(system_flow, 4),
        "pump_capacity_flow_lpm": round(pump_capacity, 4) if pump_capacity is not None else None,
        "shaft_power_kw": round(shaft_power, 4), "components": [sized[c["id"]] for c in components],
        "operating_cases": case_results, "metrics": metrics, "notes": notes,
        "status": "incomplete" if failed or missing_explicit_cases else "complete",
    }


def check_acceptance(requirements: dict, sizing: dict) -> list[dict]:
    return evaluate_criteria(requirements or {}, sizing.get("metrics", {}) or {}, "sizing")
