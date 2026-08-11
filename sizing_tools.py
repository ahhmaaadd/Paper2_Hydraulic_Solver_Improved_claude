"""
sizing_tools.py
===============
DETERMINISTIC sizing engine for the hydraulic design system.

Why deterministic: LLMs are unreliable at arithmetic and at scanning a catalog for the
smallest adequate part. So ALL physics and ALL catalog filtering live here, in pure Python.
The LLM sizing_planner only supplies engineering JUDGMENT (design pressure, which force/side
governs, speeds, margins); this module does the numbers and the part selection, and the
sizing_validator recomputes ACHIEVED performance to verify the acceptance criteria.

Every function is also exposed as a LangChain @tool (SIZING_TOOLS) if you want an agent variant,
but the graph calls the plain functions directly for reliability.

Unit conventions:  force kN | pressure bar | length mm | area cm^2 | speed m/s | flow L/min |
                   power kW | displacement cc/rev | volume L
Core identities (verified in __main__):
    F[kN]      = P[bar] * A[cm^2] / 100
    A[cm^2]    = pi/4 * (bore_mm/10)^2
    Q[L/min]   = 6 * A[cm^2] * v[m/s]
    Q_pump     = Vg[cc] * n[rpm] * eta_vol / 1000
    P_hyd[kW]  = p[bar] * Q[L/min] / 600
    d_pipe[mm] = sqrt(4*A/pi),  A[cm^2] = Q[L/min] / (6*v[m/s])
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional
from langchain_core.tools import tool

from component_catalog import CATALOG


# =========================================================================== #
# Pure calculations                                                            #
# =========================================================================== #
def area_cm2(bore_mm: float, rod_mm: float = 0.0, side: str = "cap") -> float:
    """Piston area on the cap (full-bore) or rod (annulus) side, cm^2."""
    a_bore = math.pi / 4.0 * (bore_mm / 10.0) ** 2
    if side == "rod":
        a_rod = math.pi / 4.0 * (rod_mm / 10.0) ** 2
        return a_bore - a_rod
    return a_bore


def force_kN(pressure_bar: float, area_cm2_: float) -> float:
    """Force a piston area develops at a pressure. F[kN] = P[bar]*A[cm^2]/100."""
    return pressure_bar * area_cm2_ / 100.0


def required_area_cm2(force_kN_: float, pressure_bar: float, margin: float = 1.25) -> float:
    """Minimum piston area to develop force at design pressure, incl. margin (friction/back-pressure)."""
    return margin * force_kN_ * 100.0 / pressure_bar


def bore_from_area_mm(area_cm2_: float) -> float:
    """Bore diameter (mm) for a full-bore area (cm^2)."""
    return 10.0 * math.sqrt(4.0 * area_cm2_ / math.pi)


def speed_from_phase_m_s(distance_mm: float, time_s: float) -> float:
    """Mean speed for a phase, m/s."""
    if time_s <= 0:
        return 0.0
    return (distance_mm / 1000.0) / time_s


def flow_lpm(area_cm2_: float, speed_m_s: float) -> float:
    """Flow to move a piston area at a speed. Q[L/min] = 6*A[cm^2]*v[m/s]."""
    return 6.0 * area_cm2_ * speed_m_s


def pump_displacement_cc(flow_lpm_: float, rpm: float = 1450.0, eta_vol: float = 0.9) -> float:
    """Displacement needed to deliver a flow at a shaft speed. Vg = Q*1000/(n*eta_vol)."""
    if rpm <= 0 or eta_vol <= 0:
        return 0.0
    return flow_lpm_ * 1000.0 / (rpm * eta_vol)


def pump_flow_lpm(displacement_cc: float, rpm: float = 1450.0, eta_vol: float = 0.9) -> float:
    return displacement_cc * rpm * eta_vol / 1000.0


def pipe_id_mm(flow_lpm_: float, velocity_m_s: float) -> float:
    """Minimum inner diameter for a flow at a target line velocity."""
    if velocity_m_s <= 0:
        return 0.0
    a = flow_lpm_ / (6.0 * velocity_m_s)          # cm^2
    return 10.0 * math.sqrt(4.0 * a / math.pi)


def hydraulic_power_kw(pressure_bar: float, flow_lpm_: float, overall_eff: float = 0.8) -> float:
    """Shaft power = p*Q/600 / overall_eff."""
    p = pressure_bar * flow_lpm_ / 600.0
    return p / overall_eff if overall_eff > 0 else p


def accumulator_volume_L(delta_v_L: float, p1_bar: float, p2_bar: float,
                         p0_bar: Optional[float] = None, isothermal: bool = True) -> float:
    """
    Gas volume V0 needed to deliver delta_v_L of fluid between p2 (max) and p1 (min).
    Boyle (isothermal):  V0 = dV / (p0/p1 - p0/p2).  Default precharge p0 = 0.9*p1.
    (Absolute pressures; we approximate gauge+1 ~ gauge for typical hydraulic ranges.)
    """
    p0 = p0_bar if p0_bar is not None else 0.9 * p1_bar
    n = 1.0 if isothermal else 1.4
    denom = (p0 / p1_bar) ** (1.0 / n) - (p0 / p2_bar) ** (1.0 / n)
    return delta_v_L / denom if denom > 0 else float("inf")


def counterbalance_setting_bar(load_pressure_bar: float, factor: float = 1.3) -> float:
    """CB set pressure >= factor * max load-induced pressure (Sun rule of thumb)."""
    return factor * load_pressure_bar


def relief_setting_bar(working_pressure_bar: float, margin: float = 1.1,
                       max_bar: Optional[float] = None) -> float:
    """Relief set slightly above working pressure, capped at the system limit."""
    s = margin * working_pressure_bar
    return min(s, max_bar) if max_bar else s


def tank_volume_L(pump_flow_lpm_: float, factor: float = 3.0) -> float:
    """Reservoir rule of thumb: 3-5x pump flow per minute."""
    return factor * pump_flow_lpm_


# =========================================================================== #
# Catalog selection                                                            #
# =========================================================================== #
# Per-type: the param that measures "capacity" (used to sort smallest-adequate),
# and the constraint checks {constraint_name: (catalog_param, comparison)}.
_PRESSURE_PARAMS = ("P_cont_bar", "P_max_bar", "P_max_primary_bar", "WP_bar")

# The catalog param that flow-rated valves/pumps expose:
_FLOW_PARAM = {
    "pump": "flow_at_1450rpm_lpm",
    "relief_valve": "max_flow_lpm",
    "dcv": "max_flow_lpm",
    "proportional_dcv": "max_flow_lpm",
    "flow_control_valve": "max_flow_lpm",
    "pressure_comp_flow_control": "max_flow_lpm",
    "counterbalance_valve": "max_flow_lpm",
    "pilot_check_valve": "max_flow_lpm",
    "pressure_reducing_valve": "max_flow_lpm",
    "sequence_valve": "max_flow_lpm",
    "tank": "max_pump_flow_lpm",
}
# The "size" metric to minimise when picking the smallest adequate part:
_SIZE_PARAM = {
    "pump": "flow_at_1450rpm_lpm",
    "cylinder": "bore_area_cm2",
    "accumulator": "nominal_volume_L",
    "tank": "volume_L",
}


def _pressure_of(params: Dict[str, Any]) -> Optional[float]:
    for k in _PRESSURE_PARAMS:
        if k in params and isinstance(params[k], (int, float)):
            return float(params[k])
    return None


def _parts_of_type(comp_type: str) -> List[tuple]:
    return [(k, v) for k, v in CATALOG.items() if v.get("type") == comp_type]


def select_part(comp_type: str,
                min_pressure_bar: Optional[float] = None,
                min_flow_lpm: Optional[float] = None,
                min_bore_mm: Optional[float] = None,
                min_bore_area_cm2: Optional[float] = None,
                min_force_kN: Optional[float] = None,
                min_volume_L: Optional[float] = None,
                prefer: str = "smallest") -> Dict[str, Any]:
    """
    Pick the smallest catalog part of `comp_type` that meets every given minimum.
    For cylinders, size by `min_bore_area_cm2` (the area required to develop the load at the
    design pressure) -- NOT by force_at_Pmax, which only tests whether the part can hold the load
    and would grossly oversize it.
    Returns {'key','params','ok','shortfalls','candidates_considered'}.
    """
    parts = _parts_of_type(comp_type)
    if not parts:
        return {"key": None, "params": None, "ok": False,
                "shortfalls": [f"no '{comp_type}' parts in catalog"], "candidates_considered": 0}

    flow_param = _FLOW_PARAM.get(comp_type)
    size_param = _SIZE_PARAM.get(comp_type, flow_param)

    def meets(params):
        miss = []
        if min_pressure_bar is not None:
            p = _pressure_of(params)
            if p is None or p < min_pressure_bar:
                miss.append(f"pressure {p} < {min_pressure_bar} bar")
        if min_flow_lpm is not None and flow_param:
            f = params.get(flow_param)
            if not isinstance(f, (int, float)) or f < min_flow_lpm:
                miss.append(f"{flow_param} {f} < {min_flow_lpm} L/min")
        if min_bore_area_cm2 is not None:
            ba = params.get("bore_area_cm2")
            if not isinstance(ba, (int, float)) or ba < min_bore_area_cm2:
                miss.append(f"bore_area {ba} < {min_bore_area_cm2:.2f} cm2")
        if min_bore_mm is not None:
            b = params.get("bore_mm")
            if not isinstance(b, (int, float)) or b < min_bore_mm:
                miss.append(f"bore {b} < {min_bore_mm} mm")
        if min_force_kN is not None:
            fr = params.get("force_at_Pmax_kN")
            if not isinstance(fr, (int, float)) or fr < min_force_kN:
                miss.append(f"force_at_Pmax {fr} < {min_force_kN} kN")
        if min_volume_L is not None:
            vv = params.get("nominal_volume_L") or params.get("volume_L")
            if not isinstance(vv, (int, float)) or vv < min_volume_L:
                miss.append(f"volume {vv} < {min_volume_L} L")
        return miss

    passing = []
    best_shortfall = None
    for key, v in parts:
        p = v.get("params", {})
        miss = meets(p)
        if not miss:
            passing.append((key, v, p))
        elif best_shortfall is None or len(miss) < len(best_shortfall[2]):
            best_shortfall = (key, v, miss)

    if not passing:
        return {"key": None, "params": None, "ok": False,
                "shortfalls": best_shortfall[2] if best_shortfall else ["no match"],
                "closest": best_shortfall[0] if best_shortfall else None,
                "candidates_considered": len(parts)}

    def size_key(item):
        p = item[2]
        return p.get(size_param, float("inf")) if size_param else 0.0

    passing.sort(key=size_key, reverse=(prefer == "largest"))
    key, v, p = passing[0]
    return {"key": key, "params": p, "ok": True, "shortfalls": [],
            "candidates_considered": len(parts), "alternatives": [k for k, _, _ in passing[1:4]]}


# =========================================================================== #
# LangChain tool wrappers (optional agent variant)                             #
# =========================================================================== #
@tool
def t_required_bore(force_kN: float, design_pressure_bar: float, margin: float = 1.25) -> str:
    """Minimum cylinder bore (mm) and area (cm^2) to develop force_kN at design_pressure_bar."""
    a = required_area_cm2(force_kN, design_pressure_bar, margin)
    return f"required_area_cm2={a:.2f}, min_bore_mm={bore_from_area_mm(a):.1f} (margin {margin})"


@tool
def t_flow_for_speed(bore_mm: float, rod_mm: float, speed_m_s: float, side: str = "cap") -> str:
    """Flow (L/min) to move a cylinder at speed_m_s on the given side ('cap' or 'rod')."""
    a = area_cm2(bore_mm, rod_mm, side)
    return f"area_cm2={a:.2f}, flow_lpm={flow_lpm(a, speed_m_s):.2f}"


@tool
def t_select_part(comp_type: str, min_pressure_bar: float = 0.0, min_flow_lpm: float = 0.0,
                  min_bore_mm: float = 0.0, min_volume_L: float = 0.0) -> str:
    """Select the smallest catalog part of comp_type meeting the given minimums (0 = ignore)."""
    r = select_part(comp_type,
                     min_pressure_bar=min_pressure_bar or None,
                     min_flow_lpm=min_flow_lpm or None,
                     min_bore_mm=min_bore_mm or None,
                     min_volume_L=min_volume_L or None)
    return str(r)


SIZING_TOOLS = [t_required_bore, t_flow_for_speed, t_select_part]


# =========================================================================== #
# Self-test                                                                    #
# =========================================================================== #
if __name__ == "__main__":
    # identity checks
    a = area_cm2(80, 45, "cap")
    print("bore80 cap area cm2:", round(a, 2), "=> F@160bar kN:", round(force_kN(160, a), 1))
    print("req area for 8kN@150bar (m1.25):", round(required_area_cm2(8, 150, 1.25), 2),
          "-> bore", round(bore_from_area_mm(required_area_cm2(8, 150, 1.25)), 1), "mm")
    # lift table: 700mm in 8s
    v = speed_from_phase_m_s(700, 8); print("lift speed m/s:", round(v, 4))
    # 500 kg -> ~4.9 kN; pick bore then flow
    r = select_part("cylinder", min_pressure_bar=180, min_force_kN=4.9)
    print("select cyl >=4.9kN,>=180bar:", r["key"], r["params"].get("bore_mm") if r["ok"] else r["shortfalls"])
    if r["ok"]:
        q = flow_lpm(area_cm2(r["params"]["bore_mm"], r["params"]["rod_mm"], "cap"), v)
        print("  flow for lift L/min:", round(q, 2))
        rp = select_part("pump", min_pressure_bar=180, min_flow_lpm=q)
        print("  select pump:", rp["key"], "flow", rp["params"].get("flow_at_1450rpm_lpm") if rp["ok"] else rp["shortfalls"])
    print("power 180bar*20lpm:", round(hydraulic_power_kw(180, 20), 2), "kW")
    print("pipe ID for 20lpm @4m/s:", round(pipe_id_mm(20, 4), 1), "mm")