from chat_backend.result_formatter import format_design_result


def test_format_design_result_collects_cards():
    result = format_design_result(
        {
            "requirements": {
                "title": "Clamp",
                "restated_problem": "Clamp a part.",
                "functions": [],
                "global_constraints": {},
                "acceptance_criteria": [],
            },
            "research_synthesis": {"summary": "Use standard clamping patterns."},
            "design_brief": {"design_directives": ["Keep it simple."]},
            "component_plan": {
                "planning_summary": "Use a minimal fixed-pump clamping circuit.",
                "components": [{"id": "pump1", "comp_type": "pump"}],
                "design_ledger": [{"component_id": "pump1", "reason": "Provides flow."}],
            },
            "topology": {
                "design_narrative": "Pump feeds valve and cylinder.",
                "components": [{"id": "pump1", "comp_type": "pump", "role": "main pump"}],
                "connections": [],
            },
            "topology_validation": {"verdict": "valid", "summary": "Looks sound."},
            "sizing_plan": {
                "system_design_pressure_bar": 150,
                "pump_speed_rpm": 1450,
                "components": [],
            },
            "sizing": {
                "system_design_pressure_bar": 150,
                "system_flow_lpm": 12.5,
                "shaft_power_kw": 3.1,
                "components": [
                    {
                        "component_id": "pump1",
                        "comp_type": "pump",
                        "selected_key": "Danfoss_SNP2_12cc",
                        "computed_requirements": {"min_flow_lpm": 12.5},
                        "selected_params": {"flow_at_1450rpm_lpm": 16.31},
                        "achieved": {"flow_lpm": 16.31},
                        "ok": True,
                        "shortfalls": [],
                    }
                ],
                "notes": ["system flow = max of actuator flows = 12.50 L/min"],
            },
            "sizing_validation": {
                "verdict": "valid",
                "summary": "Sizing is sound.",
                "acceptance_checks": [],
                "selection_errors": [],
                "design_issues": [],
            },
            "simulation_plan": {
                "phases": [
                    {
                        "name": "extend",
                        "actuator_id": "cyl1",
                        "driving_side": "cap",
                        "load_N": 8000,
                        "stroke_mm": 50,
                    }
                ],
                "scenarios": ["power_loss_hold"],
                "rationale": "Prove the working stroke and hold scenario.",
            },
            "simulation": {
                "phases": [
                    {
                        "name": "extend",
                        "system_pressure_bar": 120,
                        "load_pressure_bar": 75,
                        "supply_dp_bar": 2.5,
                        "return_backpressure_bar": 1.1,
                        "velocity_m_s": 0.04,
                        "phase_time_s": 1.25,
                        "relief_open": False,
                        "overrunning": False,
                        "controlled": True,
                        "runaway_risk": False,
                    }
                ],
                "cycle_time_s": 1.25,
                "peak_system_pressure_bar": 120,
                "any_stall": False,
                "scenario_findings": ["power_loss_hold: OK -- pilot-operated check provides leak-free static holding."],
                "notes": [],
            },
            "simulation_validation": {
                "verdict": "valid",
                "summary": "Solved behavior meets the requirements.",
                "acceptance_checks": [
                    {
                        "criterion_id": "time",
                        "metric": "time_to_full_force",
                        "target": "<= 1.5 s",
                        "achieved": "1.25 s",
                        "passed": True,
                    }
                ],
                "safety_findings": [],
                "design_issues": [],
                "failure_class": "none",
            },
        }
    )

    assert result.title == "Clamp"
    assert result.topology["component_plan_summary"] == "Use a minimal fixed-pump clamping circuit."
    assert result.topology["design_directives"] == ["Keep it simple."]
    assert result.summary["component_count"] == 1
    assert result.validation["verdict"] == "valid"
    assert result.summary["sizing_verdict"] == "valid"
    assert result.sizing["system"]["system_flow_lpm"] == 12.5
    assert result.sizing["components"][0]["selected_key"] == "Danfoss_SNP2_12cc"
    assert result.sizing["calculations"][0]["achieved"]["flow_lpm"] == 16.31
    assert result.summary["simulation_verdict"] == "valid"
    assert result.summary["cycle_time_s"] == 1.25
    assert result.simulation["summary"]["peak_system_pressure_bar"] == 120
    assert result.simulation["phases"][0]["phase_time_s"] == 1.25
    assert result.simulation["validation"]["acceptance_checks"][0]["passed"] is True

    # Report markdown should read like a structured document, not raw JSON.
    assert result.report_markdown.startswith("# Clamp")
    assert "## Sizing Calculations" in result.report_markdown
    assert "Danfoss_SNP2_12cc" in result.report_markdown
    assert "## Simulation Results" in result.report_markdown

    # Diagram rendering is best-effort: either an SVG string or a clear error, never both/neither.
    assert (result.circuit_diagram_svg is None) != (result.diagram_error is None)
    if result.circuit_diagram_svg is not None:
        assert result.circuit_diagram_svg.startswith("<?xml") or "<svg" in result.circuit_diagram_svg
