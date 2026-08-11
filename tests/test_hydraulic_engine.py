from __future__ import annotations

import unittest

from hydraulic_engine.criteria import evaluate
from hydraulic_engine.transient import accumulator_discharge
from hydraulic_engine.benchmarks import PROFILES, assess_profile
from hydraulic_engine.control import verify_control_logic
from hydraulic_engine.units import convert
from sizing_engine import run_sizing
from solver_model import run_simulation, verify_acceptance


def lift_fixture(with_meter: bool = True):
    components = [
        {"id": "tank", "comp_type": "tank", "role": "reservoir"},
        {"id": "pump", "comp_type": "pump", "role": "supply"},
        {"id": "rv", "comp_type": "relief_valve", "role": "overpressure"},
        {"id": "dcv", "comp_type": "dcv", "role": "direction", "function_id": "lift"},
        {"id": "cb", "comp_type": "counterbalance_valve", "role": "load control", "function_id": "lift"},
        {"id": "cyl", "comp_type": "cylinder", "role": "lift", "function_id": "lift"},
    ]
    connections = [
        {"from_component": "tank", "from_port": "T", "to_component": "pump", "to_port": "T"},
        {"from_component": "pump", "from_port": "P", "to_component": "rv", "to_port": "P"},
        {"from_component": "rv", "from_port": "T", "to_component": "tank", "to_port": "T"},
        {"from_component": "dcv", "from_port": "T", "to_component": "tank", "to_port": "T"},
        {"from_component": "dcv", "from_port": "A", "to_component": "cb", "to_port": "V"},
        {"from_component": "cb", "from_port": "C", "to_component": "cyl", "to_port": "A"},
        {"from_component": "dcv", "from_port": "B", "to_component": "cyl", "to_port": "B"},
        {"from_component": "dcv", "from_port": "B", "to_component": "cb", "to_port": "X"},
    ]
    if with_meter:
        components.append({"id": "fc", "comp_type": "pressure_comp_flow_control", "role": "meter", "function_id": "lift"})
        connections.extend([
            {"from_component": "pump", "from_port": "P", "to_component": "fc", "to_port": "A"},
            {"from_component": "fc", "from_port": "B", "to_component": "dcv", "to_port": "P"},
        ])
    else:
        connections.append({"from_component": "pump", "from_port": "P", "to_component": "dcv", "to_port": "P"})
    topology = {"components": components, "connections": connections}
    plan = {
        "system_design_pressure_bar": 160.0, "max_system_pressure_bar": 180.0,
        "pump_speed_rpm": 1450.0, "line_velocity_pressure_m_s": 4.0,
        "line_velocity_return_m_s": 2.5, "components": [],
        "operating_cases": [
            {"id": "lift", "phase_id": "lift", "actuator_id": "cyl", "function_id": "lift",
             "direction": "extend", "load_N": 4905.0, "force_margin": 1.25,
             "stroke_mm": 700.0, "target_time_s": 8.0, "mode": "meter_in"},
            {"id": "lower", "phase_id": "lower", "actuator_id": "cyl", "function_id": "lift",
             "direction": "retract", "load_N": -4905.0, "force_margin": 1.25,
             "stroke_mm": 700.0, "target_speed_m_s": 0.1, "mode": "meter_out"},
        ],
    }
    requirements = {
        "global_constraints": {"max_system_pressure": {"value": 180.0, "unit": "bar"}},
        "functions": [{"id": "lift", "holding": {"must_hold_position": True, "hold_on_power_loss": True}}],
        "safety_requirements": [{"id": "hose", "category": "hose_burst"}],
        "acceptance_criteria": [
            {"id": "lift_time", "metric": "lift_time", "comparator": "approx",
             "target": {"value": 8.0, "unit": "s"},
             "binding": {"quantity_kind": "phase_time", "phase_id": "lift"},
             "hard_constraint": False, "relative_tolerance": 0.02},
            {"id": "pressure", "metric": "system_pressure", "comparator": "<=",
             "target": {"value": 180.0, "unit": "bar"},
             "binding": {"quantity_kind": "pressure", "aggregation": "max"},
             "hard_constraint": True},
        ],
    }
    return topology, plan, requirements


class UnitAndCriteriaTests(unittest.TestCase):
    def test_dimensions_are_converted_not_relabelled(self):
        self.assertEqual(convert(1.0, "kN", "N"), 1000.0)
        with self.assertRaises(ValueError):
            convert(20.0, "L/min", "m/s")

    def test_unknown_metric_never_passes(self):
        req = {"acceptance_criteria": [{"id": "x", "metric": "mystery", "comparator": ">=",
                                        "target": {"value": 1.0, "unit": "kN"}}]}
        result = evaluate(req, {}, "test")[0]
        self.assertFalse(result["passed"])
        self.assertEqual(result["status"], "not_evaluated")

    def test_hard_pressure_limit_has_no_five_percent_slack(self):
        req = {"acceptance_criteria": [{"id": "p", "metric": "pressure", "comparator": "<=",
                                        "target": {"value": 180.0, "unit": "bar"},
                                        "binding": {"quantity_kind": "pressure"}, "hard_constraint": True}]}
        metrics = {"system.peak_pressure_bar": {"kind": "pressure", "value": 181.0, "unit": "bar"}}
        self.assertEqual(evaluate(req, metrics, "test")[0]["status"], "fail")


class SizingAndSolverTests(unittest.TestCase):
    def test_lift_metering_reaches_eight_second_target(self):
        topology, plan, requirements = lift_fixture(True)
        sizing = run_sizing(topology, plan, requirements)
        self.assertAlmostEqual(sizing["system_flow_lpm"], 6.5973, places=3)
        sim_plan = {"phases": [{"name": "lift", "actuator_id": "cyl", "driving_side": "cap",
                                "load_N": 4905.0, "stroke_mm": 700.0, "metered": True}], "scenarios": []}
        sim = run_simulation(topology, sizing, sim_plan, requirements)
        self.assertTrue(sim["cycle_complete"])
        self.assertEqual(sim["phases"][0]["status"], "converged")
        self.assertAlmostEqual(sim["phases"][0]["phase_time_s"], 8.0, places=3)
        checks = verify_acceptance(requirements, sim)
        self.assertEqual(next(x for x in checks if x["criterion_id"] == "lift_time")["status"], "pass")

    def test_no_meter_exposes_overspeed(self):
        topology, plan, requirements = lift_fixture(False)
        sizing = run_sizing(topology, plan, requirements)
        sim = run_simulation(topology, sizing, {"phases": [{"name": "lift", "actuator_id": "cyl",
            "driving_side": "cap", "load_N": 4905.0, "stroke_mm": 700.0, "metered": False}], "scenarios": []}, requirements)
        self.assertLess(sim["phases"][0]["phase_time_s"], 4.0)
        self.assertEqual(verify_acceptance(requirements, sim)[0]["status"], "fail")

    def test_impossible_motion_makes_cycle_incomplete(self):
        topology, plan, requirements = lift_fixture(True)
        sizing = run_sizing(topology, plan, requirements)
        sim = run_simulation(topology, sizing, {"phases": [{"name": "impossible", "actuator_id": "cyl",
            "driving_side": "cap", "load_N": 1e9, "stroke_mm": 100.0, "metered": True}], "scenarios": []}, requirements)
        self.assertFalse(sim["cycle_complete"])
        self.assertIsNone(sim["cycle_time_s"])
        self.assertNotEqual(sim["phases"][0]["status"], "converged")

    def test_rod_side_force_is_checked_during_selection(self):
        topology, plan, requirements = lift_fixture(True)
        plan["operating_cases"] = [{"id": "pull", "phase_id": "pull", "actuator_id": "cyl",
            "function_id": "lift", "direction": "retract", "load_N": 200_000.0,
            "force_margin": 1.25, "stroke_mm": 700.0, "target_speed_m_s": 0.02}]
        sizing = run_sizing(topology, plan, requirements)
        cylinder = next(x for x in sizing["components"] if x["component_id"] == "cyl")
        self.assertTrue(cylinder["ok"])
        self.assertGreaterEqual(cylinder["selected_params"]["bore_mm"], 160.0)


class TransientTests(unittest.TestCase):
    def test_accumulator_discharge_fails_when_pressure_window_is_exhausted(self):
        result = accumulator_discharge({"nominal_volume_L": 1.0, "precharge_pressure_bar": 150.0,
                                        "max_operating_pressure_bar": 200.0, "polytropic_exponent": 1.4},
                                       demand_lpm=60.0, pump_lpm=0.0, duration_s=2.0,
                                       minimum_pressure_bar=170.0)
        self.assertEqual(result["status"], "fail")
        self.assertLess(result["duration_achieved_s"], 2.0)


class BenchmarkCoverageTests(unittest.TestCase):
    def test_all_attached_benchmarks_have_a_profile(self):
        self.assertEqual(set(PROFILES), set(range(1, 23)))

    def test_peak_flow_problem_rejects_pump_only_design(self):
        assessment = assess_profile(16, {"components": [{"id": "p", "comp_type": "pump"}]},
                                    {"phases": [], "scenarios": []})
        self.assertEqual(assessment["status"], "fail")
        self.assertIn("energy_storage_peak_flow", assessment["missing_capabilities"])

    def test_accumulator_station_sizes_pump_for_average_not_peak(self):
        topology = {"components": [
            {"id": "tank", "comp_type": "tank", "role": "reservoir"},
            {"id": "pump", "comp_type": "pump", "role": "supply"},
            {"id": "rv", "comp_type": "relief_valve", "role": "protection"},
            {"id": "acc", "comp_type": "accumulator", "role": "peak flow"},
            {"id": "asb", "comp_type": "accumulator_safety_block", "role": "isolation"},
        ], "connections": []}
        plan = {"system_design_pressure_bar": 200.0, "max_system_pressure_bar": 220.0,
                "pump_speed_rpm": 1450.0, "operating_cases": [], "components": [{
                    "component_id": "acc", "peak_flow_lpm": 60.0, "discharge_duration_s": 2.0,
                    "recharge_duration_s": 8.0, "min_operating_pressure_bar": 170.0,
                    "max_operating_pressure_bar": 220.0, "precharge_pressure_bar": 150.0,
                }]}
        sizing = run_sizing(topology, plan, {"global_constraints": {
            "max_system_pressure": {"value": 220.0, "unit": "bar"}}})
        self.assertEqual(sizing["status"], "complete")
        self.assertAlmostEqual(sizing["system_flow_lpm"], 12.0)
        pump = next(x for x in sizing["components"] if x["component_id"] == "pump")
        self.assertLess(pump["achieved"]["capacity_flow_lpm"], 60.0)

    def test_interlock_requires_a_complete_signal_chain(self):
        topology = {"components": [
            {"id": "sensor", "comp_type": "limit_switch"},
            {"id": "logic", "comp_type": "safety_controller"},
            {"id": "valve", "comp_type": "dcv"},
        ], "connections": [
            {"from_component": "sensor", "from_port": "OUT", "to_component": "logic", "to_port": "IN1", "line": "signal"},
        ]}
        req = {"operational_logic": {"interlocks": ["door closed"]}, "safety_requirements": []}
        self.assertEqual(verify_control_logic(topology, {"phases": []}, req)["verdict"], "fail")
        topology["connections"].append(
            {"from_component": "logic", "from_port": "OUT1", "to_component": "valve", "to_port": "SOL_A", "line": "signal"}
        )
        self.assertEqual(verify_control_logic(topology, {"phases": []}, req)["verdict"], "incomplete")


if __name__ == "__main__":
    unittest.main()
