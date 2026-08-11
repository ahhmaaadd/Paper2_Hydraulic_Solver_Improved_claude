"""Regressions for four modelling faults that failed designs on their own merit.

Each of these turned a sound circuit into a failed one, and each failed *quietly*:
the phase came back `infeasible` with no diagnostic, so the failure read as a
design problem and the agents were sent to repair a circuit that was already
correct.  Together they accounted for 29 of the 30 non-converged phases in a full
22-problem benchmark run.

The fixtures here are minimal hand-built circuits, not captured artifacts, so they
keep testing the physics after the prompts and the catalog move on.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gate_preflight import autofix_topology  # noqa: E402
from hydraulic_engine.network import compile_network  # noqa: E402
from hydraulic_engine.steady import solve_steady  # noqa: E402
from pipeline_validation import netlist_structural_check  # noqa: E402
from requirements_lint import lint_requirements  # noqa: E402


def _cyl(cid: str, fn: str) -> dict:
    return {"id": cid, "comp_type": "cylinder", "function_id": fn}


def _sized(cid: str, comp_type: str, **params) -> dict:
    return {"component_id": cid, "comp_type": comp_type, "selected_params": params}


def _edge(a: str, ap: str, b: str, bp: str, line: str = "work") -> dict:
    return {"from_component": a, "from_port": ap, "to_component": b, "to_port": bp, "line": line}


class IdleValveDefaultTests(unittest.TestCase):
    """A valve the phase does not name must be centred, not opened.

    Defaulting it to the phase direction opened every idle axis's valve wide.
    The surplus flow had nowhere to go, KCL could not balance, and a two-axis
    machine could not solve a single phase.
    """

    def _two_axis(self) -> tuple[dict, dict]:
        topology = {
            "components": [
                {"id": "pump1", "comp_type": "pump", "function_id": "system"},
                {"id": "tank1", "comp_type": "tank", "function_id": "system"},
                {"id": "relief1", "comp_type": "relief_valve", "function_id": "system"},
                {"id": "dcv_a", "comp_type": "dcv", "function_id": "axis_a"},
                {"id": "dcv_b", "comp_type": "dcv", "function_id": "axis_b"},
                _cyl("cyl_a", "axis_a"), _cyl("cyl_b", "axis_b"),
            ],
            "connections": [
                _edge("pump1", "P", "relief1", "P", "pressure"),
                _edge("relief1", "T", "tank1", "T", "return"),
                _edge("tank1", "T", "pump1", "T", "suction"),
                _edge("pump1", "P", "dcv_a", "P", "pressure"),
                _edge("pump1", "P", "dcv_b", "P", "pressure"),
                _edge("dcv_a", "T", "tank1", "T", "return"),
                _edge("dcv_b", "T", "tank1", "T", "return"),
                _edge("dcv_a", "A", "cyl_a", "A"), _edge("cyl_a", "B", "dcv_a", "B"),
                _edge("dcv_b", "A", "cyl_b", "A"), _edge("cyl_b", "B", "dcv_b", "B"),
            ],
        }
        sizing = {"components": [
            _sized("pump1", "pump", flow_at_1450rpm_lpm=60.0, max_flow_lpm=60.0),
            _sized("relief1", "relief_valve", max_flow_lpm=80.0, cracking_pressure_bar=200.0),
            _sized("dcv_a", "dcv", max_flow_lpm=80.0, spool_centre="closed_centre"),
            _sized("dcv_b", "dcv", max_flow_lpm=80.0, spool_centre="closed_centre"),
            _sized("cyl_a", "cylinder", bore_mm=80.0, rod_mm=45.0, stroke_mm=400.0),
            _sized("cyl_b", "cylinder", bore_mm=80.0, rod_mm=45.0, stroke_mm=400.0),
        ]}
        return topology, sizing

    def _phase(self) -> dict:
        return {
            "name": "axis_a_extend", "actuator_id": "cyl_a", "driving_side": "cap",
            "load_N": 20_000.0, "stroke_mm": 400.0, "target_speed_m_s": 0.1,
            "component_states": {"dcv_a": "extend"},   # dcv_b deliberately unnamed
        }

    def test_unnamed_valve_of_another_axis_contributes_no_branch(self):
        topology, sizing = self._two_axis()
        net = compile_network(topology, sizing, self._phase(), {})
        owners = {b.component_id for b in net.branches}
        self.assertIn("dcv_a", owners, "the commanded valve must still be modelled")
        self.assertNotIn(
            "dcv_b", owners,
            "the idle axis's valve was left open, so it draws supply into a cylinder "
            "this phase does not drive and the network cannot balance",
        )

    def test_phase_solves_with_the_idle_axis_present(self):
        topology, sizing = self._two_axis()
        result = solve_steady(compile_network(topology, sizing, self._phase(), {}))
        self.assertTrue(result["diagnostics"]["converged"], result["diagnostics"])
        self.assertEqual(result["status"], "converged")
        self.assertGreater(result["velocity_m_s"], 0.0)

    def test_named_valve_is_still_honoured(self):
        topology, sizing = self._two_axis()
        phase = self._phase()
        phase["component_states"]["dcv_b"] = "extend"
        net = compile_network(topology, sizing, phase, {})
        self.assertIn("dcv_b", {b.component_id for b in net.branches})


class MeterBranchTests(unittest.TestCase):
    """A metering element limits flow; it must never force it.

    Modelled as `q == q_set` a flow-control valve became a flow source in the
    middle of the circuit, so any line that had to carry something other than the
    valve's setting made the system unsolvable.
    """

    def _circuit(self, fcv_rating: float) -> tuple[dict, dict]:
        topology = {
            "components": [
                {"id": "pump1", "comp_type": "pump", "function_id": "system"},
                {"id": "tank1", "comp_type": "tank", "function_id": "system"},
                {"id": "relief1", "comp_type": "relief_valve", "function_id": "system"},
                {"id": "dcv1", "comp_type": "dcv", "function_id": "lift"},
                {"id": "fcv1", "comp_type": "flow_control_valve", "function_id": "lift"},
                _cyl("cyl1", "lift"),
            ],
            "connections": [
                _edge("pump1", "P", "relief1", "P", "pressure"),
                _edge("relief1", "T", "tank1", "T", "return"),
                _edge("tank1", "T", "pump1", "T", "suction"),
                _edge("pump1", "P", "dcv1", "P", "pressure"),
                _edge("dcv1", "T", "tank1", "T", "return"),
                _edge("dcv1", "A", "fcv1", "P"), _edge("fcv1", "A", "cyl1", "A"),
                _edge("cyl1", "B", "dcv1", "B"),
            ],
        }
        sizing = {"components": [
            _sized("pump1", "pump", flow_at_1450rpm_lpm=60.0, max_flow_lpm=60.0),
            _sized("relief1", "relief_valve", max_flow_lpm=80.0, cracking_pressure_bar=200.0),
            _sized("dcv1", "dcv", max_flow_lpm=80.0, spool_centre="closed_centre"),
            _sized("fcv1", "flow_control_valve", max_flow_lpm=fcv_rating),
            _sized("cyl1", "cylinder", bore_mm=80.0, rod_mm=45.0, stroke_mm=400.0),
        ]}
        return topology, sizing

    def _phase(self, target_flow: float) -> dict:
        return {
            "name": "lift_extend", "actuator_id": "cyl1", "driving_side": "cap",
            "load_N": 20_000.0, "stroke_mm": 400.0, "metered": True,
            "target_flow_lpm": target_flow, "target_speed_m_s": 0.1,
            "component_states": {"dcv1": "extend"},
        }

    def test_line_carrying_less_than_the_setting_still_solves(self):
        # The cylinder can only accept what its area and the supply allow.  A
        # meter set well above that must simply sit wide open.
        topology, sizing = self._circuit(120.0)
        result = solve_steady(compile_network(topology, sizing, self._phase(90.0), {}))
        self.assertTrue(result["diagnostics"]["converged"], result["diagnostics"])
        self.assertLessEqual(
            result["branch_flows_lpm"]["fcv1"], 90.0 + 1e-6,
            "a meter must not pass more than its setting",
        )

    def test_meter_caps_the_flow_it_passes(self):
        topology, sizing = self._circuit(120.0)
        result = solve_steady(compile_network(topology, sizing, self._phase(12.0), {}))
        self.assertTrue(result["diagnostics"]["converged"], result["diagnostics"])
        self.assertLessEqual(result["branch_flows_lpm"]["fcv1"], 12.0 + 1e-6)


class HoldingValveFacingTests(unittest.TestCase):
    """Two load-control valves in series is ordinary practice and must solve.

    A pilot check for a leak-free hold plus a counterbalance for controlled
    lowering is a standard pairing.  Each cartridge is compiled as the two
    internal paths it physically has -- free flow V->C through the integral
    check, and the load-holding path C->V -- so neither direction depends on
    guessing which way round the valve was plumbed.
    """

    def _chain(self) -> tuple[dict, dict]:
        topology = {
            "components": [
                {"id": "pump1", "comp_type": "pump", "function_id": "system"},
                {"id": "tank1", "comp_type": "tank", "function_id": "system"},
                {"id": "relief1", "comp_type": "relief_valve", "function_id": "system"},
                {"id": "dcv1", "comp_type": "dcv", "function_id": "lift"},
                {"id": "cbv1", "comp_type": "counterbalance_valve", "function_id": "lift"},
                {"id": "pocv1", "comp_type": "pilot_check_valve", "function_id": "lift"},
                _cyl("cyl1", "lift"),
            ],
            "connections": [
                _edge("pump1", "P", "relief1", "P", "pressure"),
                _edge("relief1", "T", "tank1", "T", "return"),
                _edge("tank1", "T", "pump1", "T", "suction"),
                _edge("pump1", "P", "dcv1", "P", "pressure"),
                _edge("dcv1", "T", "tank1", "T", "return"),
                _edge("dcv1", "A", "cbv1", "V"),
                _edge("cbv1", "C", "pocv1", "V"),
                _edge("pocv1", "C", "cyl1", "A"),
                _edge("cyl1", "B", "dcv1", "B"),
                _edge("cbv1", "X", "dcv1", "B", "pilot"),
                _edge("pocv1", "X", "dcv1", "B", "pilot"),
            ],
        }
        sizing = {"components": [
            _sized("pump1", "pump", flow_at_1450rpm_lpm=40.0, max_flow_lpm=40.0),
            _sized("relief1", "relief_valve", max_flow_lpm=80.0, cracking_pressure_bar=245.0),
            _sized("dcv1", "dcv", max_flow_lpm=80.0, spool_centre="closed_centre"),
            _sized("cbv1", "counterbalance_valve", max_flow_lpm=150.0,
                   setting_bar=120.0, pilot_ratio=3.0, check_cracking_bar=1.7),
            _sized("pocv1", "pilot_check_valve", max_flow_lpm=150.0,
                   setting_bar=3.0, pilot_ratio=3.5, check_cracking_bar=1.0),
            _sized("cyl1", "cylinder", bore_mm=100.0, rod_mm=56.0, stroke_mm=500.0),
        ]}
        return topology, sizing

    def test_every_cartridge_carries_both_of_its_internal_paths(self):
        topology, sizing = self._chain()
        phase = {
            "name": "lift_lower", "actuator_id": "cyl1", "driving_side": "rod",
            "load_N": -30_000.0, "stroke_mm": 500.0, "target_speed_m_s": 0.1,
            "component_states": {"dcv1": "retract"},
        }
        net = compile_network(topology, sizing, phase, {})
        kinds = {b.id: b.kind for b in net.branches}
        for cartridge in ("cbv1", "pocv1"):
            self.assertEqual(
                kinds.get(f"{cartridge}:hold"), "counterbalance_reverse",
                "the load-holding path must exist or the lowering stroke is blocked",
            )
            self.assertEqual(
                kinds.get(f"{cartridge}:free"), "check",
                "the integral check must exist or the powered direction is blocked",
            )

    def test_the_powered_direction_is_not_blocked_by_its_own_holding_valve(self):
        """A cartridge on the driven line must still pass the raise stroke.

        Compiling one direction only meant a counterbalance read as
        return-facing conducted nothing at all when the axis was driven through
        it, and the phase came back `infeasible` -- indistinguishable from a
        genuinely undersized circuit.
        """
        topology, sizing = self._chain()
        phase = {
            "name": "lift_raise", "actuator_id": "cyl1", "driving_side": "cap",
            "load_N": 30_000.0, "stroke_mm": 500.0, "target_speed_m_s": 0.05,
            "component_states": {"dcv1": "extend"},
        }
        result = solve_steady(compile_network(topology, sizing, phase, {}))
        self.assertEqual(result["status"], "converged", result["diagnostics"])
        self.assertGreater(
            abs(result["velocity_m_s"]), 1e-3,
            "the raise stroke is driven through the cartridges' free-flow path",
        )

    def test_lowering_stroke_actually_moves(self):
        topology, sizing = self._chain()
        phase = {
            "name": "lift_lower", "actuator_id": "cyl1", "driving_side": "rod",
            "load_N": -30_000.0, "stroke_mm": 500.0, "target_speed_m_s": 0.1,
            "component_states": {"dcv1": "retract"},
        }
        result = solve_steady(compile_network(topology, sizing, phase, {}))
        self.assertEqual(result["status"], "converged", result["diagnostics"])
        self.assertGreater(
            abs(result["velocity_m_s"]), 1e-3,
            "the axis stalled: the return path is blocked",
        )


class ShortedPortTests(unittest.TestCase):
    """A component with both ports on one node controls nothing."""

    def _shorted(self) -> dict:
        return {
            "components": [
                {"id": "pump1", "comp_type": "pump", "function_id": "system"},
                {"id": "tank1", "comp_type": "tank", "function_id": "system"},
                {"id": "relief1", "comp_type": "relief_valve", "function_id": "system"},
                {"id": "dcv1", "comp_type": "dcv", "function_id": "lift"},
                {"id": "cbv1", "comp_type": "counterbalance_valve", "function_id": "lift"},
                _cyl("cyl1", "lift"),
            ],
            "connections": [
                _edge("pump1", "P", "relief1", "P", "pressure"),
                _edge("relief1", "T", "tank1", "T", "return"),
                _edge("tank1", "T", "pump1", "T", "suction"),
                _edge("pump1", "P", "dcv1", "P", "pressure"),
                _edge("dcv1", "T", "tank1", "T", "return"),
                _edge("dcv1", "A", "cbv1", "V"),
                _edge("cbv1", "C", "cyl1", "A"),
                _edge("dcv1", "A", "cyl1", "A"),       # the bypass that shorts V to C
                _edge("cyl1", "B", "dcv1", "B"),
                _edge("cbv1", "X", "dcv1", "B", "pilot"),
            ],
        }

    def test_gate_names_the_shorted_component(self):
        errors, _ = netlist_structural_check(self._shorted())
        shorts = [e for e in errors if "same node" in e]
        self.assertEqual(len(shorts), 1, errors)
        self.assertIn("cbv1", shorts[0])

    def test_autofix_removes_only_the_bypass(self):
        design = self._shorted()
        before = len(design["connections"])
        notes = autofix_topology(design, {})
        self.assertTrue(any("shorted" in n for n in notes), notes)
        self.assertEqual(len(design["connections"]), before - 1)
        remaining = {(c["from_component"], c["from_port"], c["to_component"], c["to_port"])
                     for c in design["connections"]}
        self.assertNotIn(("dcv1", "A", "cyl1", "A"), remaining)
        self.assertIn(("dcv1", "A", "cbv1", "V"), remaining)
        self.assertIn(("cbv1", "C", "cyl1", "A"), remaining)
        self.assertEqual([e for e in netlist_structural_check(design)[0] if "same node" in e], [])

    def test_a_relief_sharing_the_pump_node_is_never_removed(self):
        # The relief valve legitimately sits on the same node as everything else
        # fed by the pump.  An earlier repair treated it as a bypass and deleted
        # the circuit's overpressure protection.
        design = self._shorted()
        autofix_topology(design, {})
        remaining = {(c["from_component"], c["to_component"]) for c in design["connections"]}
        self.assertIn(("pump1", "relief1"), remaining)

    def test_element_looping_back_to_one_component_is_left_to_the_builder(self):
        # Both ports onto the same neighbour has no single correct repair;
        # guessing one shredded the circuit, so the gate must simply report it.
        design = self._shorted()
        design["connections"] = [c for c in design["connections"]
                                 if not (c["from_component"] == "dcv1" and c["to_component"] == "cyl1")]
        design["connections"].append(_edge("cbv1", "C", "dcv1", "A"))
        notes = autofix_topology(design, {})
        self.assertFalse([n for n in notes if "shorted" in n], notes)
        self.assertTrue([e for e in netlist_structural_check(design)[0] if "same node" in e])


class OpposedCylinderTests(unittest.TestCase):
    """Cylinders on one axis must be driven from the same work port.

    A two-cylinder platform lift had one cap side on the valve's A port and the
    other on B, so "raise" extended one and retracted the other.  They fought,
    one cavitated, the other stalled, and the phase reported `infeasible`.
    """

    def _axis(self, second_port: str) -> dict:
        return {
            "components": [
                {"id": "pump1", "comp_type": "pump", "function_id": "system"},
                {"id": "tank1", "comp_type": "tank", "function_id": "system"},
                {"id": "relief1", "comp_type": "relief_valve", "function_id": "system"},
                {"id": "dcv1", "comp_type": "dcv", "function_id": "lift"},
                {"id": "cbv_a", "comp_type": "counterbalance_valve", "function_id": "lift"},
                {"id": "cbv_b", "comp_type": "counterbalance_valve", "function_id": "lift"},
                _cyl("cyl_a", "lift"), _cyl("cyl_b", "lift"),
            ],
            "connections": [
                _edge("pump1", "P", "relief1", "P", "pressure"),
                _edge("relief1", "T", "tank1", "T", "return"),
                _edge("tank1", "T", "pump1", "T", "suction"),
                _edge("pump1", "P", "dcv1", "P", "pressure"),
                _edge("dcv1", "T", "tank1", "T", "return"),
                _edge("dcv1", "A", "cbv_a", "V"), _edge("cbv_a", "C", "cyl_a", "A"),
                _edge("dcv1", second_port, "cbv_b", "V"), _edge("cbv_b", "C", "cyl_b", "A"),
                _edge("cyl_a", "B", "dcv1", "B"), _edge("cyl_b", "B", "dcv1", "B"),
                _edge("cbv_a", "X", "dcv1", "B", "pilot"),
                _edge("cbv_b", "X", "dcv1", "B", "pilot"),
            ],
        }

    def _opposed(self, design: dict) -> list[str]:
        return [e for e in netlist_structural_check(design)[0] if "OPPOSITE work ports" in e]

    def test_opposed_cap_sides_are_blocked(self):
        found = self._opposed(self._axis("B"))
        self.assertEqual(len(found), 1, found)
        self.assertIn("cyl_a", found[0])
        self.assertIn("cyl_b", found[0])

    def test_the_valve_is_found_through_the_holding_valves(self):
        # The directional valve is never on the cylinder's own node once a
        # counterbalance sits between them, so a node-identity test misses this
        # entirely.  The walk has to pass through the load-control element.
        self.assertTrue(self._opposed(self._axis("B")))

    def test_a_correctly_split_axis_passes(self):
        self.assertEqual(self._opposed(self._axis("A")), [])


class RapidLoadAdvisoryTests(unittest.TestCase):
    """A rapid stroke at full process force sizes the supply for the product."""

    def _plan(self, fast_load: float) -> dict:
        return {"operating_cases": [
            {"id": "clamp_fast", "actuator_id": "cyl1", "direction": "extend",
             "load_N": fast_load, "target_speed_m_s": 0.15},
            {"id": "clamp_build", "actuator_id": "cyl1", "direction": "extend",
             "load_N": 1_500_000.0, "target_speed_m_s": 0.04},
        ]}

    def test_full_force_on_the_fast_stroke_is_flagged(self):
        from gate_preflight import rapid_phase_load_warnings
        warnings = rapid_phase_load_warnings(self._plan(1_500_000.0))
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("clamp_fast", warnings[0])

    def test_a_light_rapid_stroke_is_silent(self):
        from gate_preflight import rapid_phase_load_warnings
        self.assertEqual(rapid_phase_load_warnings(self._plan(20_000.0)), [])

    def test_opposite_directions_are_not_compared(self):
        # A lift table that lowers faster than it lifts carries the same gravity
        # load at both speeds, which is entirely normal and must not be flagged.
        from gate_preflight import rapid_phase_load_warnings
        plan = {"operating_cases": [
            {"id": "lift_up", "actuator_id": "cyl1", "direction": "extend",
             "load_N": 5_000.0, "target_speed_m_s": 0.02},
            {"id": "lift_down", "actuator_id": "cyl1", "direction": "retract",
             "load_N": 5_000.0, "target_speed_m_s": 0.12},
        ]}
        self.assertEqual(rapid_phase_load_warnings(plan), [])


class DriftToleranceLintTests(unittest.TestCase):
    """A qualitative phrase recorded as 0 mm is not a measurement."""

    def _spec(self, tolerance: dict | None, duration: dict | None) -> dict:
        return {"functions": [{
            "id": "lift",
            "holding": {"hold_on_power_loss": True, "no_creep": True,
                        "drift_tolerance": tolerance, "hold_duration": duration},
        }]}

    def _holding(self, spec: dict) -> dict:
        return lint_requirements(spec)[0]["functions"][0]["holding"]

    def test_explicit_zero_is_replaced_with_a_reachable_threshold(self):
        holding = self._holding(self._spec(
            {"value": 0.0, "unit": "mm", "source": "explicit", "raw_text": "must not drop"}, None))
        self.assertGreater(
            holding["drift_tolerance"]["value"], 0.0,
            "a 0.000 mm limit cannot be met by any real seat, so the check can never pass",
        )
        self.assertEqual(holding["drift_tolerance"]["source"], "assumed")

    def test_the_original_wording_is_preserved(self):
        holding = self._holding(self._spec(
            {"value": 0.0, "unit": "mm", "source": "explicit", "raw_text": "must not drop"}, None))
        self.assertEqual(holding["drift_tolerance"]["raw_text"], "must not drop")

    def test_a_present_but_empty_duration_is_still_filled(self):
        holding = self._holding(self._spec(None, {"value": None, "unit": "s", "source": "assumed"}))
        self.assertIsNotNone(holding["hold_duration"]["value"])

    def test_a_real_stated_tolerance_is_never_overwritten(self):
        holding = self._holding(self._spec(
            {"value": 0.05, "unit": "mm", "source": "explicit", "raw_text": "0.05 mm"}, None))
        self.assertEqual(holding["drift_tolerance"]["value"], 0.05)
        self.assertEqual(holding["drift_tolerance"]["source"], "explicit")


class DurationCriterionBindingTests(unittest.TestCase):
    """A time criterion judged against a hold phase can never pass.

    A hold phase's phase_time IS its hold duration, so "reach 8 kN in under
    1.5 s" bound to a ten-minute clamp hold compared 600 s against 1.5 s and
    reported the circuit at fault.
    """

    def _spec(self, bound_to: str) -> dict:
        return {
            "functions": [{
                "id": "clamp",
                "motion_phases": [
                    {"name": "advance", "distance": {"value": 50.0, "unit": "mm"},
                     "speed": {"value": 0.1, "unit": "m/s"}},
                    {"name": "hold", "distance": None, "speed": None,
                     "force": {"value": 8.0, "unit": "kN"}},
                    {"name": "retract", "distance": {"value": 50.0, "unit": "mm"},
                     "speed": {"value": 0.2, "unit": "m/s"}},
                ],
            }],
            "acceptance_criteria": [{
                "id": "time_to_force", "metric": "time_to_full_force", "comparator": "<=",
                "target": {"value": 1.5, "unit": "s"},
                "binding": {"quantity_kind": "phase_time", "phase_id": bound_to,
                            "aggregation": "max"},
            }],
        }

    def _bound(self, spec: dict) -> str:
        return lint_requirements(spec)[0]["acceptance_criteria"][0]["binding"]["phase_id"]

    def test_a_hold_binding_is_moved_to_the_preceding_stroke(self):
        self.assertEqual(self._bound(self._spec("clamp_hold")), "clamp_advance")

    def test_a_motion_binding_is_left_alone(self):
        self.assertEqual(self._bound(self._spec("clamp_advance")), "clamp_advance")

    def test_a_non_duration_criterion_is_never_rebound(self):
        spec = self._spec("clamp_hold")
        spec["acceptance_criteria"][0]["binding"]["quantity_kind"] = "force"
        self.assertEqual(self._bound(spec), "clamp_hold")

    def test_an_ambiguous_case_is_left_for_a_human(self):
        # Two candidate strokes before the hold means no single right answer.
        spec = self._spec("clamp_hold")
        spec["functions"][0]["motion_phases"].insert(
            0, {"name": "approach", "distance": {"value": 200.0, "unit": "mm"},
                "speed": {"value": 0.5, "unit": "m/s"}})
        self.assertEqual(self._bound(spec), "clamp_hold")


class SequenceOrderTests(unittest.TestCase):
    """The declared cycle constrains order, not phase count.

    Consuming one simulated phase per declared step made a "system receives
    signal to push part" step eat the extend phase, so the retract step had
    nothing left and a correct two-phase simulation was rejected.
    """

    TOPOLOGY = {
        "components": [
            {"id": "cyl1", "comp_type": "cylinder", "function_id": "push"},
            {"id": "cyl2", "comp_type": "cylinder", "function_id": "clamp"},
        ],
        "connections": [],
    }

    def _verify(self, steps: list[dict], phase_actuators: list[str]) -> dict:
        from hydraulic_engine.control import verify_control_logic

        plan = {"phases": [{"name": f"p{i}", "actuator_id": a}
                           for i, a in enumerate(phase_actuators)]}
        requirements = {"operational_logic": {"sequence": steps}}
        checks = verify_control_logic(self.TOPOLOGY, plan, requirements)["checks"]
        return next(c for c in checks if c["check"] == "declared_sequence_order")

    def test_a_non_motion_step_does_not_consume_a_phase(self):
        steps = [
            {"order": 1, "function_ids": ["push"], "description": "receives signal"},
            {"order": 2, "function_ids": ["push"], "description": "extends"},
            {"order": 3, "function_ids": ["push"], "description": "retracts"},
        ]
        self.assertEqual(self._verify(steps, ["cyl1", "cyl1"])["status"], "pass")

    def test_a_step_without_any_phase_is_reported_but_does_not_block(self):
        from hydraulic_engine.control import verify_control_logic

        steps = [
            {"order": 1, "function_ids": ["push"]},
            {"order": 2, "function_ids": ["clamp"]},
        ]
        plan = {"phases": [{"name": "p0", "actuator_id": "cyl1"}]}
        checks = verify_control_logic(
            self.TOPOLOGY, plan, {"operational_logic": {"sequence": steps}})["checks"]
        order = next(c for c in checks if c["check"] == "declared_sequence_order")
        gap = next(c for c in checks if c["check"] == "sequence_steps_without_a_phase")
        self.assertEqual(order["status"], "pass")
        self.assertEqual(gap["status"], "not_evaluated")
        self.assertIn("2", str(gap["detail"]))

    def test_a_genuine_inversion_still_fails(self):
        steps = [
            {"order": 1, "function_ids": ["push"]},
            {"order": 2, "function_ids": ["clamp"]},
        ]
        # The clamp phase runs first, contradicting the declared order.
        result = self._verify(steps, ["cyl2", "cyl1"])
        self.assertEqual(result["status"], "fail")
        self.assertIn("out of order", result["detail"])

    def test_the_declared_order_passes(self):
        steps = [
            {"order": 1, "function_ids": ["push"]},
            {"order": 2, "function_ids": ["clamp"]},
        ]
        self.assertEqual(self._verify(steps, ["cyl1", "cyl2"])["status"], "pass")


class InterlockChainTests(unittest.TestCase):
    """The interlock gate must be satisfiable.

    It demands a monitored input onto the sensor.  A position sensor's input
    port is MECH, and until `cylinder.MECH` existed nothing in the model could
    drive it -- so three benchmarks spent every build round failing a check no
    netlist could pass.
    """

    def _machine(self, axes: int, sensor_type: str) -> tuple[dict, dict]:
        components = [
            {"id": "pump1", "comp_type": "pump", "function_id": "system"},
            {"id": "tank1", "comp_type": "tank", "function_id": "system"},
            {"id": "relief1", "comp_type": "relief_valve", "function_id": "system"},
            {"id": "ctrl1", "comp_type": "controller", "function_id": "system"},
            {"id": "sensor1", "comp_type": sensor_type, "function_id": "axis0"},
        ]
        connections = [
            _edge("pump1", "P", "relief1", "P", "pressure"),
            _edge("relief1", "T", "tank1", "T", "return"),
            _edge("tank1", "T", "pump1", "T", "suction"),
            _edge("sensor1", "OUT", "ctrl1", "IN1", "signal"),
        ]
        for i in range(axes):
            components += [
                {"id": f"dcv{i}", "comp_type": "dcv", "function_id": f"axis{i}"},
                _cyl(f"cyl{i}", f"axis{i}"),
            ]
            connections += [
                _edge("pump1", "P", f"dcv{i}", "P", "pressure"),
                _edge(f"dcv{i}", "T", "tank1", "T", "return"),
                _edge(f"dcv{i}", "A", f"cyl{i}", "A"),
                _edge(f"cyl{i}", "B", f"dcv{i}", "B"),
            ]
        requirements = {
            "operational_logic": {"interlocks": [
                {"id": "il1", "description": "axis0 must be home first",
                 "related_function_ids": ["axis0"]},
            ]},
            "functions": [{"id": f"axis{i}"} for i in range(axes)],
        }
        return {"components": components, "connections": connections}, requirements

    def _interlock_errors(self, design: dict, requirements: dict) -> list[str]:
        from pipeline_validation import topology_contract_check

        return [e for e in topology_contract_check(design, requirements)[0]
                if "interlock" in e.lower()]

    def test_a_cylinder_can_carry_a_position_sensor(self):
        from tools import PORTS_BY_TYPE
        self.assertIn("MECH", PORTS_BY_TYPE["cylinder"])

    def test_a_mechanical_mount_is_a_valid_edge(self):
        design, _ = self._machine(1, "position_sensor")
        design["connections"].append(_edge("cyl0", "MECH", "sensor1", "MECH", "mechanical"))
        self.assertEqual(
            [e for e in netlist_structural_check(design)[0] if "no port" in e], [])

    def test_the_position_sensor_chain_is_completed(self):
        design, requirements = self._machine(1, "position_sensor")
        self.assertTrue(self._interlock_errors(design, requirements))
        autofix_topology(design, requirements)
        self.assertEqual(self._interlock_errors(design, requirements), [])

    def test_the_pressure_sensor_chain_is_completed(self):
        design, requirements = self._machine(1, "pressure_sensor")
        autofix_topology(design, requirements)
        self.assertEqual(self._interlock_errors(design, requirements), [])

    def test_the_commanded_valve_is_the_interlocked_one_on_a_multi_axis_machine(self):
        # An earlier version only wired the controller when the machine had a
        # single valve, so every real multi-axis machine kept a broken chain.
        design, requirements = self._machine(4, "position_sensor")
        autofix_topology(design, requirements)
        self.assertEqual(self._interlock_errors(design, requirements), [])
        commanded = {c["to_component"] for c in design["connections"]
                     if c.get("line") == "signal" and c["from_component"] == "ctrl1"}
        self.assertEqual(commanded, {"dcv0"}, "only the interlocked axis should be commanded")

    def test_a_mech_port_left_unwired_is_not_an_error(self):
        # Most cylinders are not monitored; MECH must stay optional.
        design, _ = self._machine(1, "pressure_sensor")
        self.assertEqual(
            [e for e in netlist_structural_check(design)[0] if "MECH" in e], [])


class DecompressionValveTests(unittest.TestCase):
    """A decompression valve is commanded, not pressure-triggered.

    Modelled as a live relief it was a permanent hole in the work line: a
    catalog part cracking at 20 bar sat on a line needing 50 bar to lift its
    load, so it passed the whole pump flow to tank and the axis never moved.
    """

    def _circuit(self) -> tuple[dict, dict]:
        topology = {
            "components": [
                {"id": "pump1", "comp_type": "pump", "function_id": "system"},
                {"id": "tank1", "comp_type": "tank", "function_id": "system"},
                {"id": "relief1", "comp_type": "relief_valve", "function_id": "system"},
                {"id": "dcv1", "comp_type": "dcv", "function_id": "lift"},
                {"id": "dv1", "comp_type": "decompression_valve", "function_id": "lift"},
                _cyl("cyl1", "lift"),
            ],
            "connections": [
                _edge("pump1", "P", "relief1", "P", "pressure"),
                _edge("relief1", "T", "tank1", "T", "return"),
                _edge("tank1", "T", "pump1", "T", "suction"),
                _edge("pump1", "P", "dcv1", "P", "pressure"),
                _edge("dcv1", "T", "tank1", "T", "return"),
                _edge("dcv1", "A", "cyl1", "A"), _edge("cyl1", "B", "dcv1", "B"),
                _edge("dv1", "P", "dcv1", "A"), _edge("dv1", "T", "tank1", "T", "return"),
            ],
        }
        sizing = {"components": [
            _sized("pump1", "pump", flow_at_1450rpm_lpm=30.0, max_flow_lpm=30.0),
            _sized("relief1", "relief_valve", max_flow_lpm=60.0, cracking_pressure_bar=200.0),
            _sized("dcv1", "dcv", max_flow_lpm=60.0, spool_centre="closed_centre"),
            _sized("dv1", "decompression_valve", max_flow_lpm=160.0, setting_bar=20.0),
            _sized("cyl1", "cylinder", bore_mm=50.0, rod_mm=28.0, stroke_mm=400.0),
        ]}
        return topology, sizing

    def _phase(self, states: dict) -> dict:
        return {
            "name": "lift_raise", "actuator_id": "cyl1", "driving_side": "cap",
            "load_N": 9_800.0, "stroke_mm": 400.0, "target_speed_m_s": 0.0875,
            "component_states": states,
        }

    def test_an_uncommanded_decompression_valve_carries_no_branch(self):
        topology, sizing = self._circuit()
        net = compile_network(topology, sizing, self._phase({"dcv1": "extend"}), {})
        self.assertNotIn("dv1", {b.component_id for b in net.branches})

    def test_the_lift_moves_with_the_valve_present(self):
        topology, sizing = self._circuit()
        result = solve_steady(compile_network(topology, sizing, self._phase({"dcv1": "extend"}), {}))
        self.assertEqual(result["status"], "converged", result["diagnostics"])
        self.assertGreater(
            result["velocity_m_s"], 1e-3,
            "the decompression valve is dumping the supply during a normal working phase",
        )

    def test_it_still_conducts_when_the_phase_opens_it(self):
        topology, sizing = self._circuit()
        net = compile_network(
            topology, sizing, self._phase({"dcv1": "extend", "dv1": "open"}), {})
        self.assertIn("dv1", {b.component_id for b in net.branches})


class SupplyPortTests(unittest.TestCase):
    """A tank/dump port is a destination, never a source."""

    def _design(self, feed_from: tuple[str, str]) -> dict:
        return {
            "components": [
                {"id": "pump1", "comp_type": "pump", "function_id": "system"},
                {"id": "tank1", "comp_type": "tank", "function_id": "system"},
                {"id": "relief1", "comp_type": "relief_valve", "function_id": "system"},
                {"id": "asb1", "comp_type": "accumulator_safety_block", "function_id": "system"},
                {"id": "acc1", "comp_type": "accumulator", "function_id": "system"},
                {"id": "dcv1", "comp_type": "dcv", "function_id": "lift"},
                _cyl("cyl1", "lift"),
            ],
            "connections": [
                _edge("pump1", "P", "relief1", "P", "pressure"),
                _edge("relief1", "T", "tank1", "T", "return"),
                _edge("tank1", "T", "pump1", "T", "suction"),
                _edge("pump1", "P", "asb1", "P", "pressure"),
                _edge("asb1", "A", "acc1", "P", "pressure"),
                _edge(feed_from[0], feed_from[1], "dcv1", "P", "pressure"),
                _edge("dcv1", "T", "tank1", "T", "return"),
                _edge("dcv1", "A", "cyl1", "A"), _edge("cyl1", "B", "dcv1", "B"),
            ],
        }

    def _errors(self, design: dict) -> list[str]:
        return [e for e in netlist_structural_check(design)[0] if "dump port" in e]

    def test_a_supply_taken_from_a_dump_port_is_blocked(self):
        found = self._errors(self._design(("asb1", "T")))
        self.assertEqual(len(found), 1, found)
        self.assertIn("dcv1", found[0])
        self.assertIn("asb1", found[0])

    def test_a_supply_from_the_pump_passes(self):
        self.assertEqual(self._errors(self._design(("pump1", "P"))), [])

    def test_a_valve_returning_to_tank_is_not_flagged(self):
        # dcv1.T -> tank1.T is present in every fixture above and must stay legal.
        self.assertEqual(self._errors(self._design(("pump1", "P"))), [])


class InterlockShapeTests(unittest.TestCase):
    """An interlock arrives as a string or as a dict, and both are legitimate.

    The schema types the field `List[str]`, which is what the extractor emits;
    `requirements_lint` promotes sequence preconditions into richer dicts in the
    same field.  Code that assumed dicts crashed an entire run outright -- and
    because the shape varies by model, simply changing the gateway deployment
    was enough to expose it.  Both shapes are exercised here so a repair path
    can never again be written against only the one the current model happens
    to produce.
    """

    REQUIREMENTS = {
        "functions": [{"id": "clamp"}, {"id": "drill_feed"}],
    }

    def _with(self, interlocks: list) -> dict:
        spec = dict(self.REQUIREMENTS)
        spec["operational_logic"] = {"interlocks": interlocks}
        return spec

    def test_plain_strings_name_their_functions(self):
        from pipeline_validation import interlock_functions

        governed = interlock_functions(self._with(
            ["The drill_feed must not advance unless the clamp is closed."]))
        self.assertEqual(governed, {"clamp", "drill_feed"})

    def test_dicts_with_explicit_relations_are_used_verbatim(self):
        from pipeline_validation import interlock_functions

        governed = interlock_functions(self._with(
            [{"id": "i1", "related_function_ids": ["clamp"]}]))
        self.assertEqual(governed, {"clamp"})

    def test_a_dict_without_relations_falls_back_to_its_text(self):
        from pipeline_validation import interlock_functions

        governed = interlock_functions(self._with(
            [{"id": "i1", "description": "guard shut before drill_feed starts"}]))
        self.assertEqual(governed, {"drill_feed"})

    def test_mixed_shapes_in_one_list(self):
        from pipeline_validation import interlock_functions

        governed = interlock_functions(self._with([
            "clamp must close first",
            {"id": "i2", "related_function_ids": ["drill_feed"]},
        ]))
        self.assertEqual(governed, {"clamp", "drill_feed"})

    def test_the_autofix_survives_string_interlocks(self):
        # The crash this guards: autofix_topology called .get on a str.
        design = {
            "components": [
                {"id": "pump1", "comp_type": "pump", "function_id": "system"},
                {"id": "tank1", "comp_type": "tank", "function_id": "system"},
                {"id": "relief1", "comp_type": "relief_valve", "function_id": "system"},
                {"id": "ctrl1", "comp_type": "controller", "function_id": "system"},
                {"id": "sensor1", "comp_type": "position_sensor", "function_id": "clamp"},
                {"id": "dcv1", "comp_type": "dcv", "function_id": "clamp"},
                _cyl("cyl1", "clamp"),
            ],
            "connections": [_edge("pump1", "P", "dcv1", "P", "pressure")],
        }
        notes = autofix_topology(design, self._with(["clamp must close before drill_feed"]))
        self.assertTrue(notes)
        commanded = {c["to_component"] for c in design["connections"]
                     if c.get("line") == "signal" and c["from_component"] == "ctrl1"}
        self.assertEqual(commanded, {"dcv1"})


if __name__ == "__main__":
    unittest.main()
