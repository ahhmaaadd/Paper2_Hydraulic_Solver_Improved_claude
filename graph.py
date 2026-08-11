"""
LangGraph wiring for the full pipeline:

    requirements (extract -> critic -> human loop -> finalize)
      -> research (planner -> parallel web_research -> synthesizer)
      -> topology (design_brief -> component_planner -> netlist_builder -> topology_validator)
      -> sizing   (sizing_planner -> sizing_calculator -> sizing_validator)
      -> solve    (simulation_framer -> numerical_solver -> simulation_validator)
      -> finalize_pipeline -> END

Design ideas carried over:
  * a curated DesignBrief goes in, not a raw spec dump
  * plan -> wire split, with a design_ledger recording what is being built
  * the builder is given the EXACT valid ports per component
  * an invalid netlist is REPAIRED in place rather than re-rolled

Added this round:
  * every agent is handed a `design_rules` contract card generated from the same
    constants the gates check, so it is told the rules it is graded on;
  * `gate_preflight` runs those gates as soon as an artifact exists, repairs in
    code anything with exactly one correct answer, and turns what is left into
    an instruction naming the component, the port and the change;
  * each design node retries inside itself with that instruction before spending
    a graph round, and routing escalates to the stage that can actually fix the
    failure rather than the one that noticed it;
  * every agent call is traced, so `run_design.py` can print what each agent was
    asked and what it answered as the run happens.
"""

from __future__ import annotations

import operator
import json
from operator import add
from typing import Annotated, List, Optional, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import interrupt, Command, Send

from utils import make_llm
from tools import web_search
from tools import (
    ALLOWED_TYPES,
    available_component_classes, compact_catalog_envelope, port_reference,
)
from observability import call_context, get_tracer, traced
import observability as obs
from design_rules import Audience, context_from_state, render_card
import gate_preflight as preflight
from sizing_engine import run_sizing, check_acceptance
from hydraulic_engine.feasibility import assess as assess_feasibility
from solver_model import run_simulation, verify_acceptance
from requirements_lint import lint_requirements
# The contract checks themselves are now called through `gate_preflight`, which
# adds the auto-repairs and the actionable repair text.  Only the two helpers the
# nodes use directly are imported here.
from pipeline_validation import (
    component_plan_check,
    netlist_structural_check,
    restore_planned_components,
)
from schema import (
    normalize_plan_maps,
    RequirementsSpec, CritiqueResult,
    ResearchPlan, TaskFinding, ResearchSynthesis,
    DesignBrief, ComponentPlan, TopologyDesign, TopologyReview,
    SizingPlan, SizingReview,
    SimulationPlan, SimulationReview,
)
from prompts import (
    REFERENCE_CIRCUITS,
    EXTRACTOR_PROMPT,
    CRITIC_PROMPT,
    RESEARCH_PLANNER_PROMPT,
    RESEARCH_DISTILLER_PROMPT,
    RESEARCH_SYNTHESIZER_PROMPT,
    DESIGN_BRIEF_PROMPT,
    COMPONENT_PLANNER_PROMPT,
    NETLIST_BUILDER_PROMPT,
    SIZING_PLANNER_PROMPT,
    SIZING_REVIEWER_PROMPT,
    SIMULATION_FRAMER_PROMPT,
    SIMULATION_REVIEWER_PROMPT,
    TOPOLOGY_REVIEWER_PROMPT,
)

# --------------------------------------------------------------------------- #
# Structured-output agents (method="json_schema" -> strict mode)               #
#                                                                              #
# Built lazily and cached, for two reasons: importing this module must not      #
# require an API key (the deterministic tests and `run_design.py --deterministic`#
# run offline), and each agent is wrapped so its exact prompt and parsed answer  #
# are traced without any node body having to care.                              #
# --------------------------------------------------------------------------- #
_AGENT_SPECS = {
    "extractor": (RequirementsSpec, "extractor"),
    "critic": (CritiqueResult, "critic"),
    "research_planner": (ResearchPlan, "research"),
    "research_distiller": (TaskFinding, "research"),
    "research_synthesizer": (ResearchSynthesis, "research"),
    "design_brief": (DesignBrief, "design_brief"),
    "component_planner": (ComponentPlan, "component_planner"),
    "netlist_builder": (TopologyDesign, "netlist_builder"),
    "topology_reviewer": (TopologyReview, "reviewer"),
    "sizing_planner": (SizingPlan, "sizing_planner"),
    "sizing_reviewer": (SizingReview, "reviewer"),
    "simulation_framer": (SimulationPlan, "simulation_framer"),
    "simulation_reviewer": (SimulationReview, "reviewer"),
    "assumptions": (None, "assumptions"),
}
_AGENTS: dict[str, object] = {}


def agent(name: str):
    """The traced, structured-output runnable for one pipeline agent."""
    if name not in _AGENTS:
        model, node = _AGENT_SPECS[name]
        runnable = make_llm(node)
        if model is not None:
            runnable = runnable.with_structured_output(model, method="json_schema")
        _AGENTS[name] = traced(name, runnable)
    return _AGENTS[name]

# --------------------------------------------------------------------------- #
# State                                                                        #
# --------------------------------------------------------------------------- #
class OverallState(TypedDict, total=False):
    user_query: str

    # requirements
    clarification_answers: Annotated[List[str], operator.add]
    requirements: Optional[RequirementsSpec]
    critique: Optional[CritiqueResult]
    round: int
    max_rounds: int
    ready: bool
    requirements_ready: bool
    # Design pressure and per-axis bore/flow, computed from the requirements and
    # the catalog before any component is placed.  See hydraulic_engine.feasibility.
    feasibility: dict
    requirements_lint_notes: List[str]
    requirements_overruled: bool
    benchmark_problem_id: Optional[int]
    unresolved_blocking: bool
    pipeline_status: str
    blocking_stage: Optional[str]
    blocking_reasons: List[str]
    blocking_repairs: List[str]
    release_ready: bool
    execution_stats: dict
    # Deterministic repairs applied in code, and retries absorbed inside a node.
    inner_retries: int

    # research
    research_plan: dict
    research_tasks: List[dict]
    task: dict
    research_findings: Annotated[List[dict], add]
    research_synthesis: dict

    # topology
    design_brief: dict
    component_plan: dict
    component_plan_errors: List[str]
    component_plan_repairs: List[str]
    component_plan_warnings: List[str]
    component_plan_round: int
    component_plan_signature_history: List[str]
    topology: dict
    topology_validation: dict
    topology_round: int
    max_topology_rounds: int
    max_component_plan_rounds: int
    topology_error_history: List[str]
    topology_signature_history: List[str]
    # Rounds where the deterministic checks were clean and only the semantic
    # reviewer objected; the reviewer's veto is bounded, the gates' is not.
    reviewer_only_rounds: int
    topology_review_overruled: bool
    auto_repairs: List[str]
    topology_ready: bool
    topology_unresolved: bool

    # --- sizing phase ---
    sizing_plan: dict
    sizing_plan_errors: List[str]
    sizing_plan_repairs: List[str]
    sizing: dict
    sizing_validation: dict
    sizing_round: int
    max_sizing_rounds: int
    sizing_signature_history: List[str]
    sizing_reviewer_only_rounds: int
    sizing_review_overruled: bool
    sizing_ready: bool
    sizing_unresolved: bool

    # --- simulation / solver phase ---
    simulation_plan: dict
    simulation_plan_errors: List[str]
    simulation_plan_repairs: List[str]
    simulation: dict
    simulation_validation: dict
    simulation_round: int
    max_simulation_rounds: int
    simulation_signature_history: List[str]
    simulation_reviewer_only_rounds: int
    simulation_ready: bool
    simulation_unresolved: bool

    # cost/latency controls and transparent run accounting
    max_research_tasks: int
    research_distillation: bool
    skip_research: bool
    semantic_reviews_skipped: int


# --------------------------------------------------------------------------- #
# Retry budgets                                                                #
#                                                                              #
# These used to be scattered literals that disagreed with each other: the
# planner was gated on `max_topology_rounds` in one router and on
# `max_component_plan_rounds` in another, and `max_sizing_rounds` defaulted to 3
# in one place and 2 in another.  One table, one accessor.
#
# `*_inner` budgets are retries inside a node, which cost one model call each.
# The others are graph rounds, which cost a whole downstream stage.
# --------------------------------------------------------------------------- #
BUDGETS = {
    "component_plan": 4,
    "topology": 6,
    "sizing": 3,
    "simulation": 3,
    "planner_inner": 2,
    "sizing_inner": 2,
    "framer_inner": 2,
}


def _budget(state: dict, name: str) -> int:
    return int(state.get(f"max_{name}_rounds", BUDGETS[name]))


def _push_signature(state: dict, stage: str, report) -> List[str]:
    """Track the identity of each stage's failure set so a stall is detectable.

    Comparing raw error strings made a stalled repair loop look like progress
    whenever a number inside a message moved.  The report's signature is built
    from (rule id, target) pairs instead.
    """
    history = list(state.get(f"{stage}_signature_history", []) or [])
    history.append(report.signature() if report is not None else "[]")
    return history


def _stalled(state: dict, stage: str) -> bool:
    history = state.get(f"{stage}_signature_history", []) or []
    return len(history) >= 2 and history[-1] == history[-2] and history[-1] != "[]"


def _req_dict(req) -> dict:
    if req is None:
        return {}
    if hasattr(req, 'model_dump'):
        return req.model_dump()
    return req if isinstance(req, dict) else {}


def _to_json(obj) -> str:
    if obj is None:
        return "{}"
    if hasattr(obj, "model_dump_json"):
        return obj.model_dump_json(indent=2)
    if isinstance(obj, dict):
        return json.dumps(obj, indent=2, default=str)
    return str(obj)


def _acceptance_repair(check: dict) -> str:
    """Name the lever that moves a failed criterion, by what it measures.

    "achieved 112 kN against >= 135 kN" is a fact; which input to change is the
    part the sizing planner needs, and it differs by quantity.
    """
    metric = str(check.get("metric") or "").lower()
    head = (
        f"{check.get('criterion_id')}: achieved {check.get('achieved')} against target "
        f"{check.get('target')}."
    )
    if "force" in metric or "thrust" in metric or "clamp" in metric:
        return (
            f"{head} Force is area x pressure. Raise the operating case's load_N for that phase to "
            f"the required force so a larger bore is selected, or lower system_design_pressure_bar "
            f"(a lower pressure forces a bigger bore, and bigger bore x lower pressure still wins "
            f"when the catalog has the bore). Do not raise the design pressure above the ceiling."
        )
    if "speed" in metric or "velocity" in metric:
        return (
            f"{head} Speed is flow divided by area. Raise the case's target speed so the pump is "
            f"sized for it, or reduce the bore by raising system_design_pressure_bar. If the "
            f"achieved speed is too HIGH, meter that phase: set mode='meter_out' and give the "
            f"function a flow-control element."
        )
    if "time" in metric or "cycle" in metric:
        return (
            f"{head} Phase time is stroke divided by speed. Check the case's stroke_mm against the "
            f"declared travel, and raise its speed target if the stroke is right."
        )
    if "pressure" in metric:
        return (
            f"{head} Lower system_design_pressure_bar; the engine adds the relief valve's own flow "
            f"override on top of the setting, so the working pressure needs headroom under the "
            f"ceiling."
        )
    if "drift" in metric or "synchron" in metric:
        return (
            f"{head} Drift is leak volume over piston area. Increase the area (lower the design "
            f"pressure), use a leak-free pilot check valve for the hold, or add closed-loop position "
            f"control for a synchronisation tolerance."
        )
    return (
        f"{head} Adjust the judgment that drives it -- design pressure sets the bore and therefore "
        f"the force; the speed target sets the flow and therefore the pump."
    )


def _capability_repair(item: dict) -> str:
    """Name the component types that realize a capability the design is missing.

    "capability load_holding: fail" tells the planner nothing it can act on; the
    accepted types do, and they come from the same table the check consults.
    """
    from hydraulic_engine.capabilities import CAPABILITY_COMPONENTS

    capability = item.get("capability")
    accepted = sorted(CAPABILITY_COMPONENTS.get(capability, set()))
    detail = item.get("detail") or f"capability '{capability}' is not realized"
    if not accepted:
        return f"{detail}. No component type in the catalog provides it; record a blocking catalog_gap."
    extra = (
        " Its C port must also bolt directly onto the cylinder port, with pilot X from the opposite "
        "work line."
        if capability in {"load_holding", "counterbalance_overrunning"} else ""
    )
    return (
        f"{detail}. Add a component whose comp_type is one of {accepted}, and set its function_id to "
        f"the function that needs it (or exactly \"system\" for shared hardware).{extra}"
    )


def _compact_sizing_context(sizing: dict | None) -> dict:
    """Keep only simulation-framing fields; omit bulky catalog parameter dumps."""
    sizing = sizing or {}
    return {
        "status": sizing.get("status"),
        "system_design_pressure_bar": sizing.get("system_design_pressure_bar"),
        "max_system_pressure_bar": sizing.get("max_system_pressure_bar"),
        "relief_setting_bar": sizing.get("relief_setting_bar"),
        "system_flow_lpm": sizing.get("system_flow_lpm"),
        "operating_cases": sizing.get("operating_cases", []) or [],
        "components": [
            {
                "component_id": item.get("component_id"),
                "comp_type": item.get("comp_type"),
                "selected_key": item.get("selected_key"),
                "computed_requirements": item.get("computed_requirements", {}),
                "achieved": item.get("achieved", {}),
                "ok": item.get("ok"),
            }
            for item in sizing.get("components", []) or []
        ],
    }


# =========================================================================== #
# REQUIREMENTS PHASE                                                          #
# =========================================================================== #
def extract_node(state: OverallState) -> dict:
    msgs = [SystemMessage(EXTRACTOR_PROMPT), HumanMessage(state["user_query"])]
    answers = state.get("clarification_answers") or []
    if answers:
        joined = "\n".join(f"- {a}" for a in answers)
        msgs.append(HumanMessage(
            "Additional clarifications from the user (treat as authoritative; "
            "update the spec and re-tag affected values as 'explicit'):\n" + joined
        ))
    spec: RequirementsSpec = agent("extractor").invoke(msgs)
    return {"requirements": spec, "round": state.get("round", 0)}


def critic_node(state: OverallState) -> dict:
    spec = state["requirements"]
    payload = (
        "ORIGINAL USER TEXT:\n" + state["user_query"]
        + "\n\nEXTRACTED SPEC (JSON):\n" + spec.model_dump_json(indent=2)
    )
    critique: CritiqueResult = agent("critic").invoke([SystemMessage(CRITIC_PROMPT), HumanMessage(payload)])
    return {"critique": critique}


def human_node(state: OverallState) -> dict:
    critique = state["critique"]
    questions = [
        {"id": q.id, "question": q.question, "why_it_matters": q.why_it_matters}
        for q in critique.blocking_questions
    ]
    answer = interrupt({"type": "requirements_clarification", "questions": questions})
    answers = answer if isinstance(answer, list) else [str(answer)]
    return {"clarification_answers": answers, "round": state.get("round", 0) + 1}


def finalize_node(state: OverallState) -> dict:
    spec = state["requirements"]
    critique = state.get("critique")
    unresolved = False
    answered = list(state.get("clarification_answers") or [])
    rounds_spent = state.get("round", 0) >= state.get("max_rounds", 3)
    if critique:
        if critique.proposed_assumptions:
            spec.assumptions.extend(critique.proposed_assumptions)
        if critique.completeness_status == "needs_clarification":
            unresolved = True
    # The critic can keep finding new questions indefinitely.  Once the
    # clarification budget is spent AND every question it did ask has been
    # answered -- with documented engineering assumptions, in a batch run -- a
    # design should proceed with the open questions recorded, not be refused.
    # Observed live: benchmark 11 answered six questions across three rounds and
    # was still blocked at requirements, so nothing was ever designed.
    overruled = unresolved and rounds_spent and bool(answered)
    if overruled:
        unresolved = False

    # Several downstream gates key off specific requirement fields; when the
    # extractor drops one, the gate does not fail, it silently never fires.
    # Repair what is deterministically repairable and record what was changed.
    spec_dict = _req_dict(spec)
    linted, lint_notes = lint_requirements(spec_dict)

    # The benchmark id is supplied by the caller running a benchmark, never
    # inferred from prose.  Inferring it would let similar-sounding prompts
    # claim a coverage profile they were not evaluated against.
    injected_id = state.get("benchmark_problem_id")
    if injected_id is not None and linted.get("benchmark_problem_id") is None:
        linted["benchmark_problem_id"] = injected_id
        lint_notes.append(f"Benchmark problem id {injected_id} injected by the caller.")

    if overruled:
        open_questions = [
            q.question if hasattr(q, "question") else str(q)
            for q in (critique.blocking_questions if critique else [])
        ]
        linted.setdefault("open_questions", []).extend(open_questions)
        note = (
            f"The requirements critic still reports open questions after "
            f"{state.get('round', 0)} clarification round(s); {len(answered)} answer(s) were "
            f"supplied and recorded as assumptions. Proceeding with the design and carrying the "
            f"open questions forward: {open_questions}"
        )
        lint_notes.append(note)
        get_tracer().warn(note)

    # Feasibility is decided here, on the requirements alone, before a single
    # component exists.  Design pressure is a one-dimensional search over the
    # catalog's pressure classes; leaving it to the planner produced a 630 bar
    # design for a catalog whose best part is rated 350, and the failure only
    # surfaced as thirty "no catalog part fits" errors after a topology had been
    # built, reviewed and re-reviewed.
    feasibility = assess_feasibility(linted)
    if feasibility.get("status") == "infeasible":
        get_tracer().warn(
            "Feasibility triage: no design pressure in this catalog serves every axis. "
            + "; ".join(
                f"{item.get('function_id')}: {item.get('requirement')}"
                for item in feasibility.get("required_architecture", [])
            )
        )
    return {
        "requirements": linted,
        "requirements_lint_notes": lint_notes,
        "requirements_ready": not unresolved,
        "requirements_overruled": overruled,
        "feasibility": feasibility,
        "ready": False,
        "unresolved_blocking": unresolved,
    }


def route_after_critic(state: OverallState) -> str:
    critique = state["critique"]
    rounds_left = state.get("round", 0) < state.get("max_rounds", 3)
    if critique.completeness_status == "needs_clarification" and rounds_left:
        return "human"
    return "finalize"


def route_after_requirements(state: OverallState) -> str:
    return "research_planner" if state.get("requirements_ready") else "finalize_pipeline"


# =========================================================================== #
# RESEARCH PHASE                                                              #
# =========================================================================== #
def research_planner_node(state: OverallState) -> dict:
    plan: ResearchPlan = agent("research_planner").invoke([
        SystemMessage(RESEARCH_PLANNER_PROMPT),
        HumanMessage("Hydraulic requirements specification:\n" + _to_json(state.get("requirements"))),
    ])
    # Bound fan-out and de-duplicate near-identical searches.  This is both a
    # latency/cost control and a guard against research noise overwhelming the
    # circuit-facing context.
    limit = max(1, int(state.get("max_research_tasks", 6)))
    tasks = []
    seen_queries = set()
    for task in plan.tasks:
        item = task.model_dump()
        query_key = " ".join(str(item.get("query") or "").lower().split())
        if not query_key or query_key in seen_queries:
            continue
        seen_queries.add(query_key)
        tasks.append(item)
        if len(tasks) >= limit:
            break
    compact_plan = plan.model_dump()
    compact_plan["tasks"] = tasks
    return {"research_plan": compact_plan, "research_tasks": tasks}


def fan_out_research(state: OverallState) -> List[Send]:
    tasks = state.get("research_tasks", []) or [
        {
            "id": "baseline_hydraulic_design_rules",
            "category": "standard",
            "query": "hydraulic machinery circuit safety design ISO 4413 application standard",
            "objective": "Identify baseline hydraulic design and application-standard constraints.",
            "related_function_ids": [],
        }
    ]
    return [
        Send(
            "web_research",
            {
                "task": task,
                "research_distillation": state.get("research_distillation", False),
                "skip_research": state.get("skip_research", False),
            },
        )
        for task in tasks
    ]


def web_research_node(state: OverallState) -> dict:
    task = state["task"]
    if state.get("skip_research"):
        # `--no-research` has to mean no external calls at all, not "one search".
        # The synthesizer still runs and still constrains itself to the catalog
        # vocabulary; it simply has no web evidence to cite.
        return {"research_findings": [{
            "task_id": task["id"], "category": task.get("category", "standard"),
            "summary": "Web research was disabled for this run.",
            "confidence": "low", "key_points": [], "component_candidates": [],
            "formulas": [], "values": [], "standards": [], "citations": [],
        }]}
    try:
        results = web_search(task["query"], max_results=3)
    except Exception as exc:
        return {"research_findings": [{
            "task_id": task["id"], "category": task["category"],
            "summary": f"Search failed: {exc}", "confidence": "low",
            "key_points": [], "component_candidates": [], "formulas": [],
            "values": [], "standards": [], "citations": [],
        }]}
    payload = (
        "Research task:\n" + json.dumps(task, indent=2)
        + "\n\nWeb search results:\n" + json.dumps(results, indent=2, default=str)
    )
    if state.get("research_distillation"):
        finding: TaskFinding = agent("research_distiller").invoke(
            [SystemMessage(RESEARCH_DISTILLER_PROMPT), HumanMessage(payload)]
        )
        return {"research_findings": [finding.model_dump()]}

    # Fast/default path: retain source snippets and citations without another
    # model call.  The single synthesizer call performs cross-task distillation.
    finding = {
        "task_id": task["id"],
        "category": task["category"],
        "summary": "\n".join(
            f"{item.get('title')}: {item.get('content')}"
            for item in results
        )[:3200],
        "key_points": [
            (item.get("content") or "")[:600]
            for item in results
            if item.get("content")
        ],
        "component_candidates": [],
        "formulas": [],
        "values": [],
        "standards": [],
        "citations": [
            {"title": item.get("title"), "url": item.get("url")}
            for item in results
            if item.get("url")
        ],
        "confidence": "medium" if results else "low",
    }
    return {"research_findings": [finding]}


def research_synthesizer_node(state: OverallState) -> dict:
    payload = (
        "Requirements:\n" + _to_json(state.get("requirements"))
        + "\n\nCATALOG-AVAILABLE COMPONENT CLASSES (recommend ONLY from these):\n"
        + available_component_classes()
        + "\n\nResearch findings:\n" + json.dumps(state.get("research_findings", []), indent=2, default=str)
    )
    synth: ResearchSynthesis = agent("research_synthesizer").invoke([SystemMessage(RESEARCH_SYNTHESIZER_PROMPT), HumanMessage(payload)])
    return {"research_synthesis": synth.model_dump()}


# =========================================================================== #
# TOPOLOGY PHASE                                                              #
# =========================================================================== #
# The netlist structural check lives in `pipeline_validation` so that
# `gate_preflight` and `design_rules` can use it without importing the graph.
structural_check = netlist_structural_check


def design_brief_node(state: OverallState) -> dict:
    brief: DesignBrief = agent("design_brief").invoke([
        SystemMessage(DESIGN_BRIEF_PROMPT),
        HumanMessage("Requirements specification:\n" + _to_json(state.get("requirements"))),
    ])
    return {"design_brief": brief.model_dump()}


def _feasibility_block(feasibility: dict | None) -> str:
    """The pre-design feasibility triage, rendered for a planning prompt.

    Design pressure is a one-dimensional search over the pressure classes the
    catalog offers, so it is computed rather than judged; the planner is given
    the answer and the ceiling instead of being left to guess and be corrected
    after a topology exists.  See `hydraulic_engine.feasibility`.
    """
    if not feasibility:
        return ""
    lines = [
        "\n\nFEASIBILITY TRIAGE (computed from the requirements and the catalog, before any design):",
        f"  recommended system_design_pressure_bar: {feasibility.get('recommended_design_pressure_bar')}",
        f"  highest design pressure this catalog can serve: "
        f"{feasibility.get('catalog_max_design_pressure_bar')} bar -- never exceed it",
        f"  most flow one work line can carry: {feasibility.get('line_flow_capacity_lpm')} L/min",
    ]
    lines += [f"  - {note}" for note in feasibility.get("notes", []) or []]
    architecture = feasibility.get("required_architecture") or []
    if architecture:
        lines.append("  This machine CANNOT be built as a plain single-stage circuit. Per axis:")
        for item in architecture:
            lines.append(f"    {item.get('function_id')}: {item.get('requirement')}")
            lines += [f"      option: {opt}" for opt in item.get("options", [])]
    return "\n".join(lines)


def component_planner_node(state: OverallState) -> dict:
    rs = state.get("research_synthesis", {}) or {}
    payload = (
        "DESIGN BRIEF:\n" + _to_json(state.get("design_brief"))
        + "\n\nRESEARCH -- buildable circuit patterns:\n"
        + json.dumps(rs.get("circuit_patterns", []), indent=2, default=str)
        + "\n\nRESEARCH -- recommended component classes:\n"
        + json.dumps(rs.get("component_class_evidence", []), indent=2, default=str)
        + "\n\nRESEARCH -- applicable standards/design rules:\n"
        + json.dumps(rs.get("standards", []), indent=2, default=str)
        + "\n\nCOMPACT CATALOG ENVELOPE (types/ports only; sizing selects exact parts):\n"
        + compact_catalog_envelope()
        + _feasibility_block(state.get("feasibility"))
        + "\n\nPlan the circuit (think first, then types, then intent)."
    )
    previous_plan = state.get("component_plan")
    validation = state.get("topology_validation") or {}
    simulation_validation = state.get("simulation_validation") or {}
    previous_errors = (
        state.get("component_plan_errors", [])
        + validation.get("structural_errors", [])
        + simulation_validation.get("contract_errors", [])
        + simulation_validation.get("safety_findings", [])
        + [
            item.get("detail") or f"missing capability: {item.get('capability')}"
            for item in simulation_validation.get("capability_failures", []) or []
        ]
        + [
            item.get("detail") or f"control failure: {item.get('check')}"
            for item in simulation_validation.get("control_failures", []) or []
        ]
        + (
            [
                "Benchmark coverage failure: "
                + json.dumps(simulation_validation.get("benchmark_failure"), default=str)
            ]
            if simulation_validation.get("benchmark_failure")
            else []
        )
        + [
            item.get("description", "")
            for item in validation.get("design_issues", [])
            if item.get("severity") == "error"
        ]
    )
    previous_repairs = state.get("component_plan_repairs", []) or []
    if previous_plan and previous_errors:
        payload += (
            "\n\nRETRY CONTRACT: revise the previous full plan. Preserve every valid function-scoped "
            "component and add/correct only what the listed errors require.\n"
            "PREVIOUS PLAN:\n" + json.dumps(previous_plan, separators=(",", ":"), default=str)
            + "\nERRORS:\n" + "\n".join(f"- {item}" for item in previous_errors)
            + ("\nHOW TO FIX:\n" + "\n".join(f"- {item}" for item in previous_repairs)
               if previous_repairs else "")
        )

    requirements = _req_dict(state.get("requirements"))
    card = render_card(Audience.PLANNER, context_from_state(state))
    messages = [SystemMessage(COMPONENT_PLANNER_PROMPT), SystemMessage(card),
                SystemMessage(REFERENCE_CIRCUITS), HumanMessage(payload)]
    labels = ["design brief", "research", "catalog envelope", "contract card", "exemplars"]

    # An in-node retry is by far the cheapest correction available: one planner
    # call, against a graph round that costs a builder call and a validator call
    # as well.  Two attempts here remove most single-omission failures before
    # any of that is spent.
    tracer = get_tracer()
    report = None
    plain_plan: dict = {}
    inner_retries = 0
    for attempt in range(1 + _budget(state, "planner_inner")):
        with call_context(labels=labels, repairs=previous_repairs if attempt == 0 else report.repairs):
            plan: ComponentPlan = agent("component_planner").invoke(messages)
        plain_plan = plan.model_dump()
        report = preflight.preflight_component_plan(plain_plan, requirements)
        tracer.gate("component_plan_check", report.errors, report.warnings, report.repairs)
        if report.ok:
            break
        inner_retries += 1
        messages = messages[:-1] + [HumanMessage(payload + "\n\n" + report.as_retry_block(plain_plan))]

    return {
        "component_plan": plain_plan,
        "component_plan_errors": report.errors if report else [],
        "component_plan_repairs": report.repairs if report else [],
        "component_plan_warnings": report.warnings if report else [],
        "component_plan_signature_history": _push_signature(state, "component_plan", report),
        "component_plan_round": state.get("component_plan_round", 0) + 1,
        "inner_retries": state.get("inner_retries", 0) + inner_retries,
        "topology_ready": False,
        "sizing_ready": False,
        "simulation_ready": False,
    }


def route_after_component_planner(state: OverallState) -> str:
    # The planner gets its own budget; it used to be gated on the topology
    # budget in this router and on the plan budget in the other one, so the two
    # disagreed about how many attempts it had.
    if (
        state.get("component_plan_errors")
        and state.get("component_plan_round", 0) < _budget(state, "component_plan")
        and not _stalled(state, "component_plan")
    ):
        return "component_planner"
    return "netlist_builder"


def netlist_builder_node(state: OverallState) -> dict:
    plan = state["component_plan"]
    types_used = [c["comp_type"] for c in plan.get("components", [])]
    # also include any type the validator might want us to add (whole allowed set as fallback ref)
    ref = port_reference(set(types_used) | set(ALLOWED_TYPES))

    prev = state.get("topology_validation")
    repairs = (prev or {}).get("repairs", []) or []
    if prev and prev.get("verdict") == "invalid" and state.get("topology"):
        # REPAIR MODE: edit the existing netlist to fix exactly the reported issues.
        # Only ERRORS are work.  Warnings and auto-repair notes used to be pasted
        # in here too, which asked the builder to "fix" the sentence describing a
        # repair that had already been applied -- whose only available action was
        # to undo it.
        issues = list(prev.get("structural_errors", [])) + [
            i["description"] for i in prev.get("design_issues", []) if i.get("severity") == "error"
        ]
        payload = (
            "PORT REFERENCE (valid ports per type):\n" + ref
            + "\n\nCOMPONENT PLAN (design ledger / intent):\n" + json.dumps(plan, indent=2, default=str)
            + "\n\nCURRENT NETLIST:\n" + _to_json(state.get("topology"))
            + "\n\nVALIDATION ISSUES TO FIX:\n"
            + "\n".join(f"- {x}" for x in issues)
            + ("\n\nHOW TO FIX EACH:\n" + "\n".join(f"- {x}" for x in repairs) if repairs else "")
            + (
                "\n\nALREADY AUTO-REPAIRED (present in the netlist above -- keep them):\n"
                + "\n".join(f"- {x}" for x in prev.get("auto_repair_notes", []) or [])
                if prev.get("auto_repair_notes") else ""
            )
        )
    else:
        # BUILD MODE: turn the plan into the complete netlist.
        payload = (
            "PORT REFERENCE (valid ports per type):\n" + ref
            + "\n\nCOMPONENT PLAN to wire into a complete netlist:\n" + json.dumps(plan, indent=2, default=str)
        )

    card = render_card(Audience.BUILDER, context_from_state(state))
    with call_context(labels=["port reference", "component plan", "contract card", "exemplars"],
                      repairs=repairs):
        design: TopologyDesign = agent("netlist_builder").invoke([
            SystemMessage(NETLIST_BUILDER_PROMPT), SystemMessage(card),
            SystemMessage(REFERENCE_CIRCUITS), HumanMessage(payload),
        ])
    plain_design, restored = restore_planned_components(design.model_dump(), plan)
    if restored:
        plain_design.setdefault("open_issues", []).append(
            "Deterministic plan-preservation guard restored omitted component ids: "
            + ", ".join(restored)
            + ". They are unwired for that reason only -- wire them per the plan's connection_intent."
        )
    return {"topology": plain_design, "topology_round": state.get("topology_round", 0) + 1}


def topology_validator_node(state: OverallState) -> dict:
    design = state["topology"]
    requirements = _req_dict(state.get("requirements"))
    component_plan = state.get("component_plan")
    # Everything with exactly one correct fix -- a dangling relief port, an
    # inverted V/C pair, a missing function_implementation entry, an approved
    # plan amendment -- is repaired in code before an LLM round is spent.
    report = preflight.preflight_topology(design, requirements, component_plan)
    plan_errors = state.get("component_plan_errors", []) or []
    plan_warnings = state.get("component_plan_warnings", []) or []
    errors = list(dict.fromkeys(plan_errors + report.errors))
    repairs = list(dict.fromkeys(
        (state.get("component_plan_repairs", []) or []) + report.repairs
    ))
    warnings = list(dict.fromkeys(plan_warnings + report.warnings))
    get_tracer().gate("topology contract", errors, warnings, repairs, report.auto_repairs)

    payload = (
        "DESIGN BRIEF:\n" + _to_json(state.get("design_brief"))
        + "\n\nREQUIREMENTS (the standard you are judging against):\n"
        + _to_json(requirements)
        + "\n\nPROPOSED TOPOLOGY:\n" + _to_json(design)
        + "\n\nEVERY DETERMINISTIC STRUCTURAL AND CONTRACT CHECK PASSED.\n"
        + ("Connections placed deterministically (these are correct):\n"
           + "\n".join(f"- {note}" for note in report.auto_repairs)
           if report.auto_repairs else "")
        + ("\nAdvisory notes (not errors): " + json.dumps(warnings) if warnings else "")
    )
    skipped = 0
    if errors:
        # There is no value in paying for a semantic review of a netlist that
        # already violates a deterministic contract.  Review after repair.
        review_verdict = "invalid"
        review_issues = []
        review_summary = "Deterministic topology preflight failed; semantic review deferred until structure is valid."
        skipped = 1
    else:
        with call_context(labels=["design brief", "topology", "structural check"]):
            review: TopologyReview = agent("topology_reviewer").invoke(
                [SystemMessage(TOPOLOGY_REVIEWER_PROMPT), HumanMessage(payload)]
            )
        review_verdict = review.verdict
        review_issues = [i.model_dump() for i in review.design_issues]
        review_summary = review.summary
    verdict = "invalid" if (errors or review_verdict == "invalid") else "valid"
    validation = {
        "verdict": verdict,
        "structural_errors": errors,
        # Advisory findings are kept apart from the auto-repair notes.  Merging
        # them made a successful repair look like outstanding work: the router
        # counted it as "fixable" and the builder was asked to undo it.
        "structural_warnings": warnings,
        "auto_repair_notes": report.auto_repairs,
        "repairs": repairs,
        # Which stage can actually fix this.  Routing on the owner instead of on
        # the stage that noticed stops the builder being asked to repair
        # something only the planner can change.
        "owners": report.owners(),
        "design_issues": review_issues,
        "summary": review_summary,
        "semantic_review_skipped": bool(skipped),
    }
    # Count only the rounds where the deterministic checks were clean and the
    # semantic reviewer alone objected; that is the veto being bounded.
    reviewer_only = bool(
        not errors and any(i.get("severity") == "error" for i in review_issues)
    )
    return {
        "topology": design,
        # An approved plan amendment is merged into the component plan in place.
        # Writing it back is what makes the approval survive to the next round --
        # otherwise the builder is asked to justify the same addition every time.
        "component_plan": component_plan,
        "topology_validation": validation,
        "topology_signature_history": _push_signature(state, "topology", report),
        "reviewer_only_rounds": state.get("reviewer_only_rounds", 0) + (1 if reviewer_only else 0),
        "auto_repairs": list(state.get("auto_repairs", []) or []) + report.auto_repairs,
        "semantic_reviews_skipped": state.get("semantic_reviews_skipped", 0) + skipped,
    }


def finalize_topology_node(state: OverallState) -> dict:
    v = state.get("topology_validation", {})
    blocking_gaps = [g for g in state.get("topology", {}).get("catalog_gaps", []) if g.get("blocking")]
    reviewer_errors = [i for i in v.get("design_issues", []) or [] if i.get("severity") == "error"]
    exhausted = state.get("reviewer_only_rounds", 0) >= MAX_REVIEWER_ONLY_ROUNDS

    # A design that satisfies every deterministic contract, and whose only
    # remaining objections come from the semantic reviewer after it has had its
    # attempts, proceeds with those objections recorded rather than blocking.
    # The physics stages downstream are a far better judge of whether the
    # reviewer was right than another redesign round is.
    overruled = bool(
        reviewer_errors and exhausted and not v.get("structural_errors") and not blocking_gaps
    )
    valid = (v.get("verdict") == "valid" or overruled) and not blocking_gaps
    notes = []
    if overruled:
        notes = [
            "Proceeding past unresolved semantic review issues: every deterministic structural and "
            "contract check passed, and the reviewer had "
            f"{MAX_REVIEWER_ONLY_ROUNDS} attempts to have them repaired. The issues are recorded: "
            + "; ".join(i.get("description", "") for i in reviewer_errors)
        ]
        get_tracer().warn(notes[0])
    return {
        "topology_ready": valid,
        "topology_unresolved": not valid,
        "topology_review_overruled": overruled,
        "auto_repairs": list(state.get("auto_repairs", []) or []) + notes,
    }


MAX_REVIEWER_ONLY_ROUNDS = 2


def route_after_topology_validator(state: OverallState) -> str:
    v = state["topology_validation"]
    design = state.get("topology", {})
    rounds_left = state.get("topology_round", 0) < _budget(state, "topology")
    # Only errors are work.  A warning never makes a design "fixable": treating
    # warnings as work meant a benign unconnected control port, or the note left
    # behind by a successful auto-repair, consumed a whole repair round.
    reviewer_errors = any(i.get("severity") == "error" for i in v.get("design_issues", []))
    fixable = bool(v.get("structural_errors")) or reviewer_errors

    # The deterministic checks are the authority; the semantic review is judgment.
    # A review that objects to a design the checks have cleared gets a bounded
    # number of attempts to be right, then the design proceeds with its issues
    # recorded. Observed live: the reviewer demanded a relief valve be "in the
    # pressure line" that the netlist already had it in, and burned the whole
    # topology budget on it.
    if reviewer_errors and not v.get("structural_errors"):
        if state.get("reviewer_only_rounds", 0) >= MAX_REVIEWER_ONLY_ROUNDS:
            return "finalize_topology"
    only_blocking_gap = (
        v["verdict"] == "invalid" and not fixable
        and any(g.get("blocking") for g in design.get("catalog_gaps", []))
    )
    if v["verdict"] == "invalid" and fixable and rounds_left and not only_blocking_gap:
        plan_rounds_left = state.get("component_plan_round", 0) < _budget(state, "component_plan")
        if state.get("component_plan_errors") and plan_rounds_left:
            return "component_planner"
        # A failure the builder cannot own -- a refused plan amendment, a missing
        # capability -- goes straight to the node that can change what is being
        # built, instead of being handed back to the node that cannot.
        if Audience.PLANNER.value in (v.get("owners") or []) and plan_rounds_left:
            return "component_planner"
        # A repair round that produced exactly the same failure set as the last
        # one means the builder is stuck: the instruction cannot be satisfied by
        # wiring alone.  Escalate to the planner, which is allowed to change what
        # is being built, rather than spending the remaining budget re-running an
        # impossible repair.
        if _stalled(state, "topology") and plan_rounds_left:
            return "component_planner"
        return "netlist_builder"          # REPAIR in place (not full regenerate)
    return "finalize_topology"


def route_after_finalized_topology(state: OverallState) -> str:
    return "sizing_planner" if state.get("topology_ready") else "finalize_pipeline"



# =========================================================================== #
# SIZING PHASE                                                               #
# =========================================================================== #
def sizing_planner_node(state: OverallState) -> dict:
    rs = state.get("research_synthesis", {}) or {}
    payload = (
        "DESIGN BRIEF:\n" + _to_json(state.get("design_brief"))
        + "\n\nTOPOLOGY (components + connections to size):\n" + _to_json(state.get("topology"))
        + "\n\nRESEARCH -- sizing guidance:\n"
        + json.dumps(rs.get("sizing_guidance", []), indent=2, default=str)
        + _feasibility_block(state.get("feasibility"))
    )
    prev = state.get("sizing_validation")
    previous_repairs = (prev or {}).get("repairs", []) or []
    if prev and prev.get("verdict") == "invalid":
        fails = prev.get("selection_errors", []) + prev.get("contract_errors", []) + [
            c["criterion_id"] + ": " + (c.get("detail") or "failed")
            for c in prev.get("acceptance_checks", []) if not c.get("passed")
        ] + [i["description"] for i in prev.get("design_issues", []) if i.get("severity") == "error"]
        payload += ("\n\nThe previous sizing was REJECTED. Adjust judgment (design pressure, margins, "
                    "governing force/speed) to fix EXACTLY these, without over-sizing the rest:\n"
                    + "\n".join(f"- {x}" for x in fails)
                    + ("\nHOW TO FIX:\n" + "\n".join(f"- {x}" for x in previous_repairs)
                       if previous_repairs else ""))

    requirements = _req_dict(state.get("requirements"))
    topology = state.get("topology", {})
    card = render_card(Audience.SIZING, context_from_state(state))
    messages = [SystemMessage(SIZING_PLANNER_PROMPT), SystemMessage(card), HumanMessage(payload)]
    labels = ["design brief", "topology", "research", "contract card"]

    tracer = get_tracer()
    report = None
    sizing_plan: dict = {}
    inner_retries = 0
    for attempt in range(1 + _budget(state, "sizing_inner")):
        with call_context(labels=labels, repairs=previous_repairs if attempt == 0 else report.repairs):
            plan: SizingPlan = agent("sizing_planner").invoke(messages)
        # Strict structured outputs cannot express arbitrary-key maps, so the
        # model emits pair lists that are converted at the engine boundary.
        sizing_plan = normalize_plan_maps(plan.model_dump())
        # Preflighting the PLAN before the engine runs turns a whole wasted
        # sizing+validation round into one cheap re-ask, and fills the strokes
        # and speed targets that are mechanically derivable.
        report = preflight.preflight_sizing_plan(topology, sizing_plan, requirements)
        tracer.gate("sizing plan contract", report.errors, report.warnings,
                    report.repairs, report.auto_repairs)
        if report.ok:
            break
        inner_retries += 1
        messages = messages[:-1] + [HumanMessage(payload + "\n\n" + report.as_retry_block(sizing_plan))]

    return {
        "sizing_plan": sizing_plan,
        "sizing_plan_errors": report.errors if report else [],
        "sizing_plan_repairs": report.repairs if report else [],
        "inner_retries": state.get("inner_retries", 0) + inner_retries,
        "auto_repairs": list(state.get("auto_repairs", []) or []) + (report.auto_repairs if report else []),
        "sizing_ready": False,
        "simulation_ready": False,
    }


def sizing_calculator_node(state: OverallState) -> dict:
    """DETERMINISTIC: compute sizes and select catalog parts. No LLM arithmetic."""
    result = run_sizing(state["topology"], state["sizing_plan"], _req_dict(state.get("requirements")))
    return {"sizing": result, "sizing_round": state.get("sizing_round", 0) + 1}


def sizing_validator_node(state: OverallState) -> dict:
    sizing = state["sizing"]
    requirements = _req_dict(state.get("requirements"))
    # deterministic: parts that could not be selected, and acceptance-criteria checks
    selection_errors = [
        f"{c['component_id']} ({c['comp_type']}): no catalog part fits -> {c['shortfalls']}"
        for c in sizing.get("components", []) if not c.get("ok")
    ]
    checks = check_acceptance(requirements, sizing)
    failed = [c for c in checks if c.get("status") in {"fail", "error"}]
    report = preflight.preflight_sizing_result(
        state.get("topology", {}), state.get("sizing_plan", {}), sizing, requirements,
    )
    contract_errors = [f.error for f in report.blocking if "no catalog part fits" not in f.error]
    repairs = list(dict.fromkeys(report.repairs + [_acceptance_repair(c) for c in failed]))
    get_tracer().gate("sizing result contract", report.errors, report.warnings, repairs)

    # A criterion the sizing stage cannot evaluate -- one assigned to simulation,
    # or one asking for a quantity the engine does not compute -- is not a sizing
    # fault.  Shown the raw list, the reviewer read every `not_evaluated` as an
    # unverified requirement and rejected sound sizing on it, indefinitely,
    # because nothing downstream could ever change the answer.
    deferred = [c for c in checks if c.get("status") == "not_evaluated"]
    payload = (
        "DESIGN BRIEF:\n" + _to_json(state.get("design_brief"))
        + "\n\nSIZING RESULT (selected parts + achieved values):\n" + _to_json(sizing)
        + "\n\nAUTOMATIC ACCEPTANCE CHECKS:\n"
        + json.dumps([c for c in checks if c not in deferred], indent=2, default=str)
        + "\n\nCRITERIA DEFERRED TO A LATER STAGE (not sizing faults; do not reject the sizing "
          "for these -- they are verified by the physics solver, or need data the sizing engine "
          "does not produce):\n"
        + json.dumps([c.get("criterion_id") for c in deferred], default=str)
        + "\n\nSELECTION ERRORS (undersized catalog): " + json.dumps(selection_errors)
    )
    skipped = 0
    if selection_errors or failed or contract_errors:
        review_verdict = "invalid"
        review_issues = []
        review_summary = "Deterministic sizing preflight failed; semantic review deferred until calculations are complete."
        skipped = 1
    else:
        with call_context(labels=["design brief", "sizing result", "acceptance checks"]):
            review: SizingReview = agent("sizing_reviewer").invoke(
                [SystemMessage(SIZING_REVIEWER_PROMPT), HumanMessage(payload)]
            )
        review_verdict = review.verdict
        review_issues = [i.model_dump() for i in review.issues]
        review_summary = review.summary
    verdict = "invalid" if (selection_errors or failed or contract_errors or review_verdict == "invalid") else "valid"
    # Count the rounds in which every deterministic check was clean and only the
    # semantic reviewer objected; that is the veto being bounded, exactly as at
    # the topology stage.
    reviewer_only = bool(
        review_verdict == "invalid" and not selection_errors and not failed and not contract_errors
    )
    return {
        "sizing_validation": {
            "verdict": verdict,
            "acceptance_checks": checks,
            "selection_errors": selection_errors,
            "contract_errors": contract_errors,
            "repairs": repairs,
            "design_issues": review_issues,
            "summary": review_summary,
            "semantic_review_skipped": bool(skipped),
        },
        "sizing_reviewer_only_rounds": state.get("sizing_reviewer_only_rounds", 0) + (1 if reviewer_only else 0),
        "sizing_signature_history": _push_signature(state, "sizing", report),
        "semantic_reviews_skipped": state.get("semantic_reviews_skipped", 0) + skipped,
    }


def _sizing_reviewer_only(v: dict) -> bool:
    """The deterministic sizing gate is clean and only the reviewer objects."""
    return bool(
        v.get("verdict") == "invalid"
        and any(i.get("severity") == "error" for i in v.get("design_issues", []) or [])
        and not v.get("selection_errors")
        and not v.get("contract_errors")
        and not any(c.get("status") in {"fail", "error"} for c in v.get("acceptance_checks", []))
    )


def finalize_sizing_node(state: OverallState) -> dict:
    v = state.get("sizing_validation", {})
    # A sizing result that satisfies every deterministic check, and whose only
    # remaining objection is the semantic reviewer's after it has had its
    # attempts, proceeds with that objection recorded.  Without this bound the
    # reviewer could reject sizing forever over acceptance criteria the sizing
    # stage is not the one to verify, and the run ended as `blocked_sizing` with
    # no deterministic error to report -- the "unknown" rows of the last summary.
    overruled = bool(
        _sizing_reviewer_only(v)
        and state.get("sizing_reviewer_only_rounds", 0) >= MAX_REVIEWER_ONLY_ROUNDS
    )
    valid = v.get("verdict") == "valid" or overruled
    notes = []
    if overruled:
        notes = [
            "Proceeding past unresolved sizing review issues: every deterministic selection, "
            "contract and acceptance check passed, and the reviewer had "
            f"{MAX_REVIEWER_ONLY_ROUNDS} attempts to have them repaired. The issues are recorded: "
            + "; ".join(
                i.get("description", "")
                for i in v.get("design_issues", []) or []
                if i.get("severity") == "error"
            )
        ]
        get_tracer().warn(notes[0])
    return {
        "sizing_ready": valid,
        "sizing_unresolved": not valid,
        "sizing_review_overruled": overruled,
        "auto_repairs": list(state.get("auto_repairs", []) or []) + notes,
    }


def route_after_sizing_validator(state: OverallState) -> str:
    v = state["sizing_validation"]
    rounds_left = state.get("sizing_round", 0) < _budget(state, "sizing")
    # if the only problem is an undersized catalog, replanning cannot help -> finalize (escalate)
    only_undersized = (v["verdict"] == "invalid" and bool(v.get("selection_errors"))
                       and not any(c.get("status") in {"fail", "error"} for c in v.get("acceptance_checks", []))
                       and not v.get("contract_errors")
                       and not any(i.get("severity") == "error" for i in v.get("design_issues", [])))
    # The deterministic checks are the authority; the semantic review is judgment.
    if _sizing_reviewer_only(v) and state.get("sizing_reviewer_only_rounds", 0) >= MAX_REVIEWER_ONLY_ROUNDS:
        return "finalize_sizing"
    if v["verdict"] == "invalid" and rounds_left and not only_undersized and not _stalled(state, "sizing"):
        return "sizing_planner"          # adjust judgment and re-size
    return "finalize_sizing"


def route_after_finalized_sizing(state: OverallState) -> str:
    return "simulation_framer" if state.get("sizing_ready") else "finalize_pipeline"



# =========================================================================== #
# SIMULATION / SOLVER PHASE                                                   #
# =========================================================================== #
def simulation_framer_node(state: OverallState) -> dict:
    """LLM: enumerate the operating phases + special scenarios to prove. FRAMING ONLY (no math)."""
    payload = (
        "DESIGN BRIEF:\n" + _to_json(state.get("design_brief"))
        + "\n\nTOPOLOGY:\n" + _to_json(state.get("topology"))
        + "\n\nSIZING (compact framing context):\n"
        + _to_json(_compact_sizing_context(state.get("sizing")))
    )
    previous_validation = state.get("simulation_validation") or {}
    framing_errors = (
        previous_validation.get("plan_errors", [])
        or state.get("simulation_plan_errors", [])
    )
    previous_repairs = (
        previous_validation.get("repairs", []) or state.get("simulation_plan_repairs", []) or []
    )
    if framing_errors and state.get("simulation_plan"):
        payload += (
            "\n\nRETRY CONTRACT: preserve valid phases and fix the listed framing errors. "
            "Return the complete phase plan.\nPREVIOUS PLAN:\n"
            + json.dumps(state.get("simulation_plan"), separators=(",", ":"), default=str)
            + "\nERRORS:\n"
            + "\n".join(f"- {item}" for item in framing_errors)
            + ("\nHOW TO FIX:\n" + "\n".join(f"- {item}" for item in previous_repairs)
               if previous_repairs else "")
        )

    requirements = _req_dict(state.get("requirements"))
    topology = state.get("topology", {})
    sizing_plan = state.get("sizing_plan", {})
    benchmark_id = requirements.get("benchmark_problem_id")
    card = render_card(Audience.SIM, context_from_state(state))
    messages = [SystemMessage(SIMULATION_FRAMER_PROMPT), SystemMessage(card), HumanMessage(payload)]
    labels = ["design brief", "topology", "sizing", "contract card"]

    tracer = get_tracer()
    report = None
    result: dict = {}
    inner_retries = 0
    for attempt in range(1 + _budget(state, "framer_inner")):
        with call_context(labels=labels, repairs=previous_repairs if attempt == 0 else report.repairs):
            plan: SimulationPlan = agent("simulation_framer").invoke(messages)
        result = normalize_plan_maps(plan.model_dump())
        # The benchmark id is the caller's to set, never the model's to infer.
        if benchmark_id is not None:
            result["benchmark_problem_id"] = benchmark_id
        # A framing error used to cost a whole outer round in which the solver
        # node deliberately did nothing.  Correcting it here costs one call.
        report = preflight.preflight_simulation_plan(topology, sizing_plan, result, requirements)
        tracer.gate("simulation plan contract", report.errors, report.warnings,
                    report.repairs, report.auto_repairs)
        if report.ok:
            break
        inner_retries += 1
        messages = messages[:-1] + [HumanMessage(payload + "\n\n" + report.as_retry_block(result))]

    return {
        "simulation_plan": result,
        "simulation_plan_errors": report.errors if report else [],
        "simulation_plan_repairs": report.repairs if report else [],
        "inner_retries": state.get("inner_retries", 0) + inner_retries,
        "auto_repairs": list(state.get("auto_repairs", []) or []) + (report.auto_repairs if report else []),
        "simulation_ready": False,
    }


def numerical_solver_node(state: OverallState) -> dict:
    """DETERMINISTIC: solve every phase network + run scenario handlers. No LLM arithmetic."""
    if state.get("simulation_plan_errors"):
        sim = {
            "phases": [],
            "cycle_time_s": None,
            "peak_system_pressure_bar": None,
            "cycle_complete": False,
            "status": "failed",
            "physics_status": "failed",
            "scenario_findings": [],
            "safety_checks": [],
            "metrics": {},
            "notes": ["Simulation plan contract failed; numerical solve was not run."],
        }
    else:
        solver_requirements = _req_dict(state.get("requirements"))
        solver_requirements["researched_standards"] = (
            state.get("research_synthesis", {}) or {}
        ).get("standards", []) or []
        sim = run_simulation(
            state["topology"],
            state["sizing"],
            state["simulation_plan"],
            solver_requirements,
        )
    return {"simulation": sim, "simulation_round": state.get("simulation_round", 0) + 1}


def simulation_validator_node(state: OverallState) -> dict:
    sim = state["simulation"]
    checks = verify_acceptance(_req_dict(state.get("requirements")), sim)
    failed = [c for c in checks if c.get("status") in {"fail", "error", "unsupported"}]
    safety = [f for f in sim.get("scenario_findings", []) if "FAIL" in f]
    compliance = sim.get("compliance", {}) or {}
    compliance_failures = [
        r for r in compliance.get("rules", [])
        if r.get("status") in {"fail", "error"}
    ]
    release_actions = [
        r for r in compliance.get("rules", [])
        if r.get("status") in {"not_evaluated", "unsupported"}
    ]
    capability = sim.get("capability_assessment", {}) or {}
    capability_failures = [
        item for item in capability.get("checks", []) or []
        if item.get("status") in {"fail", "error"}
    ]
    release_actions.extend(
        {"source": "capability", **item}
        for item in capability.get("checks", []) or []
        if item.get("status") in {"not_evaluated", "unsupported"}
    )
    control = sim.get("control_assessment", {}) or {}
    control_failures = [
        item for item in control.get("checks", []) or []
        if item.get("status") in {"fail", "error"}
    ]
    release_actions.extend(
        {"source": "control", **item}
        for item in control.get("checks", []) or []
        if item.get("status") in {"not_evaluated", "unsupported"}
    )
    benchmark = sim.get("benchmark_assessment", {}) or {}
    benchmark_failure = benchmark if benchmark.get("status") == "fail" else None
    if benchmark.get("status") in {"clarification_required", "not_evaluated", "unsupported"}:
        release_actions.append({"source": "benchmark", **benchmark})
    plan_errors = state.get("simulation_plan_errors", []) or []
    requirements = _req_dict(state.get("requirements"))
    result_report = preflight.preflight_simulation_result(
        state.get("simulation_plan", {}), sim, requirements,
    )
    contract_errors = result_report.errors
    phase_failures = [p for p in sim.get("phases", []) if p.get("status") not in {"converged"}]
    # A failed scenario is the most useful signal the solver produces and the
    # least actionable as reported.  Turn each one into a design instruction.
    repairs = list(dict.fromkeys(
        (state.get("simulation_plan_repairs", []) or [])
        + result_report.repairs
        + preflight.scenario_repairs(sim, requirements)
        + [_capability_repair(item) for item in capability_failures]
        + [
            f"Control-logic check '{item.get('check')}' failed: {item.get('detail')}. Complete the "
            f"signal chain -- a non-signal monitored input onto the sensor, sensor.OUT -> "
            f"controller.IN1 with line='signal', and controller.OUT -> the interlocked valve's "
            f"SOL_A or CMD port with line='signal'."
            for item in control_failures
        ]
        + preflight.phase_repairs(sim, state.get("topology", {}))
    ))
    get_tracer().gate("simulation result contract", contract_errors, [], repairs)

    payload = (
        "DESIGN BRIEF:\n" + _to_json(state.get("design_brief"))
        + "\n\nSIMULATION RESULT:\n" + _to_json(sim)
        + "\n\nACCEPTANCE CHECKS:\n" + json.dumps(checks, indent=2, default=str)
        + "\n\nSCENARIO FINDINGS:\n" + json.dumps(sim.get("scenario_findings", []), indent=2)
        + "\n\nSTANDARDS RULE SCREENING:\n" + json.dumps(compliance, indent=2)
    )
    deterministic_failures = (
        failed
        or safety
        or compliance_failures
        or capability_failures
        or control_failures
        or benchmark_failure
        or phase_failures
        or plan_errors
        or contract_errors
    )
    skipped = 0
    if deterministic_failures:
        review_verdict = "invalid"
        review_issues = []
        review_summary = "Deterministic simulation preflight failed; semantic review deferred."
        skipped = 1
    else:
        review: SimulationReview = agent("simulation_reviewer").invoke(
            [SystemMessage(SIMULATION_REVIEWER_PROMPT), HumanMessage(payload)]
        )
        review_verdict = review.verdict
        review_issues = [i.model_dump() for i in review.issues]
        review_summary = review.summary

    # The deterministic engine is the authority here too.  A review that objects
    # to a result every check cleared gets a bounded number of attempts, then the
    # design proceeds with the objections recorded.  Observed live: the reviewer
    # raised an error because a force criterion was reported `not_evaluated` at
    # the simulation stage -- it had already passed at the sizing stage, which is
    # exactly where its binding assigned it.
    deterministic_only = (
        safety or compliance_failures or capability_failures or control_failures
        or benchmark_failure or phase_failures or plan_errors or contract_errors or failed
    )
    reviewer_errors = [i for i in review_issues if i.get("severity") == "error"]
    reviewer_only = bool(reviewer_errors and not deterministic_only)
    reviewer_rounds = state.get("simulation_reviewer_only_rounds", 0) + (1 if reviewer_only else 0)
    reviewer_overruled = reviewer_only and reviewer_rounds > MAX_REVIEWER_ONLY_ROUNDS
    if reviewer_overruled:
        get_tracer().warn(
            "Proceeding past unresolved simulation review issues: every deterministic check passed "
            f"and the reviewer had {MAX_REVIEWER_ONLY_ROUNDS} attempts. Recorded: "
            + "; ".join(i.get("description", "") for i in reviewer_errors)
        )

    # classify the failure so we route to the right upstream phase
    failure_class = "none"
    if plan_errors:
        failure_class = "framing"
    elif (
        safety
        or compliance_failures
        or capability_failures
        or control_failures
        or benchmark_failure
        or phase_failures
        or (reviewer_errors and not reviewer_overruled)
    ):
        failure_class = "topology"          # a missing/wrong element -> re-design
    elif failed or contract_errors:
        failure_class = "parameter"          # right structure, wrong sizes -> re-size

    verdict = "invalid" if (
        deterministic_only
        or (review_verdict == "invalid" and reviewer_errors and not reviewer_overruled)
    ) else "valid"
    return {
        "simulation_validation": {
            "verdict": verdict,
            "acceptance_checks": checks,
            "safety_findings": safety,
            "compliance_failures": compliance_failures,
            "capability_failures": capability_failures,
            "control_failures": control_failures,
            "benchmark_failure": benchmark_failure,
            "release_actions": release_actions,
            "plan_errors": plan_errors,
            "contract_errors": contract_errors,
            "repairs": repairs,
            "design_issues": review_issues,
            "failure_class": failure_class,
            "review_overruled": reviewer_overruled,
            "summary": review_summary,
            "semantic_review_skipped": bool(skipped),
        },
        "simulation_signature_history": _push_signature(state, "simulation", result_report),
        "simulation_reviewer_only_rounds": reviewer_rounds,
        "semantic_reviews_skipped": state.get("semantic_reviews_skipped", 0) + skipped,
    }


def finalize_simulation_node(state: OverallState) -> dict:
    v = state.get("simulation_validation", {})
    valid = v.get("verdict") == "valid"
    return {"simulation_ready": valid, "simulation_unresolved": not valid}


def finalize_pipeline_node(state: OverallState) -> dict:
    """Compute one unambiguous end-state; never equate graph termination with success."""
    blocking_stage: Optional[str] = None
    reasons: list[str] = []
    if not state.get("requirements_ready"):
        blocking_stage = "requirements"
        critique = state.get("critique")
        if critique:
            questions = (
                critique.blocking_questions
                if hasattr(critique, "blocking_questions")
                else critique.get("blocking_questions", [])
            )
            reasons.extend(
                q.question if hasattr(q, "question") else q.get("question", "")
                for q in questions
            )
    elif not state.get("topology_ready"):
        blocking_stage = "topology"
        validation = state.get("topology_validation", {}) or {}
        reasons.extend(validation.get("structural_errors", []) or [])
        reasons.extend(
            item.get("description", "")
            for item in validation.get("design_issues", []) or []
            if item.get("severity") == "error"
        )
    elif not state.get("sizing_ready"):
        blocking_stage = "sizing"
        validation = state.get("sizing_validation", {}) or {}
        reasons.extend(validation.get("selection_errors", []) or [])
        reasons.extend(validation.get("contract_errors", []) or [])
        reasons.extend(
            f"{item.get('criterion_id')}: {item.get('detail') or 'failed'}"
            for item in validation.get("acceptance_checks", []) or []
            if item.get("status") in {"fail", "error"}
        )
        # A sizing result rejected by the semantic reviewer alone reported no
        # reason at all, so the run summary printed "unknown" -- the single
        # least useful thing a blocked run can say.
        reasons.extend(
            f"sizing review: {item.get('description', '')}"
            for item in validation.get("design_issues", []) or []
            if item.get("severity") == "error"
        )
    elif not state.get("simulation_ready"):
        blocking_stage = "simulation"
        validation = state.get("simulation_validation", {}) or {}
        reasons.extend(validation.get("plan_errors", []) or [])
        reasons.extend(validation.get("contract_errors", []) or [])
        reasons.extend(validation.get("safety_findings", []) or [])
        reasons.extend(
            f"{item.get('criterion_id')}: {item.get('detail') or 'failed'}"
            for item in validation.get("acceptance_checks", []) or []
            if item.get("status") in {"fail", "error"}
        )
        reasons.extend(
            f"benchmark coverage: missing capabilities "
            f"{(validation.get('benchmark_failure') or {}).get('missing_capabilities')}, "
            f"missing analysis modes "
            f"{(validation.get('benchmark_failure') or {}).get('missing_analysis_modes')}"
            for _ in ([1] if validation.get("benchmark_failure") else [])
        )

    # A blocked run is far more useful with the fix attached than with the
    # complaint alone, so carry the repair text out to the caller.
    repairs: list[str] = []
    for key in ("simulation_validation", "sizing_validation", "topology_validation"):
        repairs.extend((state.get(key, {}) or {}).get("repairs", []) or [])
    repairs.extend(state.get("component_plan_repairs", []) or [])

    ready = blocking_stage is None
    release_actions = (state.get("simulation_validation", {}) or {}).get("release_actions", []) or []
    release_ready = ready and not release_actions
    status = (
        "validated"
        if release_ready
        else "validated_with_release_actions"
        if ready
        else f"blocked_{blocking_stage}"
    )
    return {
        "ready": ready,
        "release_ready": release_ready,
        "pipeline_status": status,
        "blocking_stage": blocking_stage,
        "blocking_reasons": list(dict.fromkeys(item for item in reasons if item)),
        "blocking_repairs": list(dict.fromkeys(item for item in repairs if item)),
        "execution_stats": {
            "research_tasks": len(state.get("research_tasks", []) or []),
            "per_task_research_llm_distillation": bool(
                state.get("research_distillation", False)
            ),
            "topology_build_attempts": state.get("topology_round", 0),
            "component_plan_attempts": state.get("component_plan_round", 0),
            "sizing_runs": state.get("sizing_round", 0),
            "simulation_runs": state.get("simulation_round", 0),
            "in_node_retries": state.get("inner_retries", 0),
            "auto_repairs_applied": len(state.get("auto_repairs", []) or []),
            "semantic_reviews_skipped_on_preflight_failure": state.get(
                "semantic_reviews_skipped", 0
            ),
            "downstream_stages_skipped": [
                name
                for name, present in (
                    ("sizing", bool(state.get("sizing"))),
                    ("simulation", bool(state.get("simulation"))),
                )
                if not present
            ],
        },
    }


def route_after_simulation(state: OverallState) -> str:
    v = state["simulation_validation"]
    rounds_left = state.get("simulation_round", 0) < _budget(state, "simulation")
    if v["verdict"] == "valid" or not rounds_left or _stalled(state, "simulation"):
        return "finalize_simulation"
    if v.get("failure_class") == "framing":
        return "simulation_framer"
    # parameter failure -> re-size; topology failure -> re-design (architecture's feedback edges)
    if v.get("failure_class") == "topology":
        # This used to check the topology budget before returning to the
        # component planner, which is the wrong budget: the planner is the node
        # being re-entered, so it is the planner's budget that must have room.
        if state.get("component_plan_round", 0) >= _budget(state, "component_plan"):
            return "finalize_simulation"
        return "component_planner"
    if state.get("sizing_round", 0) >= _budget(state, "sizing"):
        return "finalize_simulation"
    return "sizing_planner"


# --------------------------------------------------------------------------- #
# Node tracing                                                                 #
#                                                                              #
# Wrapping the node instead of editing its body keeps the pipeline logic clean  #
# and guarantees every stage is reported the same way.  The renderer is chosen  #
# per node, so a deterministic stage prints its tables and an agent node prints #
# whatever the agent produced.                                                 #
# --------------------------------------------------------------------------- #
_NODE_KIND = {
    "extract": "agent", "critic": "agent", "human": "io", "finalize": "engine",
    "research_planner": "agent", "web_research": "io", "research_synthesizer": "agent",
    "design_brief": "agent", "component_planner": "agent", "netlist_builder": "agent",
    "topology_validator": "gate", "finalize_topology": "engine",
    "sizing_planner": "agent", "sizing_calculator": "engine", "sizing_validator": "gate",
    "finalize_sizing": "engine", "simulation_framer": "agent",
    "numerical_solver": "engine", "simulation_validator": "gate",
    "finalize_simulation": "engine", "finalize_pipeline": "engine",
}


def _render_update(name: str, tracer, state: dict, update: dict) -> None:
    """Print the artifact a node just produced, in its own natural shape."""
    if tracer.verbosity < obs.VERBOSITY_NORMAL:
        return          # -q wants stage headings, gate verdicts and the result only
    if name == "finalize" and update.get("requirements") is not None:
        obs.render_requirements(tracer, update["requirements"], update.get("requirements_lint_notes", []))
    elif name == "design_brief":
        tracer.json_block("design brief", update.get("design_brief"), min_verbosity=obs.VERBOSITY_NORMAL)
    elif name == "component_planner":
        obs.render_component_plan(tracer, update.get("component_plan"))
    elif name == "netlist_builder":
        obs.render_topology(tracer, update.get("topology"))
    elif name == "sizing_planner":
        obs.render_sizing_plan(tracer, update.get("sizing_plan"))
    elif name == "sizing_calculator":
        obs.render_sizing(tracer, update.get("sizing"))
    elif name == "sizing_validator":
        obs.render_acceptance(tracer, (update.get("sizing_validation") or {}).get("acceptance_checks", []))
    elif name == "simulation_framer":
        obs.render_simulation_plan(tracer, update.get("simulation_plan"))
    elif name == "numerical_solver":
        obs.render_simulation(tracer, update.get("simulation"))
    elif name == "simulation_validator":
        validation = update.get("simulation_validation") or {}
        obs.render_acceptance(tracer, validation.get("acceptance_checks", []))
        if validation.get("repairs"):
            tracer.info("suggested design changes:")
            tracer.bullets(validation["repairs"], style="cyan", limit=12)
    elif name == "research_synthesizer":
        tracer.json_block("research synthesis", update.get("research_synthesis"),
                          min_verbosity=obs.VERBOSITY_FULL)


def _traced_node(name: str, fn):
    def wrapper(state: OverallState) -> dict:
        tracer = get_tracer()
        attempt = None
        budget = None
        for stage, key in (("component_planner", "component_plan"), ("netlist_builder", "topology"),
                           ("sizing_planner", "sizing"), ("simulation_framer", "simulation")):
            if name == stage:
                attempt = int(state.get(f"{key}_round", 0)) + 1
                budget = _budget(state, key)
        with tracer.node(name, kind=_NODE_KIND.get(name, "engine"), attempt=attempt, budget=budget):
            update = fn(state)
            try:
                _render_update(name, tracer, state, update or {})
            except Exception as exc:  # a broken renderer must never break a run
                tracer.warn(f"trace renderer for '{name}' failed: {type(exc).__name__}: {exc}")
        return update

    wrapper.__name__ = getattr(fn, "__name__", name)
    return wrapper


# --------------------------------------------------------------------------- #
# Graph builder                                                                #
# --------------------------------------------------------------------------- #
def build_graph(checkpointer=None, *, trace: bool = True):
    g = StateGraph(OverallState)
    _plain_add_node = g.add_node

    def add_node(name, fn):           # noqa: ANN001 - mirrors StateGraph.add_node
        return _plain_add_node(name, _traced_node(name, fn) if trace else fn)

    g.add_node = add_node

    # requirements
    g.add_node("extract", extract_node)
    g.add_node("critic", critic_node)
    g.add_node("human", human_node)
    g.add_node("finalize", finalize_node)
    g.add_node("finalize_pipeline", finalize_pipeline_node)
    # research
    g.add_node("research_planner", research_planner_node)
    g.add_node("web_research", web_research_node)
    g.add_node("research_synthesizer", research_synthesizer_node)
    # topology
    g.add_node("design_brief", design_brief_node)
    g.add_node("component_planner", component_planner_node)
    g.add_node("netlist_builder", netlist_builder_node)
    g.add_node("topology_validator", topology_validator_node)
    g.add_node("finalize_topology", finalize_topology_node)

    g.add_edge(START, "extract")
    g.add_edge("extract", "critic")
    g.add_conditional_edges("critic", route_after_critic, {"human": "human", "finalize": "finalize"})
    g.add_edge("human", "extract")
    g.add_conditional_edges(
        "finalize",
        route_after_requirements,
        {"research_planner": "research_planner", "finalize_pipeline": "finalize_pipeline"},
    )

    g.add_conditional_edges("research_planner", fan_out_research, ["web_research"])
    g.add_edge("web_research", "research_synthesizer")
    g.add_edge("research_synthesizer", "design_brief")

    g.add_edge("design_brief", "component_planner")
    g.add_conditional_edges(
        "component_planner",
        route_after_component_planner,
        {
            "component_planner": "component_planner",
            "netlist_builder": "netlist_builder",
        },
    )
    g.add_edge("netlist_builder", "topology_validator")
    g.add_conditional_edges(
        "topology_validator",
        route_after_topology_validator,
        {
            "component_planner": "component_planner",
            "netlist_builder": "netlist_builder",
            "finalize_topology": "finalize_topology",
        },
    )
    g.add_node("sizing_planner", sizing_planner_node)
    g.add_node("sizing_calculator", sizing_calculator_node)
    g.add_node("sizing_validator", sizing_validator_node)
    g.add_node("finalize_sizing", finalize_sizing_node)

    g.add_conditional_edges(
        "finalize_topology",
        route_after_finalized_topology,
        {"sizing_planner": "sizing_planner", "finalize_pipeline": "finalize_pipeline"},
    )
    g.add_edge("sizing_planner", "sizing_calculator")
    g.add_edge("sizing_calculator", "sizing_validator")
    g.add_conditional_edges(
        "sizing_validator",
        route_after_sizing_validator,
        {"sizing_planner": "sizing_planner", "finalize_sizing": "finalize_sizing"},
    )
    g.add_node("simulation_framer", simulation_framer_node)
    g.add_node("numerical_solver", numerical_solver_node)
    g.add_node("simulation_validator", simulation_validator_node)
    g.add_node("finalize_simulation", finalize_simulation_node)

    g.add_conditional_edges(
        "finalize_sizing",
        route_after_finalized_sizing,
        {"simulation_framer": "simulation_framer", "finalize_pipeline": "finalize_pipeline"},
    )
    g.add_edge("simulation_framer", "numerical_solver")
    g.add_edge("numerical_solver", "simulation_validator")
    g.add_conditional_edges(
        "simulation_validator",
        route_after_simulation,
        {"component_planner": "component_planner",
         "sizing_planner": "sizing_planner",
         "simulation_framer": "simulation_framer",
         "finalize_simulation": "finalize_simulation"},
    )
    g.add_edge("finalize_simulation", "finalize_pipeline")
    g.add_edge("finalize_pipeline", END)

    return g.compile(checkpointer=checkpointer or MemorySaver())


build_requirements_graph = build_graph  # backwards-compatible alias


# --------------------------------------------------------------------------- #
# Running a design                                                             #
#                                                                              #
# The demo block that used to live here hard-coded one problem and dumped raw  #
# JSON at the end.  `run_design.py` replaces it: it drives any benchmark        #
# problem or free-text query, prints every agent's input and output as the run  #
# happens, and writes per-stage artifacts.                                      #
#                                                                              #
#     python run_design.py --benchmark 6                                        #
#     python run_design.py --benchmark all                                      #
#     python run_design.py --query "design a ..." -vv                           #
# --------------------------------------------------------------------------- #
if __name__ == "__main__":  # pragma: no cover - convenience redirect
    print("Run a design with:   python run_design.py --benchmark 6")
    print("Run every benchmark: python run_design.py --benchmark all")
    print("All options:         python run_design.py --help")
