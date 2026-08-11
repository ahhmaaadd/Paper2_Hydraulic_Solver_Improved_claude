"""Preflight repairs the mechanically derivable and never invents a design decision.

Each test below corresponds to a failure that was observed in a live run and
cost the pipeline whole rounds -- or, in two cases, blocked it permanently.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gate_preflight as gp  # noqa: E402


def requirements(**overrides) -> dict:
    base = {
        "functions": [{
            "id": "lift", "actuator_type": "linear", "orientation": "vertical",
            "load_type": "overrunning", "total_travel": {"value": 1000, "unit": "mm"},
            "motion_phases": [
                {"name": "lifting", "speed": {"value": 0.1, "unit": "m/s"}},
                {"name": "lowering", "speed": {"value": 0.12, "unit": "m/s"}},
            ],
            "holding": {"must_hold_position": True, "retain_on_hose_burst": True},
        }],
        "derived_design_drivers": [{"capability": "load_holding", "related_function_ids": ["lift"]}],
        "safety_requirements": [{"id": "hb", "category": "hose_burst"}],
        "global_constraints": {"max_system_pressure": {"value": 250.0, "unit": "bar"}},
    }
    base.update(overrides)
    return base


def topology(connections=None) -> dict:
    return {
        "components": [
            {"id": "tank1", "comp_type": "tank"},
            {"id": "pump1", "comp_type": "pump"},
            {"id": "relief1", "comp_type": "relief_valve"},
            {"id": "dcv_lift", "comp_type": "dcv", "function_id": "lift"},
            {"id": "cbv_lift", "comp_type": "counterbalance_valve", "function_id": "lift"},
            {"id": "cyl_lift", "comp_type": "cylinder", "function_id": "lift", "config": ["vertical"]},
        ],
        "connections": connections if connections is not None else [
            {"from_component": "dcv_lift", "from_port": "A", "to_component": "cbv_lift", "to_port": "V", "line": "work"},
            {"from_component": "cbv_lift", "from_port": "C", "to_component": "cyl_lift", "to_port": "A", "line": "work"},
            {"from_component": "dcv_lift", "from_port": "B", "to_component": "cyl_lift", "to_port": "B", "line": "work"},
            {"from_component": "cbv_lift", "from_port": "X", "to_component": "dcv_lift", "to_port": "B", "line": "pilot"},
        ],
    }


class TopologyAutoRepairTests(unittest.TestCase):
    def test_power_pack_edges_with_one_correct_answer_are_wired(self):
        design = topology()
        report = gp.preflight_topology(design, requirements(), {"components": design["components"]})
        self.assertTrue(report.ok, report.errors)
        edges = {(c["from_component"], c["from_port"], c["to_component"], c["to_port"])
                 for c in design["connections"]}
        self.assertIn(("tank1", "T", "pump1", "T"), edges)
        self.assertIn(("pump1", "P", "relief1", "P"), edges)
        self.assertIn(("relief1", "T", "tank1", "T"), edges)
        self.assertIn(("dcv_lift", "T", "tank1", "T"), edges)

    def test_a_valve_wedged_between_the_C_port_and_the_cylinder_is_relocated(self):
        # Observed live: the builder put a decompression valve on the work line
        # between the holding valve and the actuator, which the gate forbids.
        # It belongs on the V side, and the flow direction must be preserved.
        design = topology(connections=[
            {"from_component": "dcv_lift", "from_port": "A", "to_component": "cbv_lift", "to_port": "V", "line": "work"},
            {"from_component": "cbv_lift", "from_port": "C", "to_component": "fcv_lift", "to_port": "P", "line": "work"},
            {"from_component": "fcv_lift", "from_port": "A", "to_component": "cyl_lift", "to_port": "A", "line": "work"},
            {"from_component": "dcv_lift", "from_port": "B", "to_component": "cyl_lift", "to_port": "B", "line": "work"},
            {"from_component": "cbv_lift", "from_port": "X", "to_component": "dcv_lift", "to_port": "B", "line": "pilot"},
        ])
        design["components"].append(
            {"id": "fcv_lift", "comp_type": "flow_control_valve", "function_id": "lift"}
        )
        report = gp.preflight_topology(design, requirements(), {"components": design["components"]})
        edges = {(c["from_component"], c["from_port"], c["to_component"], c["to_port"])
                 for c in design["connections"]}
        self.assertIn(("cbv_lift", "C", "cyl_lift", "A"), edges)
        self.assertIn(("fcv_lift", "P", "cbv_lift", "V"), edges)   # orientation preserved
        self.assertIn(("dcv_lift", "A", "fcv_lift", "A"), edges)
        self.assertTrue(report.ok, report.errors)
        self.assertTrue(any("sat between holding valve" in n for n in report.auto_repairs))

    def test_metering_hardware_the_builder_adds_is_merged_into_the_plan(self):
        # The repair prompt used to say "add the missing component" and the very
        # next gate rejected it.  A declared amendment for plumbing or metering
        # hardware is the builder's own job and is approved in place.
        design = topology()
        plan = {"components": list(design["components"])}
        design["components"].append(
            {"id": "fcv_lift", "comp_type": "flow_control_valve", "function_id": "lift"})
        design["plan_amendments"] = [{
            "component": {"id": "fcv_lift", "comp_type": "flow_control_valve",
                          "role": "meter-out throttle", "function_id": "lift"},
            "reason": "the descent speed limit cannot be met without one",
        }]
        report = gp.preflight_topology(design, requirements(), plan)
        self.assertIn("fcv_lift", {c["id"] for c in plan["components"]})
        self.assertTrue(any("amendment accepted" in n for n in report.auto_repairs))

    def test_architecture_the_builder_adds_is_refused_and_sent_to_the_planner(self):
        design = topology()
        plan = {"components": list(design["components"])}
        design["components"].append(
            {"id": "cyl_second", "comp_type": "cylinder", "function_id": "lift"})
        design["plan_amendments"] = [{
            "component": {"id": "cyl_second", "comp_type": "cylinder",
                          "role": "a second ram", "function_id": "lift"},
            "reason": "more force",
        }]
        report = gp.preflight_topology(design, requirements(), plan)
        self.assertNotIn("cyl_second", {c["id"] for c in plan["components"]})
        refusals = [f for f in report.blocking if "architecture" in f.error]
        self.assertEqual(len(refusals), 1)
        self.assertEqual(refusals[0].owner, "component_planner")

    def test_a_holding_valve_is_never_invented_by_the_repairer(self):
        design = topology()
        design["components"] = [c for c in design["components"] if c["id"] != "cbv_lift"]
        design["connections"] = [
            c for c in design["connections"] if "cbv_lift" not in (c["from_component"], c["to_component"])
        ] + [{"from_component": "dcv_lift", "from_port": "A", "to_component": "cyl_lift",
              "to_port": "A", "line": "work"}]
        report = gp.preflight_topology(design, requirements(), {"components": design["components"]})
        self.assertFalse(report.ok)
        self.assertTrue(any("holding" in e.lower() for e in report.errors))
        self.assertNotIn("counterbalance_valve", {c["comp_type"] for c in design["components"]})


class SizingPlanAutoRepairTests(unittest.TestCase):
    def _both_motions(self, **overrides) -> list[dict]:
        """One case per declared motion -- the sizing gate requires full coverage."""
        cases = [
            {"id": "lift_lifting", "phase_id": "lift_lifting", "actuator_id": "cyl_lift",
             "direction": "extend", "load_N": 30000.0, "stroke_mm": 1000.0, "target_speed_m_s": 0.1},
            {"id": "lift_lowering", "phase_id": "lift_lowering", "actuator_id": "cyl_lift",
             "direction": "retract", "load_N": -30000.0, "stroke_mm": 1000.0, "target_speed_m_s": 0.12},
        ]
        for case in cases:
            case.update(overrides)
        return cases

    def test_a_declared_motion_with_no_case_is_caught_at_sizing(self):
        # A lift table whose plan had no lowering case used to reach the
        # simulation gate before anyone noticed the machine could not come down.
        plan = {"system_design_pressure_bar": 225.0,
                "actuator_strokes_mm": {"cyl_lift": 1000.0},
                "operating_cases": self._both_motions()[:1]}
        report = gp.preflight_sizing_plan(topology(), plan, requirements())
        self.assertFalse(report.ok)
        self.assertTrue(any("lowering" in e for e in report.errors), report.errors)
        self.assertTrue(any("lift_lowering" in r for r in report.repairs), report.repairs)

    def test_a_missing_stroke_comes_from_the_declared_travel(self):
        plan = {"system_design_pressure_bar": 225.0, "operating_cases": self._both_motions()}
        report = gp.preflight_sizing_plan(topology(), plan, requirements())
        self.assertEqual(plan["actuator_strokes_mm"]["cyl_lift"], 1000.0)
        self.assertTrue(report.ok, report.errors)

    def test_a_missing_speed_target_comes_from_the_declared_motion_phase(self):
        plan = {"system_design_pressure_bar": 225.0,
                "actuator_strokes_mm": {"cyl_lift": 1000.0},
                "operating_cases": [
                    {"id": "lift_lifting", "phase_id": "lift_lifting", "actuator_id": "cyl_lift",
                     "direction": "extend", "load_N": 30000.0, "stroke_mm": 1000.0}]}
        gp.preflight_sizing_plan(topology(), plan, requirements())
        self.assertAlmostEqual(plan["operating_cases"][0]["target_speed_m_s"], 0.1)

    def test_a_design_pressure_above_the_ceiling_is_clamped_not_rejected(self):
        plan = {"system_design_pressure_bar": 400.0,
                "actuator_strokes_mm": {"cyl_lift": 1000.0},
                "operating_cases": self._both_motions()}
        report = gp.preflight_sizing_plan(topology(), plan, requirements())
        self.assertLessEqual(plan["system_design_pressure_bar"], 250.0)
        self.assertTrue(report.ok, report.errors)

    def test_case_names_are_canonicalised_onto_the_declared_motion_phases(self):
        # The sizing planner says 'raise'/'lower'; the requirements say
        # 'lifting'/'lowering'.  Two separate gates join on these tokens, and a
        # mismatch blocks a design for a naming reason.
        plan = {"system_design_pressure_bar": 225.0,
                "actuator_strokes_mm": {"cyl_lift": 1000.0},
                "operating_cases": [
                    {"id": "raise", "phase_id": "raise", "actuator_id": "cyl_lift",
                     "direction": "extend", "load_N": 30000.0, "stroke_mm": 1000.0,
                     "target_speed_m_s": 0.1},
                    {"id": "lower", "phase_id": "lower", "actuator_id": "cyl_lift",
                     "direction": "retract", "load_N": -30000.0, "stroke_mm": 1000.0,
                     "target_speed_m_s": 0.12}]}
        gp.preflight_sizing_plan(topology(), plan, requirements())
        tokens = {case["phase_id"] for case in plan["operating_cases"]}
        self.assertEqual(tokens, {"lift_lifting", "lift_lowering"})

    def test_a_load_is_never_invented(self):
        plan = {"system_design_pressure_bar": 225.0,
                "actuator_strokes_mm": {"cyl_lift": 1000.0},
                "operating_cases": [
                    {"id": "lift_lifting", "phase_id": "lift_lifting", "actuator_id": "cyl_lift",
                     "direction": "extend", "stroke_mm": 1000.0, "target_speed_m_s": 0.1}]}
        gp.preflight_sizing_plan(topology(), plan, requirements())
        self.assertIsNone(plan["operating_cases"][0].get("load_N"))


class SimulationPlanAutoRepairTests(unittest.TestCase):
    def _sizing_plan(self) -> dict:
        return {"operating_cases": [
            {"id": "lift_lifting", "phase_id": "lift_lifting", "actuator_id": "cyl_lift",
             "direction": "extend", "load_N": 30000.0, "stroke_mm": 1000.0, "target_speed_m_s": 0.1},
            {"id": "lift_lowering", "phase_id": "lift_lowering", "actuator_id": "cyl_lift",
             "direction": "retract", "load_N": -30000.0, "stroke_mm": 1000.0, "target_speed_m_s": 0.12}]}

    def test_phases_are_renamed_onto_their_sizing_cases(self):
        plan = {"phases": [
            {"name": "up", "actuator_id": "cyl_lift", "driving_side": "cap",
             "load_N": 30000.0, "stroke_mm": 1000.0},
            {"name": "down", "actuator_id": "cyl_lift", "driving_side": "rod",
             "load_N": -30000.0, "stroke_mm": 1000.0}], "scenarios": []}
        report = gp.preflight_simulation_plan(topology(), self._sizing_plan(), plan, requirements())
        self.assertEqual([p["name"] for p in plan["phases"]], ["lift_lifting", "lift_lowering"])
        self.assertTrue(report.ok, report.errors)

    def test_an_actuator_cannot_be_moving_and_held_in_the_same_phase(self):
        plan = {"phases": [
            {"name": "lift_lifting", "actuator_id": "cyl_lift", "driving_side": "cap",
             "load_N": 30000.0, "stroke_mm": 1000.0, "held_actuator_ids": ["cyl_lift"]},
            {"name": "lift_lowering", "actuator_id": "cyl_lift", "driving_side": "rod",
             "load_N": -30000.0, "stroke_mm": 1000.0}], "scenarios": []}
        report = gp.preflight_simulation_plan(topology(), self._sizing_plan(), plan, requirements())
        self.assertEqual(plan["phases"][0]["held_actuator_ids"], [])
        self.assertTrue(report.ok, report.errors)

    def test_an_ordinary_clamp_is_not_asked_to_hold_on_stored_energy(self):
        # `leakage_transient` asks whether the load holds on stored energy alone.
        # Deriving it from any long hold made every clamp -- which holds with the
        # pump running -- fail a proof its requirements never asked for. The hold
        # window supplied by the lint is an assumption, not a stated requirement.
        req = requirements(functions=[{
            "id": "clamp", "actuator_type": "linear",
            "holding": {"must_hold_position": True,
                        "hold_duration": {"value": 60.0, "unit": "s", "source": "assumed"}},
        }], safety_requirements=[])
        self.assertNotIn("leakage_transient", gp._declared_scenarios({}, req))

    def test_a_stated_power_loss_hold_is_asked_to_hold_on_stored_energy(self):
        req = requirements(functions=[{
            "id": "clamp", "actuator_type": "linear",
            "holding": {"must_hold_position": True, "hold_on_power_loss": True,
                        "hold_duration": {"value": 60.0, "unit": "s", "source": "explicit"}},
        }], safety_requirements=[{"id": "pl", "category": "power_loss_hold"}])
        self.assertIn("leakage_transient", gp._declared_scenarios({}, req))

    def test_a_volunteered_proof_the_requirements_never_asked_for_is_withdrawn(self):
        # Benchmark 1's clamp offered to prove it holds for 60 s on stored energy
        # alone. Nothing asked it to, and failing that proof blocked a design that
        # met every stated requirement.
        plan = {"phases": [
            {"name": "clamp_advance", "actuator_id": "cyl_lift", "driving_side": "cap",
             "load_N": 8000.0, "stroke_mm": 50.0}],
            "scenarios": ["power_loss_hold", "leakage_transient"]}
        notes = gp.autofix_scenarios(topology(), plan, requirements(), benchmark_id=1)
        self.assertNotIn("leakage_transient", plan["scenarios"])
        self.assertTrue(any("withdrew" in n for n in notes), notes)

    def test_a_scenario_the_benchmark_profile_requires_is_never_withdrawn(self):
        # Problem 15's profile demands `leakage_transient`; pruning it would make
        # the coverage gate unpassable.
        plan = {"phases": [], "scenarios": ["leakage_transient"]}
        gp.autofix_scenarios(topology(), plan, requirements(), benchmark_id=15)
        self.assertIn("leakage_transient", plan["scenarios"])

    def test_a_justified_scenario_is_never_withdrawn(self):
        req = requirements(safety_requirements=[{"id": "hb", "category": "hose_burst"}])
        plan = {"phases": [], "scenarios": ["runaway_on_hose_burst"]}
        gp.autofix_scenarios(topology(), plan, req, benchmark_id=None)
        self.assertIn("runaway_on_hose_burst", plan["scenarios"])

    def test_scenarios_the_requirements_state_are_declared(self):
        plan = {"phases": [
            {"name": "lift_lifting", "actuator_id": "cyl_lift", "driving_side": "cap",
             "load_N": 30000.0, "stroke_mm": 1000.0},
            {"name": "lift_lowering", "actuator_id": "cyl_lift", "driving_side": "rod",
             "load_N": -30000.0, "stroke_mm": 1000.0}], "scenarios": []}
        gp.preflight_simulation_plan(topology(), self._sizing_plan(), plan, requirements())
        self.assertIn("runaway_on_hose_burst", plan["scenarios"])
        self.assertIn("power_loss_hold", plan["scenarios"])

    def _sequenced(self):
        design = topology()
        design["components"] += [
            {"id": "dcv_drill", "comp_type": "dcv", "function_id": "drill"},
            {"id": "cyl_drill", "comp_type": "cylinder", "function_id": "drill"},
        ]
        design["components"] = [
            dict(c, function_id="clamp") if c["id"] in {"cyl_lift", "dcv_lift", "cbv_lift"} else c
            for c in design["components"]
        ]
        for c in design["components"]:
            if c["id"] == "cyl_lift":
                c["id"] = "cyl_clamp"
        req = requirements(
            functions=[{"id": "clamp", "actuator_type": "linear"},
                       {"id": "drill", "actuator_type": "linear"}],
            operational_logic={"sequence": [
                {"order": 1, "function_ids": ["clamp"]},
                {"order": 2, "function_ids": ["drill"]},
                {"order": 3, "function_ids": ["clamp"]}], "interlocks": []},
            safety_requirements=[], derived_design_drivers=[])
        return design, req

    def test_phases_are_reordered_onto_the_declared_sequence(self):
        # A clamp-and-drill cell whose phases came back drill-first failed the
        # sequence check even though every phase was right. The declared order is
        # a requirement, so restating it is bookkeeping.
        design, req = self._sequenced()
        plan = {"phases": [
            {"name": "drill_feed", "actuator_id": "cyl_drill", "driving_side": "cap",
             "load_N": 6000.0, "stroke_mm": 120.0},
            {"name": "clamp_engage", "actuator_id": "cyl_clamp", "driving_side": "cap",
             "load_N": 10000.0, "stroke_mm": 40.0},
            {"name": "clamp_release", "actuator_id": "cyl_clamp", "driving_side": "rod",
             "load_N": 500.0, "stroke_mm": 40.0},
        ], "scenarios": []}
        notes = gp.autofix_simulation_plan(design, {"operating_cases": []}, plan, req)
        self.assertEqual([p["name"] for p in plan["phases"]],
                         ["clamp_engage", "drill_feed", "clamp_release"])
        self.assertTrue(any("reordered" in n for n in notes), notes)

    def test_a_function_appearing_twice_keeps_both_of_its_phases(self):
        # One phase per step: the clamp engages at step 1 and releases at step 3,
        # and both of its phases must not be pulled onto the first step.
        design, req = self._sequenced()
        plan = {"phases": [
            {"name": "drill_feed", "actuator_id": "cyl_drill", "driving_side": "cap",
             "load_N": 6000.0, "stroke_mm": 120.0},
            {"name": "clamp_engage", "actuator_id": "cyl_clamp", "driving_side": "cap",
             "load_N": 10000.0, "stroke_mm": 40.0},
            {"name": "clamp_release", "actuator_id": "cyl_clamp", "driving_side": "rod",
             "load_N": 500.0, "stroke_mm": 40.0},
        ], "scenarios": []}
        gp.autofix_simulation_plan(design, {"operating_cases": []}, plan, req)
        self.assertEqual(len(plan["phases"]), 3)
        self.assertLess([p["name"] for p in plan["phases"]].index("drill_feed"),
                        [p["name"] for p in plan["phases"]].index("clamp_release"))

    def test_an_order_that_already_satisfies_the_sequence_is_left_alone(self):
        design, req = self._sequenced()
        original = [
            {"name": "clamp_engage", "actuator_id": "cyl_clamp", "driving_side": "cap",
             "load_N": 10000.0, "stroke_mm": 40.0},
            {"name": "drill_feed", "actuator_id": "cyl_drill", "driving_side": "cap",
             "load_N": 6000.0, "stroke_mm": 120.0},
            {"name": "clamp_release", "actuator_id": "cyl_clamp", "driving_side": "rod",
             "load_N": 500.0, "stroke_mm": 40.0},
        ]
        plan = {"phases": list(original), "scenarios": []}
        notes = gp.autofix_simulation_plan(design, {"operating_cases": []}, plan, req)
        self.assertEqual([p["name"] for p in plan["phases"]], [p["name"] for p in original])
        self.assertFalse(any("reordered" in n for n in notes), notes)

    def test_held_actuators_restate_a_declared_sequence_precondition(self):
        design = topology()
        design["components"] += [
            {"id": "dcv_drill", "comp_type": "dcv", "function_id": "drill"},
            {"id": "cyl_drill", "comp_type": "cylinder", "function_id": "drill"},
        ]
        req = requirements(operational_logic={
            "sequence": [{"order": 2, "function_ids": ["drill"],
                          "precondition": "lift is fully engaged"}],
            "interlocks": [],
        })
        plan = {"phases": [
            {"name": "drill_feed", "actuator_id": "cyl_drill", "driving_side": "cap",
             "load_N": 6000.0, "stroke_mm": 120.0}], "scenarios": []}
        gp.preflight_simulation_plan(design, {"operating_cases": []}, plan, req)
        self.assertEqual(plan["phases"][0]["held_actuator_ids"], ["cyl_lift"])


class ReportTests(unittest.TestCase):
    def test_the_signature_ignores_numeric_jitter_in_the_message(self):
        design_a = topology(connections=[])
        design_b = topology(connections=[])
        a = gp.preflight_topology(design_a, requirements(), {"components": design_a["components"]})
        b = gp.preflight_topology(design_b, requirements(), {"components": design_b["components"]})
        self.assertEqual(a.signature(), b.signature())

    def test_the_retry_block_leads_with_the_fix(self):
        design = topology()
        design["components"] = [c for c in design["components"] if c["id"] != "cbv_lift"]
        report = gp.preflight_topology(design, requirements(), {"components": design["components"]})
        block = report.as_retry_block({"components": []})
        self.assertIn("FIX:", block)
        self.assertIn("REJECTED", block)

class PhaseDiagnosisTests(unittest.TestCase):
    """A phase that does not solve must say WHY, from the flows the solver produced."""

    def _topology(self):
        design = topology()
        design["components"] += [
            {"id": "dec1", "comp_type": "decompression_valve", "function_id": "lift"},
            {"id": "tank1", "comp_type": "tank"},
        ]
        design["connections"] += [
            {"from_component": "cbv_lift", "from_port": "V", "to_component": "dec1",
             "to_port": "P", "line": "work"},
            {"from_component": "dec1", "from_port": "T", "to_component": "tank1",
             "to_port": "T", "line": "return"},
        ]
        return design

    def test_a_valve_dumping_the_pump_flow_to_tank_is_named(self):
        # Observed live: a decompression valve wired from the work line to tank
        # swallowed the entire pump delivery and the lift never moved.
        simulation = {"phases": [{
            "name": "lift_raise", "status": "infeasible", "flow_into_cyl_lpm": 7e-05,
            "branch_flows_lpm": {"pump1": 6.6, "dec1": 6.6, "cbv_lift": 0.5},
        }]}
        repairs = gp.phase_repairs(simulation, self._topology())
        self.assertTrue(any("dec1" in r and "bypass" in r for r in repairs), repairs)

    def test_a_relief_valve_is_never_blamed_for_a_stuck_actuator(self):
        # When the actuator cannot move, the pump flow goes over the relief by
        # definition. Blaming the relief reports the symptom and hides the cause.
        design = topology()
        design["components"] += [{"id": "relief1", "comp_type": "relief_valve"},
                                 {"id": "tank1", "comp_type": "tank"}]
        design["connections"] += [{"from_component": "relief1", "from_port": "T",
                                   "to_component": "tank1", "to_port": "T", "line": "return"}]
        simulation = {"phases": [{
            "name": "lift_raise", "status": "infeasible", "flow_into_cyl_lpm": 1e-06,
            "branch_flows_lpm": {"pump1": 35.0, "relief1": 35.0},
        }]}
        self.assertFalse(any("relief1" in r for r in gp.phase_repairs(simulation, design)))

    def test_a_holding_valve_passing_nothing_is_named_as_the_blocker(self):
        simulation = {"phases": [{
            "name": "lift_lower", "status": "infeasible", "flow_into_cyl_lpm": 0.0,
            "relief_open": True, "branch_flows_lpm": {"pump1": 35.0, "cbv_lift": 0.0},
        }]}
        repairs = gp.phase_repairs(simulation, topology())
        self.assertTrue(any("cbv_lift" in r and "pilot X" in r for r in repairs), repairs)

    def test_two_directional_valves_in_series_are_named_as_a_short_circuit(self):
        # Observed live: the planner gave one axis both a proportional valve and
        # a DCV, and the oil ran P->A through the first and B->T through the
        # second without ever reaching the cylinder.
        design = topology()
        design["components"].append(
            {"id": "prop1", "comp_type": "proportional_dcv", "function_id": "lift"})
        simulation = {"phases": [{
            "name": "lift_raise", "status": "infeasible", "flow_into_cyl_lpm": 1.8e-04,
            "branch_flows_lpm": {"pump1": 6.6, "prop1:P-A": 6.6, "dcv_lift:B-T": 6.6},
        }]}
        repairs = gp.phase_repairs(simulation, design)
        self.assertTrue(any("short-circuits to tank" in r for r in repairs), repairs)
        self.assertTrue(any("ONE directional element" in r for r in repairs), repairs)

    def test_a_single_directional_valve_is_not_reported_as_a_series_pair(self):
        simulation = {"phases": [{
            "name": "lift_raise", "status": "infeasible", "flow_into_cyl_lpm": 1e-04,
            "branch_flows_lpm": {"pump1": 6.6, "dcv_lift:B-T": 6.6},
        }]}
        repairs = gp.phase_repairs(simulation, topology())
        self.assertFalse(any("ONE directional element" in r for r in repairs), repairs)

    def test_a_converged_phase_produces_no_noise(self):
        simulation = {"phases": [{"name": "lift_raise", "status": "converged",
                                  "flow_into_cyl_lpm": 12.0, "branch_flows_lpm": {"pump1": 12.0}}]}
        self.assertEqual(gp.phase_repairs(simulation, topology()), [])

    def test_a_slow_phase_names_the_supply_and_the_target(self):
        simulation = {"phases": [{
            "name": "lift_raise", "status": "infeasible", "flow_into_cyl_lpm": 5.0,
            "speed_ratio_vs_target": 0.3, "branch_flows_lpm": {"pump1": 5.0},
        }]}
        repairs = gp.phase_repairs(simulation, topology())
        self.assertTrue(any("30%" in r for r in repairs), repairs)

    def test_a_runaway_phase_names_the_missing_holding_valve(self):
        simulation = {"phases": [{"name": "lift_lower", "status": "runaway",
                                  "flow_into_cyl_lpm": 12.0, "branch_flows_lpm": {}}]}
        repairs = gp.phase_repairs(simulation, topology())
        self.assertTrue(any("counterbalance" in r for r in repairs), repairs)


class ScenarioRepairTests(unittest.TestCase):
    def test_a_scenario_failure_becomes_a_design_instruction(self):
        simulation = {"safety_checks": [{
            "scenario": "power_loss_hold", "status": "fail",
            "actuators": [{"actuator": "cyl_lift", "status": "fail",
                           "predicted_drift_mm": 2.57, "limit_mm": 2.0}]}]}
        repairs = gp.scenario_repairs(simulation, requirements())
        self.assertEqual(len(repairs), 1)
        self.assertIn("2.57", repairs[0])
        self.assertIn("pilot_check_valve", repairs[0])


if __name__ == "__main__":
    unittest.main()
