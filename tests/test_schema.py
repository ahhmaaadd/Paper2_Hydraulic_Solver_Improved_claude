from schema import ComponentPlan


def test_component_plan_accepts_system_ledger_without_function_id():
    plan = ComponentPlan.model_validate(
        {
            "planning_summary": "Use a shared power unit and one actuator branch.",
            "reasoning": "Pump and relief are system-wide, not tied to one actuator.",
            "components": [
                {"id": "pump1", "comp_type": "pump", "role": "system pressure source"},
            ],
            "connection_intent": [
                {
                    "description": "Pump feeds the pressure line.",
                    "from_hint": "pump1.P",
                    "to_hint": "dcv1.P",
                }
            ],
            "design_ledger": [
                {
                    "function_id": None,
                    "component_id": "pump1",
                    "realized_by": ["pump1"],
                    "reason": "Provides flow for the whole circuit.",
                }
            ],
        }
    )

    assert plan.design_ledger[0].function_id is None
    assert plan.design_ledger[0].component_id == "pump1"
