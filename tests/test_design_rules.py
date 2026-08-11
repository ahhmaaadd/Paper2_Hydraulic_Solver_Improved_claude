"""The contract cards must stay in step with the checks that produce the errors.

The whole point of `design_rules` is that an agent is told the rules it is
graded on.  That guarantee only holds if adding a check to
`pipeline_validation.py` forces someone to document it, which is what the
coverage test below enforces.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import design_rules as dr  # noqa: E402
from rule_extraction import advisory_templates, blocking_templates, template_to_regex  # noqa: E402


def _requirements() -> dict:
    return {
        "functions": [{
            "id": "lift", "actuator_type": "linear", "orientation": "vertical",
            "load_type": "overrunning", "description": "raise and hold a suspended load",
            "total_travel": {"value": 1000, "unit": "mm"},
            "motion_phases": [{"name": "raise"}, {"name": "lower"}],
            "holding": {"must_hold_position": True, "no_creep": True, "retain_on_hose_burst": True},
        }],
        "derived_design_drivers": [
            {"capability": "load_holding", "related_function_ids": ["lift"]},
            {"capability": "counterbalance_overrunning", "related_function_ids": ["lift"]},
        ],
        "safety_requirements": [{"id": "hb", "category": "hose_burst"}],
        "operational_logic": {"interlocks": [], "sequence": []},
        "global_constraints": {"max_system_pressure": {"value": 250.0, "unit": "bar"}},
    }


class RuleCoverageTests(unittest.TestCase):
    def test_every_blocking_error_is_claimed_by_a_rule(self):
        claimed = {pattern for rule in dr.RULES for pattern in rule.error_patterns}
        unclaimed = sorted(blocking_templates() - claimed)
        self.assertEqual(
            unclaimed, [],
            "pipeline_validation can emit blocking errors that no design rule documents. "
            "Add a Rule for each, so the agent that has to satisfy it is told about it.",
        )

    def test_no_rule_claims_an_error_that_cannot_be_emitted(self):
        claimed = {pattern for rule in dr.RULES for pattern in rule.error_patterns}
        stale = sorted(claimed - blocking_templates() - advisory_templates())
        self.assertEqual(stale, [], "design rules document errors the checks no longer emit")

    def test_every_rule_is_on_a_card_and_has_an_owner(self):
        for rule in dr.RULES:
            self.assertTrue(rule.audiences, f"{rule.id} is on no card")
            self.assertIn(rule.owner, dr.Audience, f"{rule.id} has no routable owner")
            if rule.checked_by == dr.ADVISORY_ONLY:
                # Guidance that stops a mistake before any gate can see it.  It
                # earns its place on a card by being coaching, so it claims no
                # error string -- but it must be declared advisory deliberately,
                # never by forgetting to wire a rule to its check.
                self.assertFalse(
                    rule.error_patterns,
                    f"{rule.id} is marked advisory yet claims an error; point it at its check",
                )
                continue
            self.assertTrue(rule.error_patterns, f"{rule.id} claims no error")

    def test_rule_ids_are_unique(self):
        ids = [rule.id for rule in dr.RULES]
        self.assertEqual(sorted(ids), sorted(set(ids)))


class CardRenderingTests(unittest.TestCase):
    def setUp(self):
        self.ctx = dr.RuleContext(requirements=_requirements())

    def test_each_card_is_populated_and_within_budget(self):
        for audience in dr.Audience:
            card = dr.render_card(audience, self.ctx)
            self.assertIn("CONTRACT RULES", card)
            self.assertLessEqual(len(card), 7000, f"the {audience.value} card is too long to coach with")
            self.assertGreater(len(card), 200, f"the {audience.value} card rendered nothing useful")

    def test_no_card_is_silently_truncated(self):
        """Truncation drops rules the agent is still judged against.

        The netlist builder's card is the one that grows: it now carries every
        structural rule about how oil reaches an actuator.  If it outgrows the
        budget again, the rules cut off the end vanish from the prompt while the
        checks that enforce them stay armed, which is the worst of both.
        """
        for audience in dr.Audience:
            self.assertNotIn(
                "card truncated", dr.render_card(audience, self.ctx),
                f"the {audience.value} card no longer fits its budget; shorten rule bodies or "
                f"move what they coach into a deterministic builder rather than dropping them",
            )

    def test_cards_are_scoped_to_the_agent_that_can_violate_them(self):
        planner = dr.render_card(dr.Audience.PLANNER, self.ctx)
        framer = dr.render_card(dr.Audience.SIM, self.ctx)
        # The capability map is the planner's to satisfy; phase field conventions
        # are the framer's.  Neither should be carrying the other's rules.
        self.assertIn("CP-CAP-MAP", planner)
        self.assertNotIn("CP-CAP-MAP", framer)
        self.assertIn("SM-PHASE-FIELDS", framer)
        self.assertNotIn("SM-PHASE-FIELDS", planner)

    def test_a_rule_that_does_not_apply_is_not_rendered(self):
        # No interlocks are declared, so the interlock hardware rule is silent.
        card = dr.render_card(dr.Audience.PLANNER, self.ctx)
        self.assertNotIn("CP-INTERLOCK-HW", card)
        with_interlocks = dr.RuleContext(
            requirements={**_requirements(),
                          "operational_logic": {"interlocks": ["door closed before the ram runs"]}}
        )
        self.assertIn("CP-INTERLOCK-HW", dr.render_card(dr.Audience.PLANNER, with_interlocks))

    def test_the_holding_rule_names_the_functions_that_need_one(self):
        card = dr.render_card(dr.Audience.PLANNER, self.ctx)
        self.assertIn("'lift'", card)


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.ctx = dr.RuleContext(
            requirements=_requirements(),
            topology={"components": [
                {"id": "cyl_lift", "comp_type": "cylinder", "function_id": "lift"},
                {"id": "dcv_lift", "comp_type": "dcv", "function_id": "lift"},
            ]},
        )

    def test_an_error_resolves_to_exactly_one_rule(self):
        error = "Function 'lift' requires positive load/position holding but has no function-scoped actuator-side holding valve."
        matching = [rule.id for rule in dr.RULES if rule.matches(error)]
        self.assertEqual(len(matching), 1, f"ambiguous rule match: {matching}")

    def test_a_repair_names_the_component_the_port_and_the_fix(self):
        error = "Function 'lift' requires positive load/position holding but has no function-scoped actuator-side holding valve."
        repair = dr.repair_for(error, self.ctx)
        self.assertIn("counterbalance_valve", repair)   # overrunning load, not a static hold
        self.assertIn("cyl_lift", repair)               # the real actuator id, not a placeholder
        self.assertIn("dcv_lift", repair)
        self.assertIn(".C ->", repair)                  # the orientation that the gate demands

    def test_a_missing_motion_phase_repair_names_the_exact_phase(self):
        error = "Declared motion phase 'raise' for function 'lift' is missing from the simulation plan."
        repair = dr.repair_for(error, self.ctx)
        self.assertIn("lift_raise", repair)
        self.assertIn("cyl_lift", repair)

    def test_every_blocking_error_produces_some_repair(self):
        for template in sorted(blocking_templates()):
            rendered = template.replace("{}", "X")
            repair = dr.repair_for(rendered, self.ctx)
            self.assertTrue(repair and len(repair) > 20,
                            f"no usable repair text for: {template}")

    def test_owner_routing_sends_a_plan_failure_to_the_planner(self):
        self.assertEqual(
            dr.owner_for("Function 'lift' has no function-scoped directional-control element."),
            dr.Audience.PLANNER,
        )
        self.assertEqual(
            dr.owner_for("Holding valve 'cbv_lift' has no connected pilot port X."),
            dr.Audience.BUILDER,
        )
        self.assertEqual(
            dr.owner_for("Cylinder 'cyl_lift' has no explicit physical stroke in actuator_strokes_mm."),
            dr.Audience.SIZING,
        )


class TemplateRegexTests(unittest.TestCase):
    def test_a_template_matches_its_own_rendering(self):
        template = "Function '{}' has no simulation phase."
        self.assertTrue(template_to_regex(template).match("Function 'lift' has no simulation phase."))

    def test_a_template_does_not_match_a_different_error(self):
        template = "Function '{}' has no simulation phase."
        self.assertIsNone(template_to_regex(template).match("Function 'lift' has no actuator in the final topology."))


if __name__ == "__main__":
    unittest.main()
