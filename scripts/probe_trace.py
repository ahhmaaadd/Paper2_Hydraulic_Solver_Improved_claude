import sys, json
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from sizing_engine import run_sizing
from solver_model import run_simulation, verify_acceptance

# ---------- B12 detail: which pump got selected, what are failure reasons ----------
comps = [
    {"id":"tank","comp_type":"tank"},{"id":"pump","comp_type":"pump"},
    {"id":"rv","comp_type":"relief_valve"},
    {"id":"pdcv1","comp_type":"proportional_dcv","function_id":"lift1"},
    {"id":"pdcv2","comp_type":"proportional_dcv","function_id":"lift2"},
    {"id":"cb1","comp_type":"counterbalance_valve","function_id":"lift1"},
    {"id":"cb2","comp_type":"counterbalance_valve","function_id":"lift2"},
    {"id":"cyl1","comp_type":"cylinder","function_id":"lift1"},
    {"id":"cyl2","comp_type":"cylinder","function_id":"lift2"},
    {"id":"pos1","comp_type":"position_sensor","function_id":"lift1"},
    {"id":"pos2","comp_type":"position_sensor","function_id":"lift2"},
    {"id":"ctrl","comp_type":"controller"},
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
]
topo={"components":comps,"connections":conns}
load1,load2=0.6*2000*9.81,0.4*2000*9.81
plan={"system_design_pressure_bar":200.0,"max_system_pressure_bar":210.0,"pump_speed_rpm":1450.0,
  "components":[],"actuator_strokes_mm":{"cyl1":1200.0,"cyl2":1200.0},"simultaneous_functions":True,
  "operating_cases":[
    {"id":"lift1","phase_id":"lift","actuator_id":"cyl1","function_id":"lift1","direction":"extend","load_N":load1,"force_margin":1.25,"stroke_mm":1200.0,"target_speed_m_s":0.08,"simultaneous_group":"lift"},
    {"id":"lift2","phase_id":"lift","actuator_id":"cyl2","function_id":"lift2","direction":"extend","load_N":load2,"force_margin":1.25,"stroke_mm":1200.0,"target_speed_m_s":0.08,"simultaneous_group":"lift"},
  ]}
req={"global_constraints":{"max_system_pressure":{"value":210.0,"unit":"bar"}},
  "functions":[{"id":"lift1","holding":{"must_hold_position":True}},{"id":"lift2","holding":{"must_hold_position":True}}],
  "acceptance_criteria":[]}
sizing=run_sizing(topo,plan,req)
pump=[c for c in sizing["components"] if c["comp_type"]=="pump"][0]
print("B12 pump selected:",pump["selected_key"],pump["achieved"])
sim=run_simulation(topo,sizing,{"phases":[{"name":"lift","actuator_ids":["cyl1","cyl2"],"driving_side":"cap","loads_N":{"cyl1":load1,"cyl2":load2},"stroke_mm":1200.0,"synchronization_tolerance_mm":5.0,"control_strategy":"closed_loop_position"}],"scenarios":[]},req)
ph=sim["phases"][0]
print("B12 lift:",ph["status"],"reasons:",ph["diagnostics"].get("failure_reasons"))
for a in ph["actuator_results"]:
    print("   sub",a["actuator_id"] if "actuator_id" in a else a.get("name"),"v=",a.get("velocity_m_s"),"flow_into_cyl=",a.get("flow_into_cyl_lpm"))

# ---------- B9: injection molding, clamp holds while injection moves ----------
print("\n--- B9 injection molding ---")
comps=[
 {"id":"tank","comp_type":"tank"},{"id":"pump","comp_type":"pump"},{"id":"rv","comp_type":"relief_valve"},
 {"id":"dcv_c","comp_type":"dcv","function_id":"clamp"},
 {"id":"pck","comp_type":"pilot_check_valve","function_id":"clamp"},
 {"id":"cyl_c","comp_type":"cylinder","function_id":"clamp"},
 {"id":"dcv_i","comp_type":"dcv","function_id":"inject"},
 {"id":"cyl_i","comp_type":"cylinder","function_id":"inject"},
 {"id":"dcv_e","comp_type":"dcv","function_id":"eject"},
 {"id":"cyl_e","comp_type":"cylinder","function_id":"eject"},
 {"id":"ps","comp_type":"pressure_switch","function_id":"clamp"},
 {"id":"ls","comp_type":"limit_switch","function_id":"eject"},
 {"id":"ctrl","comp_type":"safety_controller"},
]
conns=[
 {"from_component":"tank","from_port":"T","to_component":"pump","to_port":"T"},
 {"from_component":"pump","from_port":"P","to_component":"rv","to_port":"P"},
 {"from_component":"rv","from_port":"T","to_component":"tank","to_port":"T"},
]
for d,c in (("dcv_c","cyl_c"),("dcv_i","cyl_i"),("dcv_e","cyl_e")):
    conns += [
      {"from_component":"pump","from_port":"P","to_component":d,"to_port":"P"},
      {"from_component":d,"from_port":"T","to_component":"tank","to_port":"T"},
      {"from_component":d,"from_port":"B","to_component":c,"to_port":"B"},
    ]
conns += [
  {"from_component":"dcv_c","from_port":"A","to_component":"pck","to_port":"V"},
  {"from_component":"pck","from_port":"C","to_component":"cyl_c","to_port":"A"},
  {"from_component":"dcv_c","from_port":"B","to_component":"pck","to_port":"X"},
  {"from_component":"dcv_i","from_port":"A","to_component":"cyl_i","to_port":"A"},
  {"from_component":"dcv_e","from_port":"A","to_component":"cyl_e","to_port":"A"},
  {"from_component":"ps","from_port":"P","to_component":"cyl_c","to_port":"A"},
  {"from_component":"ps","from_port":"OUT","to_component":"ctrl","to_port":"IN1","line":"signal"},
  {"from_component":"ls","from_port":"OUT","to_component":"ctrl","to_port":"IN2","line":"signal"},
  {"from_component":"ctrl","from_port":"OUT1","to_component":"dcv_i","to_port":"SOL_A","line":"signal"},
  {"from_component":"ctrl","from_port":"OUT2","to_component":"dcv_c","to_port":"SOL_A","line":"signal"},
]
topo={"components":comps,"connections":conns}
plan={"system_design_pressure_bar":190.0,"max_system_pressure_bar":200.0,"pump_speed_rpm":1450.0,
 "components":[],"actuator_strokes_mm":{"cyl_c":400.0,"cyl_i":200.0,"cyl_e":80.0},
 "operating_cases":[
   {"id":"close_fast","phase_id":"close_fast","actuator_id":"cyl_c","function_id":"clamp","direction":"extend","load_N":20000.0,"force_margin":1.1,"stroke_mm":360.0,"target_speed_m_s":0.3},
   {"id":"close_slow","phase_id":"close_slow","actuator_id":"cyl_c","function_id":"clamp","direction":"extend","load_N":1500000.0,"force_margin":1.15,"stroke_mm":40.0,"target_speed_m_s":0.02},
   {"id":"inject","phase_id":"inject","actuator_id":"cyl_i","function_id":"inject","direction":"extend","load_N":150000.0,"force_margin":1.2,"stroke_mm":200.0,"target_time_s":3.0},
   {"id":"open","phase_id":"open","actuator_id":"cyl_c","function_id":"clamp","direction":"retract","load_N":30000.0,"force_margin":1.1,"stroke_mm":400.0,"target_speed_m_s":0.25},
   {"id":"inj_ret","phase_id":"inj_ret","actuator_id":"cyl_i","function_id":"inject","direction":"retract","load_N":5000.0,"force_margin":1.1,"stroke_mm":200.0,"target_time_s":2.0},
   {"id":"eject","phase_id":"eject","actuator_id":"cyl_e","function_id":"eject","direction":"extend","load_N":15000.0,"force_margin":1.25,"stroke_mm":80.0,"target_time_s":1.0},
   {"id":"ej_ret","phase_id":"ej_ret","actuator_id":"cyl_e","function_id":"eject","direction":"retract","load_N":1000.0,"force_margin":1.1,"stroke_mm":80.0,"target_time_s":1.0},
 ]}
req={"global_constraints":{"max_system_pressure":{"value":200.0,"unit":"bar"}},
 "functions":[{"id":"clamp","holding":{"must_hold_position":True}},{"id":"inject"},{"id":"eject"}],
 "operational_logic":{"sequence":[
    {"order":1,"function_ids":["clamp"]},
    {"order":2,"function_ids":["inject"],"precondition":"clamp force reached"},
    {"order":3,"function_ids":["eject"]}],
   "interlocks":[{"id":"no_inject_unclamped"}]},
 "safety_requirements":[],
 "acceptance_criteria":[
   {"id":"clampF","metric":"clamp_force","comparator":">=","target":{"value":1500.0,"unit":"kN"},
    "binding":{"quantity_kind":"force","phase_id":"close_slow"},"hard_constraint":True},
   {"id":"pmax","metric":"system_pressure","comparator":"<=","target":{"value":200.0,"unit":"bar"},
    "binding":{"quantity_kind":"pressure","aggregation":"max"},"hard_constraint":True}]}
sizing=run_sizing(topo,plan,req)
print("sizing:",sizing["status"],"flow",sizing["system_flow_lpm"],"power",sizing["shaft_power_kw"])
for c in sizing["components"]:
    if not c["ok"]: print("  FAIL",c["component_id"],c["shortfalls"][:2])
sim_plan={"benchmark_problem_id":9,"phases":[
  {"name":"close_fast","actuator_id":"cyl_c","driving_side":"cap","load_N":20000.0,"stroke_mm":360.0},
  {"name":"close_slow","actuator_id":"cyl_c","driving_side":"cap","load_N":1500000.0,"stroke_mm":40.0},
  {"name":"inject","actuator_id":"cyl_i","driving_side":"cap","load_N":150000.0,"stroke_mm":200.0,"held_actuator_ids":["cyl_c"]},
  {"name":"cool","actuator_id":"cyl_c","is_hold":True,"duration_s":8.0},
  {"name":"open","actuator_id":"cyl_c","driving_side":"rod","load_N":30000.0,"stroke_mm":400.0},
  {"name":"inj_ret","actuator_id":"cyl_i","driving_side":"rod","load_N":5000.0,"stroke_mm":200.0},
  {"name":"eject","actuator_id":"cyl_e","driving_side":"cap","load_N":15000.0,"stroke_mm":80.0},
  {"name":"ej_ret","actuator_id":"cyl_e","driving_side":"rod","load_N":1000.0,"stroke_mm":80.0},
 ],"scenarios":[]}
sim=run_simulation(topo,sizing,sim_plan,req)
print("sim:",sim["status"],"physics:",sim["physics_status"],"cycle:",sim["cycle_time_s"],"peak_p:",sim["peak_system_pressure_bar"])
for ph in sim["phases"]:
    print("  ",ph.get("name"),ph.get("status"),"t=",ph.get("phase_time_s"),"p=",ph.get("system_pressure_bar"),"relief=",ph.get("relief_open"),(ph.get("diagnostics") or {}).get("message","")[:70])
print(" control:",json.dumps(sim["control_assessment"],indent=1)[:600])
print(" bench:",sim.get("benchmark_assessment",{}).get("status"),sim.get("benchmark_assessment",{}).get("missing_analysis_modes"),sim.get("benchmark_assessment",{}).get("missing_capabilities"))
for c in verify_acceptance(req,sim): print("  acc",c["criterion_id"],c["status"],c["achieved"])
