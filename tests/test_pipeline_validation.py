from __future__ import annotations

import unittest

from pipeline_validation import (
    component_plan_check,
    restore_planned_components,
    simulation_plan_contract_check,
    simulation_result_contract_check,
    sizing_contract_check,
    topology_contract_check,
)
from hydraulic_engine.criteria import evaluate
from hydraulic_engine.compliance import evaluate_compliance
from sizing_engine import run_sizing


def injection_requirements() -> dict:
    return {
        "functions": [
            {
                "id": "clamp",
                "actuator_type": "linear",
                "motion_phases": [
                    {"name": "fast_close"},
                    {"name": "slow_close"},
                    {"name": "hold"},
                    {"name": "open"},
                ],
                "holding": {"must_hold_position": True},
            },
            {
                "id": "injection",
                "actuator_type": "linear",
                "motion_phases": [{"name": "advance"}],
                "holding": {},
            },
            {
                "id": "ejection",
                "actuator_type": "linear",
                "motion_phases": [{"name": "advance"}],
                "holding": {},
            },
        ],
        "global_constraints": {
            "max_system_pressure": {"value": 200.0, "unit": "bar"}
        },
        "operational_logic": {
            "interlocks": ["Injection is enabled only while the clamp is locked."],
            "sequence": [
                {"order": 1, "function_ids": ["clamp"]},
                {
                    "order": 2,
                    "function_ids": ["injection"],
                    "precondition": "clamp locked",
                },
                {"order": 3, "function_ids": ["clamp"]},
                {"order": 4, "function_ids": ["ejection"]},
            ],
        },
        "safety_requirements": [],
        "acceptance_criteria": [],
    }


def injection_plan() -> dict:
    components = [
        {"id": "tank", "comp_type": "tank", "role": "reservoir", "function_id": "system"},
        {"id": "pump", "comp_type": "pump", "role": "supply", "function_id": "system"},
        {"id": "relief", "comp_type": "relief_valve", "role": "limit", "function_id": "system"},
        {"id": "clamp_dcv", "comp_type": "dcv", "role": "direction", "function_id": "clamp"},
        {"id": "clamp_hold", "comp_type": "pilot_check_valve", "role": "hold", "function_id": "clamp"},
        {"id": "clamp_cyl", "comp_type": "cylinder", "role": "actuator", "function_id": "clamp"},
        {"id": "inj_dcv", "comp_type": "dcv", "role": "direction", "function_id": "injection"},
        {"id": "inj_cyl", "comp_type": "cylinder", "role": "actuator", "function_id": "injection"},
        {"id": "eject_dcv", "comp_type": "dcv", "role": "direction", "function_id": "ejection"},
        {"id": "eject_cyl", "comp_type": "cylinder", "role": "actuator", "function_id": "ejection"},
        {"id": "locked", "comp_type": "pressure_switch", "role": "feedback", "function_id": "system"},
        {"id": "logic", "comp_type": "controller", "role": "sequence", "function_id": "system"},
    ]
    return {
        "reasoning": "One shared power unit and three function-scoped branches.",
        "components": components,
        "connection_intent": [
            {"description": "Supply feeds all DCVs", "from_hint": "pump.P", "to_hint": "clamp_dcv.P"}
        ],
        "design_ledger": [
            {"function_id": "clamp", "realized_by": ["clamp_dcv", "clamp_hold", "clamp_cyl"]},
            {"function_id": "injection", "realized_by": ["inj_dcv", "inj_cyl"]},
            {"function_id": "ejection", "realized_by": ["eject_dcv", "eject_cyl"]},
        ],
        "catalog_gaps": [],
    }


def injection_topology() -> dict:
    plan = injection_plan()
    components = [dict(item) for item in plan["components"]]
    connections = [
        {"from_component": "tank", "from_port": "T", "to_component": "pump", "to_port": "T", "line": "suction"},
        {"from_component": "pump", "from_port": "P", "to_component": "relief", "to_port": "P", "line": "pressure"},
        {"from_component": "relief", "from_port": "T", "to_component": "tank", "to_port": "T", "line": "return"},
        {"from_component": "pump", "from_port": "P", "to_component": "clamp_dcv", "to_port": "P", "line": "pressure"},
        {"from_component": "clamp_dcv", "from_port": "T", "to_component": "tank", "to_port": "T", "line": "return"},
        {"from_component": "clamp_dcv", "from_port": "A", "to_component": "clamp_hold", "to_port": "V", "line": "work"},
        {"from_component": "clamp_hold", "from_port": "C", "to_component": "clamp_cyl", "to_port": "A", "line": "work"},
        {"from_component": "clamp_dcv", "from_port": "B", "to_component": "clamp_cyl", "to_port": "B", "line": "work"},
        {"from_component": "clamp_dcv", "from_port": "B", "to_component": "clamp_hold", "to_port": "X", "line": "pilot"},
        {"from_component": "pump", "from_port": "P", "to_component": "inj_dcv", "to_port": "P", "line": "pressure"},
        {"from_component": "inj_dcv", "from_port": "T", "to_component": "tank", "to_port": "T", "line": "return"},
        {"from_component": "inj_dcv", "from_port": "A", "to_component": "inj_cyl", "to_port": "A", "line": "work"},
        {"from_component": "inj_dcv", "from_port": "B", "to_component": "inj_cyl", "to_port": "B", "line": "work"},
        {"from_component": "pump", "from_port": "P", "to_component": "eject_dcv", "to_port": "P", "line": "pressure"},
        {"from_component": "eject_dcv", "from_port": "T", "to_component": "tank", "to_port": "T", "line": "return"},
        {"from_component": "eject_dcv", "from_port": "A", "to_component": "eject_cyl", "to_port": "A", "line": "work"},
        {"from_component": "eject_dcv", "from_port": "B", "to_component": "eject_cyl", "to_port": "B", "line": "work"},
        {"from_component": "clamp_cyl", "from_port": "A", "to_component": "locked", "to_port": "P", "line": "pressure"},
        {"from_component": "locked", "from_port": "OUT", "to_component": "logic", "to_port": "IN1", "line": "signal"},
        {"from_component": "logic", "from_port": "OUT", "to_component": "inj_dcv", "to_port": "SOL_A", "line": "signal"},
    ]
    return {
        "components": components,
        "connections": connections,
        "function_implementations": [
            {"function_id": "clamp", "component_ids": ["clamp_dcv", "clamp_hold", "clamp_cyl"]},
            {"function_id": "injection", "component_ids": ["inj_dcv", "inj_cyl"]},
            {"function_id": "ejection", "component_ids": ["eject_dcv", "eject_cyl"]},
        ],
    }


class PipelineContractTests(unittest.TestCase):
    def test_trace_like_plan_missing_two_functions_is_rejected(self):
        plan = injection_plan()
        plan["components"] = [
            item for item in plan["components"]
            if item.get("function_id") not in {"injection", "ejection"}
        ]
        plan["design_ledger"] = [plan["design_ledger"][0]]
        errors, _ = component_plan_check(plan, injection_requirements())
        self.assertTrue(any("injection" in item for item in errors))
        self.assertTrue(any("ejection" in item for item in errors))

    def test_builder_cannot_silently_drop_planned_cylinder(self):
        plan = injection_plan()
        design = injection_topology()
        design["components"] = [
            item for item in design["components"] if item["id"] != "clamp_cyl"
        ]
        design["connections"] = [
            item for item in design["connections"]
            if item["from_component"] != "clamp_cyl" and item["to_component"] != "clamp_cyl"
        ]
        restored, ids = restore_planned_components(design, plan)
        self.assertEqual(ids, ["clamp_cyl"])
        self.assertIn("clamp_cyl", {item["id"] for item in restored["components"]})
        errors, _ = topology_contract_check(restored, injection_requirements(), plan)
        self.assertTrue(any("clamp_cyl" in item for item in errors))

    def test_valid_three_function_topology_has_full_coverage(self):
        plan = injection_plan()
        plan_errors, _ = component_plan_check(plan, injection_requirements())
        topology_errors, _ = topology_contract_check(
            injection_topology(), injection_requirements(), plan
        )
        self.assertEqual(plan_errors, [])
        self.assertEqual(topology_errors, [])

    def test_zero_case_zero_flow_sizing_cannot_be_complete(self):
        topology = injection_topology()
        result = {
            "status": "complete",
            "system_design_pressure_bar": 190.0,
            "relief_setting_bar": 195.0,
            "system_flow_lpm": 0.0,
            "shaft_power_kw": 0.0,
            "operating_cases": [],
            "components": [
                {"component_id": item["id"], "ok": True}
                for item in topology["components"]
            ],
        }
        errors = sizing_contract_check(
            topology,
            {"operating_cases": []},
            result,
            injection_requirements(),
        )
        self.assertTrue(any("no explicit operating cases" in item for item in errors))

    def test_injection_phase_must_declare_clamp_as_held(self):
        sizing_plan = {
            "operating_cases": [
                {"id": "fast_close", "phase_id": "fast_close", "actuator_id": "clamp_cyl"},
                {"id": "slow_close", "phase_id": "slow_close", "actuator_id": "clamp_cyl"},
                {"id": "hold", "phase_id": "hold", "actuator_id": "clamp_cyl"},
                {"id": "open", "phase_id": "open", "actuator_id": "clamp_cyl"},
                {"id": "advance", "phase_id": "advance", "actuator_id": "inj_cyl"},
                {"id": "ejection_advance", "phase_id": "advance", "actuator_id": "eject_cyl"},
            ]
        }
        phases = [
            {"name": "fast_close", "actuator_id": "clamp_cyl"},
            {"name": "slow_close", "actuator_id": "clamp_cyl"},
            {"name": "hold", "actuator_id": "clamp_cyl"},
            {"name": "open", "actuator_id": "clamp_cyl"},
            {"name": "advance", "actuator_id": "inj_cyl"},
            {"name": "advance", "actuator_id": "eject_cyl"},
        ]
        errors = simulation_plan_contract_check(
            injection_topology(),
            sizing_plan,
            {"phases": phases},
            injection_requirements(),
        )
        self.assertTrue(any("held_actuator_ids" in item for item in errors))
        phases[4]["held_actuator_ids"] = ["clamp_cyl"]
        errors = simulation_plan_contract_check(
            injection_topology(),
            sizing_plan,
            {"phases": phases},
            injection_requirements(),
        )
        self.assertEqual(errors, [])

    def test_failed_empty_simulation_never_passes_contract(self):
        errors = simulation_result_contract_check(
            {"phases": [{"name": "advance"}]},
            {
                "status": "failed",
                "physics_status": "failed",
                "phases": [],
                "cycle_complete": False,
            },
        )
        self.assertGreaterEqual(len(errors), 3)

    def test_acceptance_force_is_scoped_to_the_correct_function(self):
        requirements = {
            "acceptance_criteria": [
                {
                    "id": "injection_force",
                    "related_function_id": "injection",
                    "metric": "force",
                    "comparator": ">=",
                    "target": {"value": 15.0, "unit": "kN"},
                    "binding": {
                        "quantity_kind": "force",
                        "verification_stage": "sizing",
                    },
                }
            ]
        }
        metrics = {
            "phase.clamp.clamp_cyl.force_kN": {
                "kind": "force",
                "value": 1600.0,
                "unit": "kN",
                "function_id": "clamp",
                "component_id": "clamp_cyl",
            },
            "phase.injection.inj_cyl.force_kN": {
                "kind": "force",
                "value": 10.0,
                "unit": "kN",
                "function_id": "injection",
                "component_id": "inj_cyl",
            },
        }
        result = evaluate(requirements, metrics, "sizing")[0]
        self.assertEqual(result["status"], "fail")
        self.assertIn("inj_cyl", result["detail"])

    def test_large_clamp_sizes_across_segmented_four_hundred_mm_stroke(self):
        topology = {
            "components": [
                {"id": "tank", "comp_type": "tank", "role": "reservoir"},
                {"id": "pump", "comp_type": "pump", "role": "supply"},
                {"id": "relief", "comp_type": "relief_valve", "role": "limit"},
                {"id": "dcv", "comp_type": "dcv", "role": "direction", "function_id": "clamp"},
                {"id": "hold", "comp_type": "pilot_check_valve", "role": "hold", "function_id": "clamp"},
                {"id": "cyl", "comp_type": "cylinder", "role": "actuator", "function_id": "clamp"},
            ],
            "connections": [],
        }
        plan = {
            "system_design_pressure_bar": 190.0,
            "max_system_pressure_bar": 200.0,
            "pump_speed_rpm": 1450.0,
            "actuator_strokes_mm": {"cyl": 400.0},
            "components": [],
            "operating_cases": [
                {
                    "id": "fast_close",
                    "phase_id": "fast_close",
                    "actuator_id": "cyl",
                    "function_id": "clamp",
                    "direction": "extend",
                    "load_N": 0.0,
                    "force_margin": 1.25,
                    "stroke_mm": 350.0,
                    "target_speed_m_s": 0.03,
                },
                {
                    "id": "slow_clamp",
                    "phase_id": "slow_close",
                    "actuator_id": "cyl",
                    "function_id": "clamp",
                    "direction": "extend",
                    "load_N": 1_500_000.0,
                    "force_margin": 1.25,
                    "stroke_mm": 50.0,
                    "target_speed_m_s": 0.002,
                },
            ],
        }
        result = run_sizing(topology, plan, injection_requirements())
        cylinder = next(
            item for item in result["components"] if item["component_id"] == "cyl"
        )
        self.assertEqual(result["status"], "complete")
        # The point of this test is the stroke aggregation, not one catalog key:
        # 350 mm of rapid approach and 50 mm of pressing are segments of ONE
        # 400 mm physical stroke, and the cylinder must carry the 1500 kN case
        # with its margin.  Asserting the achieved engineering values keeps the
        # test meaningful when the catalog gains a better-fitting part.
        self.assertEqual(cylinder["computed_requirements"]["max_stroke_mm"], 400.0)
        self.assertGreaterEqual(cylinder["achieved"]["force_kN"], 1_500.0 * 1.25)
        self.assertTrue(cylinder["ok"])

    def test_injection_molding_standard_is_identified_but_not_certified(self):
        topology = {
            "components": [{"id": "relief", "comp_type": "relief_valve"}],
            "connections": [],
        }
        sizing = {
            "components": [
                {
                    "component_id": "relief",
                    "computed_requirements": {"min_pressure_bar": 200.0},
                    "selected_params": {"P_max_bar": 315.0},
                    "achieved": {"setting_bar": 195.0},
                }
            ]
        }
        requirements = {
            "application": "hydraulic injection molding machine",
            "global_constraints": {
                "max_system_pressure": {"value": 200.0, "unit": "bar"}
            },
            "safety_requirements": [],
        }
        result = evaluate_compliance(topology, sizing, {}, requirements)
        self.assertIn("ISO 20430:2020", result["standards"])
        clause_rule = next(
            item for item in result["rules"]
            if item["rule_id"] == "MACHINE_TYPE_C_CLAUSE_VALIDATION"
        )
        self.assertEqual(clause_rule["status"], "not_evaluated")


if __name__ == "__main__":
    unittest.main()
