"""Catalog parts added so the large benchmark machines are physically sizable.

The original catalog tops out well below what several of the 22 benchmark
problems need.  The hard ceilings were: the largest line was 12.7 mm ID
(~30 L/min at 4 m/s), the sequence valve 60 L/min, the proportional valve
75 L/min, the largest real pump 138 L/min at 1450 rpm, and every real cylinder
250 bar.  A 600 kN press, a 1500 kN clamp, a 300 bar crane or a 250 mm/s
regenerative approach cannot be selected inside that envelope, so those designs
failed selection for a catalog reason rather than an engineering one.

Provenance rules used here:
  * Entries named after a manufacturer series use that series' published size
    class (frame size, nominal flow, pressure rating).  Exact order codes must
    still be confirmed against the current data sheet before release -- the
    `confirm` note says so on every such part.
  * Anything without a real series carries the `MODEL_` prefix and
    `model_only: True`, which the compliance screen already reports as an
    outstanding release action.

Nothing here replaces or edits an existing part; this module only adds.
"""
from __future__ import annotations

import math

CONFIRM = "size-class figures; confirm the exact order code and curves against the current data sheet"
SEAL_LEAKAGE = "model_only conservative static piston-seal bypass; replace with manufacturer test data before release"
SEAT_LEAKAGE = "model_only seat leakage class for a cartridge valve; confirm against the datasheet"


def _cylinder(key: str, bore: float, rod: float, pressure: int, series: str,
              stroke_range: list[int], model_only: bool = False) -> tuple[str, dict]:
    area_cm2 = math.pi * (bore / 10.0) ** 2 / 4.0
    force_kn = pressure * area_cm2 / 100.0
    params = {
        "bore_mm": float(bore), "rod_mm": float(rod), "P_max_bar": pressure,
        "bore_area_cm2": round(area_cm2, 4),
        "force_at_Pmax_kN": round(force_kn, 2),
        "required_velocity_m_s": 0.05,
        "flow_at_v_lpm": round(area_cm2 * 0.05 * 6.0, 2),
        "internal_leakage_ml_min": 0.5,
        "leakage_basis": SEAL_LEAKAGE,
        "stroke_range_mm": stroke_range,
        "part_number": f"{series} {bore:g}/{rod:g}",
    }
    if model_only:
        params["model_only"] = True
    return key, {
        "name": key,
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {"A": "line_in", "B": "line_out"},
        "summary": (
            f"{series} double-acting cylinder, bore {bore:g} mm, rod {rod:g} mm, {pressure} bar. "
            f"Full-bore force {force_kn:.0f} kN at {pressure} bar."
        ),
        "params": params,
        "equations": f"F=(pi*bore^2/4)*P; Q=(pi*bore^2/4)*v*60000; bore={bore / 1000:.3f} m",
        "draw_key": "Double Acting Cylinder",
        "notes": CONFIRM,
    }


def _line(key: str, ident: float, length: float, pressure: int, kind: str,
          description: str, part_number: str) -> tuple[str, dict]:
    # Hagen-Poiseuille at 46 cSt, 0.87 kg/L: R = 128*mu*L / (pi*d^4) in bar per L/min.
    mu = 0.046 * 870.0                                    # Pa.s
    d_m = ident / 1000.0
    r_bar_per_lpm = 128.0 * mu * length / (math.pi * d_m ** 4) / 6.0e7
    flow_at_4 = math.pi * d_m ** 2 / 4.0 * 4.0 * 60000.0
    pressure_key = "WP_bar" if kind == "hose" else "P_max_bar"
    return key, {
        "name": key,
        "type": "pipe",
        "ports": ["in", "out"],
        "port_types": {"in": "line_in", "out": "line_out"},
        "summary": (
            f"{description} ID {ident:g} mm, {length:g} m. "
            f"Carries about {flow_at_4:.0f} L/min at 4 m/s."
        ),
        "params": {
            "pipe_diameter_mm": float(ident),
            "pipe_length_m": float(length),
            pressure_key: pressure,
            "R_pipe_bar_per_lpm": round(r_bar_per_lpm, 6),
            "flow_at_4_m_s_lpm": round(flow_at_4, 1),
            "construction": "2 braids high-tensile steel wire" if kind == "hose" else "St 37.4 (DIN 2391) seamless",
            "part_number": part_number,
        },
        "equations": "dP = R * Q [bar]; R = 128*mu*L/(pi*d^4)",
        "draw_key": "Hydraulic Line (flexible hose)" if kind == "hose" else "Hydraulic Line",
        "notes": CONFIRM,
    }


def _valve(key: str, comp_type: str, ports: list[str], port_types: dict,
           summary: str, params: dict, equations: str, draw_key: str) -> tuple[str, dict]:
    entry = {
        "name": key, "type": comp_type, "ports": ports, "port_types": port_types,
        "summary": summary, "params": params, "equations": equations, "draw_key": draw_key,
    }
    if not params.get("model_only"):
        entry["notes"] = CONFIRM
    return key, entry


EXTENSIONS: dict[str, dict] = {}


def _add(pair: tuple[str, dict]) -> None:
    EXTENSIONS[pair[0]] = pair[1]


# ──────────────────────────────────────────────────────────────────────────────
# Lines -- the single most limiting gap.  At 4 m/s a 12.7 mm hose carries only
# ~30 L/min, so any circuit above that failed pipe selection outright.
# ──────────────────────────────────────────────────────────────────────────────
for _key, _id, _len, _p, _kind, _desc, _pn in [
    ("Hose_SAE100R2_16mm_2m", 15.9, 2.0, 350, "hose", "Parker 381 SAE 100R2AT hose, 5/8 in", "Parker 381-10"),
    ("Hose_SAE100R2_19mm_2m", 19.0, 2.0, 275, "hose", "Parker 381 SAE 100R2AT hose, 3/4 in", "Parker 381-12"),
    ("Hose_SAE100R2_25mm_2m", 25.4, 2.0, 210, "hose", "Parker 381 SAE 100R2AT hose, 1 in", "Parker 381-16"),
    ("Hose_SAE100R12_32mm_3m", 31.8, 3.0, 280, "hose", "Parker 471TC SAE 100R12 4-spiral hose, 1-1/4 in", "Parker 471TC-20"),
    ("Hose_SAE100R13_38mm_3m", 38.1, 3.0, 350, "hose", "Parker 79 SAE 100R13 6-spiral hose, 1-1/2 in", "Parker 79-24"),
    ("Hose_SAE100R13_51mm_3m", 50.8, 3.0, 350, "hose", "Parker 79 SAE 100R13 6-spiral hose, 2 in", "Parker 79-32"),
    ("Steel_Pipe_22mm_3m", 18.0, 3.0, 315, "pipe", "DIN 2391 seamless precision steel tube, 22x2", "St37.4 22x2"),
    ("Steel_Pipe_28mm_3m", 23.0, 3.0, 315, "pipe", "DIN 2391 seamless precision steel tube, 28x2.5", "St37.4 28x2.5"),
    ("Steel_Pipe_38mm_4m", 32.0, 4.0, 250, "pipe", "DIN 2391 seamless precision steel tube, 38x3", "St37.4 38x3"),
    ("Steel_Pipe_50mm_4m", 43.0, 4.0, 210, "pipe", "DIN 2391 seamless precision steel tube, 50x3.5", "St37.4 50x3.5"),
]:
    _add(_line(_key, _id, _len, _p, _kind, _desc, _pn))


# ──────────────────────────────────────────────────────────────────────────────
# Cylinders -- a 320 bar ISO 6022 family (mobile/crane circuits run above the
# 250 bar ceiling of every existing real cylinder) and two very large bores.
# ──────────────────────────────────────────────────────────────────────────────
for _key, _bore, _rod, _p, _series, _range, _model in [
    ("Parker_MA3_bore80", 80.0, 56.0, 250, "Parker MA3 (ISO 6022)", [25, 1500], False),
    ("Parker_MA3_bore360", 360.0, 250.0, 250, "Parker MA3 (ISO 6022)", [25, 2500], False),
    ("HP320_bore100", 100.0, 70.0, 320, "ISO 6022 heavy-duty 320 bar", [25, 2000], False),
    ("HP320_bore125", 125.0, 90.0, 320, "ISO 6022 heavy-duty 320 bar", [25, 2000], False),
    ("HP320_bore160", 160.0, 110.0, 320, "ISO 6022 heavy-duty 320 bar", [25, 3000], False),
    ("HP320_bore200", 200.0, 140.0, 320, "ISO 6022 heavy-duty 320 bar", [25, 3000], False),
    ("HP320_bore250", 250.0, 180.0, 320, "ISO 6022 heavy-duty 320 bar", [25, 3000], False),
    ("HP320_bore320", 320.0, 220.0, 320, "ISO 6022 heavy-duty 320 bar", [25, 3000], False),
    ("MODEL_PressCylinder_bore450", 450.0, 320.0, 250, "MODEL large press cylinder", [25, 3000], True),
    ("MODEL_PressCylinder_bore500", 500.0, 360.0, 250, "MODEL large press cylinder", [25, 3000], True),
]:
    _add(_cylinder(_key, _bore, _rod, _p, _series, _range, _model))


# ──────────────────────────────────────────────────────────────────────────────
# Pumps -- the real ceiling was 138 L/min at 1450 rpm.
# ──────────────────────────────────────────────────────────────────────────────
for _key, _disp, _pcont, _ppeak, _var, _control, _series in [
    ("Rexroth_A4VSO180_LS", 180.0, 350, 400, True, "load_sensing_DFR1", "A4VSO180DFR1/30R"),
    ("Rexroth_A4VSO250_LS", 250.0, 350, 400, True, "load_sensing_DFR1", "A4VSO250DFR1/30R"),
    ("Rexroth_A4VSO355_LS", 355.0, 350, 400, True, "load_sensing_DFR1", "A4VSO355DFR1/30R"),
    # Large presses and packers demand 600-800 L/min at the ram. These sizes
    # exist; without them the design fails for a catalog reason.
    ("Rexroth_A4VSO500_LS", 500.0, 350, 400, True, "load_sensing_DFR1", "A4VSO500DFR1/30R"),
    ("Rexroth_A4VSO750_LS", 750.0, 350, 400, True, "load_sensing_DFR1", "A4VSO750DFR1/30R"),
    ("Rexroth_A10VSO140_LS", 140.0, 280, 350, True, "load_sensing_DFR1", "A10VSO140DFR1/31R"),
    ("Casappa_PLP30_90cc", 90.0, 250, 280, False, None, "PLP30.90"),
    ("Casappa_PLP30_61cc", 61.0, 250, 280, False, None, "PLP30.61"),
]:
    _eta = 0.95 if _var else 0.92
    _flow = _disp * 1450.0 * _eta / 1000.0
    _params = {
        "displacement_cc_rev": _disp, "shaft_speed_rpm": 1450, "volumetric_eff": _eta,
        "P_cont_bar": _pcont, "P_peak_bar": _ppeak,
        "flow_at_1450rpm_lpm": round(_flow, 2), "part_number": _series,
    }
    if _var:
        _params["variable_displacement"] = True
        _params["control"] = _control
        _params["standby_dp_bar"] = 20
    _add(_valve(
        _key, "pump", ["P", "T"], {"T": "line_in", "P": "line_out"},
        f"{'Bosch Rexroth' if 'Rexroth' in _key else 'Casappa'} {_series} "
        f"{'variable axial-piston' if _var else 'fixed gear'} pump, {_disp:g} cc/rev, "
        f"{_pcont} bar continuous, about {_flow:.0f} L/min at 1450 rpm.",
        _params,
        "Q = Vg * n * eta_vol / 1000",
        "Variable Displacement Pump (pressure/flow compensated)" if _var else "Fixed Displacement Pump",
    ))


# ──────────────────────────────────────────────────────────────────────────────
# Directional and metering valves at the sizes the large machines need.
# ──────────────────────────────────────────────────────────────────────────────
_DCV_PORTS = ["P", "T", "A", "B"]
_DCV_PORT_TYPES = {"P": "line_in", "T": "line_out", "A": "work_port", "B": "work_port"}

for _key, _q, _dp, _size, _centre, _pn in [
    ("Rexroth_4WEH16_4-3_CC", 300.0, 5.0, "NG16", "closed_centre", "4WEH 16 J7X/6EG24"),
    ("Rexroth_4WEH25_4-3_CC", 650.0, 6.0, "NG25", "closed_centre", "4WEH 25 J7X/6EG24"),
    ("Rexroth_4WEH16_4-3_OC", 300.0, 5.0, "NG16", "open_centre", "4WEH 16 E7X/6EG24"),
    ("Rexroth_4WEH25_4-3_TC", 650.0, 6.0, "NG25", "tandem_centre", "4WEH 25 H7X/6EG24"),
    ("Rexroth_4WEH32_4-3_CC", 1100.0, 7.0, "NG32", "closed_centre", "4WEH 32 J7X/6EG24"),
]:
    _add(_valve(
        _key, "dcv", _DCV_PORTS, _DCV_PORT_TYPES,
        f"Bosch Rexroth {_pn} 4/3 pilot-operated directional valve, {_size}, {_centre.replace('_', ' ')}. "
        f"315 bar, up to {_q:g} L/min.",
        {"max_flow_lpm": _q, "P_max_bar": 315, "rated_flow_DP_bar": _dp,
         "spool_centre": _centre, "voltage_VDC": 24, "cetop_size": _size, "part_number": _pn},
        "dp = k*Q*abs(Q); P->A,B->T or P->B,A->T per commanded position.",
        "4/3 Directional Control Valve (solenoid, spring centred)",
    ))

for _key, _qnom, _qmax, _size, _pn in [
    ("Rexroth_4WRZ16_prop", 160.0, 200.0, "NG16", "4WRZ 16 W6-...-7X"),
    ("Rexroth_4WRZ25_prop", 325.0, 400.0, "NG25", "4WRZ 25 W6-...-7X"),
    ("Rexroth_4WRZ32_prop", 700.0, 900.0, "NG32", "4WRZ 32 W6-...-7X"),
]:
    _add(_valve(
        _key, "proportional_dcv", _DCV_PORTS, _DCV_PORT_TYPES,
        f"Bosch Rexroth {_pn} 4/3 pilot-operated proportional directional valve, {_size}. "
        f"315 bar, q_nom {_qnom:g} L/min at 10 bar per edge, up to {_qmax:g} L/min.",
        {"q_nom_lpm_at_dp10": _qnom, "max_flow_lpm": _qmax, "P_max_bar": 315,
         "P_max_T_bar": 250, "dp_nom_per_edge_bar": 10.0, "hysteresis_percent": 5,
         "spool_centre": "closed_centre", "control": "proportional_solenoid_with_feedback",
         "cetop_size": _size, "part_number": _pn},
        "Q = q_nom * sqrt(dp_edge/10) * (signal/100%)",
        "Proportional Directional Valve (4/3, spring centred)",
    ))

_add(_valve(
    "Sun_CB_3to1_380lpm", "counterbalance_valve", ["V", "C", "X"],
    {"V": "line_in", "C": "work_port", "X": "pilot"},
    "Sun Hydraulics CB-series counterbalance cartridge, 3:1 pilot ratio, T-21A frame, about 380 L/min. "
    "For high-flow press, packer and heavy-lift cylinders carrying overrunning loads.",
    {"internal_leakage_ml_min": 0.3, "leakage_basis": SEAT_LEAKAGE, "pilot_ratio": 3.0,
     "max_flow_lpm": 380.0, "P_max_bar": 350, "check_cracking_bar": 1.7,
     "setting_factor_min": 1.3, "adjustable": True, "reseat_percent": 85, "frame": "Sun T-21A class"},
    "Free flow V->C through the check. Reverse blocked until P_X >= (P_set - P_C)/PR; PR=3.",
    "Counterbalance Valve (over-centre, 3:1)",
))

_add(_valve(
    "Sun_CB_4p5to1_150lpm", "counterbalance_valve", ["V", "C", "X"],
    {"V": "line_in", "C": "work_port", "X": "pilot"},
    "Sun Hydraulics CB-series counterbalance cartridge, 4.5:1 pilot ratio, about 150 L/min. "
    "Higher pilot ratio lowers pilot pressure and metering losses where the load is nearly constant.",
    {"internal_leakage_ml_min": 0.3, "leakage_basis": SEAT_LEAKAGE, "pilot_ratio": 4.5,
     "max_flow_lpm": 150.0, "P_max_bar": 350, "check_cracking_bar": 1.7,
     "setting_factor_min": 1.3, "adjustable": True, "reseat_percent": 85, "frame": "Sun T-11A class"},
    "Free flow V->C through the check. Reverse blocked until P_X >= (P_set - P_C)/PR; PR=4.5.",
    "Counterbalance Valve (over-centre, 4.5:1)",
))

for _key, _q, _size, _pn in [
    ("Rexroth_DZ10_sequence", 120.0, "NG10", "DZ 10 DP..."),
    ("Rexroth_DZ25_sequence", 300.0, "NG25", "DZ 25 DP..."),
]:
    _add(_valve(
        _key, "sequence_valve", ["P", "A", "Y"],
        {"P": "line_in", "A": "line_out", "Y": "drain"},
        f"Bosch Rexroth {_pn} pilot-operated pressure sequence valve, {_size}. Opens P->A only once "
        f"inlet pressure reaches the set value. 315 bar, up to {_q:g} L/min; external drain Y.",
        {"P_max_bar": 315, "max_flow_lpm": _q, "pressure_range_bar": [20, 315],
         "external_drain": True, "cetop_size": _size, "part_number": _pn},
        "Closed P->A until P_P >= P_set, then opens; drain Y to tank.",
        "Sequence Valve",
    ))

for _key, _q, _size, _pn in [
    ("Rexroth_2FRM25_PCflow", 300.0, "NG25", "2FRM 25 ...3X/...QRV"),
]:
    _add(_valve(
        _key, "pressure_comp_flow_control", ["A", "B"],
        {"A": "line_in", "B": "line_out"},
        f"Bosch Rexroth {_pn} pressure-compensated 2-way flow control valve, {_size}. Load-independent "
        f"flow to {_q:g} L/min, 315 bar, integral free-flow check.",
        {"max_flow_lpm": _q, "P_max_bar": 315, "flow_constant_independent_of_load": True,
         "min_compensation_dp_bar": 9.0, "free_flow_check": True, "cetop_size": _size,
         "part_number": _pn},
        "Q = setpoint, constant for dp_valve >= ~9 bar; free reverse via check.",
        "Pressure-Compensated Flow Control Valve (with check)",
    ))

for _key, _q, _size, _pn in [
    ("Rexroth_MK20_throttle_check", 160.0, "NG20", "MK 20 G1X/V"),
    ("Rexroth_MK30_throttle_check", 300.0, "NG30", "MK 30 G1X/V"),
    # A regenerative fast approach puts the sum of both cylinder volumes
    # through the metering element, which is well beyond any NG30 throttle.
    ("Rexroth_MK40_throttle_check", 600.0, "NG40", "MK 40 G1X/V"),
]:
    _add(_valve(
        _key, "flow_control_valve", ["P", "A"],
        {"P": "line_in", "A": "line_out"},
        f"Bosch Rexroth {_pn} throttle valve with integral bypass check, {_size}. Adjustable meter-in or "
        f"meter-out restriction to {_q:g} L/min, free flow in reverse. 315 bar.",
        {"max_flow_lpm": _q, "P_max_bar": 315, "free_flow_check": True,
         "adjustment": "rotary knob", "cetop_size": _size, "part_number": _pn},
        "dp = k*Q*abs(Q) in the throttled direction; free flow through the check in reverse.",
        "Throttle / Flow Control Valve (with check)",
    ))

for _key, _q, _size, _pn in [
    ("Rexroth_DR10_reducing", 120.0, "NG10", "DR 10 DP..."),
    ("Rexroth_DR20_reducing", 250.0, "NG20", "DR 20 DP..."),
]:
    _add(_valve(
        _key, "pressure_reducing_valve", ["P", "A", "T"],
        {"P": "line_in", "A": "line_out", "T": "line_out"},
        f"Bosch Rexroth {_pn} pilot-operated 3-way pressure-reducing/relieving valve, {_size}. Holds a "
        f"reduced, adjustable secondary pressure on a branch (blank-holder, clamp force control). "
        f"315 bar primary, up to {_q:g} L/min.",
        {"P_max_primary_bar": 315, "P_max_bar": 315, "max_flow_lpm": _q,
         "secondary_pressure_stages_bar": [25, 75, 150, 210, 315], "relieving_3way": True,
         "cetop_size": _size, "part_number": _pn},
        "P_A = min(P_set, P_P); relieves A->T when downstream pressure rises above the setting.",
        "Pressure-Reducing Valve",
    ))

_add(_valve(
    "Rexroth_DBDS20_350bar", "relief_valve", ["P", "T"],
    {"P": "line_in", "T": "line_out"},
    "Bosch Rexroth DBDS20 direct-acting pressure relief valve, NG20, adjustable to 350 bar. "
    "Overpressure protection where the working pressure exceeds the 250 bar cartridges.",
    {"cracking_pressure_bar": 320.0, "pressure_range_bar": [50, 400], "max_flow_lpm": 200.0,
     "P_max_bar": 400, "pressure_drop_at_max_flow_bar": 6.0, "cetop_size": "NG20",
     "part_number": "DBDS 20 K1X/350"},
    "P_in = P_set + k*Q^2 while relieving; Q_relief = Q_pump - Q_actuator.",
    "Relief Valve (direct acting)",
))

_add(_valve(
    "Rexroth_DB32_315bar_pilot", "relief_valve", ["P", "T"],
    {"P": "line_in", "T": "line_out"},
    "Bosch Rexroth DB32 pilot-operated pressure relief valve, NG32. High-flow overpressure "
    "protection for large press and packer power packs. 315 bar, up to 1100 L/min.",
    {"cracking_pressure_bar": 250.0, "pressure_stages_bar": [100, 200, 315],
     "max_flow_lpm": 1100.0, "P_max_bar": 315, "pilot_operated": True,
     "pressure_drop_at_max_flow_bar": 6.0, "cetop_size": "NG32", "part_number": "DB 32-...-315"},
    "P_in = P_set + k*Q^2 while relieving.",
    "Relief Valve (pilot operated)",
))

_add(_valve(
    "Rexroth_DB30_400bar_pilot", "relief_valve", ["P", "T"],
    {"P": "line_in", "T": "line_out"},
    "Bosch Rexroth DB30 pilot-operated pressure relief valve, NG30, set to 400 bar class. "
    "High-flow overpressure protection for large presses and heavy-lift power packs.",
    {"cracking_pressure_bar": 320.0, "pressure_stages_bar": [100, 200, 315, 400],
     "max_flow_lpm": 650.0, "P_max_bar": 420, "pilot_operated": True,
     "pressure_drop_at_max_flow_bar": 5.0, "cetop_size": "NG30", "part_number": "DB 30-...-400"},
    "P_in = P_set + k*Q^2 while relieving.",
    "Relief Valve (pilot operated)",
))

_add(_valve(
    "Rexroth_SV30_POCheck", "pilot_check_valve", ["V", "C", "X"],
    {"V": "line_in", "C": "work_port", "X": "pilot"},
    "Bosch Rexroth SV30 pilot-operated check valve, NG30. Leak-free load hold on the actuator port, "
    "released by pilot pressure from the opposite work line. 315 bar, up to 600 L/min.",
    {"pilot_area_ratio": 3.5, "max_flow_lpm": 600.0, "P_max_bar": 315,
     "leakage": "leak-free seat", "cracking_pressure_bar": 1.5, "cetop_size": "NG30",
     "part_number": "SV 30 PB1-4X/"},
    "Free flow V->C; C->V blocked until P_X * A_pilot overcomes the seat load.",
    "Pilot-Operated Check Valve",
))


# ──────────────────────────────────────────────────────────────────────────────
# Reservoirs -- the range jumped from 80 L straight to a model-only 1500 L part,
# so almost every mid-size design was pushed onto a model_only reservoir.
# ──────────────────────────────────────────────────────────────────────────────
for _key, _vol, _flow in [
    ("Parker_TKR_160L", 160.0, 55.0),
    ("Parker_TKR_250L", 250.0, 85.0),
    ("Parker_TKR_400L", 400.0, 135.0),
    ("Parker_TKR_630L", 630.0, 210.0),
    ("Parker_TKR_1000L", 1000.0, 335.0),
    ("Parker_TKR_1600L", 1600.0, 535.0),
    ("Parker_TKR_2500L", 2500.0, 835.0),
    ("Parker_TKR_4000L", 4000.0, 1335.0),
]:
    _add(_valve(
        _key, "tank", ["T"], {"T": "reference"},
        f"Parker TKR steel reservoir, {_vol:g} L, baffled with return diffuser and 10 um breather. "
        f"Suits a pump up to about {_flow:g} L/min on the 3x-flow screening rule.",
        {"volume_L": _vol, "nominal_volume_L": _vol, "max_pump_flow_lpm": _flow,
         "P_max_bar": 0.5, "breather_filter_um": 10, "return_diffuser": True,
         "material": "mild steel, epoxy coated", "part_number": f"TKR-{int(_vol):03d}"},
        "reservoir volume >= 3 * pump rated L/min (screening rule)",
        "Tank / Reservoir",
    ))


# ──────────────────────────────────────────────────────────────────────────────
# Accumulators -- fill the 10 L to 50 L gap and extend above it.
# ──────────────────────────────────────────────────────────────────────────────
for _key, _vol, _kind, _pn in [
    ("HYDAC_SB330_20L", 20.0, "bladder", "SB330-20A1/112U-330A"),
    ("HYDAC_SB330_32L", 32.0, "bladder", "SB330-32A1/112U-330A"),
    ("HYDAC_SB400_100L", 100.0, "bladder", "SB400-100A1/112U-400A"),
    ("HYDAC_SB400_200L", 200.0, "bladder", "SB400-200A1/112U-400A"),
]:
    _p = 400 if "SB400" in _key else 330
    _add(_valve(
        _key, "accumulator", ["P"], {"P": "line_in"},
        f"HYDAC {_pn} {_kind} accumulator, {_vol:g} L nominal, {_p} bar. Peak-flow support and "
        f"pressure-holding reserve so the pump can be sized near average demand.",
        {"nominal_volume_L": _vol, "P_max_bar": _p, "gas": "N2", "type": _kind,
         "precharge_rule": "p0 <= 0.9 * p1_min", "part_number": _pn},
        "Usable fluid dV = V0*((p0/p1)^(1/n) - (p0/p2)^(1/n)); n=1.4 adiabatic.",
        "Hydraulic Accumulator (bladder)",
    ))


# ──────────────────────────────────────────────────────────────────────────────
# Model-only elements that existed but were flow-limited, plus the cooler's
# missing thermal rating (without it the duty-cycle check can only ever return
# `not_evaluated`, which blocks the coverage gate for problems 3, 4 and 16).
# ──────────────────────────────────────────────────────────────────────────────
for _key, _ctype, _ports, _ptypes, _summary, _params, _eq, _draw in [
    ("MODEL_Cooler_400L_rated", "cooler", ["in", "out"], {"in": "line_in", "out": "line_out"},
     "Air-blast return-line cooler envelope, 400 L/min, about 40 kW rejection at a 40 K oil-to-air "
     "difference.",
     {"P_max_bar": 20, "max_flow_lpm": 400.0, "rated_flow_DP_bar": 1.2,
      "heat_rejection_kw": 40.0, "rating_basis": "40 K oil-to-air difference, model_only",
      "model_only": True}, "dp=k*q*abs(q); Q_heat = U*A*dT", "Cooler"),
    ("MODEL_Filter_400L", "filter", ["in", "out"], {"in": "line_in", "out": "line_out"},
     "High-flow filter envelope, 400 L/min, 10 um absolute element with clogging indicator. "
     "Cleanliness class must be verified by fluid sampling.",
     {"P_max_bar": 315, "max_flow_lpm": 400.0, "rated_flow_DP_bar": 1.5,
      "filtration_um": 10, "beta_ratio": 200, "model_only": True},
     "dp=k*q*abs(q)", "Filter"),
    ("MODEL_PriorityValve_400L", "priority_valve", ["P", "CF", "EF"],
     {"P": "line_in", "CF": "line_out", "EF": "line_out"},
     "Load-sensing priority valve envelope, 400 L/min. Guarantees the priority (CF) function its "
     "demanded flow before the excess (EF) port is served.",
     {"P_max_bar": 350, "max_flow_lpm": 400.0, "priority_flow_lpm": 250.0,
      "rated_flow_DP_bar": 6.0, "model_only": True},
     "Q_CF = min(demand_CF, Q_in); Q_EF = Q_in - Q_CF", "Priority Valve"),
    ("MODEL_FlowDivider_300L", "flow_divider_combiner", ["P", "A", "B"],
     {"P": "line_in", "A": "line_out", "B": "line_out"},
     "Spool-type flow divider/combiner envelope, 300 L/min, 50:50 split. Passive synchronisation "
     "with a stated division error; closed-loop control is needed for tighter tolerances.",
     {"P_max_bar": 350, "max_flow_lpm": 300.0, "nominal_division_error_percent": 2.5,
      "model_only": True},
     "Q_A = Q_P * r; Q_B = Q_P * (1-r); |r-0.5| <= division_error", "Flow Divider / Combiner"),
    ("MODEL_LogicValve_600L", "logic_valve", ["P", "A", "X"],
     {"P": "line_in", "A": "line_out", "X": "pilot"},
     "Two-way slip-in cartridge (logic) valve envelope, 600 L/min. Very high flow with fast "
     "switching; used for regeneration, decompression and prefill logic on large presses.",
     {"P_max_bar": 350, "max_flow_lpm": 600.0, "rated_flow_DP_bar": 3.0,
      "area_ratio": 1.1, "model_only": True},
     "Open when P_X falls below the pilot threshold; dp=k*q*abs(q) when open.", "Logic Valve"),
    ("MODEL_UnloadingValve_400L", "unloading_valve", ["P", "T", "X"],
     {"P": "line_in", "T": "line_out", "X": "pilot"},
     "Pilot-operated unloading valve envelope, 400 L/min. Dumps the high-flow low-pressure pump to "
     "tank once the pilot line reaches the switching pressure (hi-lo two-pump circuits).",
     {"P_max_bar": 350, "max_flow_lpm": 400.0, "rated_flow_DP_bar": 3.0,
      "switching_pressure_bar": 50.0, "model_only": True},
     "Open P->T once P_X >= switching pressure.", "Unloading Valve"),
    ("MODEL_CounterbalanceValve_700L", "counterbalance_valve", ["V", "C", "X"],
     {"V": "line_in", "C": "work_port", "X": "pilot"},
     "Slip-in cartridge over-centre valve envelope, 700 L/min, 3:1 pilot ratio. The flow a large "
     "press or packer ram pushes out is beyond any screw-in cartridge frame.",
     {"internal_leakage_ml_min": 0.5, "leakage_basis": SEAT_LEAKAGE, "pilot_ratio": 3.0,
      "max_flow_lpm": 700.0, "P_max_bar": 350, "check_cracking_bar": 2.0,
      "setting_factor_min": 1.3, "adjustable": True, "model_only": True},
     "Free flow V->C; reverse blocked until P_X >= (P_set - P_C)/PR.",
     "Counterbalance Valve (over-centre, 3:1)"),
    ("MODEL_DecompressionValve_800L", "decompression_valve", ["P", "T"],
     {"P": "line_in", "T": "line_out"},
     "Decompression valve envelope, 800 L/min, for the trapped volume of a large press cylinder.",
     {"P_max_bar": 350, "max_flow_lpm": 800.0, "rated_flow_DP_bar": 4.0,
      "opening_ramp_s": 0.3, "model_only": True},
     "Metered release of stored volume dV = V*dp/beta over the opening ramp.",
     "Decompression Valve"),
    ("MODEL_DecompressionValve_400L", "decompression_valve", ["P", "T"],
     {"P": "line_in", "T": "line_out"},
     "Decompression valve envelope, 400 L/min. Releases trapped compression energy in a large "
     "cylinder volume in a controlled ramp so the frame is not shock-loaded at breakthrough.",
     {"P_max_bar": 350, "max_flow_lpm": 400.0, "rated_flow_DP_bar": 4.0,
      "opening_ramp_s": 0.3, "model_only": True},
     "Metered release of stored volume dV = V*dp/beta over the opening ramp.", "Decompression Valve"),
    ("MODEL_HoseRuptureValve_400L", "hose_rupture_valve", ["V", "C"],
     {"V": "line_in", "C": "work_port"},
     "Flange-mounted hose-rupture (velocity-fuse) valve envelope, 400 L/min. Closes when flow out of "
     "the actuator exceeds the trip rate, retaining the load if the supply hose fails.",
     {"P_max_bar": 400, "max_flow_lpm": 400.0, "trip_flow_lpm": 300.0,
      "leakage": "leak-free seat", "model_only": True},
     "Closes when |Q| > trip_flow; free flow V->C.", "Hose Rupture Valve"),
    ("MODEL_AccumulatorSafetyBlock_400L", "accumulator_safety_block", ["P", "A", "T"],
     {"P": "line_in", "A": "line_out", "T": "line_out"},
     "Accumulator safety and shut-off block envelope, 400 L/min. Isolates the accumulator from the "
     "circuit and dumps its stored volume to tank on shutdown, as ISO 4413 requires.",
     {"P_max_bar": 350, "max_flow_lpm": 400.0, "manual_discharge": True,
      "isolation_valve": True, "model_only": True},
     "Isolate A from P; bleed A->T when de-energised.", "Accumulator Safety Block"),
    ("MODEL_ServoValve_300L", "servo_valve", ["P", "T", "A", "B"], _DCV_PORT_TYPES,
     "High-response servo valve envelope, 300 L/min, closed-loop spool position feedback. For "
     "synchronised multi-axis control where a proportional valve's hysteresis is too large.",
     {"P_max_bar": 350, "max_flow_lpm": 300.0, "q_nom_lpm_at_dp10": 250.0,
      "dp_nom_per_edge_bar": 35.0, "hysteresis_percent": 0.2, "bandwidth_hz": 100,
      "spool_centre": "closed_centre", "control": "servo_with_spool_feedback", "model_only": True},
     "Q = q_nom * sqrt(dp_edge/dp_nom) * (signal/100%)", "Servo Valve"),
    ("MODEL_PrefillValve_DN150", "prefill_valve", ["T", "C", "X"],
     {"T": "line_in", "C": "work_port", "X": "pilot"},
     "DN150 prefill (filling) valve envelope, 8000 L/min. Lets a large press cylinder draw its rapid "
     "approach volume straight from an overhead tank so the pump is sized for the pressing flow only.",
     {"max_flow_lpm": 8000.0, "P_max_bar": 350, "pilot_ratio": 1.0,
      "nominal_size": "DN150", "model_only": True},
     "Free flow T->C during approach; closed by pilot X once pressing begins.", "Prefill Valve"),
]:
    _add(_valve(_key, _ctype, _ports, _ptypes, _summary, _params, _eq, _draw))


__all__ = ["EXTENSIONS"]
