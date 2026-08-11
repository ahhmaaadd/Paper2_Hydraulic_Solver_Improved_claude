"""Routing and budgets: who gets asked to fix what, and how many times.

Each case here corresponds to a loop that was observed burning its whole budget
without making progress.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import graph  # noqa: E402


def validation(*, structural=(), design_issues=(), verdict="invalid", **extra) -> dict:
    return {"verdict": verdict, "structural_errors": list(structural),
            "structural_warnings": [], "design_issues": list(design_issues), **extra}


class BudgetTests(unittest.TestCase):
    def test_one_table_backs_every_budget(self):
        for name in ("component_plan", "topology", "sizing", "simulation",
                     "planner_inner", "sizing_inner", "framer_inner"):
            self.assertGreater(graph._budget({}, name), 0)

    def test_state_can_override_a_budget(self):
        self.assertEqual(graph._budget({"max_sizing_rounds": 9}, "sizing"), 9)


class StallDetectionTests(unittest.TestCase):
    def test_two_identical_failure_sets_is_a_stall(self):
        state = {"topology_signature_history": ['["NB-PATH"]', '["NB-PATH"]']}
        self.assertTrue(graph._stalled(state, "topology"))

    def test_progress_is_not_a_stall(self):
        state = {"topology_signature_history": ['["NB-PATH"]', '["NB-PILOT-X"]']}
        self.assertFalse(graph._stalled(state, "topology"))

    def test_two_clean_rounds_are_not_a_stall(self):
        state = {"topology_signature_history": ["[]", "[]"]}
        self.assertFalse(graph._stalled(state, "topology"))


class TopologyRoutingTests(unittest.TestCase):
    def test_a_warning_alone_never_costs_a_repair_round(self):
        # A successful auto-repair leaves a note. Counting notes as work meant the
        # builder was asked to "fix" a repair that had already been applied, and
        # its only available action was to undo it.
        state = {
            "topology_validation": validation(
                verdict="valid", structural=[],
                design_issues=[{"severity": "warning", "description": "prefer a larger line"}]),
            "topology": {}, "topology_round": 1,
        }
        self.assertEqual(graph.route_after_topology_validator(state), "finalize_topology")

    def test_a_structural_error_goes_back_to_the_builder(self):
        state = {
            "topology_validation": validation(structural=["Holding valve 'cbv' has no connected pilot port X."]),
            "topology": {}, "topology_round": 1,
        }
        self.assertEqual(graph.route_after_topology_validator(state), "netlist_builder")

    def test_a_failure_only_the_planner_owns_goes_to_the_planner(self):
        state = {
            "topology_validation": validation(
                structural=["Components ['cyl_x'] are not in the approved component plan."],
                owners=["component_planner"]),
            "topology": {}, "topology_round": 1, "component_plan_round": 1,
        }
        self.assertEqual(graph.route_after_topology_validator(state), "component_planner")

    def test_the_semantic_reviewer_cannot_veto_forever(self):
        # The deterministic checks are the authority. A review that objects to a
        # design they have cleared gets a bounded number of attempts.
        issues = [{"severity": "error", "description": "the relief valve is not in the pressure line"}]
        state = {
            "topology_validation": validation(structural=[], design_issues=issues),
            "topology": {}, "topology_round": 1,
            "reviewer_only_rounds": graph.MAX_REVIEWER_ONLY_ROUNDS,
        }
        self.assertEqual(graph.route_after_topology_validator(state), "finalize_topology")

    def test_the_semantic_reviewer_is_heard_first(self):
        issues = [{"severity": "error", "description": "metering is on the wrong side for the descent"}]
        state = {
            "topology_validation": validation(structural=[], design_issues=issues),
            "topology": {}, "topology_round": 1, "reviewer_only_rounds": 0,
        }
        self.assertEqual(graph.route_after_topology_validator(state), "netlist_builder")

    def test_an_overruled_review_still_lets_the_design_proceed(self):
        issues = [{"severity": "error", "description": "I would have used a different valve"}]
        state = {
            "topology_validation": validation(structural=[], design_issues=issues),
            "topology": {"catalog_gaps": []},
            "reviewer_only_rounds": graph.MAX_REVIEWER_ONLY_ROUNDS,
        }
        update = graph.finalize_topology_node(state)
        self.assertTrue(update["topology_ready"])
        self.assertTrue(update["topology_review_overruled"])
        self.assertTrue(any("Proceeding past" in n for n in update["auto_repairs"]))

    def test_a_blocking_catalog_gap_is_never_overruled(self):
        state = {
            "topology_validation": validation(structural=[], design_issues=[]),
            "topology": {"catalog_gaps": [{"blocking": True, "description": "no hydraulic motor"}]},
            "reviewer_only_rounds": graph.MAX_REVIEWER_ONLY_ROUNDS,
        }
        self.assertFalse(graph.finalize_topology_node(state)["topology_ready"])


class _Critique:
    def __init__(self, questions, status="needs_clarification"):
        self.proposed_assumptions = []
        self.completeness_status = status
        self.blocking_questions = [type("Q", (), {"question": q})() for q in questions]


class RequirementsBoundingTests(unittest.TestCase):
    """The critic can find new questions forever; the design must still get made."""

    SPEC = {"functions": [], "global_constraints": {}, "acceptance_criteria": []}

    def test_answered_questions_and_a_spent_budget_let_the_design_proceed(self):
        # Observed live: benchmark 11 answered six questions across three rounds
        # and was still blocked at requirements, so nothing was ever designed.
        out = graph.finalize_node({
            "requirements": dict(self.SPEC), "critique": _Critique(["What is the load mass?"]),
            "round": 3, "max_rounds": 3, "clarification_answers": ["q1: 500 kg assumed"],
        })
        self.assertTrue(out["requirements_ready"])
        self.assertTrue(out["requirements_overruled"])
        self.assertIn("What is the load mass?", out["requirements"]["open_questions"])
        self.assertTrue(any("open questions" in n for n in out["requirements_lint_notes"]))

    def test_an_unanswered_critic_still_blocks(self):
        out = graph.finalize_node({
            "requirements": dict(self.SPEC), "critique": _Critique(["What is the load mass?"]),
            "round": 3, "max_rounds": 3, "clarification_answers": [],
        })
        self.assertFalse(out["requirements_ready"])

    def test_a_budget_with_rounds_left_still_blocks(self):
        out = graph.finalize_node({
            "requirements": dict(self.SPEC), "critique": _Critique(["What is the load mass?"]),
            "round": 1, "max_rounds": 3, "clarification_answers": ["q1: assumed"],
        })
        self.assertFalse(out["requirements_ready"])

    def test_a_satisfied_critic_needs_no_overrule(self):
        out = graph.finalize_node({
            "requirements": dict(self.SPEC), "critique": _Critique([], status="complete"),
            "round": 0, "max_rounds": 3, "clarification_answers": [],
        })
        self.assertTrue(out["requirements_ready"])
        self.assertFalse(out["requirements_overruled"])


class SimulationRoutingTests(unittest.TestCase):
    def test_a_topology_class_failure_checks_the_planners_budget(self):
        # It used to check the topology budget before re-entering the component
        # planner, which is the wrong node's budget.
        state = {
            "simulation_validation": {"verdict": "invalid", "failure_class": "topology"},
            "simulation_round": 1, "topology_round": 99, "component_plan_round": 0,
        }
        self.assertEqual(graph.route_after_simulation(state), "component_planner")

    def test_a_framing_failure_goes_back_to_the_framer(self):
        state = {
            "simulation_validation": {"verdict": "invalid", "failure_class": "framing"},
            "simulation_round": 1,
        }
        self.assertEqual(graph.route_after_simulation(state), "simulation_framer")

    def test_a_parameter_failure_goes_back_to_sizing(self):
        state = {
            "simulation_validation": {"verdict": "invalid", "failure_class": "parameter"},
            "simulation_round": 1, "sizing_round": 0,
        }
        self.assertEqual(graph.route_after_simulation(state), "sizing_planner")

    def test_an_overruled_simulation_review_is_not_a_topology_failure(self):
        # Observed live: the reviewer raised an error because a force criterion
        # was reported `not_evaluated` at the simulation stage -- it had already
        # passed at sizing, which is where its binding assigned it.  A redesign
        # cannot fix that, so the veto is bounded.
        state = {
            "simulation_validation": {"verdict": "valid", "failure_class": "none",
                                      "review_overruled": True},
            "simulation_round": 1,
        }
        self.assertEqual(graph.route_after_simulation(state), "finalize_simulation")

    def test_a_stalled_simulation_stops_rather_than_looping(self):
        state = {
            "simulation_validation": {"verdict": "invalid", "failure_class": "parameter"},
            "simulation_round": 1, "sizing_round": 0,
            "simulation_signature_history": ['["SM-PHYSICS"]', '["SM-PHYSICS"]'],
        }
        self.assertEqual(graph.route_after_simulation(state), "finalize_simulation")


if __name__ == "__main__":
    unittest.main()
