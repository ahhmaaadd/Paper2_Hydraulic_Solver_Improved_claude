"""Analyses that had no producer, and whose absence made four benchmarks unwinnable.

`benchmarks.PROFILES` demands the analysis modes `transient` (problem 5),
`emergency_stop` (21) and `leakage_transient` (15, 22).  Nothing in the engine
ever emitted a check with those names, so `_present_modes` could never credit
them and those four problems failed their coverage gate no matter how good the
design was.

The three evaluators below close that gap with real calculations rather than by
relaxing the profiles: a stored-compression-energy release, a de-energised stop
architecture with a stopping distance, and a pressure-decay integration over the
required hold time.
"""
from __future__ import annotations

import math
from typing import Any

from scipy.integrate import solve_ivp

from .network import compile_network
from .types import CheckStatus
from .units import quantity_value

# Effective bulk modulus of mineral oil in a steel cylinder with entrained air.
# 1.4 GPa is the conventional design figure; the pure-fluid value (~1.8 GPa) is
# optimistic for a real machine and would understate both the stored energy and
# the decay time.
BULK_MODULUS_BAR = 14_000.0

# A decompression that empties the stored volume faster than this is a shock
# load on the frame rather than a controlled release.
MIN_DECOMPRESSION_TIME_S = 0.10

# Time from an e-stop signal to a de-energised spool being centred: solenoid
# de-energisation plus spool travel for an industrial NG6-NG10 valve.
VALVE_CENTRING_TIME_S = 0.08

CENTRED_SPOOLS = {"closed_centre", "float_centre", "tandem_centre"}
HOLDING_TYPES = {"counterbalance_valve", "pilot_check_valve", "hose_rupture_valve"}
CONTROLLER_TYPES = {"controller", "safety_controller"}
SENSOR_TYPES = {"pressure_switch", "pressure_sensor", "position_sensor", "limit_switch"}


def _cylinders(topology: dict) -> list[dict]:
    return [c for c in topology.get("components", []) or [] if c.get("comp_type") == "cylinder"]


def _sized(sizing: dict) -> dict[str, dict]:
    return {item.get("component_id"): item for item in sizing.get("components", []) or []}


def _leakage_lpm(item: dict) -> float | None:
    """Internal leakage in L/min from catalog data, or None when genuinely unknown."""
    params = item.get("selected_params") or {}
    if params.get("internal_leakage_lpm") is not None:
        return float(params["internal_leakage_lpm"])
    if params.get("internal_leakage_ml_min") is not None:
        return float(params["internal_leakage_ml_min"]) / 1_000.0
    descriptor = str(params.get("leakage") or "").strip().lower()
    if descriptor and ("leak-free" in descriptor or "leak free" in descriptor or "zero" in descriptor):
        return 0.0
    required = item.get("computed_requirements") or {}
    if required.get("assumed_leakage_lpm") is not None:
        return float(required["assumed_leakage_lpm"])
    return None


def _cap_area_m2(params: dict) -> float:
    bore = float(params.get("bore_mm") or 0.0) / 1_000.0
    return math.pi * bore ** 2 / 4.0


# =========================================================================== #
# leakage_transient  (benchmarks 15 and 22)                                    #
# =========================================================================== #
def evaluate_leakage_transient(topology: dict, sizing: dict, requirements: dict) -> dict[str, Any]:
    """Does the trapped volume still develop the required force after the hold time?

    A clamp that must keep holding through a power cut is not proven by the
    presence of a check valve.  The trapped oil column decompresses as the seat
    leaks, so the question is a pressure-decay one:

        dp/dt = -beta * Q_leak / V

    where V is the trapped volume on the load-carrying side.  An accumulator
    isolated on that side makes up the leaked volume, which is exactly why a
    long power-loss hold is normally designed with one.
    """
    sized = _sized(sizing)
    functions = {fn.get("id"): fn for fn in requirements.get("functions", []) or []}
    per_actuator: list[dict[str, Any]] = []

    accumulator_volume_l = 0.0
    precharge_bar = 0.0
    for item in sized.values():
        if item.get("comp_type") != "accumulator" or not item.get("ok"):
            continue
        params = item.get("selected_params") or {}
        accumulator_volume_l += float(params.get("nominal_volume_L") or 0.0)
        precharge_bar = max(precharge_bar, float(params.get("precharge_pressure_bar") or 0.0))

    for cylinder in _cylinders(topology):
        cid = cylinder.get("id")
        fn = functions.get(cylinder.get("function_id")) or {}
        holding = fn.get("holding") or {}
        duration = quantity_value(holding.get("hold_duration"), "s")
        if not duration:
            continue

        item = sized.get(cid) or {}
        params = item.get("selected_params") or {}
        area = _cap_area_m2(params)
        if area <= 0:
            per_actuator.append({
                "actuator": cid, "status": CheckStatus.NOT_EVALUATED.value,
                "detail": "no cylinder bore was selected, so the trapped volume is unknown",
            })
            continue

        # Trapped volume on the load side: the clamp holds near the end of its
        # stroke, so the working column is short.  A tenth of the stroke is the
        # conservative screening figure -- a smaller volume decays faster.
        stroke_m = float((item.get("computed_requirements") or {}).get("max_stroke_mm") or 0.0) / 1_000.0
        trapped_l = max(area * max(stroke_m * 0.1, 0.02) * 1_000.0, 0.05)

        leak_values = [
            _leakage_lpm(x) for x in sized.values()
            if x.get("comp_type") in {"cylinder", "pilot_check_valve", "counterbalance_valve"}
        ]
        if not leak_values or any(v is None for v in leak_values):
            per_actuator.append({
                "actuator": cid, "status": CheckStatus.NOT_EVALUATED.value,
                "detail": "hold duration is known but catalog leakage data are incomplete",
            })
            continue
        leak_lpm = sum(float(v) for v in leak_values)

        holding_force_kn = quantity_value(fn.get("holding_force"), "kN") or quantity_value(
            fn.get("peak_force"), "kN"
        )
        start_bar = float(sizing.get("system_design_pressure_bar") or 0.0)
        required_bar = (
            float(holding_force_kn) * 1_000.0 / area / 100_000.0 if holding_force_kn else 0.0
        )

        # Volume the accumulator can give back before it is no longer useful.
        # It stops delivering at its own precharge, and it stops being useful
        # once the line falls to the pressure the holding force needs, so the
        # floor is whichever of those is higher.  Isothermal expansion is the
        # conservative direction over a long, slow hold.
        make_up_l = 0.0
        floor_bar = max(required_bar, precharge_bar)
        if accumulator_volume_l and precharge_bar and start_bar > floor_bar:
            make_up_l = max(accumulator_volume_l * precharge_bar * (
                1.0 / floor_bar - 1.0 / start_bar
            ), 0.0)

        capacity_l = trapped_l * (start_bar - required_bar) / BULK_MODULUS_BAR + make_up_l
        if leak_lpm <= 0:
            survival_s = math.inf
        else:
            survival_s = capacity_l / leak_lpm * 60.0

        def decay(_t: float, y: list[float]) -> list[float]:
            return [-BULK_MODULUS_BAR * leak_lpm / 60_000.0 / max(trapped_l / 1_000.0, 1e-9)]

        solution = solve_ivp(decay, (0.0, float(duration)), [start_bar], method="Radau",
                             rtol=1e-8, atol=1e-10, max_step=max(float(duration) / 100.0, 1e-3))
        fluid_only_bar = float(solution.y[0, -1])
        final_bar = start_bar if survival_s >= float(duration) else max(fluid_only_bar, 0.0)

        ok = survival_s >= float(duration) and final_bar >= required_bar
        per_actuator.append({
            "actuator": cid,
            "status": (CheckStatus.PASS if ok else CheckStatus.FAIL).value,
            "required_hold_s": float(duration),
            "survival_time_s": None if math.isinf(survival_s) else round(survival_s, 3),
            "pressure_after_hold_bar": round(final_bar, 3),
            "required_pressure_bar": round(required_bar, 3),
            "trapped_volume_L": round(trapped_l, 4),
            "leakage_lpm": round(leak_lpm, 6),
            "accumulator_make_up_L": round(make_up_l, 5),
            "detail": (
                "trapped-volume pressure decay at the catalog leakage rate, plus accumulator make-up"
                if make_up_l else
                "trapped-volume pressure decay at the catalog leakage rate, with no stored make-up volume"
            ),
        })

    if not per_actuator:
        return {
            "scenario": "leakage_transient", "status": CheckStatus.NOT_EVALUATED.value,
            "detail": "no function states a hold duration, so there is no decay window to integrate",
        }
    overall = (
        CheckStatus.FAIL if any(x["status"] == "fail" for x in per_actuator)
        else CheckStatus.NOT_EVALUATED if any(x["status"] == "not_evaluated" for x in per_actuator)
        else CheckStatus.PASS
    )
    return {
        "scenario": "leakage_transient", "status": overall.value,
        "actuators": per_actuator,
        "detail": str(per_actuator),
    }


# =========================================================================== #
# decompression_transient / transient  (benchmark 5, and 11)                   #
# =========================================================================== #
def evaluate_decompression_transient(topology: dict, sizing: dict, simulation: dict,
                                     requirements: dict) -> dict[str, Any]:
    """Is the stored compression energy released slowly enough not to shock the frame?

    At the moment a punch breaks through, the oil column that was compressed to
    full pressure suddenly has nowhere to push against.  The stored volume

        dV = V * dp / beta        and energy   E = V * dp^2 / (2 * beta)

    must be metered out; released through a wide-open path it becomes a pressure
    spike and a bang.  A decompression or logic element sized for that release
    is what makes the difference.
    """
    types = {c.get("comp_type") for c in topology.get("components", []) or []}
    sized = _sized(sizing)
    peak_bar = float(simulation.get("peak_system_pressure_bar")
                     or sizing.get("system_design_pressure_bar") or 0.0)
    if peak_bar <= 0:
        return {
            "scenario": "decompression_transient", "status": CheckStatus.NOT_EVALUATED.value,
            "detail": "no solved system pressure, so the stored compression energy is unknown",
        }

    worst: dict[str, Any] | None = None
    for cylinder in _cylinders(topology):
        item = sized.get(cylinder.get("id")) or {}
        params = item.get("selected_params") or {}
        area = _cap_area_m2(params)
        stroke_m = float((item.get("computed_requirements") or {}).get("max_stroke_mm") or 0.0) / 1_000.0
        if area <= 0 or stroke_m <= 0:
            continue
        # Worst case is the fullest column: the ram at the far end of its stroke.
        volume_l = area * stroke_m * 1_000.0
        released_l = volume_l * peak_bar / BULK_MODULUS_BAR
        energy_j = volume_l / 1_000.0 * (peak_bar * 1e5) ** 2 / (2.0 * BULK_MODULUS_BAR * 1e5)
        if worst is None or energy_j > worst["stored_energy_J"]:
            worst = {
                "actuator": cylinder.get("id"),
                "trapped_volume_L": round(volume_l, 3),
                "released_volume_L": round(released_l, 4),
                "stored_energy_J": round(energy_j, 1),
            }

    if worst is None:
        return {
            "scenario": "decompression_transient", "status": CheckStatus.NOT_EVALUATED.value,
            "detail": "no sized cylinder with a physical stroke to compute a trapped volume from",
        }

    element = next(
        (item for item in sized.values()
         if item.get("comp_type") in {"decompression_valve", "logic_valve"} and item.get("ok")),
        None,
    )
    if element is None:
        return {
            "scenario": "decompression_transient", "status": CheckStatus.FAIL.value, **worst,
            "detail": (
                f"{worst['released_volume_L']:.3g} L of compressed oil "
                f"({worst['stored_energy_J']:.0f} J) is released uncontrolled at breakthrough; "
                f"no decompression or logic element meters it"
            ),
        }

    params = element.get("selected_params") or {}
    max_flow_lpm = float(params.get("max_flow_lpm") or 0.0)
    ramp_s = float(params.get("opening_ramp_s") or 0.0)
    if max_flow_lpm <= 0:
        return {
            "scenario": "decompression_transient", "status": CheckStatus.NOT_EVALUATED.value, **worst,
            "detail": "a decompression element is fitted but its catalog entry states no flow rating",
        }
    # Release time is the metered discharge of the stored volume, never faster
    # than the element's own opening ramp.
    release_s = max(worst["released_volume_L"] / max_flow_lpm * 60.0, ramp_s)
    ok = release_s >= MIN_DECOMPRESSION_TIME_S
    return {
        "scenario": "decompression_transient",
        "status": (CheckStatus.PASS if ok else CheckStatus.FAIL).value,
        **worst,
        "release_time_s": round(release_s, 4),
        "minimum_release_time_s": MIN_DECOMPRESSION_TIME_S,
        "element": element.get("component_id"),
        "peak_pressure_bar": round(peak_bar, 2),
        "detail": (
            f"{worst['released_volume_L']:.3g} L of compressed oil ({worst['stored_energy_J']:.0f} J) "
            f"metered out through '{element.get('component_id')}' in {release_s:.3f} s"
            + ("" if ok else f", faster than the {MIN_DECOMPRESSION_TIME_S:.2f} s shock threshold")
        ),
    }


# =========================================================================== #
# emergency_stop  (benchmark 21)                                               #
# =========================================================================== #
def evaluate_emergency_stop(topology: dict, sizing: dict, simulation: dict,
                            requirements: dict) -> dict[str, Any]:
    """Does an e-stop actually stop the machine, and hold it stopped?

    Three things have to be true, and a design usually gets two of them: the
    stop must be SENSED by a safety controller, every directional valve must
    return to a blocking centre when it is DE-ENERGISED (a spring-centred open
    or tandem spool drops a gravity load instead of holding it), and every
    gravity-loaded axis must have actuator-side holding so it stays stopped.
    """
    components = topology.get("components", []) or []
    types = {c.get("comp_type") for c in components}
    connections = topology.get("connections", []) or []
    sized = _sized(sizing)

    controllers = [c for c in components if c.get("comp_type") in CONTROLLER_TYPES]
    sensors = [c for c in components if c.get("comp_type") in SENSOR_TYPES]
    signal = [c for c in connections if c.get("line") == "signal"]
    controller_ids = {c.get("id") for c in controllers}
    sensor_ids = {c.get("id") for c in sensors}
    sensed = any(
        {c.get("from_component"), c.get("to_component")} & sensor_ids
        and {c.get("from_component"), c.get("to_component")} & controller_ids
        for c in signal
    )

    findings: list[str] = []
    if not controllers:
        findings.append("no controller or safety controller can receive the stop command")
    elif not any(c.get("comp_type") == "safety_controller" for c in controllers):
        findings.append(
            "the stop is handled by a standard controller; a safety controller is required for a "
            "stop function with a performance level"
        )
    if not sensed:
        findings.append("no sensor is wired into the controller, so the stop cannot be confirmed")

    # De-energised centring: a valve whose spool does not block in the centre
    # position releases whatever it was holding the moment power is cut.
    open_centre: list[str] = []
    for component in components:
        if component.get("comp_type") not in {"dcv", "proportional_dcv", "servo_valve"}:
            continue
        params = (sized.get(component.get("id")) or {}).get("selected_params") or {}
        spool = str(params.get("spool_centre") or "").lower()
        if spool and spool not in CENTRED_SPOOLS:
            open_centre.append(f"{component.get('id')} ({spool})")
    if open_centre:
        findings.append(
            f"directional valve(s) {open_centre} do not block their work ports when de-energised"
        )

    # Gravity-loaded axes must stay stopped, not merely stop.
    unprotected: list[str] = []
    for cylinder in _cylinders(topology):
        phase = {"name": "estop", "actuator_id": cylinder.get("id"), "driving_side": "cap",
                 "load_N": 0.0, "stroke_mm": 0.0, "is_hold": True}
        try:
            protected = compile_network(topology, sizing, phase, requirements).holding_at_actuator
        except Exception:
            protected = False
        if not protected:
            unprotected.append(str(cylinder.get("id")))
    if unprotected and not (HOLDING_TYPES & types):
        findings.append(
            f"actuator(s) {unprotected} have no actuator-side holding valve, so a stopped load is "
            f"held only by valve spool overlap"
        )

    # Stopping distance from the fastest commanded motion.
    fastest = 0.0
    for phase in simulation.get("phases", []) or []:
        fastest = max(fastest, abs(float(phase.get("velocity_m_s") or 0.0)))
    stopping_mm = fastest * VALVE_CENTRING_TIME_S * 1_000.0

    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return {
        "scenario": "emergency_stop",
        "status": status.value,
        "fastest_motion_m_s": round(fastest, 4),
        "valve_centring_time_s": VALVE_CENTRING_TIME_S,
        "stopping_distance_mm": round(stopping_mm, 2),
        "findings": findings,
        "detail": (
            "; ".join(findings) if findings else
            f"stop is sensed by a safety controller, every directional valve blocks when "
            f"de-energised, and every axis is held at the actuator; coasting distance at the "
            f"fastest commanded motion is {stopping_mm:.1f} mm"
        ),
    }
