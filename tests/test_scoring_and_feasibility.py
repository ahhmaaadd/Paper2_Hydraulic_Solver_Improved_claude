"""Regressions for the faults that produced 1/22 in the 2026-08-04 benchmark run.

Every failure fixed here marked a *correct* design as wrong, or blocked a design
the engine could have judged.  Each test is anchored to the number the live run
actually reported, so the test fails again the moment the behaviour returns.

Where a saved artifact makes the case sharper than a hand-built fixture -- an
acceptance criterion the extractor really wrote, a netlist the builder really
emitted -- the artifact is used and the test skips if the run directory has been
removed.  The rest are minimal fixtures that keep testing the rule after the
prompts and the catalog move on.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gate_preflight import _is_working_pressure, autofix_sizing_plan  # noqa: E402
from hydraulic_engine.criteria import evaluate  # noqa: E402
from hydraulic_engine.feasibility import assess, catalog_envelope  # noqa: E402
from hydraulic_engine.transient import safety_scenarios  # noqa: E402
from hydraulic_engine.units import bridged, dimension  # noqa: E402
from pipeline_validation import simulation_plan_contract_check  # noqa: E402
from sizing_engine import _select_capacity, run_sizing, check_acceptance  # noqa: E402
from solver_model import run_simulation  # noqa: E402


RUN = Path(__file__).resolve().parents[1] / "runs" / "20260804-003954"


def artifact(problem: str) -> dict:
    path = RUN / problem / "state.json"
    if not path.exists():
        raise unittest.SkipTest(f"saved run artifact {path} is not present")
    return json.loads(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# A1 -- a system-pressure criterion binds to the pressure it is about          #
# --------------------------------------------------------------------------- #
class PressureCriterionBinding(unittest.TestCase):
    #: The four pressure metrics b19's sizing produced.  Design pressure was
    #: exactly the 250 bar asked for; the criterion aggregated all four with
    #: `mean` and reported 200.849 bar, failing the machine on its own target.
    METRICS = {
        "system.design_pressure_bar": {"kind": "pressure", "value": 250.0, "unit": "bar", "role": "nominal"},
        "system.relief_setting_bar": {"kind": "pressure", "value": 275.0, "unit": "bar", "role": "ceiling"},
        "system.relief_override_bar": {"kind": "pressure_drop", "value": 1.698, "unit": "bar"},
        "system.relief_limited_pressure_bar": {"kind": "pressure", "value": 276.698, "unit": "bar", "role": "ceiling"},
    }

    def _check(self, metric: str, aggregation: str, target: float, comparator: str = "approx") -> dict:
        requirements = {"acceptance_criteria": [{
            "id": "ac", "metric": metric, "comparator": comparator,
            "target": {"value": target, "unit": "bar"},
            "hard_constraint": False, "relative_tolerance": 0.0, "absolute_tolerance": 0.0,
            "binding": {"quantity_kind": "pressure", "aggregation": aggregation,
                        "verification_stage": "sizing"},
        }]}
        return evaluate(requirements, self.METRICS, "sizing")[0]

    def test_nominal_criterion_takes_the_working_pressure(self):
        for aggregation in ("mean", "max", "worst", "min"):
            with self.subTest(aggregation=aggregation):
                result = self._check("nominal_system_pressure", aggregation, 250.0)
                self.assertTrue(result["passed"], result)
                self.assertEqual(result["achieved"], "250.0 bar")

    def test_ceiling_criterion_still_takes_the_relief_limited_pressure(self):
        result = self._check("max_system_pressure", "max", 276.698, comparator="<=")
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["achieved"], "276.698 bar")

    def test_pressure_drop_is_never_a_candidate(self):
        # The 1.698 bar override is a pressure DIFFERENCE.  Averaged in, it is
        # what turned a 200 bar machine's working pressure into 160 bar.
        result = self._check("working_pressure", "mean", 250.0)
        self.assertNotIn("1.698", str(result["achieved"]))
        self.assertTrue(result["passed"], result)


# --------------------------------------------------------------------------- #
# A2 -- "about 250 bar" is not exact equality                                  #
# --------------------------------------------------------------------------- #
class ApproxToleranceFloor(unittest.TestCase):
    def _evaluate(self, achieved: float, target: float, relative_tolerance: float) -> dict:
        requirements = {"acceptance_criteria": [{
            "id": "ac", "metric": "working_pressure", "comparator": "approx",
            "target": {"value": target, "unit": "bar"},
            "hard_constraint": False, "relative_tolerance": relative_tolerance,
            "binding": {"quantity_kind": "pressure", "verification_stage": "sizing"},
        }]}
        metrics = {"system.design_pressure_bar": {
            "kind": "pressure", "value": achieved, "unit": "bar", "role": "nominal"}}
        return evaluate(requirements, metrics, "sizing")[0]

    def test_zero_tolerance_approx_still_allows_a_band(self):
        # b22: 247.789 bar against "about 250 bar", written with tolerance 0.
        self.assertTrue(self._evaluate(247.789, 250.0, 0.0)["passed"])

    def test_the_band_is_not_unlimited(self):
        self.assertFalse(self._evaluate(200.0, 250.0, 0.0)["passed"])

    def test_a_stated_tolerance_larger_than_the_floor_still_wins(self):
        self.assertTrue(self._evaluate(225.0, 250.0, 0.1)["passed"])


# --------------------------------------------------------------------------- #
# A3 -- boolean, percentage and angular targets                                #
# --------------------------------------------------------------------------- #
class DimensionlessTargets(unittest.TestCase):
    def test_units_have_dimensions(self):
        self.assertEqual(dimension("boolean"), "flag")
        self.assertEqual(dimension("%"), "ratio")
        self.assertEqual(dimension("deg"), "angle")
        self.assertIsNotNone(bridged(1.0, "boolean", "boolean"))
        self.assertIsNone(bridged(1.0, "boolean", "m/s"))

    def test_speed_adjustability_binds_to_a_capability_not_a_velocity(self):
        # b03: "Extend speed shall be adjustable" arrived as `== 1.0 boolean`,
        # was classified as a SPEED criterion and compared against m/s.
        requirements = {"acceptance_criteria": [{
            "id": "ac_extend_speed_adjustable", "metric": "extend_speed_adjustability",
            "comparator": "==", "target": {"value": 1.0, "unit": "boolean"},
            "related_function_id": "part_eject_pusher", "hard_constraint": True,
        }]}
        metrics = {
            "capability.part_eject_pusher.speed_adjustable": {
                "kind": "capability", "value": 1.0, "unit": "boolean",
                "function_id": "part_eject_pusher"},
            "phase.extend.cyl.speed_m_s": {
                "kind": "speed", "value": 0.4, "unit": "m/s",
                "function_id": "part_eject_pusher"},
        }
        result = evaluate(requirements, metrics, "sizing")[0]
        self.assertEqual(result["status"], "pass", result)

    def test_an_uncomputable_dimension_is_unverified_not_failed(self):
        # An excavator's boom angle cannot be derived from a cylinder stroke
        # without linkage geometry the engine is never given.
        requirements = {"acceptance_criteria": [{
            "id": "ac_boom_angular_travel", "metric": "boom_angular_travel",
            "comparator": ">=", "target": {"value": 90.0, "unit": "deg"},
            "hard_constraint": True,
        }]}
        metrics = {"component.cyl_boom.stroke_mm": {
            "kind": "length", "value": 1000.0, "unit": "mm", "role": "stroke"}}
        result = evaluate(requirements, metrics, "sizing")[0]
        self.assertEqual(result["status"], "not_evaluated", result)


# --------------------------------------------------------------------------- #
# A4 -- the sizing engine publishes stroke                                     #
# --------------------------------------------------------------------------- #
class StrokeMetrics(unittest.TestCase):
    def test_sizing_emits_a_scoped_length_metric(self):
        state = artifact("b04")
        sizing = run_sizing(state["topology"], state["sizing_plan"], state["requirements"])
        lengths = {k: v for k, v in sizing["metrics"].items() if v.get("kind") == "length"}
        self.assertTrue(lengths, "no length metric was produced at all")
        self.assertTrue(any(v.get("role") == "stroke" for v in lengths.values()))

    def test_stroke_criteria_no_longer_sit_unevaluated(self):
        for problem in ("b04", "b05"):
            with self.subTest(problem=problem):
                state = artifact(problem)
                sizing = run_sizing(state["topology"], state["sizing_plan"], state["requirements"])
                checks = check_acceptance(state["requirements"], sizing)
                stroke = [c for c in checks if "stroke" in c["criterion_id"] or "travel" in c["criterion_id"]]
                self.assertTrue(stroke, f"{problem} has no stroke criterion to check")
                self.assertTrue(all(c["status"] == "pass" for c in stroke), stroke)

    def test_a_hold_phase_does_not_offer_a_zero_stroke(self):
        # A hold travels nowhere.  Published as a length metric its zero became
        # the `min` of "usable stroke >= 1000 mm" and failed a correct cylinder.
        state = artifact("b06")
        sizing = run_sizing(state["topology"], state["sizing_plan"], state["requirements"])
        strokes = [v["value"] for v in sizing["metrics"].values() if v.get("kind") == "length"]
        self.assertTrue(strokes)
        self.assertNotIn(0.0, strokes)

    def test_a_geometry_criterion_does_not_bind_to_a_stroke(self):
        requirements = {"acceptance_criteria": [{
            "id": "ac_worst_case_load_radius", "metric": "worst_case_load_radius",
            "comparator": ">=", "target": {"value": 8000.0, "unit": "mm"},
            "hard_constraint": True,
        }]}
        metrics = {"component.cyl.stroke_mm": {
            "kind": "length", "value": 450.0, "unit": "mm", "role": "stroke"}}
        self.assertEqual(evaluate(requirements, metrics, "sizing")[0]["status"], "not_evaluated")


# --------------------------------------------------------------------------- #
# A5 -- a total capacity is the sum of the actuators that deliver it           #
# --------------------------------------------------------------------------- #
class TotalCapacityAggregation(unittest.TestCase):
    def _metrics(self, per_point_kn: float, points: int = 4) -> dict:
        return {
            f"phase.lift.cyl_lift_point_{i}.force_kN": {
                "kind": "force", "value": per_point_kn, "unit": "kN",
                "phase_id": "lift", "component_id": f"cyl_lift_point_{i}",
            }
            for i in range(1, points + 1)
        }

    def _criterion(self, metric: str) -> dict:
        return {"acceptance_criteria": [{
            "id": "ac", "metric": metric, "comparator": ">=",
            "target": {"value": 400_000.0, "unit": "kg"}, "hard_constraint": False,
            "binding": {"quantity_kind": "force", "phase_id": "lift", "aggregation": "worst"},
        }]}

    def test_a_four_point_lift_is_rated_by_all_four_points(self):
        # b13: 202 t at one point read as the machine's whole capacity and
        # failed a 400 t requirement the machine exceeds twice over.
        result = evaluate(self._criterion("total_lifted_mass_capacity"), self._metrics(1_500.0), "sizing")[0]
        self.assertEqual(result["status"], "pass", result)

    def test_a_per_actuator_criterion_still_takes_the_worst_point(self):
        result = evaluate(self._criterion("lift_point_capacity"), self._metrics(1_500.0), "sizing")[0]
        self.assertEqual(result["status"], "fail", result)


# --------------------------------------------------------------------------- #
# B1 -- a function is never required to hold itself                            #
# --------------------------------------------------------------------------- #
class SelfHoldDeadlock(unittest.TestCase):
    def test_b01_plan_satisfies_the_contract(self):
        # Preconditions are free prose, and "ready to be clamped" contains the
        # function id.  The rule then demanded cyl_clamp appear in the
        # held_actuator_ids of the clamp's OWN phases, which SM-PHASE-FIELDS
        # forbids: unsatisfiable, so b01 solved zero phases.
        state = artifact("b01")
        errors = simulation_plan_contract_check(
            state["topology"], state.get("sizing_plan") or {},
            state["simulation_plan"], state["requirements"],
        )
        self.assertEqual([e for e in errors if "remain held" in e], [])

    def test_a_genuine_cross_actuator_interlock_still_fires(self):
        requirements = {
            "functions": [{"id": "clamp"}, {"id": "drill"}],
            "operational_logic": {"sequence": [
                {"order": 1, "function_ids": ["drill"],
                 "precondition": "the clamp is locked on the workpiece"},
            ]},
        }
        topology = {"components": [
            {"id": "cyl_clamp", "comp_type": "cylinder", "function_id": "clamp"},
            {"id": "cyl_drill", "comp_type": "cylinder", "function_id": "drill"},
        ]}
        plan = {"phases": [{"name": "drill_feed", "actuator_id": "cyl_drill",
                            "actuator_ids": ["cyl_drill"], "held_actuator_ids": []}]}
        errors = simulation_plan_contract_check(topology, {}, plan, requirements)
        self.assertTrue([e for e in errors if "remain held" in e], errors)


# --------------------------------------------------------------------------- #
# C1 -- drift is what escapes THIS actuator's held chamber                     #
# --------------------------------------------------------------------------- #
class PowerLossDrift(unittest.TestCase):
    def _drift(self, problem: str) -> dict[str, dict]:
        state = artifact(problem)
        checks = safety_scenarios(
            state["topology"], state["sizing"],
            state.get("simulation_plan") or {}, state["requirements"],
        )
        for check in checks:
            if check["scenario"] == "power_loss_hold":
                return {a["actuator"]: a for a in check.get("actuators", [])}
        raise unittest.SkipTest(f"{problem} has no power-loss hold scenario")

    def test_a_chamber_sealed_at_both_ends_cannot_drift(self):
        # Both work ports carry a leak-free pilot check, so the trapped volumes
        # are rigidly coupled: (A_cap - A_ann) * dx = 0, hence dx = 0.  The old
        # model summed every cartridge in the machine and reported 0.637 mm.
        actuator = self._drift("b02")["cyl_platform_lift"]
        self.assertEqual(actuator["status"], "pass", actuator)
        self.assertEqual(actuator["predicted_drift_mm"], 0.0)

    def test_a_leak_free_seat_blocks_the_cartridge_behind_it(self):
        # b06's counterbalance sits downstream of a leak-free pilot check and
        # cannot drain the cylinder; a series chain leaks at its tightest member.
        actuator = self._drift("b06")["cyl_vertical_load_positioning"]
        self.assertEqual(actuator["status"], "pass", actuator)
        self.assertLessEqual(actuator["predicted_drift_mm"], actuator["limit_mm"])

    def test_an_actuator_is_charged_only_with_its_own_leakage(self):
        # b12's two identical cylinders each reported 0.815 mm -- exactly double
        # -- because each was charged with both cylinders' and both cartridges'.
        drift = self._drift("b12")
        for actuator in drift.values():
            self.assertEqual(actuator["holding_elements"] and len(actuator["holding_elements"]), 1)
            self.assertLess(actuator["predicted_drift_mm"], 0.815)


# --------------------------------------------------------------------------- #
# C2 -- a metering valve is an orifice in reverse, and a rating is not a wall  #
# --------------------------------------------------------------------------- #
class SolverModelling(unittest.TestCase):
    def _simulate(self, problem: str) -> dict:
        state = artifact(problem)
        sizing = run_sizing(state["topology"], state["sizing_plan"], state["requirements"])
        return run_simulation(state["topology"], sizing, state["simulation_plan"], state["requirements"])

    def test_b03_converges_at_its_speed_target(self):
        # Reported `infeasible` while hitting 0.399997 m/s against a 0.4 m/s
        # target: the idle line's metering valve was pinned at q >= 0 and could
        # not take the reverse flow its parallel bypass check needed.
        result = self._simulate("b03")
        self.assertEqual(result["physics_status"], "complete", result.get("notes"))
        sweep = next(p for p in result["phases"] if p["name"] == "part_eject_pusher_extend_sweep")
        self.assertEqual(sweep["status"], "converged")
        self.assertAlmostEqual(sweep["speed_ratio_vs_target"], 1.0, places=2)

    def test_b01_and_b09_complete_every_phase(self):
        for problem in ("b01", "b09"):
            with self.subTest(problem=problem):
                self.assertEqual(self._simulate(problem)["physics_status"], "complete")


# --------------------------------------------------------------------------- #
# D3 -- parallel units for a flow shortfall, never for a pressure one          #
# --------------------------------------------------------------------------- #
class ParallelUnits(unittest.TestCase):
    def test_a_flow_shortfall_selects_units_in_parallel(self):
        # b07/b18: 398 L/min against a 300 L/min largest cartridge.
        selection = _select_capacity("pressure_comp_flow_control", 250.0, 398.103)
        self.assertTrue(selection["ok"], selection)
        self.assertEqual(selection["units"], 2)
        self.assertGreaterEqual(selection["capacity_flow_lpm"], 398.103)

    def test_a_pressure_shortfall_still_blocks(self):
        # Two valves in parallel do nothing whatever for a pressure rating.
        selection = _select_capacity("proportional_dcv", 700.0, 10.0)
        self.assertFalse(selection["ok"])
        self.assertTrue(any("pressure rating" in s for s in selection["shortfalls"]))

    def test_an_absurd_unit_count_blocks_rather_than_manifolding(self):
        selection = _select_capacity("pressure_comp_flow_control", 250.0, 50_000.0)
        self.assertFalse(selection["ok"])

    def test_the_bank_is_carried_into_the_sizing_record(self):
        state = artifact("b07")
        sizing = run_sizing(state["topology"], state["sizing_plan"], state["requirements"])
        banks = [c for c in sizing["components"] if (c.get("parallel_units") or 1) > 1]
        self.assertTrue(banks, "no parallel bank was recorded")
        for bank in banks:
            self.assertGreaterEqual(
                bank["selected_params"]["max_flow_lpm"],
                bank["computed_requirements"]["min_flow_lpm"],
            )


# --------------------------------------------------------------------------- #
# D2 -- a stated working pressure is a duty point, not a ceiling               #
# --------------------------------------------------------------------------- #
class WorkingPressure(unittest.TestCase):
    def test_phrasing_decides_the_meaning(self):
        self.assertTrue(_is_working_pressure(
            {"raw_text": "Working pressure is around 300 bar.", "qualifier": "around"}))
        self.assertTrue(_is_working_pressure({"raw_text": "Nominal pressure ~250 bar"}))
        self.assertFalse(_is_working_pressure(
            {"raw_text": "System pressure must stay at or below 160 bar"}))
        self.assertFalse(_is_working_pressure({"raw_text": "Maximum pressure must stay within 250 bar"}))
        self.assertFalse(_is_working_pressure({"raw_text": "Pressure limit is 140 bar"}))

    def test_the_design_pressure_becomes_the_stated_working_pressure(self):
        # b20 stated 300 bar; the autofix read it as a ceiling and wrote 270,
        # then the acceptance check failed the machine on the 300 bar asked for.
        for problem, expected in (("b20", 300.0), ("b22", 250.0)):
            with self.subTest(problem=problem):
                state = artifact(problem)
                plan = json.loads(json.dumps(state["sizing_plan"]))
                autofix_sizing_plan(state["topology"], plan, state["requirements"])
                self.assertEqual(plan["system_design_pressure_bar"], expected)
                self.assertGreater(plan["max_system_pressure_bar"], expected)

    def test_a_stated_ceiling_is_still_treated_as_a_ceiling(self):
        state = artifact("b01")
        plan = json.loads(json.dumps(state["sizing_plan"]))
        autofix_sizing_plan(state["topology"], plan, state["requirements"])
        self.assertLessEqual(plan["system_design_pressure_bar"], 160.0)


# --------------------------------------------------------------------------- #
# D1 -- feasibility before design                                              #
# --------------------------------------------------------------------------- #
class FeasibilityTriage(unittest.TestCase):
    def test_the_catalog_ceiling_is_reported(self):
        envelope = catalog_envelope()
        self.assertIsNotNone(envelope["max_design_pressure_bar"])
        self.assertLessEqual(envelope["max_design_pressure_bar"], 350.0)

    def test_a_stated_pressure_the_catalog_can_serve_is_honoured(self):
        for problem in ("b01", "b05", "b07", "b15", "b22"):
            with self.subTest(problem=problem):
                result = assess(artifact(problem)["requirements"])
                self.assertEqual(
                    result["recommended_design_pressure_bar"], result["stated_pressure_bar"]
                )

    def test_an_unstated_pressure_gets_a_conventional_one_not_a_ladder_end(self):
        # b13's planner invented 630 bar for a catalog rated 350.  With no
        # stated pressure the triage must not answer 63 bar either.
        result = assess(artifact("b13")["requirements"])
        recommended = result["recommended_design_pressure_bar"]
        self.assertGreaterEqual(recommended, 140.0)
        self.assertLessEqual(recommended, result["catalog_max_design_pressure_bar"])

    def test_an_impossible_machine_is_named_before_it_is_built(self):
        # b20 wants a 5,000 mm stroke; no catalog cylinder that can also make
        # the force offers one.  That is a fact about the machine, available
        # from the requirements alone, before any topology exists.
        result = assess(artifact("b20")["requirements"])
        self.assertEqual(result["status"], "infeasible")
        self.assertTrue(result["required_architecture"])
        self.assertTrue(any(
            "stroke" in item["requirement"] for item in result["required_architecture"]
        ))


if __name__ == "__main__":
    unittest.main()
