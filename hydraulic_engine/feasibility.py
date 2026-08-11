"""Is this machine buildable from this catalog, and at what pressure?

Sizing used to answer that question by accident, and far too late.  A design
pressure was chosen by the language model, the smallest bore satisfying the
worst force case was selected at that pressure, the fastest speed case was then
applied to the same bore, and nothing checked the product.  b09 asked a 370 mm
bore for 0.31 m/s and arrived at 2,337 L/min; b13 demanded 630 bar of a catalog
whose best pump is rated 350.  In both cases the failure surfaced as a list of
"no catalog part fits" errors after a topology had been built and reviewed, and
the advice handed back was prose.

Design pressure is a one-dimensional search over the pressure classes the
catalog actually offers, and it is decided by three equations:

    A_req = F_max * margin * 100 / p        [cm^2, F in kN, p in bar]
    Q_req = A_req * v_max * 6               [L/min]
    P_hyd = p * Q_req / 600                 [kW]

Raising the pressure shrinks the bore, which shrinks the flow, which shrinks the
pump -- and eventually leaves the catalog behind at the top end.  Lowering it
does the reverse.  There is generally a window, and this module finds it before
a single component is placed.  What it cannot find, it names: the architecture
the machine requires (regeneration, prefill, a high/low pump pair, accumulator
support, or split rapid and working stages) with the numbers that force the
choice.
"""
from __future__ import annotations

import math
from typing import Any

from component_catalog import CATALOG

from .units import quantity_value, slug


#: The classes any powered linear axis needs, so the ceiling is the lowest of
#: their pressure ratings rather than the highest rating in the whole catalog.
ESSENTIAL_CLASSES = ("cylinder", "pump", "relief_valve")
#: Directional control: at least one of these has to be rated for the pressure.
DIRECTIONAL_CLASSES = ("proportional_dcv", "dcv", "servo_valve")
#: Pressure classes to consider, in bar.  Real machines are specified on this
#: ladder, and searching it keeps the answer to a number a designer would write.
PRESSURE_LADDER = (63.0, 100.0, 140.0, 160.0, 180.0, 200.0, 210.0, 250.0, 280.0, 315.0, 350.0)
#: Parallel cartridges allowed on one line before the manifold is the problem.
MAX_PARALLEL_UNITS = 4
DEFAULT_FORCE_MARGIN = 1.25
#: Used only when the requirements state no force and no speed anywhere -- a
#: conventional industrial working pressure, reported as the default it is.
DEFAULT_DESIGN_PRESSURE_BAR = 210.0


def _params(comp_type: str) -> list[dict]:
    return [v.get("params") or {} for v in CATALOG.values() if v.get("type") == comp_type]


def _rating(params: dict) -> float | None:
    for key in ("P_cont_bar", "P_max_bar", "P_max_primary_bar", "WP_bar"):
        if isinstance(params.get(key), (int, float)):
            return float(params[key])
    return None


def _flow(comp_type: str, params: dict, rpm: float = 1450.0) -> float | None:
    if comp_type == "pump" and params.get("displacement_cc_rev"):
        return float(params["displacement_cc_rev"]) * rpm * float(params.get("volumetric_eff", 0.9)) / 1_000.0
    for key in ("max_flow_lpm", "max_pump_flow_lpm", "flow_at_1450rpm_lpm"):
        if isinstance(params.get(key), (int, float)):
            return float(params[key])
    return None


def catalog_envelope() -> dict[str, Any]:
    """The pressure and flow the catalog can actually deliver."""
    per_class: dict[str, dict[str, float | None]] = {}
    for comp_type in {v.get("type") for v in CATALOG.values() if v.get("type")}:
        parts = _params(comp_type)
        ratings = [r for r in (_rating(p) for p in parts) if r is not None]
        flows = [f for f in (_flow(comp_type, p) for p in parts) if f is not None]
        per_class[comp_type] = {
            "max_pressure_bar": max(ratings) if ratings else None,
            "max_flow_lpm": max(flows) if flows else None,
        }
    essential = [
        per_class.get(c, {}).get("max_pressure_bar")
        for c in ESSENTIAL_CLASSES
        if per_class.get(c, {}).get("max_pressure_bar") is not None
    ]
    directional = [
        per_class.get(c, {}).get("max_pressure_bar")
        for c in DIRECTIONAL_CLASSES
        if per_class.get(c, {}).get("max_pressure_bar") is not None
    ]
    ceiling = min(essential) if essential else None
    if directional:
        # Only ONE directional class has to be rated for the pressure, so the
        # best of them sets the limit, not the worst.
        ceiling = min(ceiling, max(directional)) if ceiling is not None else max(directional)
    return {"per_class": per_class, "max_design_pressure_bar": ceiling}


def _cylinder_options(pressure_bar: float) -> list[dict]:
    """Catalog cylinders rated for this pressure, smallest bore first."""
    out = []
    for params in _params("cylinder"):
        bore = params.get("bore_mm")
        if not bore or (_rating(params) or -1) < pressure_bar:
            continue
        cap = math.pi * (float(bore) / 10.0) ** 2 / 4.0
        rod = float(params.get("rod_mm") or 0.0)
        out.append({
            "bore_mm": float(bore),
            "rod_mm": rod,
            "cap_area_cm2": cap,
            "annulus_area_cm2": cap - math.pi * (rod / 10.0) ** 2 / 4.0,
            "stroke_range_mm": params.get("stroke_range_mm"),
        })
    return sorted(out, key=lambda x: x["bore_mm"])


def _stroke_ok(option: dict, travel_mm: float) -> bool:
    stroke_range = option.get("stroke_range_mm")
    if not travel_mm or not stroke_range:
        return True
    return float(stroke_range[0]) <= travel_mm <= float(stroke_range[1])


def _criterion_forces(requirements: dict, function_id: str | None) -> list[float]:
    """Loads stated as acceptance criteria, in newtons.

    A payload is normally written as a mass -- "rated to lift about 5,000 kg" --
    and lands in the acceptance criteria rather than in `peak_force`.  It is a
    LOWER bound on what the actuator must produce: any linkage between the
    cylinder and the load multiplies it, and the requirements do not carry the
    geometry to work out by how much.  Treated as a lower bound it is still
    worth having, because it catches a machine that cannot be built even
    without the linkage.
    """
    out = []
    for criterion in (requirements or {}).get("acceptance_criteria", []) or []:
        related = criterion.get("related_function_id")
        # Only a criterion that NAMES this function is evidence about it.  An
        # unscoped payload otherwise loaded every axis of the machine with the
        # whole machine's rating and pushed the search to the top of the ladder.
        if not related or not function_id or slug(related) != slug(function_id):
            continue
        target = criterion.get("target") or {}
        if target.get("value") is None:
            continue
        for unit, factor in (("N", 1.0), ("kN", 1_000.0), ("kg", 9.80665), ("tonne", 9_806.65)):
            if str(target.get("unit") or "").strip().lower() == unit.lower():
                out.append(abs(float(target["value"])) * factor)
                break
    return out


def _demand(function: dict, requirements: dict | None = None) -> dict[str, Any]:
    """Worst force, fastest speed and longest travel a function asks for."""
    forces, speeds = [], []
    for key in ("peak_force", "holding_force"):
        value = quantity_value(function.get(key), "N")
        if value:
            forces.append(abs(float(value)))
    forces.extend(_criterion_forces(requirements or {}, function.get("id")))
    for motion in function.get("motion_phases", []) or []:
        value = quantity_value(motion.get("force"), "N")
        if value:
            forces.append(abs(float(value)))
        speed = quantity_value(motion.get("speed"), "m/s")
        distance = quantity_value(motion.get("distance"), "mm")
        duration = quantity_value(motion.get("duration"), "s")
        if speed:
            speeds.append(abs(float(speed)))
        elif distance and duration:
            speeds.append(abs(float(distance)) / 1_000.0 / float(duration))
    travel = quantity_value(function.get("total_travel"), "mm")
    if not travel:
        distances = [
            quantity_value(m.get("distance"), "mm")
            for m in function.get("motion_phases", []) or []
        ]
        travel = max([abs(float(d)) for d in distances if d], default=0.0)
    return {
        "function_id": function.get("id"),
        "peak_force_N": max(forces, default=0.0),
        "max_speed_m_s": max(speeds, default=0.0),
        "travel_mm": float(travel or 0.0),
    }


def _line_capacity(envelope: dict) -> float:
    """The most flow one work line can carry, allowing parallel cartridges."""
    metering = [
        envelope["per_class"].get(c, {}).get("max_flow_lpm")
        for c in ("flow_control_valve", "pressure_comp_flow_control", "proportional_dcv",
                  "check_valve", "pilot_check_valve", "counterbalance_valve")
    ]
    best = max([f for f in metering if f], default=0.0)
    return best * MAX_PARALLEL_UNITS


def assess(requirements: dict, margin: float = DEFAULT_FORCE_MARGIN) -> dict[str, Any]:
    """Decide a design pressure from the requirements, before anything is built.

    Returns the recommended pressure and, per axis, the bore and flow it
    implies.  When no pressure in the catalog's range serves an axis, the axis
    is reported with the reason and the architecture that would relieve it --
    which is a statement about the machine, not a complaint about a part.
    """
    envelope = catalog_envelope()
    ceiling = envelope["max_design_pressure_bar"] or max(PRESSURE_LADDER)
    stated = quantity_value(
        ((requirements or {}).get("global_constraints") or {}).get("max_system_pressure"), "bar"
    )
    line_capacity = _line_capacity(envelope)
    pump_capacity = (envelope["per_class"].get("pump", {}) or {}).get("max_flow_lpm") or 0.0

    demands = [
        _demand(fn, requirements) for fn in (requirements or {}).get("functions", []) or []
        if str(fn.get("actuator_type") or "linear") == "linear"
    ]
    demands = [d for d in demands if d["peak_force_N"] or d["max_speed_m_s"]]
    if not demands:
        # Nothing quantitative to search on.  Inventing the lowest pressure on
        # the ladder would be a guess dressed as a derivation; the honest answer
        # is a conventional industrial pressure, said to be a default, plus the
        # ceiling -- which is the fact the planner actually needs, and the one it
        # got wrong when it asked this catalog for 630 bar.
        default = float(stated) if stated and stated <= ceiling else min(DEFAULT_DESIGN_PRESSURE_BAR, ceiling)
        return {
            "status": "indeterminate",
            "recommended_design_pressure_bar": default,
            "stated_pressure_bar": stated,
            "catalog_max_design_pressure_bar": ceiling,
            "line_flow_capacity_lpm": round(line_capacity, 1),
            "pump_flow_capacity_lpm": round(pump_capacity, 1),
            "sweep": [],
            "required_architecture": [],
            "notes": [
                f"No linear axis states a force or a speed, so no design pressure can be derived. "
                f"{default:g} bar is a conventional industrial default, not a calculation.",
                f"No design pressure above {ceiling:g} bar is buildable from this catalog: that is the "
                f"highest rating available in every component class a powered axis needs.",
            ],
        }

    candidates = sorted({p for p in PRESSURE_LADDER if p <= ceiling} | (
        {float(stated)} if stated and stated <= ceiling else set()
    ))
    results = []
    for pressure in candidates:
        axes, ok = [], True
        total_flow = 0.0
        for demand in demands:
            required_area = demand["peak_force_N"] / 1_000.0 * margin * 100.0 / pressure
            travel = demand["travel_mm"]
            options = _cylinder_options(pressure)
            # Force and stroke are selected together, exactly as `_select_cylinder`
            # does it.  Choosing the smallest adequate bore first and only then
            # checking its stroke range condemned machines that a larger bore --
            # already in the catalog -- serves perfectly well: b07's 3 m mast, b12's
            # 1.2 m platform and b22's 1.5 m slide were all reported impossible
            # because the smallest bore that made the force is a short-stroke part.
            option = next(
                (
                    c for c in options
                    if c["cap_area_cm2"] >= required_area
                    and _stroke_ok(c, travel)
                ),
                None,
            )
            reasons = []
            if option is None:
                by_force = [c for c in options if c["cap_area_cm2"] >= required_area]
                if not by_force:
                    reasons.append(
                        f"needs a {2 * math.sqrt(required_area / math.pi) * 10:.0f} mm bore at "
                        f"{pressure:g} bar; the largest catalog cylinder rated for that pressure is smaller"
                    )
                else:
                    longest = max(
                        (float((c.get("stroke_range_mm") or [0, 0])[1]) for c in by_force), default=0.0
                    )
                    reasons.append(
                        f"{travel:.0f} mm of travel exceeds the {longest:.0f} mm maximum stroke of every "
                        f"catalog cylinder that can also make the force at {pressure:g} bar"
                    )
                flow = None
            else:
                flow = option["cap_area_cm2"] * demand["max_speed_m_s"] * 6.0
                total_flow += flow
                if flow > line_capacity:
                    reasons.append(
                        f"{flow:.0f} L/min exceeds the {line_capacity:.0f} L/min a work line can carry "
                        f"even with {MAX_PARALLEL_UNITS} cartridges in parallel"
                    )
            axes.append({
                "function_id": demand["function_id"],
                "required_area_cm2": round(required_area, 2),
                "bore_mm": option["bore_mm"] if option else None,
                "required_flow_lpm": round(flow, 1) if flow is not None else None,
                "hydraulic_power_kw": round(pressure * flow / 600.0, 2) if flow is not None else None,
                "blocking_reasons": reasons,
            })
            ok = ok and not reasons
        if total_flow > pump_capacity * MAX_PARALLEL_UNITS:
            ok = False
        results.append({
            "design_pressure_bar": pressure,
            "feasible": ok,
            "total_flow_lpm": round(total_flow, 1),
            "hydraulic_power_kw": round(pressure * total_flow / 600.0, 2),
            "axes": axes,
        })

    feasible = [r for r in results if r["feasible"]]
    # The user's stated pressure wins whenever the catalog can serve it -- it is
    # a requirement, and an acceptance criterion will check the machine against
    # it.  With nothing stated, take the feasible pressure nearest the
    # conventional industrial default: the ends of the ladder are both bad
    # answers, 63 bar giving absurd bores and 350 bar leaving most valve classes
    # behind.
    recommended = None
    if stated and any(abs(r["design_pressure_bar"] - float(stated)) < 1e-6 for r in feasible):
        recommended = float(stated)
    elif feasible:
        recommended = min(
            feasible, key=lambda r: abs(r["design_pressure_bar"] - DEFAULT_DESIGN_PRESSURE_BAR)
        )["design_pressure_bar"]

    return {
        "status": "feasible" if recommended else "infeasible",
        "recommended_design_pressure_bar": recommended,
        "stated_pressure_bar": stated,
        "catalog_max_design_pressure_bar": ceiling,
        "line_flow_capacity_lpm": round(line_capacity, 1),
        "pump_flow_capacity_lpm": round(pump_capacity, 1),
        "sweep": results,
        "required_architecture": _architecture(results, demands, line_capacity, pump_capacity)
        if not recommended else [],
        "notes": _notes(results, stated, ceiling, recommended),
    }


def _architecture(results: list[dict], demands: list[dict], line_capacity: float,
                  pump_capacity: float) -> list[dict]:
    """What the machine needs when no single pressure serves it.

    Each entry names a real circuit answer and the number that forces it, so the
    planner receives a design instruction rather than a rejection.
    """
    out: list[dict] = []
    best = min(results, key=lambda r: sum(len(a["blocking_reasons"]) for a in r["axes"]), default=None)
    if not best:
        return out
    for axis in best["axes"]:
        for reason in axis["blocking_reasons"]:
            if "bore" in reason:
                out.append({
                    "function_id": axis["function_id"],
                    "requirement": reason,
                    "options": [
                        "split the force across N cylinders acting on the same member",
                        "raise the design pressure if a higher-rated cylinder class is available",
                        "record a blocking catalog_gap naming the bore and pressure rating required",
                    ],
                })
            elif "L/min" in reason:
                out.append({
                    "function_id": axis["function_id"],
                    "requirement": reason,
                    "options": [
                        "feed the rapid approach from a prefill valve so the pump supplies only the working flow",
                        "run the approach regeneratively, which needs only the rod-volume flow",
                        "split the motion into a rapid stage and a slower working stage",
                        "add a second pump in a high-flow/low-pressure pair, or an accumulator for the peak",
                    ],
                })
            elif "stroke" in reason:
                out.append({
                    "function_id": axis["function_id"],
                    "requirement": reason,
                    "options": [
                        "use a telescopic or multi-stage cylinder",
                        "record a blocking catalog_gap naming the stroke required",
                    ],
                })
    return out


def _notes(results: list[dict], stated: float | None, ceiling: float,
           recommended: float | None) -> list[str]:
    notes = []
    if stated and stated > ceiling:
        notes.append(
            f"The stated {stated:g} bar exceeds {ceiling:g} bar, the highest pressure every "
            f"component class in this catalog can be rated for. No design at the stated pressure "
            f"can be built from these parts."
        )
    if recommended and stated and abs(recommended - float(stated)) > 1e-6:
        notes.append(
            f"Design pressure {recommended:g} bar is recommended in place of the stated "
            f"{stated:g} bar; at the stated pressure at least one axis has no catalog solution."
        )
    if not results:
        notes.append("No linear axis stated a force or a speed, so no pressure could be derived.")
    return notes
