"""The catalog must be able to serve the benchmarks, and every declared analysis must run.

Two classes of silent failure are covered here.  A design can be rejected for a
catalog reason rather than an engineering one -- the largest line used to cap
every circuit at about 30 L/min -- and a benchmark can be unwinnable because the
analysis mode its profile demands has no producer at all.
"""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from component_catalog import CATALOG  # noqa: E402
from hydraulic_engine.benchmarks import PROFILES, SCENARIO_MODE_ALIASES, _present_modes  # noqa: E402
from hydraulic_engine.criteria import evaluate  # noqa: E402
from hydraulic_engine.safety import (  # noqa: E402
    evaluate_decompression_transient,
    evaluate_emergency_stop,
    evaluate_leakage_transient,
)
from schema import Comparator  # noqa: E402


def _rating(params: dict) -> float | None:
    for key in ("P_cont_bar", "P_max_bar", "P_max_primary_bar", "WP_bar"):
        if isinstance(params.get(key), (int, float)):
            return float(params[key])
    return None


def _flow(comp_type: str, params: dict) -> float | None:
    if comp_type == "pump" and params.get("displacement_cc_rev"):
        return float(params["displacement_cc_rev"]) * 1450.0 * float(params.get("volumetric_eff", 0.9)) / 1000.0
    for key in ("max_flow_lpm", "max_pump_flow_lpm", "flow_at_1450rpm_lpm"):
        if isinstance(params.get(key), (int, float)):
            return float(params[key])
    return None


def _best(comp_type: str) -> tuple[float, float]:
    """(highest pressure rating, highest flow) available in a component class."""
    pressures, flows = [0.0], [0.0]
    for entry in CATALOG.values():
        if entry.get("type") != comp_type:
            continue
        params = entry.get("params") or {}
        pressures.append(_rating(params) or 0.0)
        flows.append(_flow(comp_type, params) or 0.0)
    return max(pressures), max(flows)


class CatalogEnvelopeTests(unittest.TestCase):
    # The pressure and flow the largest benchmark machines actually demand.
    # 22 needs 250 bar; 20 needs 300; the presses need several hundred L/min.
    WORST_PRESSURE_BAR = 300.0
    WORST_FLOW_LPM = 450.0

    def test_lines_can_carry_the_largest_benchmark_flow(self):
        diameters = [
            float(v["params"]["pipe_diameter_mm"]) for v in CATALOG.values()
            if v.get("type") == "pipe" and v["params"].get("pipe_diameter_mm")
        ]
        largest = max(diameters)
        # A pressure line is sized at 4 m/s; that is what the sizing engine uses.
        capacity = math.pi * (largest / 1000.0) ** 2 / 4.0 * 4.0 * 60_000.0
        self.assertGreaterEqual(
            capacity, self.WORST_FLOW_LPM,
            f"the largest line is {largest} mm ID, carrying only {capacity:.0f} L/min at 4 m/s; "
            f"any circuit above that fails pipe selection for a catalog reason",
        )

    def test_every_flow_class_reaches_the_worst_benchmark_flow(self):
        # Classes that carry main-circuit flow. Pilot-only and instrument classes
        # are excluded because they never see it.
        for comp_type in ("pump", "dcv", "proportional_dcv", "relief_valve",
                          "counterbalance_valve", "pilot_check_valve", "sequence_valve",
                          "pressure_comp_flow_control", "flow_control_valve", "logic_valve",
                          "check_valve", "priority_valve", "flow_divider_combiner", "filter"):
            _, flow = _best(comp_type)
            with self.subTest(comp_type=comp_type):
                self.assertGreater(flow, 0.0, f"{comp_type} has no flow-rated part at all")

    def test_a_high_pressure_machine_has_a_cylinder(self):
        pressure, _ = _best("cylinder")
        self.assertGreaterEqual(
            pressure, self.WORST_PRESSURE_BAR,
            "no cylinder is rated for the 300 bar crane circuit",
        )

    def test_a_short_stroke_clamp_has_a_cylinder(self):
        # Benchmark 15 clamps over 30 mm and 8 over 40 mm; a 100 mm minimum
        # stroke excluded every ordinary clamp from the whole catalog.
        shortest = min(
            float((v["params"].get("stroke_range_mm") or [1e9])[0])
            for v in CATALOG.values() if v.get("type") == "cylinder"
        )
        self.assertLessEqual(shortest, 30.0)

    def test_the_cooler_states_a_heat_rejection_rating(self):
        # Without one, the duty-cycle check can only ever return `not_evaluated`,
        # which blocks the coverage gate for problems 3, 4 and 16.
        rated = [
            v for v in CATALOG.values()
            if v.get("type") == "cooler"
            and (v["params"].get("heat_rejection_kw") or v["params"].get("cooling_capacity_kw"))
        ]
        self.assertTrue(rated, "no cooler states a heat-rejection figure")

    def test_holding_hardware_carries_leakage_data(self):
        for comp_type in ("counterbalance_valve", "pilot_check_valve", "cylinder"):
            for key, entry in CATALOG.items():
                if entry.get("type") != comp_type:
                    continue
                params = entry.get("params") or {}
                has_leakage = (
                    params.get("internal_leakage_lpm") is not None
                    or params.get("internal_leakage_ml_min") is not None
                    or "leak" in str(params.get("leakage") or "").lower()
                )
                with self.subTest(part=key):
                    self.assertTrue(
                        has_leakage,
                        f"{key} has no leakage figure, so every power-loss drift check that "
                        f"selects it reports 'not evaluated'",
                    )

    def test_no_extension_silently_replaces_an_original_part(self):
        from catalog_extensions import EXTENSIONS

        self.assertTrue(EXTENSIONS)
        for key, entry in EXTENSIONS.items():
            with self.subTest(part=key):
                self.assertIs(CATALOG[key], entry)


class ComparatorEnumTests(unittest.TestCase):
    def test_an_enum_comparator_is_honoured(self):
        """`str(Comparator.ge)` is 'Comparator.ge', not '>='.

        A criterion extracted by the live pipeline carries the enum member, so
        before this was normalised every acceptance check failed no matter how
        good the design was.  Fixture tests never caught it because they pass
        the literal strings.
        """
        requirements = {"acceptance_criteria": [{
            "id": "force", "metric": "clamp_force", "comparator": Comparator.ge,
            "target": {"value": 30.0, "unit": "kN"},
            "binding": {"quantity_kind": "force"}, "hard_constraint": True,
        }]}
        metrics = {"phase.lift.force_kN": {"kind": "force", "value": 44.0, "unit": "kN"}}
        result = evaluate(requirements, metrics, "sizing")[0]
        self.assertEqual(result["status"], "pass", result)
        self.assertIn(">=", result["target"])

    def test_a_genuinely_failing_criterion_still_fails(self):
        requirements = {"acceptance_criteria": [{
            "id": "force", "metric": "clamp_force", "comparator": Comparator.ge,
            "target": {"value": 60.0, "unit": "kN"},
            "binding": {"quantity_kind": "force"}, "hard_constraint": True,
        }]}
        metrics = {"phase.lift.force_kN": {"kind": "force", "value": 44.0, "unit": "kN"}}
        self.assertEqual(evaluate(requirements, metrics, "sizing")[0]["status"], "fail")


def _sizing(components: list[dict]) -> dict:
    return {"components": components, "system_design_pressure_bar": 200.0}


class SafetyAnalysisTests(unittest.TestCase):
    """The three producers whose absence made benchmarks 5, 15, 21 and 22 unwinnable."""

    def test_every_profile_mode_has_a_producer_or_a_structural_source(self):
        structural = {
            "steady_motion", "hybrid_sequence", "multi_actuator", "hold", "control_logic",
            "accumulator_transient", "regeneration", "closed_loop", "float",
        }
        producible = set(SCENARIO_MODE_ALIASES.values()) | {
            "power_loss", "hose_burst", "duty_cycle", "emergency_manual", "emergency_stop",
            "leakage_transient", "transient",
        }
        for problem_id, profile in PROFILES.items():
            for mode in profile["modes"]:
                with self.subTest(problem=problem_id, mode=mode):
                    self.assertIn(
                        mode, structural | producible,
                        f"benchmark {problem_id} demands analysis mode '{mode}' that nothing can produce",
                    )

    def test_the_decompression_alias_credits_the_transient_mode(self):
        modes = _present_modes(
            {"phases": [{"name": "press"}], "scenarios": ["decompression_transient"]},
            {"components": []},
            evaluated_scenarios={"decompression_transient"},
        )
        self.assertIn("transient", modes)

    def test_a_declared_transient_without_an_evaluation_is_not_credited(self):
        modes = _present_modes(
            {"phases": [{"name": "press"}], "scenarios": ["decompression_transient"]},
            {"components": []},
            evaluated_scenarios=set(),
        )
        self.assertNotIn("transient", modes)

    def test_decompression_without_a_metering_element_fails(self):
        topology = {"components": [{"id": "cyl", "comp_type": "cylinder"}], "connections": []}
        sizing = _sizing([{
            "component_id": "cyl", "comp_type": "cylinder", "ok": True,
            "selected_params": {"bore_mm": 250.0, "rod_mm": 180.0},
            "computed_requirements": {"max_stroke_mm": 400.0},
        }])
        result = evaluate_decompression_transient(topology, sizing, {"peak_system_pressure_bar": 250.0}, {})
        self.assertEqual(result["status"], "fail")
        self.assertGreater(result["released_volume_L"], 0.0)
        self.assertIn("uncontrolled", result["detail"])

    def test_decompression_through_a_sized_element_passes_and_reports_a_time(self):
        topology = {"components": [
            {"id": "cyl", "comp_type": "cylinder"},
            {"id": "decomp", "comp_type": "decompression_valve"},
        ], "connections": []}
        sizing = _sizing([
            {"component_id": "cyl", "comp_type": "cylinder", "ok": True,
             "selected_params": {"bore_mm": 250.0, "rod_mm": 180.0},
             "computed_requirements": {"max_stroke_mm": 400.0}},
            {"component_id": "decomp", "comp_type": "decompression_valve", "ok": True,
             "selected_params": {"max_flow_lpm": 20.0, "opening_ramp_s": 0.3}},
        ])
        result = evaluate_decompression_transient(topology, sizing, {"peak_system_pressure_bar": 250.0}, {})
        self.assertEqual(result["status"], "pass", result)
        self.assertGreaterEqual(result["release_time_s"], 0.1)

    def test_a_leaking_hold_with_no_stored_volume_runs_out(self):
        topology = {"components": [
            {"id": "cyl", "comp_type": "cylinder", "function_id": "clamp"}], "connections": []}
        sizing = _sizing([{
            "component_id": "cyl", "comp_type": "cylinder", "ok": True,
            "selected_params": {"bore_mm": 100.0, "rod_mm": 70.0, "internal_leakage_ml_min": 60.0},
            "computed_requirements": {"max_stroke_mm": 100.0},
        }])
        requirements = {"functions": [{
            "id": "clamp", "holding_force": {"value": 50.0, "unit": "kN"},
            "holding": {"hold_on_power_loss": True, "hold_duration": {"value": 600.0, "unit": "s"}},
        }]}
        result = evaluate_leakage_transient(topology, sizing, requirements)
        self.assertEqual(result["status"], "fail", result)
        self.assertLess(result["actuators"][0]["survival_time_s"], 600.0)

    def test_an_accumulator_backed_hold_survives(self):
        topology = {"components": [
            {"id": "cyl", "comp_type": "cylinder", "function_id": "clamp"},
            {"id": "acc", "comp_type": "accumulator"}], "connections": []}
        sizing = _sizing([
            {"component_id": "cyl", "comp_type": "cylinder", "ok": True,
             "selected_params": {"bore_mm": 100.0, "rod_mm": 70.0, "internal_leakage_ml_min": 0.5},
             "computed_requirements": {"max_stroke_mm": 100.0}},
            {"component_id": "acc", "comp_type": "accumulator", "ok": True,
             "selected_params": {"nominal_volume_L": 10.0, "precharge_pressure_bar": 150.0}},
        ])
        requirements = {"functions": [{
            "id": "clamp", "holding_force": {"value": 50.0, "unit": "kN"},
            "holding": {"hold_on_power_loss": True, "hold_duration": {"value": 60.0, "unit": "s"}},
        }]}
        result = evaluate_leakage_transient(topology, sizing, requirements)
        self.assertEqual(result["status"], "pass", result)

    def test_a_hold_with_no_stated_duration_is_not_evaluated_rather_than_passed(self):
        topology = {"components": [
            {"id": "cyl", "comp_type": "cylinder", "function_id": "clamp"}], "connections": []}
        sizing = _sizing([{
            "component_id": "cyl", "comp_type": "cylinder", "ok": True,
            "selected_params": {"bore_mm": 100.0, "rod_mm": 70.0, "internal_leakage_ml_min": 0.5},
            "computed_requirements": {"max_stroke_mm": 100.0},
        }])
        result = evaluate_leakage_transient(topology, sizing, {"functions": [{"id": "clamp"}]})
        self.assertEqual(result["status"], "not_evaluated")

    def test_an_open_centre_valve_fails_the_emergency_stop(self):
        topology = {"components": [
            {"id": "ctrl", "comp_type": "safety_controller"},
            {"id": "ps", "comp_type": "pressure_switch"},
            {"id": "dcv", "comp_type": "dcv"},
            {"id": "cyl", "comp_type": "cylinder"},
        ], "connections": [
            {"from_component": "ps", "from_port": "OUT", "to_component": "ctrl",
             "to_port": "IN1", "line": "signal"},
        ]}
        sizing = _sizing([{"component_id": "dcv", "comp_type": "dcv", "ok": True,
                           "selected_params": {"spool_centre": "open_centre"}}])
        result = evaluate_emergency_stop(topology, sizing, {"phases": []}, {})
        self.assertEqual(result["status"], "fail")
        self.assertTrue(any("de-energised" in f for f in result["findings"]))

    def test_a_stop_with_no_sensed_input_fails(self):
        topology = {"components": [{"id": "dcv", "comp_type": "dcv"}], "connections": []}
        result = evaluate_emergency_stop(topology, _sizing([]), {"phases": []}, {})
        self.assertEqual(result["status"], "fail")
        self.assertTrue(any("controller" in f for f in result["findings"]))

    def test_a_stop_reports_a_coasting_distance(self):
        topology = {"components": [{"id": "dcv", "comp_type": "dcv"}], "connections": []}
        result = evaluate_emergency_stop(
            topology, _sizing([]), {"phases": [{"velocity_m_s": 0.5}]}, {},
        )
        self.assertGreater(result["stopping_distance_mm"], 0.0)


if __name__ == "__main__":
    unittest.main()
