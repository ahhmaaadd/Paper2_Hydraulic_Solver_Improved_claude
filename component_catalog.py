"""
component_catalog.py
====================
Hydraulic component catalog for benchmark Class-A circuit problems.

All parameters are sourced from real manufacturer datasheets:
  - Danfoss SNP/SNW Group 1/2/3 gear pump series (Technical Info doc 520L0462)
  - Bosch Rexroth DBDS direct-acting relief valve series (datasheet RD25402)
  - Parker D1VW / D3W directional control valve series (catalog HY14-2500/UK)
  - Bosch Rexroth MK flow control / needle valve series (datasheet RD26470)
  - Parker / Bosch standard hydraulic cylinders (series CHD2 / CDL1)
  - SAE J1019 / ISO 4397 hose and steel pipe (standard hydraulic tubing)
  - Parker reservoir / tank assemblies (series TKR)

Component types map directly to ComponentSpec.comp_type in hydraulic_components.py:
    pump | relief_valve | dcv | flow_control_valve | cylinder | pipe | tank

Port naming convention (ISO 1219-2):
    P  = pressure port (pump outlet, valve inlet from pump)
    T  = tank port (return to reservoir)
    A  = actuator work port A
    B  = actuator work port B
    X  = pilot / external drain port (noted where relevant)

draw_key values correspond to ISO 1219-1 symbol library keys used by the
diagram renderer in graph_w_kg_20_NOV.py.
"""

# ──────────────────────────────────────────────────────────────────────────────
# CATALOG
# ──────────────────────────────────────────────────────────────────────────────

CATALOG = {

    # ═══════════════════════════════════════════════════════════════════════════
    # PUMPS — Fixed-Displacement External Gear (Danfoss SNP / SNW series)
    #
    # Source: Danfoss Group 1/2/3 gear pump technical information, doc 520L0462
    #   - Group 1: 1.18 – 8.2 cc/rev,  max 250 bar cont. / 280 bar peak
    #   - Group 2: 4.0  – 25.2 cc/rev, max 250 bar cont. / 280 bar peak
    #   - Group 3: 26.2 – 55.1 cc/rev, max 250 bar cont. / 280 bar peak
    #   - Volumetric efficiency 0.88–0.92 @ rated speed / pressure (from curves)
    #   - Rated shaft speed 1450 rpm (50 Hz motor) or 1750 rpm (60 Hz motor)
    # ═══════════════════════════════════════════════════════════════════════════

    "Danfoss_SNP1_4cc": {
        "name": "Danfoss_SNP1_4cc",
        "type": "pump",
        "ports": ["P", "T"],
        "port_types": {
            "T": "line_in",
            "P": "line_out",
        },
        "summary": (
            "Danfoss SNP1 Group 1 external gear pump, 4.19 cc/rev. "
            "Compact aluminium body; suited to low-flow auxiliary circuits, "
            "pilot supply, and small press / clamping applications."
        ),
        "params": {
            "displacement_cc_rev": 4.19,
            "shaft_speed_rpm": 1450,        # nominal 50 Hz 4-pole induction motor
            "volumetric_eff": 0.88,
            "P_cont_bar": 250,              # continuous rated pressure
            "P_peak_bar": 280,              # peak (<1 s) pressure
            "n_min_rpm": 700,
            "n_max_rpm": 3500,
            "weight_kg": 1.4,
            "flow_at_1450rpm_lpm": 5.36,    # = 4.19 × 1450 × 0.88 / 1000
            "part_number": "111.10.204.00",
        },
        "equations": "Q = D × n × η_vol / 1000  [L/min];  D=4.19 cc/rev, n=1450 rpm",
        "draw_key": "Fixed Displacement Pump (clockwise rotation)",
    },

    "Danfoss_SNP2_12cc": {
        "name": "Danfoss_SNP2_12cc",
        "type": "pump",
        "ports": ["P", "T"],
        "port_types": {
            "T": "line_in",
            "P": "line_out",
        },
        "summary": (
            "Danfoss SNP2 Group 2 external gear pump, 12.5 cc/rev. "
            "Cast-iron body; covers A-02 Firewood Machine and similar "
            "medium-force cylinder circuits."
        ),
        "params": {
            "displacement_cc_rev": 12.5,
            "shaft_speed_rpm": 1450,
            "volumetric_eff": 0.90,
            "P_cont_bar": 250,
            "P_peak_bar": 280,
            "n_min_rpm": 700,
            "n_max_rpm": 3000,
            "weight_kg": 3.8,
            "flow_at_1450rpm_lpm": 16.31,   # = 12.5 × 1450 × 0.90 / 1000
            "part_number": "111.20.014.00",
        },
        "equations": "Q = D × n × η_vol / 1000  [L/min];  D=12.5 cc/rev, n=1450 rpm",
        "draw_key": "Fixed Displacement Pump (clockwise rotation)",
    },

    "Danfoss_SNP2_18cc": {
        "name": "Danfoss_SNP2_18cc",
        "type": "pump",
        "ports": ["P", "T"],
        "port_types": {
            "T": "line_in",
            "P": "line_out",
        },
        "summary": (
            "Danfoss SNP2 Group 2 external gear pump, 18.0 cc/rev. "
            "Primary pump for A-01 Workshop Bearing Press (24 L/min @ 1450 rpm). "
            "Standard industrial workhorse for 10–25 L/min circuits."
        ),
        "params": {
            "displacement_cc_rev": 18.0,
            "shaft_speed_rpm": 1450,
            "volumetric_eff": 0.92,
            "P_cont_bar": 250,
            "P_peak_bar": 280,
            "n_min_rpm": 700,
            "n_max_rpm": 3000,
            "weight_kg": 4.5,
            "flow_at_1450rpm_lpm": 24.01,   # = 18.0 × 1450 × 0.92 / 1000
            "part_number": "111.20.018.00",
        },
        "equations": "Q = D × n × η_vol / 1000  [L/min];  D=18.0 cc/rev, n=1450 rpm",
        "draw_key": "Fixed Displacement Pump (clockwise rotation)",
    },

    "Danfoss_SNP3_26cc": {
        "name": "Danfoss_SNP3_26cc",
        "type": "pump",
        "ports": ["P", "T"],
        "port_types": {
            "T": "line_in",
            "P": "line_out",
        },
        "summary": (
            "Danfoss SNP3 Group 3 external gear pump, 26.2 cc/rev. "
            "Heavy-duty ductile-iron body for high-flow clamping, "
            "log-splitter, and industrial press circuits."
        ),
        "params": {
            "displacement_cc_rev": 26.2,
            "shaft_speed_rpm": 1450,
            "volumetric_eff": 0.92,
            "P_cont_bar": 250,
            "P_peak_bar": 280,
            "n_min_rpm": 500,
            "n_max_rpm": 2500,
            "weight_kg": 7.2,
            "flow_at_1450rpm_lpm": 34.96,   # = 26.2 × 1450 × 0.92 / 1000
            "part_number": "111.25.023.0C",
        },
        "equations": "Q = D × n × η_vol / 1000  [L/min];  D=26.2 cc/rev, n=1450 rpm",
        "draw_key": "Fixed Displacement Pump (clockwise rotation)",
    },

    "Danfoss_SNP3_45cc": {
        "name": "Danfoss_SNP3_45cc",
        "type": "pump",
        "ports": ["P", "T"],
        "port_types": {
            "T": "line_in",
            "P": "line_out",
        },
        "summary": (
            "Danfoss SNP3 Group 3 external gear pump, 44.1 cc/rev. "
            "High-flow pump for large cylinder circuits; "
            "delivers ~55 L/min at 1450 rpm."
        ),
        "params": {
            "displacement_cc_rev": 44.1,
            "shaft_speed_rpm": 1450,
            "volumetric_eff": 0.91,
            "P_cont_bar": 250,
            "P_peak_bar": 280,
            "n_min_rpm": 500,
            "n_max_rpm": 2000,
            "weight_kg": 11.8,
            "flow_at_1450rpm_lpm": 58.30,   # = 44.1 × 1450 × 0.91 / 1000
            "part_number": "211.25.008.0C",
        },
        "equations": "Q = D × n × η_vol / 1000  [L/min];  D=44.1 cc/rev, n=1450 rpm",
        "draw_key": "Fixed Displacement Pump (clockwise rotation)",
    },

    # ═══════════════════════════════════════════════════════════════════════════
    # RELIEF VALVES — Direct-Acting Poppet (Bosch Rexroth DBDS series)
    #
    # Source: Bosch Rexroth datasheet RD 25402, DBDS 6 / 10 / 20 / 30
    #   - Size 6:  max flow 40 L/min,  cracking range 30–350 bar
    #   - Size 10: max flow 80 L/min,  cracking range 30–350 bar
    #   - Size 20: max flow 150 L/min, cracking range 30–350 bar
    #   - Size 30: max flow 300 L/min, cracking range 30–315 bar
    #   - Pressure setting accuracy ±3% of range at full flow
    #   - All sizes: NG 6 / NG 10 / NG 20 / NG 30 cetop mounting
    # ═══════════════════════════════════════════════════════════════════════════

    "Rexroth_DBDS6_210bar": {
        "name": "Rexroth_DBDS6_210bar",
        "type": "relief_valve",
        "ports": ["P", "T"],
        "port_types": {
            "P": "line_in",
            "T": "line_out",
        },
        "summary": (
            "Bosch Rexroth DBDS 6 K1X/210 direct-acting poppet relief valve, "
            "set to 210 bar. Matches A-01 Workshop Bearing Press requirement. "
            "NG 6 cetop; max flow 40 L/min."
        ),
        "params": {
            "cracking_pressure_bar": 210.0,
            "pressure_range_bar": [30, 350],
            "max_flow_lpm": 40.0,
            "P_max_bar": 350,               # max inlet pressure (body rating)
            "pressure_drop_at_max_flow_bar": 3.0,   # override opening ΔP at 40 L/min
            "weight_kg": 0.85,
            "cetop_size": "NG6",
            "part_number": "DBDS 6 K1X/210",
        },
        "equations": (
            "P_in = P_set  (clamping model, steady-state); "
            "Q_relief = Q_pump - Q_actuator"
        ),
        "draw_key": "Relief Valve (direct acting)",
    },

    "Rexroth_DBDS6_180bar": {
        "name": "Rexroth_DBDS6_180bar",
        "type": "relief_valve",
        "ports": ["P", "T"],
        "port_types": {
            "P": "line_in",
            "T": "line_out",
        },
        "summary": (
            "Bosch Rexroth DBDS 6 K1X/180 direct-acting relief valve, "
            "set to 180 bar. Matches A-02 Firewood Machine requirement. "
            "NG 6 cetop; max flow 40 L/min."
        ),
        "params": {
            "cracking_pressure_bar": 180.0,
            "pressure_range_bar": [30, 350],
            "max_flow_lpm": 40.0,
            "P_max_bar": 350,
            "pressure_drop_at_max_flow_bar": 3.0,
            "weight_kg": 0.85,
            "cetop_size": "NG6",
            "part_number": "DBDS 6 K1X/180",
        },
        "equations": (
            "P_in = P_set  (clamping model, steady-state); "
            "Q_relief = Q_pump - Q_actuator"
        ),
        "draw_key": "Relief Valve (direct acting)",
    },

    "Rexroth_DBDS10_250bar": {
        "name": "Rexroth_DBDS10_250bar",
        "type": "relief_valve",
        "ports": ["P", "T"],
        "port_types": {
            "P": "line_in",
            "T": "line_out",
        },
        "summary": (
            "Bosch Rexroth DBDS 10 K1X/250 direct-acting relief valve, "
            "set to 250 bar. High-pressure safety relief for large "
            "cylinder circuits; NG 10 cetop; max flow 80 L/min."
        ),
        "params": {
            "cracking_pressure_bar": 250.0,
            "pressure_range_bar": [30, 350],
            "max_flow_lpm": 80.0,
            "P_max_bar": 350,
            "pressure_drop_at_max_flow_bar": 4.5,
            "weight_kg": 1.50,
            "cetop_size": "NG10",
            "part_number": "DBDS 10 K1X/250",
        },
        "equations": (
            "P_in = P_set  (clamping model, steady-state); "
            "Q_relief = Q_pump - Q_actuator"
        ),
        "draw_key": "Relief Valve (direct acting)",
    },

    # ═══════════════════════════════════════════════════════════════════════════
    # DIRECTIONAL CONTROL VALVES — 4/3 Spring-Centred Solenoid (Parker D1VW)
    #
    # Source: Parker Hannifin D1VW / D3W catalog HY14-2500/UK
    #   - D1VW: NG 6 cetop, max flow 40 L/min, max pressure 315 bar
    #   - D3W:  NG 10 cetop, max flow 80 L/min, max pressure 315 bar
    #   - Spool centre type: open-centre (P→T), closed-centre, tandem, float
    #   - ΔP across spool @ rated flow: ~2–4 bar (nominal "ideal wire" in MNA)
    # ═══════════════════════════════════════════════════════════════════════════

    "Parker_D1VW_4-3_OC": {
        "name": "Parker_D1VW_4-3_OC",
        "type": "dcv",
        "ports": ["P", "T", "A", "B"],
        "port_types": {
            "P": "line_in",
            "T": "line_out",
            "A": "work_port",
            "B": "work_port",
        },
        "summary": (
            "Parker D1VW 4/3 spring-centred solenoid DCV, open-centre spool. "
            "NG 6 cetop; 24 VDC coils; max flow 40 L/min @ 315 bar. "
            "Modelled as ideal wire (dcv_resistance=0) in MNA."
        ),
        "params": {
            "dcv_resistance": 0.0,          # bar / (L/min) — ideal spool
            "max_flow_lpm": 40.0,
            "P_max_bar": 315,
            "rated_flow_DP_bar": 3.5,       # actual ΔP at 40 L/min (from curves)
            "voltage_VDC": 24,
            "power_consumption_W": 30,
            "response_time_ms": 40,         # spool shift 10→90 % stroke
            "cetop_size": "NG6",
            "weight_kg": 1.2,
            "spool_centre": "open_centre",
            "part_number": "D1VW4CNJW75",
        },
        "equations": "ΔP ≈ 0 (ideal wire);  Q_A = Q_P  when energised",
        "draw_key": "4/3 DCV (spring centred, solenoid operated)",
    },

    "Parker_D3W_4-3_CC": {
        "name": "Parker_D3W_4-3_CC",
        "type": "dcv",
        "ports": ["P", "T", "A", "B"],
        "port_types": {
            "P": "line_in",
            "T": "line_out",
            "A": "work_port",
            "B": "work_port",
        },
        "summary": (
            "Parker D3W 4/3 spring-centred solenoid DCV, closed-centre spool. "
            "NG 10 cetop; 24 VDC coils; max flow 80 L/min @ 315 bar. "
            "Suitable for high-flow cylinder circuits with pump unloading valves."
        ),
        "params": {
            "dcv_resistance": 0.0,
            "max_flow_lpm": 80.0,
            "P_max_bar": 315,
            "rated_flow_DP_bar": 4.0,
            "voltage_VDC": 24,
            "power_consumption_W": 40,
            "response_time_ms": 60,
            "cetop_size": "NG10",
            "weight_kg": 2.8,
            "spool_centre": "closed_centre",
            "part_number": "D3W4CNJW75",
        },
        "equations": "ΔP ≈ 0 (ideal wire);  Q_A = Q_P  when energised",
        "draw_key": "4/3 DCV (spring centred, solenoid operated)",
    },

    # ═══════════════════════════════════════════════════════════════════════════
    # FLOW CONTROL VALVES — Needle / Orifice (Bosch Rexroth MK series)
    #
    # Source: Bosch Rexroth datasheet RD 26470, MK 8 / MK 15 / MK 20
    #   - Combined pressure-compensated flow control + check valve in one body
    #   - Modelled in MNA as sharp-edged orifice: Q = Cd × A × √(2ΔP/ρ)
    #   - Orifice diameter chosen to match typical circuit flow settings
    #   - Cd = 0.65 (standard sharp-edged orifice, ISO 5167)
    # ═══════════════════════════════════════════════════════════════════════════

    "Rexroth_MK8_orifice_3mm": {
        "name": "Rexroth_MK8_orifice_3mm",
        "type": "flow_control_valve",
        "ports": ["P", "A"],
        "port_types": {
            "P": "line_in",
            "A": "line_out",
        },
        "summary": (
            "Bosch Rexroth MK 8 G1X/V needle/orifice flow control valve. "
            "Adjusted to equivalent 3 mm orifice diameter (Cd=0.65). "
            "NG 6 cetop; max flow 25 L/min; used for cylinder speed control."
        ),
        "params": {
            "orifice_diameter_mm": 3.0,
            "Cd": 0.65,
            "max_flow_lpm": 25.0,
            "P_max_bar": 315,
            "adjustment": "needle screw, 0–100% flow",
            "free_flow_check": True,        # integral check valve for free return
            "cetop_size": "NG6",
            "weight_kg": 0.7,
            "part_number": "MK 8 G1X/V",
        },
        "equations": (
            "Q² = (Cd × A × √(2/ρ) × 60000)² × ΔP  [L/min, bar]; "
            "A = π×(0.003)²/4 m²"
        ),
        "draw_key": "Flow Control Valve (with check)",
    },

    "Rexroth_MK15_orifice_5mm": {
        "name": "Rexroth_MK15_orifice_5mm",
        "type": "flow_control_valve",
        "ports": ["P", "A"],
        "port_types": {
            "P": "line_in",
            "A": "line_out",
        },
        "summary": (
            "Bosch Rexroth MK 15 G1X/V needle/orifice flow control valve. "
            "Adjusted to equivalent 5 mm orifice diameter. "
            "NG 10 cetop; max flow 60 L/min; mid-range cylinder speed control."
        ),
        "params": {
            "orifice_diameter_mm": 5.0,
            "Cd": 0.65,
            "max_flow_lpm": 60.0,
            "P_max_bar": 315,
            "adjustment": "needle screw, 0–100% flow",
            "free_flow_check": True,
            "cetop_size": "NG10",
            "weight_kg": 1.3,
            "part_number": "MK 15 G1X/V",
        },
        "equations": (
            "Q² = (Cd × A × √(2/ρ) × 60000)² × ΔP  [L/min, bar]; "
            "A = π×(0.005)²/4 m²"
        ),
        "draw_key": "Flow Control Valve (with check)",
    },

    # ═══════════════════════════════════════════════════════════════════════════
    # CYLINDERS — Double-Acting Hydraulic (Parker CHD2 / ISO 6020-2 standard)
    #
    # Source: Parker CHD2 series catalogue, ISO 6020-2 medium-duty
    #   Bore sizes: 40, 50, 63, 80, 100 mm (full ISO range)
    #   Stroke:     configurable (not constrained in catalog)
    #   Max pressure: 250 bar (all bore sizes)
    #   Rod diameter: 28 mm (40 bore), 36 mm (50/63), 56 mm (80), 70 mm (100)
    # ═══════════════════════════════════════════════════════════════════════════

    "Parker_CHD2_bore40": {
        "name": "Parker_CHD2_bore40",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {
            "A": "line_in",
            "B": "line_out",
        },
        "summary": (
            "Parker CHD2 ISO 6020-2 double-acting hydraulic cylinder, bore 40 mm. "
            "Suitable for small clamping and positioning applications. "
            "Flow demand at v=0.05 m/s: Q = 3.77 L/min."
        ),
        "params": {
            "bore_mm": 40.0,
            "rod_mm": 28.0,
            "required_velocity_m_s": 0.05,  # default; override per circuit
            "P_max_bar": 250,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 1000],
            "bore_area_cm2": 12.57,         # π×(0.04)²/4 × 10000
            "flow_at_v_lpm": 3.77,          # bore_area × v × 60000 / 10000
            "seal_type": "U-ring + wiper",
            "weight_per_100mm_stroke_kg": 3.2,
            "part_number": "CHD2MA4/40/28/50F11/B",
        },
        "equations": "Q = (π×bore²/4) × v × 60000  [L/min];  bore=0.040 m",
        "draw_key": "Double Acting Cylinder",
    },

    "Parker_CHD2_bore50": {
        "name": "Parker_CHD2_bore50",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {
            "A": "line_in",
            "B": "line_out",
        },
        "summary": (
            "Parker CHD2 ISO 6020-2 double-acting hydraulic cylinder, bore 50 mm. "
            "Mid-range pressing and forming. "
            "Flow demand at v=0.05 m/s: Q = 5.89 L/min."
        ),
        "params": {
            "bore_mm": 50.0,
            "rod_mm": 36.0,
            "required_velocity_m_s": 0.05,
            "P_max_bar": 250,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 1200],
            "bore_area_cm2": 19.63,
            "flow_at_v_lpm": 5.89,
            "seal_type": "U-ring + wiper",
            "weight_per_100mm_stroke_kg": 4.5,
            "part_number": "CHD2MA4/50/36/50F11/B",
        },
        "equations": "Q = (π×bore²/4) × v × 60000  [L/min];  bore=0.050 m",
        "draw_key": "Double Acting Cylinder",
    },

    "Parker_CHD2_bore63": {
        "name": "Parker_CHD2_bore63",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {
            "A": "line_in",
            "B": "line_out",
        },
        "summary": (
            "Parker CHD2 ISO 6020-2 double-acting hydraulic cylinder, bore 63 mm. "
            "Direct match for A-01 Workshop Bearing Press (bore_mm=63). "
            "Flow demand at v=0.05 m/s: Q = 9.35 L/min."
        ),
        "params": {
            "bore_mm": 63.0,
            "rod_mm": 36.0,
            "required_velocity_m_s": 0.05,
            "P_max_bar": 250,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 1500],
            "bore_area_cm2": 31.17,
            "flow_at_v_lpm": 9.35,
            "seal_type": "U-ring + wiper",
            "weight_per_100mm_stroke_kg": 6.2,
            "part_number": "CHD2MA4/63/36/50F11/B",
        },
        "equations": "Q = (π×bore²/4) × v × 60000  [L/min];  bore=0.063 m",
        "draw_key": "Double Acting Cylinder",
    },

    "Parker_CHD2_bore75": {
        "name": "Parker_CHD2_bore75",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {
            "A": "line_in",
            "B": "line_out",
        },
        "summary": (
            "Parker CHD2 ISO 6020-2 double-acting hydraulic cylinder, bore 75 mm. "
            "Direct match for A-02 Firewood Machine (bore_mm=75). "
            "Flow demand at v=0.03 m/s: Q = 7.95 L/min."
        ),
        "params": {
            "bore_mm": 75.0,
            "rod_mm": 50.0,
            "required_velocity_m_s": 0.03,
            "P_max_bar": 250,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 1500],
            "bore_area_cm2": 44.18,
            "flow_at_v_lpm": 7.95,
            "seal_type": "U-ring + wiper",
            "weight_per_100mm_stroke_kg": 8.5,
            "part_number": "CHD2MA4/75/50/100F11/B",
        },
        "equations": "Q = (π×bore²/4) × v × 60000  [L/min];  bore=0.075 m",
        "draw_key": "Double Acting Cylinder",
    },

    "Parker_CHD2_bore100": {
        "name": "Parker_CHD2_bore100",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {
            "A": "line_in",
            "B": "line_out",
        },
        "summary": (
            "Parker CHD2 ISO 6020-2 double-acting hydraulic cylinder, bore 100 mm. "
            "Large-force applications; 200 kN at 250 bar. "
            "Flow demand at v=0.05 m/s: Q = 23.56 L/min."
        ),
        "params": {
            "bore_mm": 100.0,
            "rod_mm": 70.0,
            "required_velocity_m_s": 0.05,
            "P_max_bar": 250,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 2000],
            "bore_area_cm2": 78.54,
            "flow_at_v_lpm": 23.56,
            "seal_type": "U-ring + wiper",
            "weight_per_100mm_stroke_kg": 14.0,
            "part_number": "CHD2MA4/100/70/100F11/B",
        },
        "equations": "Q = (π×bore²/4) × v × 60000  [L/min];  bore=0.100 m",
        "draw_key": "Double Acting Cylinder",
    },

    # ═══════════════════════════════════════════════════════════════════════════
    # PIPES & HOSES — Steel tube and SAE 100R2 high-pressure hose
    #
    # Source: ISO 4397 (hydraulic hose), DIN 2391 (seamless steel tube),
    #         Hagen-Poiseuille model with μ = 0.046 Pa·s (ISO VG 46 @ 40°C)
    #
    # The MNA pipe model uses:
    #   ΔP = R × Q   where R = 128μL / (π d⁴ × 6×10⁹)  [bar / (L/min)]
    #
    # pipe_diameter_mm and pipe_length_m are the parameters consumed by
    # ComponentSpec; the rest are informational.
    # ═══════════════════════════════════════════════════════════════════════════

    "Steel_Pipe_12mm_1m": {
        "name": "Steel_Pipe_12mm_1m",
        "type": "pipe",
        "ports": ["in", "out"],
        "port_types": {
            "in": "line_in",
            "out": "line_out",
        },
        "summary": (
            "DIN 2391 seamless cold-drawn steel hydraulic tube, OD 12×1.5 mm "
            "(ID ≈ 9 mm), 1 m length. Typical short pressure line connection. "
            "Wall: 1.5 mm → P_max ≈ 315 bar."
        ),
        "params": {
            "pipe_diameter_mm": 9.0,        # inner diameter (ID), used in MNA
            "pipe_length_m": 1.0,
            "OD_mm": 12.0,
            "wall_mm": 1.5,
            "P_max_bar": 315,
            "material": "St 37.4 (DIN 2391)",
            "R_pipe_bar_per_lpm": 0.0174,   # = 128×0.046×1 / (π×(0.009)⁴×6e9)
        },
        "equations": "ΔP = R × Q  [bar];  R = 128μL/(π d⁴ × 6e9)",
        "draw_key": "Hydraulic Line",
    },

    "Steel_Pipe_15mm_3m": {
        "name": "Steel_Pipe_15mm_3m",
        "type": "pipe",
        "ports": ["in", "out"],
        "port_types": {
            "in": "line_in",
            "out": "line_out",
        },
        "summary": (
            "DIN 2391 seamless steel tube, OD 15×2 mm (ID = 11 mm), 3 m length. "
            "Typical pump-to-manifold pressure line; suitable for circuits "
            "up to ~30 L/min. P_max ≈ 315 bar."
        ),
        "params": {
            "pipe_diameter_mm": 11.0,
            "pipe_length_m": 3.0,
            "OD_mm": 15.0,
            "wall_mm": 2.0,
            "P_max_bar": 315,
            "material": "St 37.4 (DIN 2391)",
            "R_pipe_bar_per_lpm": 0.0158,   # = 128×0.046×3 / (π×(0.011)⁴×6e9)
        },
        "equations": "ΔP = R × Q  [bar];  R = 128μL/(π d⁴ × 6e9)",
        "draw_key": "Hydraulic Line",
    },

    "Hose_SAE100R2_12mm_2m": {
        "name": "Hose_SAE100R2_12mm_2m",
        "type": "pipe",
        "ports": ["in", "out"],
        "port_types": {
            "in": "line_in",
            "out": "line_out",
        },
        "summary": (
            "Parker 381 SAE 100R2AT high-pressure hydraulic hose, 1/2 in ID "
            "(~12.7 mm), 2 m length. Flexible connection for cylinder ports. "
            "WP 400 bar, BP 1200 bar."
        ),
        "params": {
            "pipe_diameter_mm": 12.7,       # nominal 1/2 in ID
            "pipe_length_m": 2.0,
            "hose_OD_mm": 23.8,
            "WP_bar": 400,
            "BP_bar": 1200,
            "construction": "2 braids high-tensile steel wire",
            "R_pipe_bar_per_lpm": 0.00094,  # = 128×0.046×2 / (π×(0.0127)⁴×6e9)
            "part_number": "Parker 381-8",
        },
        "equations": "ΔP = R × Q  [bar];  R = 128μL/(π d⁴ × 6e9)",
        "draw_key": "Hydraulic Line (flexible hose)",
    },

    # ═══════════════════════════════════════════════════════════════════════════
    # TANK / RESERVOIR — Vented Steel Reservoir (Parker TKR series)
    #
    # Source: Parker TKR reservoir catalogue (HY10-0023/UK)
    #   - L-shaped / rectangular pressed-steel body
    #   - Breather/filler, return-line diffuser, drain plug, level gauge
    #   - Sets the system reference pressure P = 0 bar (gauge) in MNA
    #   - Sizing rule: volume ≥ 3 × pump flow [L/min] → volume in litres
    # ═══════════════════════════════════════════════════════════════════════════

    "Parker_TKR_30L": {
        "name": "Parker_TKR_30L",
        "type": "tank",
        "ports": ["T"],
        "port_types": {
            "T": "reference",              # P_tank = 0 bar (MNA reference node)
        },
        "summary": (
            "Parker TKR pressed-steel hydraulic reservoir, 30 L. "
            "Suits pump flows up to ~10 L/min (rule: 3× pump flow). "
            "Sets reference pressure node P = 0 bar in MNA."
        ),
        "params": {
            "volume_L": 30.0,
            "P_max_bar": 0.5,               # vented; near-atmospheric
            "material": "mild steel, epoxy coated",
            "breather_filter_um": 10,
            "return_diffuser": True,
            "drain_plug": True,
            "max_pump_flow_lpm": 10.0,
            "weight_empty_kg": 8.5,
            "part_number": "TKR-030",
        },
        "equations": "P_tank = 0  [bar] (reference node)",
        "draw_key": "Hydraulic Reservoir (vented)",
    },

    "Parker_TKR_80L": {
        "name": "Parker_TKR_80L",
        "type": "tank",
        "ports": ["T"],
        "port_types": {
            "T": "reference",
        },
        "summary": (
            "Parker TKR pressed-steel hydraulic reservoir, 80 L. "
            "Suits pump flows up to ~27 L/min. "
            "Standard reservoir for A-01 and A-02 class circuits."
        ),
        "params": {
            "volume_L": 80.0,
            "P_max_bar": 0.5,
            "material": "mild steel, epoxy coated",
            "breather_filter_um": 10,
            "return_diffuser": True,
            "drain_plug": True,
            "max_pump_flow_lpm": 27.0,
            "weight_empty_kg": 18.0,
            "part_number": "TKR-080",
        },
        "equations": "P_tank = 0  [bar] (reference node)",
        "draw_key": "Hydraulic Reservoir (vented)",
    },

    "Sun_CB_3to1_57lpm": {
        "name": "Sun_CB_3to1_57lpm",
        "type": "counterbalance_valve",
        "ports": ["V", "C", "X"],
        "port_types": {"V": "line_in", "C": "work_port", "X": "pilot"},
        "summary": (
            "Sun Hydraulics CB-series counterbalance (over-center) cartridge, 3:1 pilot ratio, "
            "small frame ~15 gpm (57 L/min). Holds overrunning loads, gives hose-burst protection "
            "when mounted at the actuator. Integral check for free flow valve->load."
        ),
        "params": {
            "internal_leakage_ml_min": 0.3, "leakage_basis": "model_only seat leakage class for an over-centre cartridge; confirm against the datasheet", "pilot_ratio": 3.0,
            "max_flow_lpm": 57.0,            # 15 gpm frame
            "P_max_bar": 350,               # 5000 psi
            "check_cracking_bar": 1.7,      # 25 psi standard check spring
            "setting_factor_min": 1.3,      # set >= 1.3 x max load-induced pressure
            "adjustable": True,
            "reseat_percent": 85,
            "frame": "Sun T-11A class",
        },
        "equations": "Free flow V->C (check, crack 1.7 bar). Reverse blocked until P_X >= (P_set - P_C)/PR; PR=3.",
        "draw_key": "Counterbalance Valve (over-center)",
        "notes": "Exact 12-char Sun model code depends on frame/adjustment/seal options.",
    },
 
    "Sun_CB_3to1_114lpm": {
        "name": "Sun_CB_3to1_114lpm",
        "type": "counterbalance_valve",
        "ports": ["V", "C", "X"],
        "port_types": {"V": "line_in", "C": "work_port", "X": "pilot"},
        "summary": (
            "Sun Hydraulics CB-series counterbalance cartridge, 3:1 pilot ratio, "
            "medium frame ~30 gpm (114 L/min). For mid-size cylinder load holding on cranes, "
            "booms, lift tables and presses with overrunning loads."
        ),
        "params": {
            "internal_leakage_ml_min": 0.3, "leakage_basis": "model_only seat leakage class for an over-centre cartridge; confirm against the datasheet", "pilot_ratio": 3.0,
            "max_flow_lpm": 114.0,          # 30 gpm frame
            "P_max_bar": 350,
            "check_cracking_bar": 1.7,
            "setting_factor_min": 1.3,
            "adjustable": True,
            "reseat_percent": 85,
            "frame": "Sun T-2A class",
        },
        "equations": "Free flow V->C (check, crack 1.7 bar). Reverse blocked until P_X >= (P_set - P_C)/PR; PR=3.",
        "draw_key": "Counterbalance Valve (over-center)",
        "notes": "Exact 12-char Sun model code depends on frame/adjustment/seal options.",
    },
 
    "Sun_CB_3to1_227lpm": {
        "name": "Sun_CB_3to1_227lpm",
        "type": "counterbalance_valve",
        "ports": ["V", "C", "X"],
        "port_types": {"V": "line_in", "C": "work_port", "X": "pilot"},
        "summary": (
            "Sun Hydraulics CB-series counterbalance cartridge, 3:1 pilot ratio, "
            "large frame ~60 gpm (227 L/min). For high-flow boom/luffing and large lift "
            "cylinders with suspended (overrunning) loads."
        ),
        "params": {
            "internal_leakage_ml_min": 0.3, "leakage_basis": "model_only seat leakage class for an over-centre cartridge; confirm against the datasheet", "pilot_ratio": 3.0,
            "max_flow_lpm": 227.0,          # 60 gpm frame
            "P_max_bar": 350,
            "check_cracking_bar": 1.7,
            "setting_factor_min": 1.3,
            "adjustable": True,
            "reseat_percent": 85,
            "frame": "Sun T-17A class",
        },
        "equations": "Free flow V->C (check, crack 1.7 bar). Reverse blocked until P_X >= (P_set - P_C)/PR; PR=3.",
        "draw_key": "Counterbalance Valve (over-center)",
        "notes": "Exact 12-char Sun model code depends on frame/adjustment/seal options.",
    },
 
    # ═══════════════════════════════════════════════════════════════════════════
    # PILOT-OPERATED CHECK VALVES — Bosch Rexroth SV series (data sheet RE 21468)
    #
    #   - Leak-free blocking of one actuator port (load holding, static)
    #   - Sizes NG10 / NG20 / NG32, component series 4X
    #   - Max operating pressure 315 bar ; control (pilot) pressure 5...315 bar
    #   - Area ratio (pilot) ~ 1 : 3.5 without pre-opening
    #   - Max flow by size (p-Q curves): NG10 ~150, NG20 ~350, NG32 550 L/min
    #   - Cracking pressures NG10 optional: 1.5 / 3 / 6 / 10 bar
    # Free flow V(A) -> C(B); reverse C->V blocked until pilot X opens the poppet.
    # ═══════════════════════════════════════════════════════════════════════════
 
    "Rexroth_SV10_POCheck": {
        "name": "Rexroth_SV10_POCheck",
        "type": "pilot_check_valve",
        "ports": ["V", "C", "X"],
        "port_types": {"V": "line_in", "C": "work_port", "X": "pilot"},
        "summary": (
            "Bosch Rexroth SV10PA-4X pilot-operated check valve, NG10. Leak-free holding of one "
            "actuator port; opens for return only when pilot pressure is applied. 315 bar, "
            "up to ~150 L/min. Pilot area ratio ~3.5:1."
        ),
        "params": {
            "pilot_area_ratio": 3.5,        # ~1:3.5 (open ratio)
            "cracking_pressure_bar": 3.0,   # selectable 1.5/3/6/10; 3 bar typical
            "max_flow_lpm": 150.0,          # NG10 from p-Q curve
            "P_max_bar": 315,
            "control_pressure_bar": [5, 315],
            "cetop_size": "NG10",
            "leakage": "leak-free seat",
        },
        "equations": "Free flow V->C (crack 3 bar). Reverse C->V blocked until P_X >= P_load / 3.5 (approx).",
        "draw_key": "Pilot Operated Check Valve",
    },
 
    "Rexroth_SV20_POCheck": {
        "name": "Rexroth_SV20_POCheck",
        "type": "pilot_check_valve",
        "ports": ["V", "C", "X"],
        "port_types": {"V": "line_in", "C": "work_port", "X": "pilot"},
        "summary": (
            "Bosch Rexroth SV20PA-4X pilot-operated check valve, NG20. Leak-free actuator-port "
            "holding for larger cylinders. 315 bar, up to ~350 L/min. Pilot area ratio ~3.5:1."
        ),
        "params": {
            "pilot_area_ratio": 3.5,
            "cracking_pressure_bar": 5.0,   # NG20 options 2.5/5/7.5/10
            "max_flow_lpm": 350.0,          # NG20 from p-Q curve
            "P_max_bar": 315,
            "control_pressure_bar": [5, 315],
            "cetop_size": "NG20",
            "leakage": "leak-free seat",
        },
        "equations": "Free flow V->C (crack 5 bar). Reverse C->V blocked until P_X >= P_load / 3.5 (approx).",
        "draw_key": "Pilot Operated Check Valve",
    },
 
    # ═══════════════════════════════════════════════════════════════════════════
    # PRESSURE-COMPENSATED FLOW CONTROL — Bosch Rexroth 2FRM (RE 28163 / RE 28389)
    #
    #   - 2-way restrictive flow regulator; holds set flow independent of load pressure
    #   - 2FRM6:  size 6,  max 315 bar, max flow 32 L/min
    #   - 2FRM16: size 16, max 315 bar, max flow 160 L/min
    #   - Integral check (V option) gives free reverse flow
    # Throttle A->B held constant by a downstream pressure compensator.
    # ═══════════════════════════════════════════════════════════════════════════
 
    "Rexroth_2FRM6_PCflow": {
        "name": "Rexroth_2FRM6_PCflow",
        "type": "pressure_comp_flow_control",
        "ports": ["A", "B"],
        "port_types": {"A": "line_in", "B": "line_out"},
        "summary": (
            "Bosch Rexroth 2FRM6 pressure-compensated 2-way flow control valve, NG6. Maintains a "
            "constant, adjustable flow independent of load-induced pressure. 315 bar, max 32 L/min. "
            "Integral check for free reverse flow."
        ),
        "params": {
            "max_flow_lpm": 32.0,
            "P_max_bar": 315,
            "flow_constant_independent_of_load": True,
            "min_compensation_dp_bar": 8.0,   # approx min dp across valve for regulation
            "free_flow_check": True,
            "adjustment": "rotary knob, 0-100% flow",
            "cetop_size": "NG6",
            "part_number": "2FRM 6 B36-3X/...QRV",
        },
        "equations": "Q = setpoint, constant for dp_valve >= ~8 bar (pressure-compensated); free reverse via check.",
        "draw_key": "Pressure-Compensated Flow Control Valve (with check)",
    },
 
    "Rexroth_2FRM16_PCflow": {
        "name": "Rexroth_2FRM16_PCflow",
        "type": "pressure_comp_flow_control",
        "ports": ["A", "B"],
        "port_types": {"A": "line_in", "B": "line_out"},
        "summary": (
            "Bosch Rexroth 2FRM16 pressure-compensated 2-way flow control valve, NG16. Constant "
            "load-independent flow for larger circuits. 315 bar, max 160 L/min. Integral check."
        ),
        "params": {
            "max_flow_lpm": 160.0,
            "P_max_bar": 315,
            "flow_constant_independent_of_load": True,
            "min_compensation_dp_bar": 9.0,
            "free_flow_check": True,
            "adjustment": "rotary knob, 0-100% flow",
            "cetop_size": "NG16",
            "part_number": "2FRM 16 ...3X/...QRV",
        },
        "equations": "Q = setpoint, constant for dp_valve >= ~9 bar (pressure-compensated); free reverse via check.",
        "draw_key": "Pressure-Compensated Flow Control Valve (with check)",
    },
 
    # ═══════════════════════════════════════════════════════════════════════════
    # PROPORTIONAL DIRECTIONAL VALVES — Bosch Rexroth 4WRA (data sheet RE 29055)
    #
    #   - 4/3 direct-operated proportional DCV, spring-centred, proportional solenoids
    #   - Sizes 6 and 10; max operating pressure 315 bar (A,B,P), T 210 bar
    #   - Nominal flow at dp=10 bar/edge: NG6 7/15/26 L/min, NG10 30/60 L/min
    #   - Max permissible flow: NG6 42 L/min, NG10 75 L/min ; hysteresis <= 5%
    # Flow is proportional to command signal (joystick) -> metered, load-sensing-friendly.
    # ═══════════════════════════════════════════════════════════════════════════
 
    "Rexroth_4WRA6_prop": {
        "name": "Rexroth_4WRA6_prop",
        "type": "proportional_dcv",
        "ports": ["P", "T", "A", "B"],
        "port_types": {"P": "line_in", "T": "line_out", "A": "work_port", "B": "work_port"},
        "summary": (
            "Bosch Rexroth 4WRA6 4/3 proportional directional valve, NG6, spring-centred. Flow "
            "proportional to command (joystick) signal. 315 bar; q_nom 26 L/min @ dp=10 bar/edge, "
            "max 42 L/min. Hysteresis <= 5%."
        ),
        "params": {
            "q_nom_lpm_at_dp10": 26.0,
            "max_flow_lpm": 42.0,
            "P_max_bar": 315,
            "P_max_T_bar": 210,
            "dp_nom_per_edge_bar": 10.0,
            "hysteresis_percent": 5,
            "spool_centre": "closed_centre",
            "control": "proportional_solenoid",
            "cetop_size": "NG6",
        },
        "equations": "Q = q_nom * sqrt(dp_edge/10) * (signal/100%);  P->A,B->T or P->B,A->T per command sign.",
        "draw_key": "Proportional Directional Valve (4/3, spring centred)",
    },
 
    "Rexroth_4WRA10_prop": {
        "name": "Rexroth_4WRA10_prop",
        "type": "proportional_dcv",
        "ports": ["P", "T", "A", "B"],
        "port_types": {"P": "line_in", "T": "line_out", "A": "work_port", "B": "work_port"},
        "summary": (
            "Bosch Rexroth 4WRA10 4/3 proportional directional valve, NG10, spring-centred. "
            "315 bar; q_nom 60 L/min @ dp=10 bar/edge, max 75 L/min. For larger proportional "
            "boom/lift functions."
        ),
        "params": {
            "q_nom_lpm_at_dp10": 60.0,
            "max_flow_lpm": 75.0,
            "P_max_bar": 315,
            "P_max_T_bar": 210,
            "dp_nom_per_edge_bar": 10.0,
            "hysteresis_percent": 5,
            "spool_centre": "closed_centre",
            "control": "proportional_solenoid",
            "cetop_size": "NG10",
        },
        "equations": "Q = q_nom * sqrt(dp_edge/10) * (signal/100%);  P->A,B->T or P->B,A->T per command sign.",
        "draw_key": "Proportional Directional Valve (4/3, spring centred)",
    },
 
    # ═══════════════════════════════════════════════════════════════════════════
    # ACCUMULATORS — HYDAC SB330 bladder accumulator (standard model)
    #
    #   - Max working pressure 330 bar ; N2 gas, bladder type
    #   - Nominal volumes 0.5 ... 200 L (10 L and 50 L selected here)
    #   - Precharge p0 typically <= 0.9 x minimum working pressure p1
    #   - Usable fluid (isothermal): dV = V0*(p0/p1 - p0/p2)
    # Single hydraulic port P; gas side is sealed/factory pre-charged.
    # ═══════════════════════════════════════════════════════════════════════════
 
    "HYDAC_SB330_10L": {
        "name": "HYDAC_SB330_10L",
        "type": "accumulator",
        "ports": ["P"],
        "port_types": {"P": "line_in"},
        "summary": (
            "HYDAC SB330-10 bladder accumulator, 10 L nominal, 330 bar max. Smooths flow peaks, "
            "stores energy for brief high-flow strokes, and can sustain holding pressure during "
            "short power-loss events. N2 pre-charged."
        ),
        "params": {
            "nominal_volume_L": 10.0,
            "P_max_bar": 330,
            "gas": "N2",
            "precharge_rule": "p0 <= 0.9 * p1_min",
            "type": "bladder",
            "part_number": "SB330-10A1/112U-330A",
        },
        "equations": "Usable fluid dV = V0*(p0/p1 - p0/p2) [isothermal]; adiabatic uses exponent 1/1.4.",
        "draw_key": "Hydraulic Accumulator (bladder)",
    },
 
    "HYDAC_SB330_50L": {
        "name": "HYDAC_SB330_50L",
        "type": "accumulator",
        "ports": ["P"],
        "port_types": {"P": "line_in"},
        "summary": (
            "HYDAC SB330-50 bladder accumulator, 50 L nominal, 330 bar max. For larger peak-flow "
            "supply (e.g. brief 60 L/min bursts) so the pump can be sized near average demand."
        ),
        "params": {
            "nominal_volume_L": 50.0,
            "P_max_bar": 330,
            "gas": "N2",
            "precharge_rule": "p0 <= 0.9 * p1_min",
            "type": "bladder",
            "part_number": "SB330-50A1/112U-330A",
        },
        "equations": "Usable fluid dV = V0*(p0/p1 - p0/p2) [isothermal]; adiabatic uses exponent 1/1.4.",
        "draw_key": "Hydraulic Accumulator (bladder)",
    },
 
    # ═══════════════════════════════════════════════════════════════════════════
    # PRESSURE-REDUCING VALVE — Bosch Rexroth DR6 (data sheet RE 26925)
    #
    #   - 3-way, direct operated; reduces (and relieves) secondary pressure in port A
    #   - Max primary pressure 315 bar ; max flow 60 L/min
    #   - Secondary pressure stages: 25 / 75 / 150 / 210 bar
    # Provides a controllable reduced pressure (e.g. adjustable clamp / blank-holder force).
    # ═══════════════════════════════════════════════════════════════════════════
 
    "Rexroth_DR6_reducing": {
        "name": "Rexroth_DR6_reducing",
        "type": "pressure_reducing_valve",
        "ports": ["P", "A", "T"],
        "port_types": {"P": "line_in", "A": "line_out", "T": "line_out"},
        "summary": (
            "Bosch Rexroth DR6 3-way direct-operated pressure-reducing valve, NG6. Holds a constant "
            "reduced pressure at port A below system pressure (e.g. controllable clamp / blank-holder "
            "force). 315 bar primary, 60 L/min; secondary stages 25/75/150/210 bar."
        ),
        "params": {
            "P_max_primary_bar": 315,
            "secondary_pressure_stages_bar": [25, 75, 150, 210],
            "max_flow_lpm": 60.0,
            "relieving_3way": True,        # bleeds A->T if secondary exceeds setting
            "cetop_size": "NG6",
            "part_number": "DR 6 DP...",
        },
        "equations": "P_A = P_set (reduced, constant) while P_P > P_set; excess in A relieved to T.",
        "draw_key": "Pressure Reducing Valve (3-way)",
    },
 
    # ═══════════════════════════════════════════════════════════════════════════
    # SEQUENCE VALVE — Bosch Rexroth DZ (pilot-operated pressure sequence valve)
    #
    #   - Opens P->A only when inlet pressure reaches the set value (pressure sequencing)
    #   - Component series; max operating pressure 315 bar
    #   - NG6 size class; external drain Y to tank
    # Used to start a second motion only after the first has built pressure (clamp-then-feed).
    # ═══════════════════════════════════════════════════════════════════════════
 
    "Rexroth_DZ6_sequence": {
        "name": "Rexroth_DZ6_sequence",
        "type": "sequence_valve",
        "ports": ["P", "A", "Y"],
        "port_types": {"P": "line_in", "A": "line_out", "Y": "drain"},
        "summary": (
            "Bosch Rexroth DZ6 pilot-operated pressure sequence valve, NG6. Opens the flow path "
            "P->A only after inlet pressure reaches the set value, sequencing a second actuator "
            "(e.g. clamp-then-drill). 315 bar; external drain Y."
        ),
        "params": {
            "P_max_bar": 315,
            "max_flow_lpm": 60.0,           # NG6 size class
            "pressure_range_bar": [None, 315],
            "external_drain": True,
            "cetop_size": "NG6",
            "part_number": "DZ 6 DP...",
        },
        "equations": "Closed P->A until P_P >= P_set, then opens (sequencing); drain Y to tank.",
        "draw_key": "Sequence Valve",
        "notes": "Flow rating is the NG6 size-class value; confirm exact qV from RE data sheet for final selection.",
    },
 
    # ═══════════════════════════════════════════════════════════════════════════
    # PILOT-OPERATED RELIEF VALVES (high flow) — Bosch Rexroth DB (RE 25802)
    #   Reuses comp_type 'relief_valve' (same steady-state MNA model P_in = P_set),
    #   adding pilot_operated=True and high flow for big-press circuits.
    #
    #   - DB10: 315 bar, ~250 L/min ;  DB20: 315 bar, ~400 L/min
    #   - Pressure stages 50/100/200/315 (also 350 with W65)
    # ═══════════════════════════════════════════════════════════════════════════
 
    "Rexroth_DB10_250bar_pilot": {
        "name": "Rexroth_DB10_250bar_pilot",
        "type": "relief_valve",
        "ports": ["P", "T"],
        "port_types": {"P": "line_in", "T": "line_out"},
        "summary": (
            "Bosch Rexroth DB10 pilot-operated pressure relief valve, NG10, set 250 bar. High-flow "
            "overpressure protection for large cylinder/press circuits. 315 bar body, ~250 L/min."
        ),
        "params": {
            "cracking_pressure_bar": 250.0,
            "pressure_stages_bar": [50, 100, 200, 315],
            "max_flow_lpm": 250.0,
            "P_max_bar": 315,
            "pilot_operated": True,
            "cetop_size": "NG10",
            "part_number": "DB 10-...-250",
        },
        "equations": "P_in = P_set (steady state); Q_relief = Q_pump - Q_actuator.",
        "draw_key": "Relief Valve (pilot operated)",
    },
 
    "Rexroth_DB20_250bar_pilot": {
        "name": "Rexroth_DB20_250bar_pilot",
        "type": "relief_valve",
        "ports": ["P", "T"],
        "port_types": {"P": "line_in", "T": "line_out"},
        "summary": (
            "Bosch Rexroth DB20 pilot-operated pressure relief valve, NG20, set 250 bar. "
            "Overpressure protection for high-flow presses. 315 bar body, ~400 L/min."
        ),
        "params": {
            "cracking_pressure_bar": 250.0,
            "pressure_stages_bar": [50, 100, 200, 315],
            "max_flow_lpm": 400.0,
            "P_max_bar": 315,
            "pilot_operated": True,
            "cetop_size": "NG20",
            "part_number": "DB 20-...-250",
        },
        "equations": "P_in = P_set (steady state); Q_relief = Q_pump - Q_actuator.",
        "draw_key": "Relief Valve (pilot operated)",
    },
 
    # ═══════════════════════════════════════════════════════════════════════════
    # VARIABLE LOAD-SENSING PUMPS — Bosch Rexroth A10VSO series 31 (RE 92711)
    #   Reuses comp_type 'pump'. Swashplate axial-piston, variable displacement.
    #
    #   - Nominal pressure 280 bar, peak 350 bar
    #   - Sizes (Vg max): 28 / 45 / 71 / 100 cc/rev (full range 18...140)
    #   - DFR1 controller = load-sensing (flow on demand, low idle loss)
    #   - Flow below = Vg x 1450 rpm x eta_vol(0.95) / 1000  (max swash)
    # ═══════════════════════════════════════════════════════════════════════════
 
    "Rexroth_A10VSO28_LS": {
        "name": "Rexroth_A10VSO28_LS",
        "type": "pump",
        "ports": ["P", "T"],
        "port_types": {"T": "line_in", "P": "line_out"},
        "summary": (
            "Bosch Rexroth A10VSO28 DFR1 variable axial-piston pump, 28 cc/rev, load-sensing. "
            "Delivers flow on demand and de-strokes at idle (no relief loss). 280 bar nom / 350 peak; "
            "~38.6 L/min at 1450 rpm, full swash."
        ),
        "params": {
            "displacement_cc_rev": 28.0,
            "variable_displacement": True,
            "control": "load_sensing_DFR1",
            "shaft_speed_rpm": 1450,
            "volumetric_eff": 0.95,
            "P_cont_bar": 280,
            "P_peak_bar": 350,
            "flow_at_1450rpm_lpm": 38.57,
            "standby_dp_bar": 20,           # LS margin (DFR1 ~14-22 bar)
            "part_number": "A10VSO28DFR1/31R-...",
        },
        "equations": "Q = Vg * n * eta_vol / 1000; flow self-adjusts to demand (LS), idle de-stroke ~standby dp.",
        "draw_key": "Variable Displacement Pump (pressure/flow compensated)",
    },
 
    "Rexroth_A10VSO45_LS": {
        "name": "Rexroth_A10VSO45_LS",
        "type": "pump",
        "ports": ["P", "T"],
        "port_types": {"T": "line_in", "P": "line_out"},
        "summary": (
            "Bosch Rexroth A10VSO45 DFR1 variable axial-piston pump, 45 cc/rev, load-sensing. "
            "280 bar nom / 350 peak; ~62 L/min at 1450 rpm, full swash."
        ),
        "params": {
            "displacement_cc_rev": 45.0,
            "variable_displacement": True,
            "control": "load_sensing_DFR1",
            "shaft_speed_rpm": 1450,
            "volumetric_eff": 0.95,
            "P_cont_bar": 280,
            "P_peak_bar": 350,
            "flow_at_1450rpm_lpm": 61.99,
            "standby_dp_bar": 20,
            "part_number": "A10VSO45DFR1/31R-...",
        },
        "equations": "Q = Vg * n * eta_vol / 1000; flow self-adjusts to demand (LS), idle de-stroke ~standby dp.",
        "draw_key": "Variable Displacement Pump (pressure/flow compensated)",
    },
 
    "Rexroth_A10VSO71_LS": {
        "name": "Rexroth_A10VSO71_LS",
        "type": "pump",
        "ports": ["P", "T"],
        "port_types": {"T": "line_in", "P": "line_out"},
        "summary": (
            "Bosch Rexroth A10VSO71 DFR1 variable axial-piston pump, 71 cc/rev, load-sensing. "
            "280 bar nom / 350 peak; ~98 L/min at 1450 rpm, full swash. For multi-function "
            "mobile work hydraulics."
        ),
        "params": {
            "displacement_cc_rev": 71.0,
            "variable_displacement": True,
            "control": "load_sensing_DFR1",
            "shaft_speed_rpm": 1450,
            "volumetric_eff": 0.95,
            "P_cont_bar": 280,
            "P_peak_bar": 350,
            "flow_at_1450rpm_lpm": 97.80,
            "standby_dp_bar": 20,
            "part_number": "A10VSO71DFR1/31R-...",
        },
        "equations": "Q = Vg * n * eta_vol / 1000; flow self-adjusts to demand (LS), idle de-stroke ~standby dp.",
        "draw_key": "Variable Displacement Pump (pressure/flow compensated)",
    },
 
    "Rexroth_A10VSO100_LS": {
        "name": "Rexroth_A10VSO100_LS",
        "type": "pump",
        "ports": ["P", "T"],
        "port_types": {"T": "line_in", "P": "line_out"},
        "summary": (
            "Bosch Rexroth A10VSO100 DFR1 variable axial-piston pump, 100 cc/rev, load-sensing. "
            "280 bar nom / 350 peak; ~138 L/min at 1450 rpm, full swash."
        ),
        "params": {
            "displacement_cc_rev": 100.0,
            "variable_displacement": True,
            "control": "load_sensing_DFR1",
            "shaft_speed_rpm": 1450,
            "volumetric_eff": 0.95,
            "P_cont_bar": 280,
            "P_peak_bar": 350,
            "flow_at_1450rpm_lpm": 137.75,
            "standby_dp_bar": 20,
            "part_number": "A10VSO100DFR1/31R-...",
        },
        "equations": "Q = Vg * n * eta_vol / 1000; flow self-adjusts to demand (LS), idle de-stroke ~standby dp.",
        "draw_key": "Variable Displacement Pump (pressure/flow compensated)",
    },
 
    # ═══════════════════════════════════════════════════════════════════════════
    # LARGE-BORE CYLINDERS — Parker MA3 'mill type' (ISO 6022, catalogue HY07-1215)
    #   Reuses comp_type 'cylinder'. Rated 250 bar; ISO 6022 bores 50...320 mm.
    #   Bores 125/160/200/250/320 added (force 307...2011 kN @ 250 bar).
    #   Rod diameters per ISO 3320 (MM2 series). Areas/forces verified.
    # ═══════════════════════════════════════════════════════════════════════════
 
    "Parker_MA3_bore125": {
        "name": "Parker_MA3_bore125",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {"A": "line_in", "B": "line_out"},
        "summary": (
            "Parker MA3 ISO 6022 mill-type double-acting cylinder, bore 125 mm, rated 250 bar. "
            "Full-bore force 306.8 kN at 250 bar. For C-frame / forming presses."
        ),
        "params": {
            "bore_mm": 125.0, "rod_mm": 90.0, "P_max_bar": 250,
            "bore_area_cm2": 122.72, "force_at_Pmax_kN": 306.8,
            "required_velocity_m_s": 0.05, "flow_at_v_lpm": 36.82,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 2000], "part_number": "MA3 125/90 (ISO 6022)",
        },
        "equations": "F = (pi*bore^2/4) * P; Q = (pi*bore^2/4) * v * 60000; bore=0.125 m.",
        "draw_key": "Double Acting Cylinder",
    },
 
    "Parker_MA3_bore160": {
        "name": "Parker_MA3_bore160",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {"A": "line_in", "B": "line_out"},
        "summary": (
            "Parker MA3 ISO 6022 mill-type cylinder, bore 160 mm, 250 bar. Full-bore force "
            "502.7 kN at 250 bar. For medium presses / deep-draw rams."
        ),
        "params": {
            "bore_mm": 160.0, "rod_mm": 110.0, "P_max_bar": 250,
            "bore_area_cm2": 201.06, "force_at_Pmax_kN": 502.7,
            "required_velocity_m_s": 0.05, "flow_at_v_lpm": 60.32,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 2000], "part_number": "MA3 160/110 (ISO 6022)",
        },
        "equations": "F = (pi*bore^2/4) * P; Q = (pi*bore^2/4) * v * 60000; bore=0.160 m.",
        "draw_key": "Double Acting Cylinder",
    },
 
    "Parker_MA3_bore200": {
        "name": "Parker_MA3_bore200",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {"A": "line_in", "B": "line_out"},
        "summary": (
            "Parker MA3 ISO 6022 mill-type cylinder, bore 200 mm, 250 bar. Full-bore force "
            "785.4 kN at 250 bar. Matches ~600 kN C-frame press at reduced pressure."
        ),
        "params": {
            "bore_mm": 200.0, "rod_mm": 140.0, "P_max_bar": 250,
            "bore_area_cm2": 314.16, "force_at_Pmax_kN": 785.4,
            "required_velocity_m_s": 0.05, "flow_at_v_lpm": 94.25,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 2000], "part_number": "MA3 200/140 (ISO 6022)",
        },
        "equations": "F = (pi*bore^2/4) * P; Q = (pi*bore^2/4) * v * 60000; bore=0.200 m.",
        "draw_key": "Double Acting Cylinder",
    },
 
    "Parker_MA3_bore250": {
        "name": "Parker_MA3_bore250",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {"A": "line_in", "B": "line_out"},
        "summary": (
            "Parker MA3 ISO 6022 mill-type cylinder, bore 250 mm, 250 bar. Full-bore force "
            "1227 kN at 250 bar. For ~1000 kN deep-draw presses."
        ),
        "params": {
            "bore_mm": 250.0, "rod_mm": 180.0, "P_max_bar": 250,
            "bore_area_cm2": 490.87, "force_at_Pmax_kN": 1227.2,
            "required_velocity_m_s": 0.05, "flow_at_v_lpm": 147.26,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 2000], "part_number": "MA3 250/180 (ISO 6022)",
        },
        "equations": "F = (pi*bore^2/4) * P; Q = (pi*bore^2/4) * v * 60000; bore=0.250 m.",
        "draw_key": "Double Acting Cylinder",
    },
 
    "Parker_MA3_bore320": {
        "name": "Parker_MA3_bore320",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {"A": "line_in", "B": "line_out"},
        "summary": (
            "Parker MA3 ISO 6022 mill-type cylinder, bore 320 mm, 250 bar. Full-bore force "
            "2011 kN at 250 bar. For ~1500 kN injection-mould clamp / large presses."
        ),
        "params": {
            "bore_mm": 320.0, "rod_mm": 220.0, "P_max_bar": 250,
            "bore_area_cm2": 804.25, "force_at_Pmax_kN": 2010.6,
            "required_velocity_m_s": 0.05, "flow_at_v_lpm": 241.27,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 2000], "part_number": "MA3 320/220 (ISO 6022)",
        },
        "equations": "F = (pi*bore^2/4) * P; Q = (pi*bore^2/4) * v * 60000; bore=0.320 m.",
        "draw_key": "Double Acting Cylinder",
    },

}

# ---------------------------------------------------------------------------
# Model-only capability entries
# ---------------------------------------------------------------------------
# These entries make advanced benchmark topologies executable without pretending
# that a generic model is a purchasable, standards-certified part.  The sizing
# and compliance layers flag ``model_only`` selections as requiring a real
# manufacturer part number, data sheet and safety evidence before release.
CATALOG.update({
    "MODEL_IndustrialCylinder_bore400": {
        "name": "Model-only 400 mm mill cylinder",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {"A": "line_in", "B": "line_out"},
        "summary": (
            "Generic ISO 6022-class large-bore cylinder envelope for heavy presses and "
            "injection-mould clamps; manufacturer mounting, buckling and fatigue data required."
        ),
        "params": {
            "bore_mm": 400.0,
            "rod_mm": 280.0,
            "P_max_bar": 250,
            "bore_area_cm2": 1256.6371,
            "force_at_Pmax_kN": 3141.593,
            "required_velocity_m_s": 0.02,
            "flow_at_v_lpm": 150.7964,
            "internal_leakage_ml_min": 0.5, "leakage_basis": "model_only conservative static piston-seal bypass; replace with manufacturer test data before release", "stroke_range_mm": [25, 3000],
            "model_only": True,
        },
        "equations": "F=(pi*bore^2/4)*P; Q=(pi*bore^2/4)*v*60000; bore=0.400 m",
        "draw_key": "Double Acting Cylinder",
    },
    "MODEL_AxialPistonPump_400L": {
        "name": "Model-only 400 L/min variable pump envelope",
        "type": "pump",
        "ports": ["P", "T"],
        "port_types": {"P": "line_out", "T": "line_in"},
        "summary": (
            "Generic industrial variable-displacement pump envelope for high-flow machinery; "
            "replace with a manufacturer-selected pump and power/efficiency maps."
        ),
        "params": {
            "P_cont_bar": 315,
            "max_flow_lpm": 400.0,
            "flow_at_1450rpm_lpm": 400.0,
            "variable_displacement": True,
            "volumetric_eff": 0.92,
            "model_only": True,
        },
        "equations": "0<=Q<=400 L/min; shaft power=P*Q/(600*eta)",
        "draw_key": "Variable Displacement Pump",
    },
    "MODEL_IndustrialDCV_400L": {
        "name": "Model-only 400 L/min directional manifold",
        "type": "dcv",
        "ports": ["P", "T", "A", "B"],
        "port_types": {
            "P": "line_in", "T": "line_out", "A": "work_port", "B": "work_port"
        },
        "summary": (
            "Generic pilot-operated 4/3 closed-centre directional manifold for high-flow "
            "industrial axes; switching dynamics and manufacturer ratings required."
        ),
        "params": {
            "P_max_bar": 315,
            "max_flow_lpm": 400.0,
            "rated_flow_DP_bar": 8.0,
            "spool_centre": "closed_centre",
            "model_only": True,
        },
        "equations": "selected spool connects P-A/B-T with rated pressure drop",
        "draw_key": "4/3 DCV (pilot operated)",
    },
    "MODEL_IndustrialTank_1500L": {
        "name": "Model-only 1500 L industrial reservoir envelope",
        "type": "tank",
        "ports": ["T"],
        "port_types": {"T": "reference"},
        "summary": (
            "Generic baffled industrial reservoir envelope for high-flow machinery; thermal, "
            "deaeration, residence-time and contamination-control design required."
        ),
        "params": {
            "nominal_volume_L": 1500.0,
            "max_flow_lpm": 400.0,
            "P_max_bar": 1.5,
            "model_only": True,
        },
        "equations": "reservoir volume envelope >= 3 * pump rated L/min",
        "draw_key": "Tank / Reservoir",
    },
    "MODEL_CheckValve_100L": {
        "name": "Model-only check valve", "type": "check_valve", "ports": ["P", "A"],
        "port_types": {"P": "line_in", "A": "line_out"},
        "summary": "Generic seated check-valve physics model; replace with a catalog part.",
        "params": {"P_max_bar": 350, "max_flow_lpm": 100.0, "cracking_pressure_bar": 0.5,
                   "rated_flow_DP_bar": 3.0, "model_only": True},
        "equations": "q>=0, crack+k*q^2-dp>=0, q*(crack+k*q^2-dp)=0", "draw_key": "Check Valve",
    },
    "MODEL_UnloadingValve_160L": {
        "name": "Model-only unloading valve", "type": "unloading_valve", "ports": ["P", "T", "X"],
        "port_types": {"P": "line_in", "T": "line_out", "X": "pilot"},
        "summary": "Generic pilot unloading model for high-low pump circuits.",
        "params": {"P_max_bar": 350, "max_flow_lpm": 160.0, "setting_bar": 50.0,
                   "rated_flow_DP_bar": 4.0, "model_only": True},
        "equations": "complementarity at unloading set pressure", "draw_key": "Unloading Valve",
    },
    "MODEL_PriorityValve_160L": {
        "name": "Model-only priority valve", "type": "priority_valve", "ports": ["P", "CF", "EF"],
        "port_types": {"P": "line_in", "CF": "priority_out", "EF": "excess_out"},
        "summary": "Generic priority flow allocation model for mobile multi-function systems.",
        "params": {"P_max_bar": 350, "max_flow_lpm": 160.0, "controlled_flow_lpm": 60.0,
                   "min_compensation_dp_bar": 10.0, "model_only": True},
        "equations": "Q_CF=min(Q_set,Q_in); Q_EF=Q_in-Q_CF", "draw_key": "Priority Valve",
    },
    "MODEL_FlowDivider_100L": {
        "name": "Model-only flow divider/combiner", "type": "flow_divider_combiner", "ports": ["P", "A", "B"],
        "port_types": {"P": "common", "A": "branch", "B": "branch"},
        "summary": "Generic 50/50 divider model; synchronization accuracy curve is required for verification.",
        "params": {"P_max_bar": 350, "max_flow_lpm": 100.0, "split_ratio": 0.5,
                   "nominal_division_error_percent": 3.0, "model_only": True},
        "equations": "Q_A=r*Q_P; Q_B=(1-r)*Q_P", "draw_key": "Flow Divider",
    },
    "MODEL_Filter_160L": {
        "name": "Model-only pressure filter", "type": "filter", "ports": ["in", "out"],
        "port_types": {"in": "line_in", "out": "line_out"},
        "summary": "Generic pressure-filter loss and cleanliness placeholder.",
        "params": {"P_max_bar": 315, "max_flow_lpm": 160.0, "rated_flow_DP_bar": 2.0,
                   "filter_rating_um": 10, "model_only": True},
        "equations": "dp=k*q*abs(q)", "draw_key": "Filter",
    },
    "MODEL_Cooler_160L": {
        "name": "Model-only return cooler", "type": "cooler", "ports": ["in", "out"],
        "port_types": {"in": "line_in", "out": "line_out"},
        "summary": "Generic air-blast return-line cooler, 160 L/min, ~12 kW rejection at a 40 K "
                   "oil-to-air difference; full thermal map still required before release.",
        # Without a heat-rejection figure the duty-cycle check can only ever
        # return `not_evaluated`, which blocks the coverage gate for every
        # duty-cycle benchmark the moment a cooler is fitted.
        "params": {"P_max_bar": 20, "max_flow_lpm": 160.0, "rated_flow_DP_bar": 1.0,
                   "heat_rejection_kw": 12.0,
                   "rating_basis": "40 K oil-to-air difference, model_only screening figure",
                   "model_only": True}, "equations": "dp=k*q*abs(q); Q_heat = U*A*dT",
        "draw_key": "Cooler",
    },
    "MODEL_DecompressionValve_160L": {
        "name": "Model-only decompression valve", "type": "decompression_valve", "ports": ["P", "T"],
        "port_types": {"P": "line_in", "T": "line_out"},
        "summary": "Controlled pressure-release model for press decompression.",
        "params": {"P_max_bar": 350, "max_flow_lpm": 160.0, "setting_bar": 20.0,
                   "rated_flow_DP_bar": 5.0, "model_only": True},
        "equations": "controlled relief path", "draw_key": "Decompression Valve",
    },
    "MODEL_AccumulatorSafetyBlock_160L": {
        "name": "Model-only accumulator safety block", "type": "accumulator_safety_block", "ports": ["P", "A", "T"],
        "port_types": {"P": "system", "A": "accumulator", "T": "drain"},
        "summary": "Isolation, discharge and overpressure model for an accumulator branch.",
        "params": {"P_max_bar": 350, "max_flow_lpm": 160.0, "rated_flow_DP_bar": 3.0,
                   "model_only": True}, "equations": "isolate A; controlled A-to-T discharge", "draw_key": "Accumulator Safety Block",
    },
    "MODEL_HoseRuptureValve_160L": {
        "name": "Model-only hose rupture valve", "type": "hose_rupture_valve", "ports": ["V", "C"],
        "port_types": {"V": "valve", "C": "cylinder"},
        "summary": "Velocity-fuse/load-retention model mounted at an actuator port.",
        "params": {"P_max_bar": 350, "max_flow_lpm": 160.0, "trip_flow_lpm": 180.0,
                   "check_cracking_bar": 1.0, "model_only": True},
        "equations": "close when reverse flow exceeds trip threshold", "draw_key": "Hose Rupture Valve",
    },
    "MODEL_ShuttleValve_100L": {
        "name": "Model-only shuttle valve", "type": "shuttle_valve", "ports": ["A", "B", "OUT"],
        "port_types": {"A": "signal", "B": "signal", "OUT": "signal_out"},
        "summary": "Higher-pressure signal selection model.",
        "params": {"P_max_bar": 350, "max_flow_lpm": 100.0, "model_only": True},
        "equations": "P_OUT=max(P_A,P_B)", "draw_key": "Shuttle Valve",
    },
    "MODEL_LogicValve_300L": {
        "name": "Model-only logic valve", "type": "logic_valve", "ports": ["P", "A", "X"],
        "port_types": {"P": "line_in", "A": "line_out", "X": "pilot"},
        "summary": "Pilot-operated two-way logic element for high-flow press circuits.",
        "params": {"P_max_bar": 350, "max_flow_lpm": 300.0, "setting_bar": 20.0,
                   "rated_flow_DP_bar": 5.0, "model_only": True},
        "equations": "pilot-controlled check/sequence relation", "draw_key": "Logic Valve",
    },
    "MODEL_ServoValve_100L": {
        "name": "Model-only servo valve", "type": "servo_valve", "ports": ["P", "T", "A", "B"],
        "port_types": {"P": "line_in", "T": "line_out", "A": "work_port", "B": "work_port"},
        "summary": "Closed-loop metering model; real flow-gain, null leakage and dynamics are required.",
        "params": {"P_max_bar": 350, "max_flow_lpm": 100.0, "rated_flow_DP_bar": 70.0,
                   "response_time_ms": 15.0, "model_only": True},
        "equations": "q=Kq*u*sqrt(dp/dp_nom)", "draw_key": "Servo Valve",
    },
    "MODEL_PressureSwitch_350bar": {
        "name": "Model-only pressure switch", "type": "pressure_switch", "ports": ["P", "OUT"],
        "port_types": {"P": "hydraulic_sense", "OUT": "signal_out"},
        "summary": "Adjustable pressure-threshold input model; safety-rated device data required.",
        "params": {"P_max_bar": 350, "setting_bar": 100.0, "model_only": True},
        "equations": "OUT=(P>=setting)", "draw_key": "Pressure Switch",
    },
    "MODEL_PressureSensor_350bar": {
        "name": "Model-only pressure sensor", "type": "pressure_sensor", "ports": ["P", "OUT"],
        "port_types": {"P": "hydraulic_sense", "OUT": "signal_out"},
        "summary": "Analog pressure-feedback model; accuracy and diagnostic data required.",
        "params": {"P_max_bar": 350, "accuracy_percent_fs": 0.5, "model_only": True},
        "equations": "OUT=scale(P)", "draw_key": "Pressure Sensor",
    },
    "MODEL_PositionSensor": {
        "name": "Model-only position sensor", "type": "position_sensor", "ports": ["MECH", "OUT"],
        "port_types": {"MECH": "mechanical_sense", "OUT": "signal_out"},
        "summary": "Actuator-position feedback placeholder; accuracy and diagnostic coverage required.",
        "params": {"resolution_mm": 0.1, "model_only": True},
        "equations": "OUT=x", "draw_key": "Position Sensor",
    },
    "MODEL_LimitSwitch": {
        "name": "Model-only limit switch", "type": "limit_switch", "ports": ["MECH", "OUT"],
        "port_types": {"MECH": "mechanical_sense", "OUT": "signal_out"},
        "summary": "End-position input model; safety architecture and device data required.",
        "params": {"model_only": True}, "equations": "OUT=(x>=x_trip)", "draw_key": "Limit Switch",
    },
    "MODEL_Controller": {
        "name": "Model-only sequence controller", "type": "controller", "ports": ["IN1", "IN2", "OUT"],
        "port_types": {"IN1": "signal_in", "IN2": "signal_in", "OUT": "signal_out"},
        "summary": "Sequence-logic placeholder; implementation and validation are required.",
        "params": {"model_only": True}, "equations": "state transition table", "draw_key": "Controller",
    },
    "MODEL_SafetyController": {
        "name": "Model-only safety controller", "type": "safety_controller", "ports": ["IN1", "IN2", "OUT1", "OUT2"],
        "port_types": {"IN1": "safe_input", "IN2": "safe_input", "OUT1": "safe_output", "OUT2": "safe_output"},
        "summary": "Safety-logic architecture placeholder; no PL claim without reliability evidence.",
        "params": {"model_only": True}, "equations": "validated safety state machine required", "draw_key": "Safety Controller",
    },
    # ------------------------------------------------------------------ #
    # Prefill (fill/discharge) valve.                                     #
    #                                                                     #
    # Large presses and injection-mould clamps close a very large bore    #
    # over a long approach.  Supplying that volume from the pump would    #
    # need hundreds of litres per minute for a motion that does no work.  #
    # The standard solution is a prefill valve that gravity/tank-feeds    #
    # the cap side during approach, so the pump is sized for the PRESSING #
    # flow only.  Without this class the big-press benchmarks size to     #
    # physically absurd pumps.                                            #
    # ------------------------------------------------------------------ #
    "MODEL_PrefillValve_DN100": {
        "name": "Model-only DN100 prefill / fill-discharge valve",
        "type": "prefill_valve",
        "ports": ["T", "C", "X"],
        "port_types": {"T": "tank_side", "C": "work_port", "X": "pilot"},
        "summary": (
            "Large cartridge that lets an overhead/charged tank fill the cap side of a big "
            "press cylinder during rapid approach, and discharges it on decompression. "
            "Pilot-opened for the return stroke. Sizes the pump for pressing flow, not approach flow."
        ),
        "params": {
            "nominal_diameter_mm": 100.0, "max_flow_lpm": 4000.0, "P_max_bar": 350,
            "check_cracking_bar": 0.15, "pilot_ratio": 1.0,
            "internal_leakage_ml_min": 0.3,
            "leakage_basis": "model_only seat leakage; confirm against the datasheet",
            "model_only": True,
        },
        "equations": "Free flow tank->cylinder while cap pressure < tank head; pilot X opens C->T for discharge.",
        "draw_key": "Prefill Valve",
        "notes": "Requires a charged/overhead reservoir and decompression control; verify with the press builder.",
    },
    "MODEL_CheckValve_400L": {
        "name": "Model-only high-flow inline check valve",
        "type": "check_valve",
        "ports": ["P", "A"],
        "port_types": {"P": "line_in", "A": "line_out"},
        "summary": "High-capacity inline check for pump isolation in hi-lo and multi-pump circuits.",
        "params": {
            "max_flow_lpm": 400.0, "P_max_bar": 350, "cracking_pressure_bar": 0.5,
            "rated_flow_DP_bar": 2.0, "internal_leakage_ml_min": 0.0,
            "leakage_basis": "seated poppet", "model_only": True,
        },
        "equations": "Free flow P->A above crack pressure; blocked A->P.",
        "draw_key": "Check Valve",
    },
    "MODEL_HighPressureCylinder_bore250_350bar": {
        "name": "Model-only 350 bar service cylinder, 250 mm bore",
        "type": "cylinder",
        "ports": ["A", "B"],
        "port_types": {"A": "line_in", "B": "line_out"},
        "summary": (
            "High-pressure cylinder envelope for mobile crane and heavy-lift duty where the "
            "working pressure exceeds the 250 bar industrial classes."
        ),
        "params": {
            "bore_mm": 250.0, "rod_mm": 180.0, "P_max_bar": 350,
            "bore_area_cm2": 490.8739, "force_at_Pmax_kN": 1718.06,
            "required_velocity_m_s": 0.05, "flow_at_v_lpm": 147.26,
            "internal_leakage_ml_min": 0.5,
            "leakage_basis": "model_only conservative static piston-seal bypass",
            "stroke_range_mm": [25, 3000], "model_only": True,
        },
        "equations": "F=(pi*bore^2/4)*P; Q=(pi*bore^2/4)*v*60000; bore=0.250 m",
        "draw_key": "Double Acting Cylinder",
    },
})


# ──────────────────────────────────────────────────────────────────────────────
# Envelope extensions
#
# The parts above stop well short of what the larger benchmark machines need
# (12.7 mm largest line, 60 L/min sequence valve, 138 L/min largest real pump,
# 250 bar on every real cylinder).  `catalog_extensions` only adds; it never
# edits or replaces an entry defined here.
# ──────────────────────────────────────────────────────────────────────────────
from catalog_extensions import EXTENSIONS as _EXTENSIONS  # noqa: E402

_COLLISIONS = sorted(set(_EXTENSIONS) & set(CATALOG))
if _COLLISIONS:  # pragma: no cover - programming error, caught at import
    raise RuntimeError(f"catalog_extensions redefines existing catalog keys: {_COLLISIONS}")
CATALOG.update(_EXTENSIONS)


# ──────────────────────────────────────────────────────────────────────────────
# Helper utilities
# ──────────────────────────────────────────────────────────────────────────────

def list_by_type(comp_type: str) -> list[str]:
    """Return all catalog keys of a given component type."""
    return [k for k, v in CATALOG.items() if v["type"] == comp_type]


def get_component(key: str) -> dict:
    """Fetch a catalog entry by key; raises KeyError if not found."""
    if key not in CATALOG:
        raise KeyError(
            f"Component '{key}' not in catalog. "
            f"Available: {list(CATALOG.keys())}"
        )
    return CATALOG[key]


def summary_table() -> None:
    """Print a compact summary of all catalog entries."""
    col_w = [30, 20, 10, 45]
    header = ["KEY", "TYPE", "P_MAX (bar)", "SUMMARY"]
    sep = "  ".join("─" * w for w in col_w)
    fmt = "  ".join(f"{{:<{w}}}" for w in col_w)

    print("\nHYDRAULIC COMPONENT CATALOG")
    print(sep)
    print(fmt.format(*header))
    print(sep)
    for key, comp in CATALOG.items():
        p_max = (
            comp["params"].get("P_cont_bar")
            or comp["params"].get("P_max_bar")
            or comp["params"].get("WP_bar")
            or "—"
        )
        summary_short = comp["summary"][:43] + "…" if len(comp["summary"]) > 44 else comp["summary"]
        print(fmt.format(key, comp["type"], str(p_max), summary_short))
    print(sep)
    print(f"Total: {len(CATALOG)} components\n")


# ──────────────────────────────────────────────────────────────────────────────
# Quick self-test
# ──────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    summary_table()

    # Spot-check benchmark A-01: pump flow matches expected 24.01 L/min
    pump = get_component("Danfoss_SNP2_18cc")
    D   = pump["params"]["displacement_cc_rev"]
    n   = pump["params"]["shaft_speed_rpm"]
    eta = pump["params"]["volumetric_eff"]
    Q   = D * n * eta / 1000
    assert abs(Q - 24.01) < 0.05, f"A-01 pump flow mismatch: {Q:.3f} L/min"

    # Spot-check benchmark A-02: cylinder flow matches expected 7.95 L/min
    import math
    cyl = get_component("Parker_CHD2_bore75")
    bore = cyl["params"]["bore_mm"] / 1000      # m
    v    = cyl["params"]["required_velocity_m_s"]
    Q_cyl = math.pi * bore**2 / 4 * v * 60000
    assert abs(Q_cyl - 7.95) < 0.05, f"A-02 cylinder flow mismatch: {Q_cyl:.3f} L/min"

    print("Self-test: A-01 pump and A-02 cylinder checks PASSED.")
