from __future__ import annotations

from typing import Any

from chat_backend.diagram import DiagramUnavailableError, render_circuit_svg
from chat_backend.models import DesignResult


def as_plain(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if isinstance(value, dict):
        return {k: as_plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [as_plain(v) for v in value]
    return value


def _quantity_text(quantity: Any) -> str | None:
    q = as_plain(quantity)
    if not isinstance(q, dict):
        return None
    value = q.get("value")
    unit = q.get("unit") or ""
    qualifier = q.get("qualifier")
    raw = q.get("raw_text")
    if value is None:
        return raw
    prefix = f"{qualifier} " if qualifier else ""
    return f"{prefix}{value:g} {unit}".strip()


def _unique_citations(research: dict[str, Any]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    citations: list[dict[str, Any]] = []

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            url = value.get("url")
            if isinstance(url, str) and url and url not in seen:
                seen.add(url)
                citations.append({"title": value.get("title") or url, "url": url})
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(research)
    return citations


def _format_functions(requirements: dict[str, Any]) -> list[dict[str, Any]]:
    functions: list[dict[str, Any]] = []
    for fn in requirements.get("functions", []) or []:
        phases = []
        for phase in fn.get("motion_phases", []) or []:
            phases.append(
                {
                    "name": phase.get("name"),
                    "description": phase.get("description"),
                    "distance": _quantity_text(phase.get("distance")),
                    "speed": _quantity_text(phase.get("speed")),
                    "force": _quantity_text(phase.get("force")),
                    "duration": _quantity_text(phase.get("duration")),
                    "load_type": phase.get("load_type"),
                }
            )
        functions.append(
            {
                "id": fn.get("id"),
                "name": fn.get("name"),
                "description": fn.get("description"),
                "actuator_type": fn.get("actuator_type"),
                "orientation": fn.get("orientation"),
                "load_type": fn.get("load_type"),
                "total_travel": _quantity_text(fn.get("total_travel")),
                "peak_force": _quantity_text(fn.get("peak_force")),
                "holding_force": _quantity_text(fn.get("holding_force")),
                "phases": phases,
            }
        )
    return functions


def _format_acceptance(requirements: dict[str, Any]) -> list[dict[str, Any]]:
    criteria: list[dict[str, Any]] = []
    for item in requirements.get("acceptance_criteria", []) or []:
        criteria.append(
            {
                "id": item.get("id"),
                "description": item.get("description"),
                "metric": item.get("metric"),
                "comparator": item.get("comparator"),
                "target": _quantity_text(item.get("target")),
                "source": item.get("source"),
            }
        )
    return criteria


def _format_sizing(state: dict[str, Any]) -> dict[str, Any]:
    sizing_plan = as_plain(state.get("sizing_plan")) or {}
    sizing = as_plain(state.get("sizing")) or {}
    validation = as_plain(state.get("sizing_validation")) or {}
    components = sizing.get("components", []) or []

    return {
        "system": {
            "design_pressure_bar": sizing.get("system_design_pressure_bar"),
            "system_flow_lpm": sizing.get("system_flow_lpm"),
            "shaft_power_kw": sizing.get("shaft_power_kw"),
            "pump_speed_rpm": sizing_plan.get("pump_speed_rpm"),
            "line_velocity_pressure_m_s": sizing_plan.get("line_velocity_pressure_m_s"),
            "line_velocity_return_m_s": sizing_plan.get("line_velocity_return_m_s"),
            "simultaneous_functions": sizing_plan.get("simultaneous_functions"),
            "max_system_pressure_bar": sizing.get("max_system_pressure_bar"),
            "relief_setting_bar": sizing.get("relief_setting_bar"),
            "pump_capacity_flow_lpm": sizing.get("pump_capacity_flow_lpm"),
            "status": sizing.get("status"),
        },
        "plan": {
            "rationale": sizing_plan.get("rationale"),
            "assumptions": sizing_plan.get("assumptions", []) or [],
            "actuator_strokes_mm": sizing_plan.get("actuator_strokes_mm", {}) or {},
            "operating_cases": sizing_plan.get("operating_cases", []) or [],
            "concurrency_groups": sizing_plan.get("concurrency_groups", []) or [],
            "components": sizing_plan.get("components", []) or [],
        },
        "components": [
            {
                "component_id": item.get("component_id"),
                "comp_type": item.get("comp_type"),
                "selected_key": item.get("selected_key"),
                "computed_requirements": item.get("computed_requirements", {}) or {},
                "selected_params": item.get("selected_params", {}) or {},
                "achieved": item.get("achieved", {}) or {},
                "ok": item.get("ok", True),
                "shortfalls": item.get("shortfalls", []) or [],
            }
            for item in components
        ],
        "calculations": [
            {
                "component_id": item.get("component_id"),
                "comp_type": item.get("comp_type"),
                "required": item.get("computed_requirements", {}) or {},
                "achieved": item.get("achieved", {}) or {},
            }
            for item in components
            if item.get("computed_requirements") or item.get("achieved")
        ],
        "notes": sizing.get("notes", []) or [],
        "operating_cases": sizing.get("operating_cases", []) or [],
        "metrics": sizing.get("metrics", {}) or {},
        "validation": {
            "verdict": validation.get("verdict"),
            "summary": validation.get("summary"),
            "acceptance_checks": validation.get("acceptance_checks", []) or [],
            "selection_errors": validation.get("selection_errors", []) or [],
            "contract_errors": validation.get("contract_errors", []) or [],
            "design_issues": validation.get("design_issues", []) or [],
            "sizing_ready": state.get("sizing_ready"),
            "sizing_unresolved": state.get("sizing_unresolved"),
        },
    }


def _format_simulation(state: dict[str, Any]) -> dict[str, Any]:
    plan = as_plain(state.get("simulation_plan")) or {}
    simulation = as_plain(state.get("simulation")) or {}
    validation = as_plain(state.get("simulation_validation")) or {}
    phases = simulation.get("phases", []) or []

    return {
        "method": {
            "title": "Port-aware nonlinear hydraulic network and hybrid scenario solver",
            "summary": (
                "For each operating state, the solver compiles component ports and valve states "
                "into a nonlinear pressure/flow network, enforces node continuity, component "
                "constitutive equations and cylinder force balance, then evaluates transient "
                "storage/leakage scenarios, faults and standards design rules."
            ),
            "steps": [
                "Frame required operating phases and safety scenarios from the design brief.",
                "Compile explicit port nets, pilot lines and directional-valve states.",
                "Solve bounded node pressures, branch flows and actuator velocity with scaled residuals.",
                "Integrate accumulator and leakage scenarios and inject required failure states.",
                "Report convergence diagnostics; incomplete or unsupported checks never pass silently.",
                "Screen ISO 4413, ISO 1219-2 and ISO 13849 design-rule evidence separately from certification.",
            ],
        },
        "plan": {
            "rationale": plan.get("rationale"),
            "assumptions": plan.get("assumptions", []) or [],
            "phases": plan.get("phases", []) or [],
            "scenarios": plan.get("scenarios", []) or [],
        },
        "summary": {
            "cycle_time_s": simulation.get("cycle_time_s"),
            "peak_system_pressure_bar": simulation.get("peak_system_pressure_bar"),
            "any_stall": simulation.get("any_stall"),
            "phase_count": len(phases),
            "verdict": validation.get("verdict"),
            "solver_status": simulation.get("status"),
            "physics_status": simulation.get("physics_status"),
            "cycle_complete": simulation.get("cycle_complete"),
        },
        "phases": [
            {
                "name": item.get("name"),
                "actuator_id": item.get("actuator_id"),
                "held_actuator_ids": item.get("held_actuator_ids", []) or [],
                "status": item.get("status"),
                "system_pressure_bar": item.get("system_pressure_bar"),
                "load_pressure_bar": item.get("load_pressure_bar"),
                "supply_dp_bar": item.get("supply_dp_bar"),
                "return_backpressure_bar": item.get("return_backpressure_bar"),
                "driving_area_cm2": item.get("driving_area_cm2"),
                "velocity_m_s": item.get("velocity_m_s"),
                "flow_into_cyl_lpm": item.get("flow_into_cyl_lpm"),
                "phase_time_s": item.get("phase_time_s"),
                "stroke_mm": item.get("stroke_mm"),
                "relief_open": item.get("relief_open", False),
                "overrunning": item.get("overrunning", False),
                "controlled": item.get("controlled", True),
                "runaway_risk": item.get("runaway_risk", False),
                "notes": item.get("notes", []) or [],
                "detail": item.get("detail", {}) or {},
                "port_pressures_bar": item.get("port_pressures_bar", {}) or {},
                "branch_flows_lpm": item.get("branch_flows_lpm", {}) or {},
                "diagnostics": item.get("diagnostics", {}) or {},
            }
            for item in phases
        ],
        "scenario_findings": simulation.get("scenario_findings", []) or [],
        "safety_checks": simulation.get("safety_checks", []) or [],
        "capability_assessment": simulation.get("capability_assessment", {}) or {},
        "control_assessment": simulation.get("control_assessment", {}) or {},
        "benchmark_assessment": simulation.get("benchmark_assessment", {}) or {},
        "compliance": simulation.get("compliance", {}) or {},
        "metrics": simulation.get("metrics", {}) or {},
        "notes": simulation.get("notes", []) or [],
        "validation": {
            "verdict": validation.get("verdict"),
            "summary": validation.get("summary"),
            "acceptance_checks": validation.get("acceptance_checks", []) or [],
            "safety_findings": validation.get("safety_findings", []) or [],
            "plan_errors": validation.get("plan_errors", []) or [],
            "contract_errors": validation.get("contract_errors", []) or [],
            "design_issues": validation.get("design_issues", []) or [],
            "failure_class": validation.get("failure_class"),
            "compliance_failures": validation.get("compliance_failures", []) or [],
            "capability_failures": validation.get("capability_failures", []) or [],
            "control_failures": validation.get("control_failures", []) or [],
            "benchmark_failure": validation.get("benchmark_failure"),
            "release_actions": validation.get("release_actions", []) or [],
            "simulation_ready": state.get("simulation_ready"),
            "simulation_unresolved": state.get("simulation_unresolved"),
        },
    }


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _merge_selected_keys(
    components: list[dict[str, Any]], sizing_components: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    by_id = {c.get("component_id"): c.get("selected_key") for c in sizing_components}
    merged: list[dict[str, Any]] = []
    for component in components:
        component = dict(component)
        selected_key = by_id.get(component.get("id"))
        if selected_key:
            component["selected_key"] = selected_key
        merged.append(component)
    return merged


def _build_report_markdown(
    title: str,
    summary: dict[str, Any],
    requirements: dict[str, Any],
    topology: dict[str, Any],
    sizing: dict[str, Any],
    simulation: dict[str, Any],
    validation: dict[str, Any],
    assumptions: list[Any],
    gaps: list[Any],
    citations: list[dict[str, Any]],
) -> str:
    sections: list[str] = [f"# {title}"]

    headline = summary.get("headline")
    summary_lines = [
        f"- **Pipeline status:** {_fmt(summary.get('pipeline_status'))}; "
        f"design ready={_fmt(summary.get('ready'))}, release ready={_fmt(summary.get('release_ready'))}",
        f"- **Verdict:** validation={_fmt(summary.get('validation_verdict'))}, "
        f"sizing={_fmt(summary.get('sizing_verdict'))}, simulation={_fmt(summary.get('simulation_verdict'))}",
        f"- **Components:** {_fmt(summary.get('component_count'))} "
        f"({_fmt(summary.get('connection_count'))} connections)",
        f"- **System flow:** {_fmt(summary.get('system_flow_lpm'))} L/min, "
        f"**shaft power:** {_fmt(summary.get('shaft_power_kw'))} kW",
        f"- **Cycle time:** {_fmt(summary.get('cycle_time_s'))} s, "
        f"**peak pressure:** {_fmt(summary.get('peak_system_pressure_bar'))} bar",
    ]
    if summary.get("blocking_reasons"):
        summary_lines.append(
            f"- **Blocked at {_fmt(summary.get('blocking_stage'))}:** "
            + "; ".join(summary.get("blocking_reasons", []))
        )
    sections.append("## Summary\n" + (f"{headline}\n\n" if headline else "") + "\n".join(summary_lines))

    req_lines = []
    if requirements.get("restated_problem"):
        req_lines.append(requirements["restated_problem"])
    for fn in requirements.get("functions", []) or []:
        req_lines.append(
            f"- **{fn.get('name') or fn.get('id')}**: {fn.get('description') or ''} "
            f"(peak force {_fmt(fn.get('peak_force'))}, travel {_fmt(fn.get('total_travel'))})"
        )
    if requirements.get("acceptance_criteria"):
        req_lines.append("\n| Criterion | Metric | Target |\n|---|---|---|")
        for item in requirements["acceptance_criteria"]:
            req_lines.append(
                f"| {_fmt(item.get('description') or item.get('id'))} | {_fmt(item.get('metric'))} "
                f"| {item.get('comparator') or ''} {_fmt(item.get('target'))} |"
            )
    sections.append("## Requirements\n" + "\n".join(req_lines) if req_lines else "## Requirements\n-")

    topo_lines = []
    if topology.get("design_narrative"):
        topo_lines.append(topology["design_narrative"])
    components = topology.get("components", []) or []
    if components:
        ledger_by_id = {
            entry.get("component_id"): entry.get("reason")
            for entry in topology.get("design_ledger", []) or []
        }
        topo_lines.append("\n| Component | Role | Type | Rationale |\n|---|---|---|---|")
        for component in components:
            rationale = ledger_by_id.get(component.get("id")) or ""
            topo_lines.append(
                f"| {_fmt(component.get('id'))} | {_fmt(component.get('role'))} "
                f"| {_fmt(component.get('comp_type'))} | {rationale} |"
            )
    sections.append("## Component Selection\n" + "\n".join(topo_lines) if topo_lines else "## Component Selection\n-")

    sizing_lines = []
    system = sizing.get("system", {}) or {}
    sizing_lines.append(
        f"Design pressure {_fmt(system.get('design_pressure_bar'))} bar, "
        f"system flow {_fmt(system.get('system_flow_lpm'))} L/min, "
        f"shaft power {_fmt(system.get('shaft_power_kw'))} kW."
    )
    for note in sizing.get("notes", []) or []:
        sizing_lines.append(f"- {note}")
    sizing_components = sizing.get("components", []) or []
    if sizing_components:
        sizing_lines.append("\n| Component | Selected Part | Required | Achieved | OK |\n|---|---|---|---|---|")
        for item in sizing_components:
            required = ", ".join(f"{k}={_fmt(v)}" for k, v in (item.get("computed_requirements") or {}).items())
            achieved = ", ".join(f"{k}={_fmt(v)}" for k, v in (item.get("achieved") or {}).items())
            sizing_lines.append(
                f"| {_fmt(item.get('component_id'))} | {_fmt(item.get('selected_key'))} "
                f"| {required or '-'} | {achieved or '-'} | {_fmt(item.get('ok'))} |"
            )
    sections.append("## Sizing Calculations\n" + "\n".join(sizing_lines))

    sim_lines = []
    phases = simulation.get("phases", []) or []
    if phases:
        sim_lines.append(
            "| Phase | Status | Pressure (bar) | Velocity (m/s) | Time (s) | Relief | Overrunning | Runaway |"
            "\n|---|---|---|---|---|---|---|---|"
        )
        for phase in phases:
            sim_lines.append(
                f"| {_fmt(phase.get('name'))} | {_fmt(phase.get('status'))} | {_fmt(phase.get('system_pressure_bar'))} "
                f"| {_fmt(phase.get('velocity_m_s'))} | {_fmt(phase.get('phase_time_s'))} "
                f"| {_fmt(phase.get('relief_open'))} | {_fmt(phase.get('overrunning'))} "
                f"| {_fmt(phase.get('runaway_risk'))} |"
            )
    for finding in simulation.get("scenario_findings", []) or []:
        sim_lines.append(f"- {finding}")
    sections.append("## Simulation Results\n" + "\n".join(sim_lines) if sim_lines else "## Simulation Results\n-")

    benchmark = simulation.get("benchmark_assessment", {}) or {}
    if benchmark:
        benchmark_lines = [
            f"- **Problem:** {_fmt(benchmark.get('problem_id'))} — {_fmt(benchmark.get('name'))}",
            f"- **Coverage status:** {_fmt(benchmark.get('status'))}",
            f"- **Missing capabilities:** {', '.join(benchmark.get('missing_capabilities', []) or []) or '-'}",
            f"- **Missing analysis modes:** {', '.join(benchmark.get('missing_analysis_modes', []) or []) or '-'}",
            f"- **Required clarifications:** {', '.join(benchmark.get('required_clarifications', []) or []) or '-'}",
        ]
        sections.append("## Benchmark Coverage\n" + "\n".join(benchmark_lines))

    control = simulation.get("control_assessment", {}) or {}
    if control.get("checks"):
        control_lines = ["| Check | Status | Detail |", "|---|---|---|"]
        for check in control.get("checks", []):
            control_lines.append(f"| {_fmt(check.get('check'))} | {_fmt(check.get('status'))} | {_fmt(check.get('detail'))} |")
        sections.append("## Sequence and Interlock Checks\n" + "\n".join(control_lines))

    compliance = simulation.get("compliance", {}) or {}
    if compliance:
        compliance_lines = [f"**Screening verdict:** {_fmt(compliance.get('verdict'))}",
                            f"_{_fmt(compliance.get('claim'))}_"]
        compliance_lines.append("\n| Rule | Standard | Status | Evidence gap |\n|---|---|---|---|")
        for rule in compliance.get("rules", []) or []:
            compliance_lines.append(
                f"| {_fmt(rule.get('rule_id'))} | {_fmt(rule.get('standard'))} | {_fmt(rule.get('status'))} "
                f"| {', '.join(rule.get('missing_evidence', []) or []) or '-'} |"
            )
        sections.append("## Standards Design-Rule Screening\n" + "\n".join(compliance_lines))

    validation_lines = [f"**Verdict:** {_fmt(validation.get('verdict'))} - {_fmt(validation.get('summary'))}"]
    sections.append("## Validation\n" + "\n".join(validation_lines))

    if assumptions or gaps:
        misc_lines = []
        for item in assumptions:
            misc_lines.append(f"- Assumption: {item if isinstance(item, str) else item.get('text', item)}")
        for item in gaps:
            misc_lines.append(f"- Gap: {item if isinstance(item, str) else item.get('text', item)}")
        sections.append("## Assumptions & Gaps\n" + "\n".join(misc_lines))

    if citations:
        sections.append(f"## Citations\n{len(citations)} source(s) referenced below.")

    return "\n\n".join(sections)


def format_design_result(state: dict[str, Any]) -> DesignResult:
    plain = as_plain(state) or {}
    requirements = as_plain(plain.get("requirements")) or {}
    research = as_plain(plain.get("research_synthesis")) or {}
    design_brief = as_plain(plain.get("design_brief")) or {}
    component_plan = as_plain(plain.get("component_plan")) or {}
    topology = as_plain(plain.get("topology")) or {}
    validation = as_plain(plain.get("topology_validation")) or {}
    sizing = _format_sizing(plain)
    simulation = _format_simulation(plain)

    title = requirements.get("title") or requirements.get("application") or "Hydraulic Design"
    topology_components = topology.get("components", []) or []
    topology_connections = topology.get("connections", []) or []

    formatted_requirements = {
        "application": requirements.get("application"),
        "restated_problem": requirements.get("restated_problem"),
        "global_constraints": requirements.get("global_constraints") or {},
        "functions": _format_functions(requirements),
        "acceptance_criteria": _format_acceptance(requirements),
        "safety_requirements": requirements.get("safety_requirements", []) or [],
    }

    formatted_research = {
        "summary": research.get("summary"),
        "component_class_evidence": research.get("component_class_evidence", []) or [],
        "circuit_patterns": research.get("circuit_patterns", []) or [],
        "sizing_guidance": research.get("sizing_guidance", []) or [],
        "standards": research.get("standards", []) or [],
        "open_gaps": research.get("open_gaps", []) or [],
    }

    formatted_topology = {
        "design_narrative": topology.get("design_narrative"),
        "design_directives": design_brief.get("design_directives", []) or [],
        "component_plan_summary": component_plan.get("planning_summary"),
        "connection_intent": component_plan.get("connection_intent", []) or [],
        "design_ledger": component_plan.get("design_ledger", []) or [],
        "components": topology_components,
        "connections": topology_connections,
        "function_implementations": topology.get("function_implementations", []) or [],
        "design_decisions": topology.get("design_decisions", []) or [],
    }

    formatted_validation = {
        "pipeline_status": plain.get("pipeline_status"),
        "ready": plain.get("ready"),
        "release_ready": plain.get("release_ready"),
        "blocking_stage": plain.get("blocking_stage"),
        "blocking_reasons": plain.get("blocking_reasons", []) or [],
        "verdict": validation.get("verdict"),
        "summary": validation.get("summary"),
        "structural_errors": validation.get("structural_errors", []) or [],
        "structural_warnings": validation.get("structural_warnings", []) or [],
        "design_issues": validation.get("design_issues", []) or [],
        "topology_ready": plain.get("topology_ready"),
        "topology_unresolved": plain.get("topology_unresolved"),
        "requirements_unresolved": plain.get("unresolved_blocking"),
    }

    assumptions: list[dict[str, Any] | str] = []
    assumptions.extend(requirements.get("assumptions", []) or [])
    assumptions.extend(topology.get("assumptions", []) or [])

    gaps: list[dict[str, Any] | str] = []
    gaps.extend(research.get("open_gaps", []) or [])
    gaps.extend(topology.get("catalog_gaps", []) or [])

    summary = {
        "pipeline_status": plain.get("pipeline_status"),
        "ready": bool(plain.get("ready")),
        "release_ready": bool(plain.get("release_ready")),
        "blocking_stage": plain.get("blocking_stage"),
        "blocking_reasons": plain.get("blocking_reasons", []) or [],
        "semantic_reviews_skipped": plain.get("semantic_reviews_skipped", 0),
        "execution_stats": plain.get("execution_stats", {}) or {},
        "headline": topology.get("design_narrative") or requirements.get("restated_problem"),
        "planned_component_count": len(component_plan.get("components", []) or []),
        "component_count": len(topology_components),
        "connection_count": len(topology_connections),
        "validation_verdict": validation.get("verdict"),
        "sizing_verdict": sizing.get("validation", {}).get("verdict"),
        "simulation_verdict": simulation.get("validation", {}).get("verdict"),
        "system_flow_lpm": sizing.get("system", {}).get("system_flow_lpm"),
        "shaft_power_kw": sizing.get("system", {}).get("shaft_power_kw"),
        "cycle_time_s": simulation.get("summary", {}).get("cycle_time_s"),
        "peak_system_pressure_bar": simulation.get("summary", {}).get("peak_system_pressure_bar"),
        "unresolved": bool(
            not plain.get("ready")
            or plain.get("unresolved_blocking")
            or plain.get("topology_unresolved")
            or plain.get("sizing_unresolved")
            or plain.get("simulation_unresolved")
        ),
    }

    raw = {
        "requirements": requirements,
        "research_synthesis": research,
        "design_brief": design_brief,
        "component_plan": component_plan,
        "topology": topology,
        "topology_validation": validation,
        "sizing_plan": as_plain(plain.get("sizing_plan")) or {},
        "sizing": as_plain(plain.get("sizing")) or {},
        "sizing_validation": as_plain(plain.get("sizing_validation")) or {},
        "simulation_plan": as_plain(plain.get("simulation_plan")) or {},
        "simulation": as_plain(plain.get("simulation")) or {},
        "simulation_validation": as_plain(plain.get("simulation_validation")) or {},
    }

    citations = _unique_citations(research)

    diagram_components = _merge_selected_keys(topology_components, sizing.get("components", []))
    circuit_diagram_svg = None
    diagram_error = None
    try:
        circuit_diagram_svg = render_circuit_svg(
            {"components": diagram_components, "connections": topology_connections}
        )
    except DiagramUnavailableError as exc:
        diagram_error = str(exc)

    report_markdown = _build_report_markdown(
        title,
        summary,
        formatted_requirements,
        formatted_topology,
        sizing,
        simulation,
        formatted_validation,
        assumptions,
        gaps,
        citations,
    )

    return DesignResult(
        title=title,
        summary=summary,
        requirements=formatted_requirements,
        research=formatted_research,
        topology=formatted_topology,
        sizing=sizing,
        simulation=simulation,
        validation=formatted_validation,
        assumptions=assumptions,
        gaps=gaps,
        citations=citations,
        report_markdown=report_markdown,
        circuit_diagram_svg=circuit_diagram_svg,
        diagram_error=diagram_error,
        raw=raw,
    )
