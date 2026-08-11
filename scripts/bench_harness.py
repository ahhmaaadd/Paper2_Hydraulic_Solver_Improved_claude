"""End-to-end exercise of the deterministic core on representative Paper-2 benchmarks.

Builds topologies the way the LLM planner is expected to, then runs
run_sizing -> run_simulation -> verify_acceptance and reports statuses.
"""
import json, sys, math
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from sizing_engine import run_sizing
from solver_model import run_simulation, verify_acceptance

LAST_RESULT: dict = {}
# The CLI renders these artifacts itself; printing them here as well would
# duplicate every table.
PRINT = True


def show(tag, sizing, sim, checks):
    LAST_RESULT.clear()
    LAST_RESULT.update({"tag": tag, "sizing": sizing, "simulation": sim, "acceptance": checks})
    if not PRINT:
        return
    print(f"\n===== {tag} =====")
    print("sizing status:", sizing["status"], "| flow:", sizing["system_flow_lpm"], "lpm | power:", sizing["shaft_power_kw"], "kW")
    bad = [c for c in sizing["components"] if not c["ok"]]
    for b in bad: print("  sizing FAIL:", b["component_id"], b["shortfalls"][:2])
    print("sim status:", sim["status"], "| physics:", sim["physics_status"], "| cycle_time:", sim["cycle_time_s"], "| peak_p:", sim["peak_system_pressure_bar"])
    for ph in sim["phases"]:
        print(f"  phase {ph.get('name')}: {ph.get('status')} t={ph.get('phase_time_s')} v={ph.get('velocity_m_s')} p={ph.get('system_pressure_bar')} relief={ph.get('relief_open')} msg={((ph.get('diagnostics') or {}).get('message') or '')[:90]}")
    for sc in sim["safety_checks"]:
        print(f"  scenario {sc['scenario']}: {sc['status']}")
    ca = sim.get("capability_assessment", {})
    for c in ca.get("checks", []):
        if c["status"] != "pass": print("  capability", c["capability"], c["status"], c["detail"][:100])
    ctrl = sim.get("control_assessment", {})
    for c in ctrl.get("checks", []):
        if c["status"] != "pass": print("  control", c["check"], c["status"])
    if sim.get("benchmark_assessment"):
        ba = sim["benchmark_assessment"]
        print("  benchmark gate:", ba["status"], "| missing caps:", ba["missing_capabilities"], "| missing modes:", ba["missing_analysis_modes"])
    for c in checks:
        print(f"  acceptance {c['criterion_id']}: {c['status']} achieved={c['achieved']} target={c['target']}")

# ---------------------------------------------------------------- Benchmark 1: CNC clamp
def bench1():
    comps = [
        {"id":"tank","comp_type":"tank","role":"reservoir"},
        {"id":"pump","comp_type":"pump","role":"supply"},
        {"id":"rv","comp_type":"relief_valve","role":"overpressure"},
        {"id":"dcv","comp_type":"dcv","role":"direction","function_id":"clamp"},
        {"id":"pilot_ck","comp_type":"pilot_check_valve","role":"load holding","function_id":"clamp"},
        {"id":"cyl","comp_type":"cylinder","role":"clamp","function_id":"clamp"},
    ]
    conns = [
        {"from_component":"tank","from_port":"T","to_component":"pump","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"rv","to_port":"P"},
        {"from_component":"rv","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"dcv","to_port":"P"},
        {"from_component":"dcv","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"dcv","from_port":"A","to_component":"pilot_ck","to_port":"V"},
        {"from_component":"pilot_ck","from_port":"C","to_component":"cyl","to_port":"A"},
        {"from_component":"dcv","from_port":"B","to_component":"cyl","to_port":"B"},
        {"from_component":"dcv","from_port":"B","to_component":"pilot_ck","to_port":"X"},
    ]
    topo = {"components":comps,"connections":conns}
    plan = {"system_design_pressure_bar":150.0,"max_system_pressure_bar":160.0,"pump_speed_rpm":1450.0,
        "components":[],
        "actuator_strokes_mm":{"cyl":50.0},
        "operating_cases":[
            {"id":"advance","phase_id":"advance","actuator_id":"cyl","function_id":"clamp","direction":"extend",
             "load_N":8000.0,"force_margin":1.25,"stroke_mm":50.0,"target_time_s":1.2,"mode":"normal"},
            {"id":"release","phase_id":"release","actuator_id":"cyl","function_id":"clamp","direction":"retract",
             "load_N":500.0,"force_margin":1.25,"stroke_mm":50.0,"target_time_s":1.5,"mode":"normal"}]}
    req = {"global_constraints":{"max_system_pressure":{"value":160.0,"unit":"bar"}},
        "functions":[{"id":"clamp","holding":{"must_hold_position":True}}],
        "safety_requirements":[],
        "acceptance_criteria":[
            {"id":"clamp_force","metric":"clamp_force","comparator":">=","target":{"value":8.0,"unit":"kN"},
             "binding":{"quantity_kind":"force","phase_id":"advance"},"hard_constraint":True},
            {"id":"time_to_force","metric":"advance_time","comparator":"<=","target":{"value":1.5,"unit":"s"},
             "binding":{"quantity_kind":"phase_time","phase_id":"advance"},"hard_constraint":True},
            {"id":"pmax","metric":"system_pressure","comparator":"<=","target":{"value":160.0,"unit":"bar"},
             "binding":{"quantity_kind":"pressure","aggregation":"max"},"hard_constraint":True}]}
    sizing = run_sizing(topo, plan, req)
    sim_plan = {"benchmark_problem_id":1,
        "phases":[
            {"name":"advance","actuator_id":"cyl","driving_side":"cap","load_N":8000.0,"stroke_mm":50.0,"metered":False},
            {"name":"hold","actuator_id":"cyl","is_hold":True,"duration_s":10.0},
            {"name":"stall_test","actuator_id":"cyl","driving_side":"cap","load_N":1e9,"stroke_mm":0.0,"is_stall":True},
            {"name":"release","actuator_id":"cyl","driving_side":"rod","load_N":500.0,"stroke_mm":50.0,"metered":False}],
        "scenarios":[]}
    sim = run_simulation(topo, sizing, sim_plan, req)
    show("B1 CNC clamp", sizing, sim, verify_acceptance(req, sim))

# ---------------------------------------------------------------- Benchmark 6: suspended load with counterbalance
def bench6():
    comps = [
        {"id":"tank","comp_type":"tank","role":"reservoir"},
        {"id":"pump","comp_type":"pump","role":"supply"},
        {"id":"rv","comp_type":"relief_valve","role":"overpressure"},
        {"id":"fc","comp_type":"pressure_comp_flow_control","role":"meter","function_id":"lift"},
        {"id":"dcv","comp_type":"dcv","role":"direction","function_id":"lift"},
        {"id":"cb","comp_type":"counterbalance_valve","role":"load control","function_id":"lift"},
        {"id":"cyl","comp_type":"cylinder","role":"lift","function_id":"lift"},
    ]
    conns = [
        {"from_component":"tank","from_port":"T","to_component":"pump","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"rv","to_port":"P"},
        {"from_component":"rv","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"fc","to_port":"A"},
        {"from_component":"fc","from_port":"B","to_component":"dcv","to_port":"P"},
        {"from_component":"dcv","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"dcv","from_port":"A","to_component":"cb","to_port":"V"},
        {"from_component":"cb","from_port":"C","to_component":"cyl","to_port":"A"},
        {"from_component":"dcv","from_port":"B","to_component":"cyl","to_port":"B"},
        {"from_component":"dcv","from_port":"B","to_component":"cb","to_port":"X"},
    ]
    topo = {"components":comps,"connections":conns}
    plan = {"system_design_pressure_bar":230.0,"max_system_pressure_bar":250.0,"pump_speed_rpm":1450.0,
        "components":[],
        "actuator_strokes_mm":{"cyl":1000.0},
        "operating_cases":[
            {"id":"lift","phase_id":"lift","actuator_id":"cyl","function_id":"lift","direction":"extend",
             "load_N":30000.0,"force_margin":1.25,"stroke_mm":1000.0,"target_speed_m_s":0.1,"mode":"meter_in"},
            {"id":"lower","phase_id":"lower","actuator_id":"cyl","function_id":"lift","direction":"retract",
             "load_N":-30000.0,"force_margin":1.1,"stroke_mm":1000.0,"target_speed_m_s":0.12,"mode":"meter_out"}]}
    req = {"global_constraints":{"max_system_pressure":{"value":250.0,"unit":"bar"}},
        "functions":[{"id":"lift","holding":{"must_hold_position":True,"hold_on_power_loss":True,
                                              "retain_on_hose_burst":True,"no_creep":True,
                                              "hold_duration":{"value":600.0,"unit":"s"},
                                              "drift_tolerance":{"value":2.0,"unit":"mm"}}}],
        "safety_requirements":[{"id":"hb","category":"hose_burst"},{"id":"pl","category":"power_loss_hold"}],
        "acceptance_criteria":[
            {"id":"lift_speed","metric":"lift_speed","comparator":"approx","target":{"value":0.1,"unit":"m/s"},
             "binding":{"quantity_kind":"speed","phase_id":"lift"},"hard_constraint":False,"relative_tolerance":0.05},
            {"id":"lower_speed","metric":"lower_speed","comparator":"<=","target":{"value":0.12,"unit":"m/s"},
             "binding":{"quantity_kind":"speed","phase_id":"lower"},"hard_constraint":True},
            {"id":"pmax","metric":"system_pressure","comparator":"<=","target":{"value":250.0,"unit":"bar"},
             "binding":{"quantity_kind":"pressure","aggregation":"max"},"hard_constraint":True}]}
    sizing = run_sizing(topo, plan, req)
    sim_plan = {"benchmark_problem_id":6,
        "phases":[
            {"name":"lift","actuator_id":"cyl","driving_side":"cap","load_N":30000.0,"stroke_mm":1000.0,"metered":True},
            {"name":"hold","actuator_id":"cyl","is_hold":True,"duration_s":5.0},
            {"name":"lower","actuator_id":"cyl","driving_side":"rod","load_N":-30000.0,"stroke_mm":1000.0,"metered":True}],
        "scenarios":["power_loss_hold","runaway_on_hose_burst"]}
    sim = run_simulation(topo, sizing, sim_plan, req)
    show("B6 suspended load", sizing, sim, verify_acceptance(req, sim))

# ---------------------------------------------------------------- Benchmark 14: regenerative press
def bench14():
    comps = [
        {"id":"tank","comp_type":"tank","role":"reservoir"},
        {"id":"pump","comp_type":"pump","role":"supply"},
        {"id":"rv","comp_type":"relief_valve","role":"overpressure"},
        {"id":"dcv","comp_type":"dcv","role":"direction","function_id":"press"},
        {"id":"seq","comp_type":"sequence_valve","role":"hi-lo switch","function_id":"press"},
        {"id":"cyl","comp_type":"cylinder","role":"press","function_id":"press"},
        {"id":"ps","comp_type":"pressure_switch","role":"transition sensing","function_id":"press"},
        {"id":"ctrl","comp_type":"controller","role":"mode logic"},
    ]
    conns = [
        {"from_component":"tank","from_port":"T","to_component":"pump","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"rv","to_port":"P"},
        {"from_component":"rv","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"dcv","to_port":"P"},
        {"from_component":"dcv","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"dcv","from_port":"A","to_component":"cyl","to_port":"A"},
        {"from_component":"dcv","from_port":"B","to_component":"cyl","to_port":"B"},
        {"from_component":"seq","from_port":"P","to_component":"cyl","to_port":"B"},
        {"from_component":"seq","from_port":"A","to_component":"tank","to_port":"T"},
        {"from_component":"ps","from_port":"P","to_component":"cyl","to_port":"A"},
        {"from_component":"ps","from_port":"OUT","to_component":"ctrl","to_port":"IN1","line":"signal"},
        {"from_component":"ctrl","from_port":"OUT","to_component":"dcv","to_port":"SOL_A","line":"signal"},
    ]
    topo = {"components":comps,"connections":conns}
    plan = {"system_design_pressure_bar":240.0,"max_system_pressure_bar":250.0,"pump_speed_rpm":1800.0,
        "components":[],
        "actuator_strokes_mm":{"cyl":500.0},
        "operating_cases":[
            {"id":"rapid","phase_id":"rapid","actuator_id":"cyl","function_id":"press","direction":"extend",
             "load_N":5000.0,"force_margin":1.1,"stroke_mm":400.0,"target_speed_m_s":0.25,"mode":"regenerative"},
            {"id":"press","phase_id":"press","actuator_id":"cyl","function_id":"press","direction":"extend",
             "load_N":300000.0,"force_margin":1.25,"stroke_mm":100.0,"target_speed_m_s":0.025,"mode":"normal"},
            {"id":"return","phase_id":"return","actuator_id":"cyl","function_id":"press","direction":"retract",
             "load_N":3000.0,"force_margin":1.1,"stroke_mm":500.0,"target_speed_m_s":0.2,"mode":"normal"}]}
    req = {"global_constraints":{"max_system_pressure":{"value":250.0,"unit":"bar"}},
        "functions":[{"id":"press","special_modes":["regenerative fast approach"]}],
        "safety_requirements":[],
        "acceptance_criteria":[
            {"id":"rapid_speed","metric":"rapid_speed","comparator":"approx","target":{"value":0.25,"unit":"m/s"},
             "binding":{"quantity_kind":"speed","phase_id":"rapid"},"hard_constraint":False,"relative_tolerance":0.1},
            {"id":"press_force","metric":"press_force","comparator":">=","target":{"value":300.0,"unit":"kN"},
             "binding":{"quantity_kind":"force","phase_id":"press"},"hard_constraint":True},
            {"id":"pmax","metric":"system_pressure","comparator":"<=","target":{"value":250.0,"unit":"bar"},
             "binding":{"quantity_kind":"pressure","aggregation":"max"},"hard_constraint":True}]}
    sizing = run_sizing(topo, plan, req)
    sim_plan = {"benchmark_problem_id":14,
        "phases":[
            {"name":"rapid","actuator_id":"cyl","driving_side":"cap","load_N":5000.0,"stroke_mm":400.0,
             "component_states":{"dcv":"regen"},"metered":False},
            {"name":"press","actuator_id":"cyl","driving_side":"cap","load_N":300000.0,"stroke_mm":100.0,"metered":False},
            {"name":"return","actuator_id":"cyl","driving_side":"rod","load_N":3000.0,"stroke_mm":500.0,"metered":False}],
        "scenarios":[]}
    sim = run_simulation(topo, sizing, sim_plan, req)
    show("B14 regenerative press", sizing, sim, verify_acceptance(req, sim))
    # inspect what pump flow the solver actually injected in the regen phase
    for c in sizing["operating_cases"]:
        print("  case", c["id"], "pump_flow", c.get("required_pump_flow_lpm"), "inlet_flow", c.get("required_inlet_flow_lpm"))

# ---------------------------------------------------------------- Benchmark 16: accumulator peak flow
def bench16():
    comps = [
        {"id":"tank","comp_type":"tank","role":"reservoir"},
        {"id":"pump","comp_type":"pump","role":"supply"},
        {"id":"rv","comp_type":"relief_valve","role":"overpressure"},
        {"id":"acc","comp_type":"accumulator","role":"energy storage"},
        {"id":"asb","comp_type":"accumulator_safety_block","role":"isolation"},
        {"id":"dcv","comp_type":"dcv","role":"direction","function_id":"stroke"},
        {"id":"cyl","comp_type":"cylinder","role":"work","function_id":"stroke"},
    ]
    conns = [
        {"from_component":"tank","from_port":"T","to_component":"pump","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"rv","to_port":"P"},
        {"from_component":"rv","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"asb","to_port":"P"},
        {"from_component":"asb","from_port":"A","to_component":"acc","to_port":"P"},
        {"from_component":"asb","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"dcv","to_port":"P"},
        {"from_component":"dcv","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"dcv","from_port":"A","to_component":"cyl","to_port":"A"},
        {"from_component":"dcv","from_port":"B","to_component":"cyl","to_port":"B"},
    ]
    topo = {"components":comps,"connections":conns}
    plan = {"system_design_pressure_bar":200.0,"max_system_pressure_bar":210.0,"pump_speed_rpm":1450.0,
        "components":[{"component_id":"acc","peak_flow_lpm":60.0,"discharge_duration_s":2.0,
                       "recharge_duration_s":8.0,"min_operating_pressure_bar":170.0,
                       "max_operating_pressure_bar":210.0,"precharge_pressure_bar":150.0}],
        "actuator_strokes_mm":{"cyl":300.0},
        "operating_cases":[
            {"id":"fast","phase_id":"fast","actuator_id":"cyl","function_id":"stroke","direction":"extend",
             "load_N":20000.0,"force_margin":1.25,"stroke_mm":300.0,"target_time_s":2.0,"mode":"normal"},
            {"id":"reset","phase_id":"reset","actuator_id":"cyl","function_id":"stroke","direction":"retract",
             "load_N":1000.0,"force_margin":1.1,"stroke_mm":300.0,"target_time_s":3.0,"mode":"normal"}]}
    req = {"global_constraints":{"max_system_pressure":{"value":210.0,"unit":"bar"}},
        "functions":[{"id":"stroke"}],
        "safety_requirements":[],
        "acceptance_criteria":[
            {"id":"pmax","metric":"system_pressure","comparator":"<=","target":{"value":210.0,"unit":"bar"},
             "binding":{"quantity_kind":"pressure","aggregation":"max"},"hard_constraint":True}]}
    sizing = run_sizing(topo, plan, req)
    sim_plan = {"benchmark_problem_id":16,
        "phases":[
            {"name":"fast","actuator_id":"cyl","driving_side":"cap","load_N":20000.0,"stroke_mm":300.0,"metered":False},
            {"name":"reset","actuator_id":"cyl","driving_side":"rod","load_N":1000.0,"stroke_mm":300.0,"metered":False}],
        "scenarios":[]}
    sim = run_simulation(topo, sizing, sim_plan, req)
    show("B16 accumulator station", sizing, sim, verify_acceptance(req, sim))
    for c in sizing["components"]:
        if c["comp_type"]=="accumulator":
            print("  accumulator req:", json.dumps(c["computed_requirements"]))

# ---------------------------------------------------------------- Benchmark 12: two-cylinder sync platform
def bench12():
    comps = [
        {"id":"tank","comp_type":"tank","role":"reservoir"},
        {"id":"pump","comp_type":"pump","role":"supply"},
        {"id":"rv","comp_type":"relief_valve","role":"overpressure"},
        {"id":"pdcv1","comp_type":"proportional_dcv","role":"axis 1 control","function_id":"lift1"},
        {"id":"pdcv2","comp_type":"proportional_dcv","role":"axis 2 control","function_id":"lift2"},
        {"id":"cb1","comp_type":"counterbalance_valve","role":"load control","function_id":"lift1"},
        {"id":"cb2","comp_type":"counterbalance_valve","role":"load control","function_id":"lift2"},
        {"id":"cyl1","comp_type":"cylinder","role":"lift end 1","function_id":"lift1"},
        {"id":"cyl2","comp_type":"cylinder","role":"lift end 2","function_id":"lift2"},
        {"id":"pos1","comp_type":"position_sensor","role":"feedback 1","function_id":"lift1"},
        {"id":"pos2","comp_type":"position_sensor","role":"feedback 2","function_id":"lift2"},
        {"id":"ctrl","comp_type":"controller","role":"sync control"},
    ]
    conns = [
        {"from_component":"tank","from_port":"T","to_component":"pump","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"rv","to_port":"P"},
        {"from_component":"rv","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"pump","from_port":"P","to_component":"pdcv1","to_port":"P"},
        {"from_component":"pump","from_port":"P","to_component":"pdcv2","to_port":"P"},
        {"from_component":"pdcv1","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"pdcv2","from_port":"T","to_component":"tank","to_port":"T"},
        {"from_component":"pdcv1","from_port":"A","to_component":"cb1","to_port":"V"},
        {"from_component":"cb1","from_port":"C","to_component":"cyl1","to_port":"A"},
        {"from_component":"pdcv1","from_port":"B","to_component":"cyl1","to_port":"B"},
        {"from_component":"pdcv1","from_port":"B","to_component":"cb1","to_port":"X"},
        {"from_component":"pdcv2","from_port":"A","to_component":"cb2","to_port":"V"},
        {"from_component":"cb2","from_port":"C","to_component":"cyl2","to_port":"A"},
        {"from_component":"pdcv2","from_port":"B","to_component":"cyl2","to_port":"B"},
        {"from_component":"pdcv2","from_port":"B","to_component":"cb2","to_port":"X"},
        {"from_component":"pos1","from_port":"OUT","to_component":"ctrl","to_port":"IN1","line":"signal"},
        {"from_component":"pos2","from_port":"OUT","to_component":"ctrl","to_port":"IN2","line":"signal"},
        {"from_component":"ctrl","from_port":"OUT","to_component":"pdcv1","to_port":"CMD","line":"signal"},
        {"from_component":"ctrl","from_port":"OUT","to_component":"pdcv2","to_port":"CMD","line":"signal"},
        {"from_component":"pos1","from_port":"MECH","to_component":"cyl1","to_port":"A","line":"mechanical"},
        {"from_component":"pos2","from_port":"MECH","to_component":"cyl2","to_port":"A","line":"mechanical"},
    ]
    topo = {"components":comps,"connections":conns}
    load1, load2 = 0.6*2000*9.81, 0.4*2000*9.81
    plan = {"system_design_pressure_bar":200.0,"max_system_pressure_bar":210.0,"pump_speed_rpm":1450.0,
        "components":[],
        "actuator_strokes_mm":{"cyl1":1200.0,"cyl2":1200.0},
        "simultaneous_functions":True,
        "operating_cases":[
            {"id":"lift1","phase_id":"lift","actuator_id":"cyl1","function_id":"lift1","direction":"extend",
             "load_N":load1,"force_margin":1.25,"stroke_mm":1200.0,"target_speed_m_s":0.08,"mode":"normal","simultaneous_group":"lift"},
            {"id":"lift2","phase_id":"lift","actuator_id":"cyl2","function_id":"lift2","direction":"extend",
             "load_N":load2,"force_margin":1.25,"stroke_mm":1200.0,"target_speed_m_s":0.08,"mode":"normal","simultaneous_group":"lift"},
            {"id":"lower1","phase_id":"lower","actuator_id":"cyl1","function_id":"lift1","direction":"retract",
             "load_N":-load1,"force_margin":1.1,"stroke_mm":1200.0,"target_speed_m_s":0.08,"mode":"normal","simultaneous_group":"lower"},
            {"id":"lower2","phase_id":"lower","actuator_id":"cyl2","function_id":"lift2","direction":"retract",
             "load_N":-load2,"force_margin":1.1,"stroke_mm":1200.0,"target_speed_m_s":0.08,"mode":"normal","simultaneous_group":"lower"}]}
    req = {"global_constraints":{"max_system_pressure":{"value":210.0,"unit":"bar"}},
        "functions":[{"id":"lift1","holding":{"must_hold_position":True}},
                     {"id":"lift2","holding":{"must_hold_position":True}}],
        "safety_requirements":[],
        "acceptance_criteria":[
            {"id":"level","metric":"synchronization_drift","comparator":"<=","target":{"value":5.0,"unit":"mm"},
             "binding":{"quantity_kind":"drift"},"hard_constraint":True},
            {"id":"pmax","metric":"system_pressure","comparator":"<=","target":{"value":210.0,"unit":"bar"},
             "binding":{"quantity_kind":"pressure","aggregation":"max"},"hard_constraint":True}]}
    sizing = run_sizing(topo, plan, req)
    sim_plan = {"benchmark_problem_id":12,
        "phases":[
            {"name":"lift","actuator_ids":["cyl1","cyl2"],"driving_side":"cap",
             "loads_N":{"cyl1":load1,"cyl2":load2},"stroke_mm":1200.0,"metered":True,
             "synchronization_tolerance_mm":5.0,"control_strategy":"closed_loop_position"},
            {"name":"lower","actuator_ids":["cyl1","cyl2"],"driving_side":"rod",
             "loads_N":{"cyl1":-load1,"cyl2":-load2},"stroke_mm":1200.0,"metered":True,
             "synchronization_tolerance_mm":5.0,"control_strategy":"closed_loop_position"}],
        "scenarios":["synchronization"]}
    sim = run_simulation(topo, sizing, sim_plan, req)
    show("B12 sync platform", sizing, sim, verify_acceptance(req, sim))


# --------------------------------------------------------------------------- #
# Importable fixtures                                                          #
#                                                                              #
# This file used to run every fixture at import, which made it unusable from a  #
# test or from `run_design.py --deterministic`.  Each fixture is now a callable  #
# that returns its artifacts, and the module only runs them when executed       #
# directly.                                                                     #
# --------------------------------------------------------------------------- #
def _fixture(fn):
    def run() -> dict:
        fn()
        return dict(LAST_RESULT)
    run.__name__ = fn.__name__
    return run


FIXTURES = {
    1: _fixture(bench1),
    6: _fixture(bench6),
    12: _fixture(bench12),
    14: _fixture(bench14),
    16: _fixture(bench16),
}


def run_all() -> dict[int, dict]:
    return {number: fixture() for number, fixture in FIXTURES.items()}


if __name__ == "__main__":
    run_all()
