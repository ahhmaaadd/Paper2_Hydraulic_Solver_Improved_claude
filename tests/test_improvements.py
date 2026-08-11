"""Regression tests for the defects found by end-to-end benchmark exercise.

Each test corresponds to a defect that the previous suite could not see,
because the previous suite tested components in isolation while these defects
lived in the interactions between them.
"""
from __future__ import annotations

import unittest

from hydraulic_engine.benchmarks import assess_profile
from hydraulic_engine.criteria import evaluate
from hydraulic_engine.duty import declared_but_not_evaluated, evaluate_emergency_manual
from pipeline_validation import (
    auto_repair_topology,
    component_plan_check,
    unplanned_components,
)
from requirements_lint import lint_requirements
from sizing_engine import run_sizing
from solver_model import run_simulation, verify_acceptance


def clamp_fixture(max_pressure_bar: float = 160.0):
    components = [
        {"id": "tank", "comp_type": "tank"},
        {"id": "pump", "comp_type": "pump"},
        {"id": "rv", "comp_type": "relief_valve"},
        {"id": "dcv", "comp_type": "dcv", "function_id": "clamp"},
        {"id": "pck", "comp_type": "pilot_check_valve", "function_id": "clamp"},
        {"id": "cyl", "comp_type": "cylinder", "function_id": "clamp"},
    ]
    connections = [
        {"from_component": "tank", "from_port": "T", "to_component": "pump", "to_port": "T"},
        {"from_component": "pump", "from_port": "P", "to_component": "rv", "to_port": "P"},
        {"from_component": "rv", "from_port": "T", "to_component": "tank", "to_port": "T"},
        {"from_component": "pump", "from_port": "P", "to_component": "dcv", "to_port": "P"},
        {"from_component": "dcv", "from_port": "T", "to_component": "tank", "to_port": "T"},
        {"from_component": "dcv", "from_port": "A", "to_component": "pck", "to_port": "V"},
        {"from_component": "pck", "from_port": "C", "to_component": "cyl", "to_port": "A"},
        {"from_component": "dcv", "from_port": "B", "to_component": "cyl", "to_port": "B"},
        {"from_component": "dcv", "from_port": "B", "to_component": "pck", "to_port": "X"},
    ]
    plan = {
        "system_design_pressure_bar": 150.0,
        "max_system_pressure_bar": max_pressure_bar,
        "pump_speed_rpm": 1450.0,
        "components": [],
        "actuator_strokes_mm": {"cyl": 50.0},
        "operating_cases": [
            {"id": "advance", "phase_id": "advance", "actuator_id": "cyl", "function_id": "clamp",
             "direction": "extend", "load_N": 8000.0, "force_margin": 1.25,
             "stroke_mm": 50.0, "target_time_s": 1.2},
            {"id": "release", "phase_id": "release", "actuator_id": "cyl", "function_id": "clamp",
             "direction": "retract", "load_N": 500.0, "force_margin": 1.25,
             "stroke_mm": 50.0, "target_time_s": 1.5},
        ],
    }
    requirements = {
        "global_constraints": {"max_system_pressure": {"value": max_pressure_bar, "unit": "bar"}},
        "functions": [{"id": "clamp", "holding": {"must_hold_position": True}}],
        "acceptance_criteria": [
            {"id": "pmax", "metric": "system_pressure", "comparator": "<=",
             "target": {"value": max_pressure_bar, "unit": "bar"},
             "binding": {"quantity_kind": "pressure", "aggregation": "max"},
             "hard_constraint": True},
        ],
    }
    return {"components": components, "connections": connections}, plan, requirements


class ReliefOverrideTests(unittest.TestCase):
    """A relief valve does not hold its setting while it passes flow."""

    def test_relief_setting_leaves_room_for_its_own_override(self):
        _, plan, requirements = clamp_fixture()
        topology, _, _ = clamp_fixture()
        sizing = run_sizing(topology, plan, requirements)
        setting = sizing["relief_setting_bar"]
        override = sizing["metrics"]["system.relief_override_bar"]["value"]
        self.assertLessEqual(setting + override, 160.0 + 1e-9)

    def test_stall_is_capped_inside_the_hard_pressure_limit(self):
        topology, plan, requirements = clamp_fixture()
        sizing = run_sizing(topology, plan, requirements)
        sim = run_simulation(topology, sizing, {"phases": [
            {"name": "advance", "actuator_id": "cyl", "driving_side": "cap",
             "load_N": 8000.0, "stroke_mm": 50.0},
            {"name": "stall", "actuator_id": "cyl", "driving_side": "cap",
             "load_N": 1e9, "stroke_mm": 0.0, "is_stall": True},
        ], "scenarios": []}, requirements)
        stall = next(p for p in sim["phases"] if p["name"] == "stall")
        self.assertTrue(stall["stall_pressure_limited"])
        self.assertLessEqual(sim["peak_system_pressure_bar"], 160.0 + 1e-6)
        checks = verify_acceptance(requirements, sim)
        self.assertEqual(next(c for c in checks if c["criterion_id"] == "pmax")["status"], "pass")

    def test_failed_stall_containment_becomes_a_safety_failure(self):
        topology, plan, requirements = clamp_fixture()
        # Force the relief above the ceiling so containment must fail.
        plan = dict(plan, relief_setting_bar=400.0)
        sizing = run_sizing(topology, plan, requirements)
        sizing["relief_setting_bar"] = 400.0
        for item in sizing["components"]:
            if item["comp_type"] == "relief_valve":
                item["achieved"] = {"setting_bar": 400.0}
        sim = run_simulation(topology, sizing, {"phases": [
            {"name": "advance", "actuator_id": "cyl", "driving_side": "cap",
             "load_N": 8000.0, "stroke_mm": 50.0},
            {"name": "stall", "actuator_id": "cyl", "driving_side": "cap",
             "load_N": 1e9, "stroke_mm": 0.0, "is_stall": True},
        ], "scenarios": []}, requirements)
        self.assertTrue(any(
            c["scenario"] == "stall_pressure_containment" and c["status"] == "fail"
            for c in sim["safety_checks"]
        ))
        self.assertEqual(sim["status"], "failed")


class LeakageDataTests(unittest.TestCase):
    """The power-loss drift check must be reachable, not permanently unknown."""

    def test_catalog_supplies_leakage_for_holding_hardware(self):
        from component_catalog import CATALOG
        for key, part in CATALOG.items():
            if part["type"] in {"cylinder", "counterbalance_valve"}:
                params = part.get("params") or {}
                self.assertIsNotNone(
                    params.get("internal_leakage_ml_min"),
                    f"{key} has no leakage figure, so drift can never be computed",
                )

    def test_planner_leakage_assumption_reaches_the_result(self):
        topology, plan, requirements = clamp_fixture()
        plan = dict(plan, components=[{"component_id": "cyl", "assumed_leakage_lpm": 0.01}])
        sizing = run_sizing(topology, plan, requirements)
        cyl = next(c for c in sizing["components"] if c["component_id"] == "cyl")
        self.assertEqual(cyl["computed_requirements"]["assumed_leakage_lpm"], 0.01)


class ScopeBindingTests(unittest.TestCase):
    """A criterion bound to one phase must not be verified against another."""

    def test_exact_phase_binding_wins_over_a_substring_match(self):
        requirements = {"acceptance_criteria": [{
            "id": "lift_speed", "metric": "speed", "comparator": "<=",
            "target": {"value": 0.1, "unit": "m/s"},
            "binding": {"quantity_kind": "speed", "phase_id": "lift"},
            "hard_constraint": True,
        }]}
        metrics = {
            "phase.lift.speed_m_s": {"kind": "speed", "value": 0.09, "unit": "m/s", "phase_id": "lift"},
            "phase.lift1.speed_m_s": {"kind": "speed", "value": 5.0, "unit": "m/s", "phase_id": "lift1"},
        }
        result = evaluate(requirements, metrics, "simulation")[0]
        self.assertEqual(result["status"], "pass")
        self.assertIn("phase.lift.speed_m_s", result["detail"])


class DeclaredScenarioTests(unittest.TestCase):
    """Writing a scenario token is not the same as analysing it."""

    def test_unconsumed_scenario_is_reported_not_credited(self):
        reported = declared_but_not_evaluated({"scenarios": ["duty_cycle"]}, set())
        self.assertEqual(reported[0]["status"], "declared_not_evaluated")

    def test_benchmark_gate_does_not_credit_an_unevaluated_declaration(self):
        topology = {"components": [
            {"id": "rv", "comp_type": "relief_valve"},
            {"id": "cyl", "comp_type": "cylinder", "function_id": "push"},
        ]}
        plan = {"phases": [{"name": "push", "actuator_id": "cyl"}], "scenarios": ["duty_cycle"]}
        # Declared but never evaluated -> the mode must still be missing.
        bare = assess_profile(3, topology, plan, evaluated_scenarios=set())
        self.assertIn("duty_cycle", bare["missing_analysis_modes"])
        self.assertIn("duty_cycle", bare["declared_but_unevaluated_modes"])
        # Evaluated -> credited.
        backed = assess_profile(3, topology, plan, evaluated_scenarios={"duty_cycle"})
        self.assertNotIn("duty_cycle", backed["missing_analysis_modes"])

    def test_emergency_manual_requires_a_manual_path(self):
        powered_only = {"components": [{"id": "dcv", "comp_type": "dcv", "role": "solenoid control"}]}
        self.assertEqual(evaluate_emergency_manual(powered_only, {})["status"], "fail")
        with_manual = {"components": [
            {"id": "dcv", "comp_type": "dcv", "role": "solenoid control"},
            {"id": "bleed", "comp_type": "flow_control_valve",
             "role": "manual emergency lowering bleed"},
        ]}
        self.assertEqual(evaluate_emergency_manual(with_manual, {})["status"], "pass")


class TopologyRepairTests(unittest.TestCase):
    """Mechanical defects with one correct fix must not cost an LLM round."""

    def test_inverted_holding_valve_intent_is_rejected_at_plan_time(self):
        plan = {
            "components": [
                {"id": "pump1", "comp_type": "pump", "function_id": "system"},
                {"id": "tank1", "comp_type": "tank", "function_id": "system"},
                {"id": "relief1", "comp_type": "relief_valve", "function_id": "system"},
                {"id": "dcv1", "comp_type": "dcv", "function_id": "lift"},
                {"id": "cyl1", "comp_type": "cylinder", "function_id": "lift"},
                {"id": "cbv1", "comp_type": "counterbalance_valve", "function_id": "lift"},
            ],
            "connection_intent": [
                {"from_hint": "dcv1.A", "to_hint": "cbv1.C"},
                {"from_hint": "cbv1.V", "to_hint": "cyl1.B"},
            ],
            "design_ledger": [{"function_id": "lift", "components": ["cyl1"]}],
        }
        requirements = {"functions": [
            {"id": "lift", "actuator_type": "linear",
             "holding": {"must_hold_position": True}},
        ]}
        errors, _ = component_plan_check(plan, requirements)
        self.assertTrue(any("port C must bolt to the actuator" in e.lower() or
                            "port c must bolt to the actuator" in e.lower() for e in errors))

    def test_dangling_pilot_is_repaired_deterministically(self):
        design = {
            "components": [
                {"id": "dcv1", "comp_type": "dcv", "function_id": "lift"},
                {"id": "cyl1", "comp_type": "cylinder", "function_id": "lift"},
                {"id": "cbv1", "comp_type": "counterbalance_valve", "function_id": "lift"},
            ],
            "connections": [
                {"from_component": "dcv1", "from_port": "A", "to_component": "cbv1", "to_port": "V"},
                {"from_component": "cbv1", "from_port": "C", "to_component": "cyl1", "to_port": "A"},
                {"from_component": "cyl1", "from_port": "B", "to_component": "dcv1", "to_port": "B"},
            ],
        }
        repaired, notes = auto_repair_topology(design, {})
        self.assertTrue(notes)
        self.assertTrue(any(
            conn.get("from_component") == "cbv1" and conn.get("from_port") == "X"
            for conn in repaired["connections"]
        ))

    def test_invented_component_is_reported(self):
        design = {"components": [{"id": "a"}, {"id": "b"}]}
        plan = {"components": [{"id": "a"}]}
        self.assertEqual(unplanned_components(design, plan), ["b"])


class RequirementsLintTests(unittest.TestCase):
    """Gates that key off dropped fields must not silently never fire."""

    def test_pressure_ceiling_gains_an_acceptance_criterion(self):
        spec = {"global_constraints": {"max_system_pressure": {"value": 200, "unit": "bar"}},
                "acceptance_criteria": [
                    {"id": "force", "metric": "force", "comparator": ">=",
                     "target": {"value": 1500, "unit": "kN"}}]}
        linted, notes = lint_requirements(spec)
        self.assertEqual(len(linted["acceptance_criteria"]), 2)
        self.assertTrue(any("pressure ceiling" in n for n in notes))

    def test_sequence_precondition_becomes_an_interlock(self):
        spec = {"operational_logic": {"sequence": [
            {"order": 1, "function_ids": ["clamp"]},
            {"order": 2, "function_ids": ["inject"], "precondition": "clamp is holding"},
        ], "interlocks": []}}
        linted, _ = lint_requirements(spec)
        self.assertEqual(len(linted["operational_logic"]["interlocks"]), 1)

    def test_two_stage_motion_derives_a_special_mode(self):
        spec = {"functions": [{"id": "clamp", "motion_phases": [
            {"name": "close_fast"}, {"name": "close_slow"}]}]}
        linted, _ = lint_requirements(spec)
        self.assertIn("two_speed_force_switching", linted["functions"][0]["special_modes"])

    def test_lint_never_invents_an_absent_limit(self):
        spec = {"global_constraints": {}, "acceptance_criteria": []}
        linted, _ = lint_requirements(spec)
        self.assertEqual(linted["acceptance_criteria"], [])

    def test_a_criterion_bound_to_a_bare_motion_name_is_made_exact(self):
        # Phases are named <function_id>_<motion>, so a criterion bound to phase
        # "lift" substring-matched every phase of a function called
        # "lift_table_actuation" -- and with aggregation "max" the lift-time
        # criterion was judged against the dwell and failed.
        spec = {"functions": [{"id": "lift_table_actuation", "motion_phases": [
                    {"name": "lift"}, {"name": "hold"}, {"name": "lower"}]}],
                "acceptance_criteria": [{
                    "id": "criteria_1", "metric": "time_to_target_height", "comparator": "<=",
                    "target": {"value": 8.0, "unit": "s"},
                    "binding": {"quantity_kind": "phase_time", "phase_id": "lift",
                                "aggregation": "max"}}]}
        linted, notes = lint_requirements(spec)
        self.assertEqual(
            linted["acceptance_criteria"][0]["binding"]["phase_id"], "lift_table_actuation_lift")
        self.assertTrue(any("bound it to the exact phase" in n for n in notes), notes)

    def test_an_ambiguous_motion_name_is_left_alone(self):
        # The same motion name on two functions cannot be resolved to one phase.
        spec = {"functions": [
                    {"id": "clamp", "motion_phases": [{"name": "advance"}]},
                    {"id": "drill", "motion_phases": [{"name": "advance"}]}],
                "acceptance_criteria": [{
                    "id": "c1", "metric": "advance_time", "comparator": "<=",
                    "target": {"value": 2.0, "unit": "s"},
                    "binding": {"quantity_kind": "phase_time", "phase_id": "advance"}}]}
        linted, _ = lint_requirements(spec)
        self.assertEqual(linted["acceptance_criteria"][0]["binding"]["phase_id"], "advance")

    def test_an_already_exact_binding_is_untouched(self):
        spec = {"functions": [{"id": "lift", "motion_phases": [{"name": "lift_raise"}]}],
                "acceptance_criteria": [{
                    "id": "c1", "metric": "raise_time", "comparator": "<=",
                    "target": {"value": 8.0, "unit": "s"},
                    "binding": {"quantity_kind": "phase_time", "phase_id": "lift_raise"}}]}
        linted, _ = lint_requirements(spec)
        self.assertEqual(linted["acceptance_criteria"][0]["binding"]["phase_id"], "lift_raise")

    def test_a_hold_with_no_duration_gets_a_recorded_verification_window(self):
        # Without a duration the power-loss drift check can only ever report
        # `not_evaluated`, so the design proceeds looking safe because nothing was
        # measured.  The window is a verification choice, not a performance
        # target, so it is supplied and recorded as an assumption.
        spec = {"functions": [{"id": "clamp", "holding": {"must_hold_position": True}}]}
        linted, notes = lint_requirements(spec)
        holding = linted["functions"][0]["holding"]
        self.assertEqual(holding["hold_duration"]["value"], 60.0)
        self.assertEqual(holding["hold_duration"]["source"], "assumed")
        self.assertEqual(holding["drift_tolerance"]["value"], 2.0)
        self.assertTrue(any("assumed 60 s" in n for n in notes))
        self.assertTrue(any("hold" in a["id"] for a in linted["assumptions"]))

    def test_a_stated_hold_duration_is_never_overwritten(self):
        spec = {"functions": [{"id": "clamp", "holding": {
            "hold_on_power_loss": True,
            "hold_duration": {"value": 300.0, "unit": "s", "source": "explicit"},
            "drift_tolerance": {"value": 0.5, "unit": "mm", "source": "explicit"}}}]}
        linted, _ = lint_requirements(spec)
        holding = linted["functions"][0]["holding"]
        self.assertEqual(holding["hold_duration"]["value"], 300.0)
        self.assertEqual(holding["drift_tolerance"]["value"], 0.5)

    def test_a_function_with_no_holding_claim_gains_nothing(self):
        spec = {"functions": [{"id": "pusher", "holding": {}}]}
        linted, _ = lint_requirements(spec)
        self.assertEqual(linted["functions"][0]["holding"], {})

    def test_no_creep_gets_a_tight_but_achievable_threshold(self):
        # `no_creep` means no PERCEPTIBLE movement.  Read literally it becomes a
        # 0.000 mm limit that no real seat can meet, so the drift check could
        # never pass however good the design was -- observed live on benchmark 1.
        spec = {"functions": [{"id": "lift", "holding": {
            "must_hold_position": True, "no_creep": True}}]}
        linted, notes = lint_requirements(spec)
        tolerance = linted["functions"][0]["holding"]["drift_tolerance"]
        self.assertGreater(tolerance["value"], 0.0)
        self.assertLess(tolerance["value"], 1.0)      # tighter than an ordinary hold
        self.assertEqual(tolerance["source"], "assumed")
        self.assertTrue(any("perceptible" in n for n in notes))
        self.assertTrue(any("no_creep_threshold" in a["id"] for a in linted["assumptions"]))

    def test_a_no_creep_function_is_held_to_a_tighter_limit_than_an_ordinary_one(self):
        def tolerance_for(**holding):
            spec = {"functions": [{"id": "f", "holding": {"must_hold_position": True, **holding}}]}
            return lint_requirements(spec)[0]["functions"][0]["holding"]["drift_tolerance"]["value"]

        self.assertLess(tolerance_for(no_creep=True), tolerance_for())


class MultiAxisTests(unittest.TestCase):
    """Concurrent axes must share one supply instead of each taking all of it."""

    def _platform(self):
        components = [
            {"id": "tank", "comp_type": "tank"},
            {"id": "pump", "comp_type": "pump"},
            {"id": "rv", "comp_type": "relief_valve"},
            {"id": "pdcv1", "comp_type": "proportional_dcv", "function_id": "lift1"},
            {"id": "pdcv2", "comp_type": "proportional_dcv", "function_id": "lift2"},
            {"id": "cb1", "comp_type": "counterbalance_valve", "function_id": "lift1"},
            {"id": "cb2", "comp_type": "counterbalance_valve", "function_id": "lift2"},
            {"id": "cyl1", "comp_type": "cylinder", "function_id": "lift1"},
            {"id": "cyl2", "comp_type": "cylinder", "function_id": "lift2"},
            {"id": "pos1", "comp_type": "position_sensor", "function_id": "lift1"},
            {"id": "pos2", "comp_type": "position_sensor", "function_id": "lift2"},
            {"id": "ctrl", "comp_type": "controller"},
        ]
        connections = [
            {"from_component": "tank", "from_port": "T", "to_component": "pump", "to_port": "T"},
            {"from_component": "pump", "from_port": "P", "to_component": "rv", "to_port": "P"},
            {"from_component": "rv", "from_port": "T", "to_component": "tank", "to_port": "T"},
        ]
        for valve, cyl, cb in (("pdcv1", "cyl1", "cb1"), ("pdcv2", "cyl2", "cb2")):
            connections += [
                {"from_component": "pump", "from_port": "P", "to_component": valve, "to_port": "P"},
                {"from_component": valve, "from_port": "T", "to_component": "tank", "to_port": "T"},
                {"from_component": valve, "from_port": "A", "to_component": cb, "to_port": "V"},
                {"from_component": cb, "from_port": "C", "to_component": cyl, "to_port": "A"},
                {"from_component": valve, "from_port": "B", "to_component": cyl, "to_port": "B"},
                {"from_component": valve, "from_port": "B", "to_component": cb, "to_port": "X"},
            ]
        load1, load2 = 0.6 * 2000 * 9.81, 0.4 * 2000 * 9.81
        plan = {
            "system_design_pressure_bar": 200.0, "max_system_pressure_bar": 210.0,
            "pump_speed_rpm": 1450.0, "components": [],
            "actuator_strokes_mm": {"cyl1": 1200.0, "cyl2": 1200.0},
            "simultaneous_functions": True,
            "operating_cases": [
                {"id": "lift1", "phase_id": "lift", "actuator_id": "cyl1", "function_id": "lift1",
                 "direction": "extend", "load_N": load1, "force_margin": 1.25,
                 "stroke_mm": 1200.0, "target_speed_m_s": 0.08, "simultaneous_group": "lift"},
                {"id": "lift2", "phase_id": "lift", "actuator_id": "cyl2", "function_id": "lift2",
                 "direction": "extend", "load_N": load2, "force_margin": 1.25,
                 "stroke_mm": 1200.0, "target_speed_m_s": 0.08, "simultaneous_group": "lift"},
            ],
        }
        requirements = {
            "global_constraints": {"max_system_pressure": {"value": 210.0, "unit": "bar"}},
            "functions": [{"id": "lift1", "holding": {"must_hold_position": True}},
                          {"id": "lift2", "holding": {"must_hold_position": True}}],
            "acceptance_criteria": [],
        }
        return {"components": components, "connections": connections}, plan, requirements, load1, load2

    def test_concurrent_design_selects_a_variable_displacement_pump(self):
        topology, plan, requirements, _, _ = self._platform()
        sizing = run_sizing(topology, plan, requirements)
        pump = next(c for c in sizing["components"] if c["comp_type"] == "pump")
        self.assertTrue(pump["selected_params"].get("variable_displacement"))

    def test_both_axes_reach_the_commanded_speed(self):
        topology, plan, requirements, load1, load2 = self._platform()
        sizing = run_sizing(topology, plan, requirements)
        sim = run_simulation(topology, sizing, {"phases": [{
            "name": "lift", "actuator_ids": ["cyl1", "cyl2"], "driving_side": "cap",
            "loads_N": {"cyl1": load1, "cyl2": load2}, "stroke_mm": 1200.0,
            "synchronization_tolerance_mm": 5.0, "control_strategy": "closed_loop_position",
        }], "scenarios": []}, requirements)
        phase = sim["phases"][0]
        self.assertEqual(phase["status"], "converged")
        for sub in phase["actuator_results"]:
            self.assertAlmostEqual(sub["velocity_m_s"], 0.08, places=3)


class SimulationGuardTests(unittest.TestCase):
    """Physically meaningless results must never be reported as converged."""

    def test_phase_is_refused_when_the_supply_was_never_sized(self):
        topology, plan, requirements = clamp_fixture()
        sizing = run_sizing(topology, plan, requirements)
        for item in sizing["components"]:
            if item["comp_type"] == "pump":
                item["ok"] = False
        sim = run_simulation(topology, sizing, {"phases": [
            {"name": "advance", "actuator_id": "cyl", "driving_side": "cap",
             "load_N": 8000.0, "stroke_mm": 50.0},
        ], "scenarios": []}, requirements)
        self.assertEqual(sim["phases"][0]["status"], "clarification_required")
        self.assertFalse(sim["cycle_complete"])

    def test_grossly_off_target_speed_does_not_pass_as_converged(self):
        topology, plan, requirements = clamp_fixture()
        sizing = run_sizing(topology, plan, requirements)
        sim = run_simulation(topology, sizing, {"phases": [
            {"name": "advance", "actuator_id": "cyl", "driving_side": "cap",
             "load_N": 8000.0, "stroke_mm": 50.0, "target_speed_m_s": 0.001},
        ], "scenarios": []}, requirements)
        phase = sim["phases"][0]
        self.assertTrue(phase.get("off_target"))
        self.assertTrue(phase.get("uncontrolled_overspeed"))

    def test_a_phase_far_slower_than_intended_fails(self):
        topology, plan, requirements = clamp_fixture()
        sizing = run_sizing(topology, plan, requirements)
        sim = run_simulation(topology, sizing, {"phases": [
            {"name": "advance", "actuator_id": "cyl", "driving_side": "cap",
             "load_N": 8000.0, "stroke_mm": 50.0, "target_speed_m_s": 5.0},
        ], "scenarios": []}, requirements)
        phase = sim["phases"][0]
        self.assertTrue(phase.get("off_target"))
        self.assertFalse(phase["cycle_complete"])


class LineScopeTests(unittest.TestCase):
    """A valve is sized for the line it sits on, not its function's worst case."""

    def test_rod_side_valve_is_not_sized_for_cap_side_flow(self):
        components = [
            {"id": "tank", "comp_type": "tank"},
            {"id": "pump", "comp_type": "pump"},
            {"id": "rv", "comp_type": "relief_valve"},
            {"id": "dcv", "comp_type": "dcv", "function_id": "press"},
            {"id": "seq", "comp_type": "sequence_valve", "function_id": "press"},
            {"id": "cyl", "comp_type": "cylinder", "function_id": "press"},
        ]
        connections = [
            {"from_component": "tank", "from_port": "T", "to_component": "pump", "to_port": "T"},
            {"from_component": "pump", "from_port": "P", "to_component": "rv", "to_port": "P"},
            {"from_component": "rv", "from_port": "T", "to_component": "tank", "to_port": "T"},
            {"from_component": "pump", "from_port": "P", "to_component": "dcv", "to_port": "P"},
            {"from_component": "dcv", "from_port": "T", "to_component": "tank", "to_port": "T"},
            {"from_component": "dcv", "from_port": "A", "to_component": "cyl", "to_port": "A"},
            {"from_component": "dcv", "from_port": "B", "to_component": "cyl", "to_port": "B"},
            {"from_component": "seq", "from_port": "P", "to_component": "cyl", "to_port": "B"},
            {"from_component": "seq", "from_port": "A", "to_component": "tank", "to_port": "T"},
        ]
        plan = {
            "system_design_pressure_bar": 240.0, "max_system_pressure_bar": 250.0,
            "pump_speed_rpm": 1800.0, "components": [],
            "actuator_strokes_mm": {"cyl": 500.0},
            "operating_cases": [
                {"id": "rapid", "phase_id": "rapid", "actuator_id": "cyl", "function_id": "press",
                 "direction": "extend", "load_N": 5000.0, "force_margin": 1.1,
                 "stroke_mm": 400.0, "target_speed_m_s": 0.25, "mode": "regenerative"},
            ],
        }
        requirements = {
            "global_constraints": {"max_system_pressure": {"value": 250.0, "unit": "bar"}},
            "functions": [{"id": "press"}], "acceptance_criteria": [],
        }
        sizing = run_sizing({"components": components, "connections": connections},
                            plan, requirements)
        seq = next(c for c in sizing["components"] if c["component_id"] == "seq")
        cyl = next(c for c in sizing["components"] if c["component_id"] == "cyl")
        cap_inlet = next(
            c["required_inlet_flow_lpm"] for c in sizing["operating_cases"] if c["id"] == "rapid"
        )
        self.assertEqual(seq["computed_requirements"]["line_side"], "rod")
        # The rod-side element must not inherit the cap-side inlet demand.
        self.assertLess(seq["computed_requirements"]["min_flow_lpm"], cap_inlet)
        self.assertTrue(cyl["ok"])


class PrefillTests(unittest.TestCase):
    """A prefill valve lets the pump be sized for pressing, not approach."""

    def test_prefill_removes_the_approach_volume_from_pump_duty(self):
        components = [
            {"id": "tank", "comp_type": "tank"},
            {"id": "pump", "comp_type": "pump"},
            {"id": "rv", "comp_type": "relief_valve"},
            {"id": "dcv", "comp_type": "dcv", "function_id": "clamp"},
            {"id": "prefill", "comp_type": "prefill_valve", "function_id": "clamp"},
            {"id": "cyl", "comp_type": "cylinder", "function_id": "clamp"},
        ]
        connections = [
            {"from_component": "tank", "from_port": "T", "to_component": "pump", "to_port": "T"},
            {"from_component": "pump", "from_port": "P", "to_component": "rv", "to_port": "P"},
            {"from_component": "rv", "from_port": "T", "to_component": "tank", "to_port": "T"},
            {"from_component": "pump", "from_port": "P", "to_component": "dcv", "to_port": "P"},
            {"from_component": "dcv", "from_port": "T", "to_component": "tank", "to_port": "T"},
            {"from_component": "dcv", "from_port": "A", "to_component": "cyl", "to_port": "A"},
            {"from_component": "dcv", "from_port": "B", "to_component": "cyl", "to_port": "B"},
            {"from_component": "prefill", "from_port": "C", "to_component": "cyl", "to_port": "A"},
            {"from_component": "prefill", "from_port": "T", "to_component": "tank", "to_port": "T"},
        ]
        plan = {
            "system_design_pressure_bar": 190.0, "max_system_pressure_bar": 200.0,
            "pump_speed_rpm": 1450.0, "components": [],
            "actuator_strokes_mm": {"cyl": 400.0},
            "operating_cases": [
                {"id": "close_fast", "phase_id": "close_fast", "actuator_id": "cyl",
                 "function_id": "clamp", "direction": "extend", "load_N": 20000.0,
                 "force_margin": 1.1, "stroke_mm": 360.0, "target_speed_m_s": 0.3,
                 "mode": "prefill"},
                {"id": "close_slow", "phase_id": "close_slow", "actuator_id": "cyl",
                 "function_id": "clamp", "direction": "extend", "load_N": 1500000.0,
                 "force_margin": 1.15, "stroke_mm": 40.0, "target_speed_m_s": 0.02},
            ],
        }
        requirements = {
            "global_constraints": {"max_system_pressure": {"value": 200.0, "unit": "bar"}},
            "functions": [{"id": "clamp"}], "acceptance_criteria": [],
        }
        sizing = run_sizing({"components": components, "connections": connections},
                            plan, requirements)
        approach = next(c for c in sizing["operating_cases"] if c["id"] == "close_fast")
        self.assertTrue(approach["supplied_by_prefill"])
        # Pump duty follows the pressing case, not the far larger approach case.
        self.assertLess(sizing["system_flow_lpm"], approach["pump_flow_before_prefill_lpm"])


class StructuredOutputSchemaTests(unittest.TestCase):
    """Ensure every response model can be expressed in strict JSON Schema."""

    LLM_FACING = [
        "RequirementsSpec", "CritiqueResult", "ResearchPlan", "TaskFinding",
        "ResearchSynthesis", "DesignBrief", "ComponentPlan", "TopologyDesign",
        "TopologyReview", "SizingPlan", "SizingReview", "SimulationPlan",
        "SimulationReview",
    ]

    @staticmethod
    def _free_form_objects(node, path, defs, seen):
        """Yield paths of objects strict structured outputs cannot represent."""
        found = []
        if not isinstance(node, dict):
            return found
        if "$ref" in node:
            name = node["$ref"].split("/")[-1]
            if name in seen:
                return found
            return StructuredOutputSchemaTests._free_form_objects(
                defs.get(name, {}), path, defs, seen | {name}
            )
        if node.get("type") == "object":
            extra = node.get("additionalProperties")
            if extra not in (False, None) or ("properties" not in node and extra is None):
                found.append(path)
            for key, value in (node.get("properties") or {}).items():
                found += StructuredOutputSchemaTests._free_form_objects(
                    value, f"{path}.{key}", defs, seen
                )
        for key in ("items", "anyOf", "oneOf", "allOf"):
            sub = node.get(key)
            if isinstance(sub, list):
                for item in sub:
                    found += StructuredOutputSchemaTests._free_form_objects(item, path, defs, seen)
            elif isinstance(sub, dict):
                found += StructuredOutputSchemaTests._free_form_objects(
                    sub, f"{path}[]", defs, seen
                )
        return found

    def test_no_llm_facing_model_uses_an_arbitrary_key_map(self):
        import schema as schema_module

        offenders = {}
        for name in self.LLM_FACING:
            model = getattr(schema_module, name)
            document = model.model_json_schema()
            paths = self._free_form_objects(
                document, name, document.get("$defs", {}), set()
            )
            if paths:
                offenders[name] = paths
        self.assertEqual(
            offenders, {},
            "These fields cannot be expressed in OpenAI strict structured outputs. "
            "Carry them as a list of explicit {key, value} objects and convert them "
            "back with schema.normalize_plan_maps().",
        )

    def test_pair_lists_normalise_to_the_maps_the_engine_expects(self):
        from schema import normalize_plan_maps

        plan = normalize_plan_maps({
            "actuator_strokes": [{"actuator_id": "cyl", "stroke_mm": 50.0}],
            "phases": [{
                "name": "lift",
                "loads_per_actuator": [{"actuator_id": "c1", "load_N": 100.0}],
                "component_state_list": [{"component_id": "dcv", "state": "extend"}],
            }],
        })
        self.assertEqual(plan["actuator_strokes_mm"], {"cyl": 50.0})
        self.assertEqual(plan["phases"][0]["loads_N"], {"c1": 100.0})
        self.assertEqual(plan["phases"][0]["component_states"], {"dcv": "extend"})

    def test_normalisation_is_idempotent_and_keeps_explicit_dicts(self):
        from schema import normalize_plan_maps

        original = {"actuator_strokes_mm": {"cyl": 42.0}}
        self.assertEqual(normalize_plan_maps(original), original)
        merged = normalize_plan_maps({
            "actuator_strokes": [{"actuator_id": "cyl", "stroke_mm": 1.0}],
            "actuator_strokes_mm": {"cyl": 99.0},
        })
        self.assertEqual(merged["actuator_strokes_mm"]["cyl"], 99.0)


if __name__ == "__main__":
    unittest.main()
