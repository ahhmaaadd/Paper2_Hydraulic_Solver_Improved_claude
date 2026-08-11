from __future__ import annotations

from chat_backend.models import DesignResult, RevisionRoute


CHANGE_WORDS = {
    "change",
    "revise",
    "modify",
    "replace",
    "remove",
    "add",
    "increase",
    "decrease",
    "reduce",
    "raise",
    "lower",
    "make",
    "switch",
    "use",
}

REQUIREMENT_TERMS = {
    "pressure",
    "bar",
    "force",
    "kn",
    "stroke",
    "travel",
    "mm",
    "speed",
    "time",
    "second",
    "seconds",
    "cycle",
    "load",
    "mass",
    "kg",
    "actuator",
    "cylinder",
    "orientation",
    "vertical",
    "horizontal",
    "hold",
    "safety",
    "standard",
    "flow",
    "l/min",
}

HARD_REQUIREMENT_TERMS = REQUIREMENT_TERMS - {"hold", "holding", "cylinder", "flow"}

TOPOLOGY_TERMS = {
    "valve",
    "pump",
    "tank",
    "relief",
    "dcv",
    "connection",
    "port",
    "line",
    "circuit",
    "topology",
    "component",
    "accumulator",
    "counterbalance",
    "pilot",
    "flow control",
}

PRESENTATION_TERMS = {
    "explain",
    "why",
    "summarize",
    "summary",
    "show",
    "list",
    "what",
    "which",
    "describe",
}


def classify_revision_request(text: str) -> RevisionRoute:
    lowered = text.lower()
    has_change = any(word in lowered for word in CHANGE_WORDS)
    has_requirement = any(term in lowered for term in REQUIREMENT_TERMS)
    has_hard_requirement = any(term in lowered for term in HARD_REQUIREMENT_TERMS)
    has_topology = any(term in lowered for term in TOPOLOGY_TERMS)
    has_presentation = any(term in lowered for term in PRESENTATION_TERMS)
    has_number = any(ch.isdigit() for ch in lowered)

    if has_presentation and not has_change and not has_number:
        return RevisionRoute.presentation_only
    if has_topology and has_change and not has_number and not has_hard_requirement:
        return RevisionRoute.topology_only
    if has_requirement or has_number:
        return RevisionRoute.requirements_affecting
    if has_topology:
        return RevisionRoute.topology_only
    if has_change:
        return RevisionRoute.requirements_affecting
    return RevisionRoute.presentation_only


def answer_from_result(question: str, result: DesignResult | None) -> str:
    if result is None:
        return "There is no completed design to explain yet."

    lowered = question.lower()
    validation = result.validation
    topology = result.topology
    requirements = result.requirements
    simulation = result.simulation

    if "solver" in lowered or "simulation" in lowered or "phase" in lowered:
        summary = simulation.get("summary", {}) or {}
        sim_validation = simulation.get("validation", {}) or {}
        phases = simulation.get("phases", []) or []
        lines = [
            f"Solver verdict: {sim_validation.get('verdict') or 'unknown'}.",
            sim_validation.get("summary") or "No solver summary was produced.",
        ]
        if summary:
            lines.append(
                "Solved totals: "
                f"cycle time {summary.get('cycle_time_s', 'unknown')} s, "
                f"peak pressure {summary.get('peak_system_pressure_bar', 'unknown')} bar."
            )
        if phases:
            lines.append("Solved phases:")
            for phase in phases:
                lines.append(
                    f"- {phase.get('name')}: {phase.get('system_pressure_bar')} bar, "
                    f"{phase.get('velocity_m_s')} m/s, {phase.get('phase_time_s')} s, "
                    f"controlled={phase.get('controlled')}"
                )
        return "\n".join(lines)

    if "component" in lowered or "parts" in lowered:
        components = topology.get("components", []) or []
        if not components:
            return "No topology components are available in the completed design."
        lines = ["The current design uses these component instances:"]
        for comp in components:
            lines.append(f"- {comp.get('id')}: {comp.get('comp_type')} for {comp.get('role')}")
        return "\n".join(lines)

    if "validation" in lowered or "valid" in lowered:
        verdict = validation.get("verdict") or "unknown"
        summary = validation.get("summary") or "No validation summary was produced."
        return f"Validation verdict: {verdict}. {summary}"

    if "requirement" in lowered:
        restated = requirements.get("restated_problem") or "No requirements summary is available."
        return restated

    headline = result.summary.get("headline") or result.title
    verdict = result.summary.get("validation_verdict") or "unknown"
    return f"{headline}\n\nValidation verdict: {verdict}."


def build_revision_query(original_query: str, result: DesignResult | None, request: str) -> str:
    previous_requirements = result.raw.get("requirements") if result else {}
    return (
        "Revise this hydraulic design task while preserving every previous requirement "
        "that is not contradicted by the requested change.\n\n"
        f"ORIGINAL USER REQUEST:\n{original_query}\n\n"
        f"PREVIOUS FINAL REQUIREMENTS JSON:\n{previous_requirements}\n\n"
        f"REQUESTED CHANGE:\n{request}\n\n"
        "Return an updated complete hydraulic system design for the changed task."
    )
