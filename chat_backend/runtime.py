from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from langgraph.types import Command

from graph import (
    _budget as graph_budget,
    build_graph,
    component_planner_node,
    design_brief_node,
    finalize_pipeline_node,
    finalize_simulation_node,
    finalize_topology_node,
    finalize_sizing_node,
    netlist_builder_node,
    route_after_topology_validator,
    route_after_simulation,
    route_after_sizing_validator,
    numerical_solver_node,
    simulation_framer_node,
    simulation_validator_node,
    sizing_calculator_node,
    sizing_planner_node,
    sizing_validator_node,
    topology_validator_node,
)
from chat_backend.models import (
    ChatEvent,
    ChatMessage,
    ChatMessageKind,
    ChatRole,
    ClarificationAnswer,
    ClarificationQuestion,
    ClarificationRequest,
    CreateSessionResponse,
    DesignResult,
    RevisionRoute,
    RunStage,
    SessionStatus,
    StageSnapshot,
    StageStatus,
)
from chat_backend.result_formatter import as_plain, format_design_result
from chat_backend.revision import answer_from_result, build_revision_query, classify_revision_request


STAGE_LABELS = {
    RunStage.requirements: "Extracting and reviewing requirements",
    RunStage.clarification: "Waiting for clarification",
    RunStage.research: "Researching hydraulic patterns",
    RunStage.topology: "Designing circuit topology",
    RunStage.validation: "Validating the topology",
    RunStage.sizing: "Sizing components and calculations",
    RunStage.simulation: "Solving phases and checking requirements",
    RunStage.revision: "Applying requested changes",
    RunStage.final: "Preparing final result",
    RunStage.error: "Run failed",
}

NODE_STAGE = {
    "extract": RunStage.requirements,
    "critic": RunStage.requirements,
    "finalize": RunStage.requirements,
    "human": RunStage.clarification,
    "research_planner": RunStage.research,
    "web_research": RunStage.research,
    "research_synthesizer": RunStage.research,
    "design_brief": RunStage.topology,
    "component_planner": RunStage.topology,
    "netlist_builder": RunStage.topology,
    "topology_validator": RunStage.validation,
    "finalize_topology": RunStage.validation,
    "sizing_planner": RunStage.sizing,
    "sizing_calculator": RunStage.sizing,
    "sizing_validator": RunStage.sizing,
    "finalize_sizing": RunStage.sizing,
    "simulation_framer": RunStage.simulation,
    "numerical_solver": RunStage.simulation,
    "simulation_validator": RunStage.simulation,
    "finalize_simulation": RunStage.simulation,
    "finalize_pipeline": RunStage.final,
}


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@dataclass
class ChatSession:
    session_id: str
    graph_factory: Callable[[], Any]
    graph: Any = field(init=False)
    thread_id: str = field(init=False)
    run_index: int = 0
    status: SessionStatus = SessionStatus.idle
    messages: list[ChatMessage] = field(default_factory=list)
    events: list[ChatEvent] = field(default_factory=list)
    stages: dict[RunStage, StageSnapshot] = field(default_factory=dict)
    stage_logs: dict[RunStage, list[str]] = field(default_factory=dict)
    pending_clarification: Optional[ClarificationRequest] = None
    latest_state: dict[str, Any] = field(default_factory=dict)
    result: Optional[DesignResult] = None
    original_query: str = ""
    last_error: Optional[str] = None
    lock: threading.RLock = field(default_factory=threading.RLock)
    worker: Optional[threading.Thread] = None

    def __post_init__(self) -> None:
        self.graph = self.graph_factory()
        self.thread_id = f"{self.session_id}:run-{self.run_index}"

    @property
    def config(self) -> dict[str, Any]:
        return {"configurable": {"thread_id": self.thread_id}}

    def next_thread(self) -> None:
        self.run_index += 1
        self.thread_id = f"{self.session_id}:run-{self.run_index}"


class HydraulicChatRuntime:
    def __init__(self, graph_factory: Callable[[], Any] = build_graph):
        self.graph_factory = graph_factory
        self.sessions: dict[str, ChatSession] = {}
        self.lock = threading.RLock()

    def create_session(self) -> CreateSessionResponse:
        session_id = uuid.uuid4().hex
        session = ChatSession(session_id=session_id, graph_factory=self.graph_factory)
        with self.lock:
            self.sessions[session_id] = session
        self._emit(session, "session", {"status": session.status})
        return self.snapshot(session_id)

    def snapshot(self, session_id: str) -> CreateSessionResponse:
        session = self._get(session_id)
        with session.lock:
            return CreateSessionResponse(
                session_id=session.session_id,
                status=session.status,
                messages=list(session.messages),
                stages=list(session.stages.values()),
                pending_clarification=session.pending_clarification,
                result=session.result,
            )

    def events_after(self, session_id: str, after: int = 0) -> list[ChatEvent]:
        session = self._get(session_id)
        with session.lock:
            return [event for event in session.events if event.sequence > after]

    def send_message(
        self,
        session_id: str,
        content: str,
        clarification_answers: list[ClarificationAnswer] | None = None,
    ) -> RevisionRoute | None:
        session = self._get(session_id)
        clarification_answers = clarification_answers or []
        with session.lock:
            if session.status == SessionStatus.running:
                raise RuntimeError("A run is already in progress for this session.")
            self._append_message(session, ChatRole.user, content or self._answers_text(clarification_answers))

            if session.pending_clarification:
                answers = self._normalize_answers(session.pending_clarification, content, clarification_answers)
                session.pending_clarification = None
                self._start_worker(session, Command(resume=answers), resume=True)
                return None

            if session.result is None:
                session.original_query = content
                payload = self._initial_payload(content)
                self._start_worker(session, payload)
                return None

            route = classify_revision_request(content)
            if route == RevisionRoute.presentation_only:
                answer = answer_from_result(content, session.result)
                self._append_message(session, ChatRole.assistant, answer)
                return route
            if route == RevisionRoute.topology_only:
                self._start_topology_revision(session, content)
                return route

            revision_query = build_revision_query(session.original_query, session.result, content)
            session.next_thread()
            self._start_worker(session, self._initial_payload(revision_query), revision=True)
            return route

    def _get(self, session_id: str) -> ChatSession:
        with self.lock:
            session = self.sessions.get(session_id)
        if session is None:
            raise KeyError(session_id)
        return session

    def _emit(self, session: ChatSession, event_type: str, payload: dict[str, Any]) -> ChatEvent:
        with session.lock:
            sequence = len(session.events) + 1
            event = ChatEvent(
                sequence=sequence,
                id=_new_id("evt"),
                session_id=session.session_id,
                type=event_type,  # type: ignore[arg-type]
                payload=as_plain(payload) or {},
            )
            session.events.append(event)
            return event

    def _append_message(
        self,
        session: ChatSession,
        role: ChatRole,
        content: str,
        kind: ChatMessageKind = ChatMessageKind.text,
        clarification: ClarificationRequest | None = None,
        result: DesignResult | None = None,
    ) -> ChatMessage:
        message = ChatMessage(
            id=_new_id("msg"),
            role=role,
            content=content,
            kind=kind,
            clarification=clarification,
            result=result,
        )
        with session.lock:
            session.messages.append(message)
        self._emit(session, "message", {"message": message})
        return message

    def _append_stage_log(self, session: ChatSession, stage: RunStage, line: str | None) -> list[str]:
        with session.lock:
            log = session.stage_logs.setdefault(stage, [])
            if line:
                log.append(line)
            return list(log)

    def _set_stage(
        self,
        session: ChatSession,
        stage: RunStage,
        status: StageStatus,
        detail: str | None = None,
    ) -> None:
        lines = self._append_stage_log(session, stage, detail)
        snapshot = StageSnapshot(
            stage=stage,
            label=STAGE_LABELS.get(stage, stage.value),
            status=status,
            detail=detail,
            detail_lines=lines,
        )
        with session.lock:
            session.stages[stage] = snapshot
        self._emit(session, "stage", {"stage": snapshot})

    def _start_worker(
        self,
        session: ChatSession,
        payload: dict[str, Any] | Command,
        resume: bool = False,
        revision: bool = False,
    ) -> None:
        with session.lock:
            session.status = SessionStatus.running
            session.last_error = None
            self._emit(session, "session", {"status": session.status})
        worker = threading.Thread(
            target=self._run_graph_worker,
            args=(session, payload, resume, revision),
            daemon=True,
        )
        session.worker = worker
        worker.start()

    def _run_graph_worker(
        self,
        session: ChatSession,
        payload: dict[str, Any] | Command,
        resume: bool,
        revision: bool,
    ) -> None:
        try:
            with session.lock:
                session.stage_logs = {}
            if revision:
                self._set_stage(session, RunStage.revision, StageStatus.active, "Re-running the design with your requested change.")
            if resume:
                self._set_stage(session, RunStage.clarification, StageStatus.complete, "Clarification received.")

            for update in session.graph.stream(payload, session.config, stream_mode="updates"):
                self._handle_graph_update(session, update)

            snapshot = session.graph.get_state(session.config)
            values = as_plain(getattr(snapshot, "values", {}) or {})
            with session.lock:
                if values:
                    session.latest_state = values

            pending = self._extract_interrupt(snapshot)
            if pending:
                self._handle_clarification(session, pending)
                return

            self._complete_with_result(session, values)
        except Exception as exc:  # noqa: BLE001 - errors must become chat events
            self._fail(session, exc)

    def _start_topology_revision(self, session: ChatSession, request: str) -> None:
        with session.lock:
            session.status = SessionStatus.running
            self._emit(session, "session", {"status": session.status})
        worker = threading.Thread(target=self._topology_revision_worker, args=(session, request), daemon=True)
        session.worker = worker
        worker.start()

    def _topology_revision_worker(self, session: ChatSession, request: str) -> None:
        try:
            with session.lock:
                session.stage_logs = {}
            self._set_stage(session, RunStage.revision, StageStatus.active, "Applying topology-level change.")
            with session.lock:
                state = dict(session.latest_state)
            state["revision_request"] = request
            state["component_plan_round"] = 0
            state["topology_round"] = 0
            state["sizing_round"] = 0
            state["simulation_round"] = 0
            state["inner_retries"] = state.get("inner_retries", 0)
            # Budgets come from graph.BUDGETS via `_budget()`; restating them
            # here is what let this path disagree with the graph routers.
            for key in ("component_plan", "topology", "sizing", "simulation"):
                state.pop(f"{key}_signature_history", None)
            state.pop("component_plan", None)
            state.pop("topology", None)
            state.pop("topology_validation", None)
            for key in (
                "sizing_plan",
                "sizing",
                "sizing_acceptance_checks",
                "sizing_selection_errors",
                "sizing_validation",
                "sizing_ready",
                "sizing_unresolved",
                "simulation_plan",
                "simulation",
                "simulation_validation",
                "simulation_ready",
                "simulation_unresolved",
            ):
                state.pop(key, None)
            if not state.get("design_brief"):
                self._set_stage(session, RunStage.topology, StageStatus.active, "Preparing a compact design brief.")
                state.update(as_plain(design_brief_node(state)) or {})

            self._set_stage(session, RunStage.topology, StageStatus.active, "Replanning the component set.")
            state.update(as_plain(component_planner_node(state)) or {})
            while (
                state.get("component_plan_errors")
                and state.get("component_plan_round", 0) < graph_budget(state, "component_plan")
            ):
                state.update(as_plain(component_planner_node(state)) or {})
            self._set_stage(session, RunStage.topology, StageStatus.complete, self._component_plan_detail(state.get("component_plan")))

            while True:
                self._set_stage(session, RunStage.topology, StageStatus.active, "Building or repairing the circuit netlist.")
                state.update(as_plain(netlist_builder_node(state)) or {})
                self._set_stage(session, RunStage.topology, StageStatus.complete, self._topology_detail(state.get("topology")))

                self._set_stage(session, RunStage.validation, StageStatus.active, "Checking topology integrity and design fit.")
                state.update(as_plain(topology_validator_node(state)) or {})
                route = route_after_topology_validator(state)
                if route == "component_planner":
                    self._set_stage(
                        session,
                        RunStage.topology,
                        StageStatus.active,
                        "Repairing incomplete function coverage in the component plan.",
                    )
                    state.update(as_plain(component_planner_node(state)) or {})
                    continue
                if route != "netlist_builder":
                    break

            state.update(as_plain(finalize_topology_node(state)) or {})
            if state.get("topology_ready"):
                self._run_sizing_phase(session, state)
            if state.get("sizing_ready"):
                self._run_simulation_phase(session, state)
            state.update(as_plain(finalize_pipeline_node(state)) or {})
            with session.lock:
                session.latest_state = state
            self._complete_with_result(session, state)
        except Exception as exc:  # noqa: BLE001
            self._fail(session, exc)

    def _run_sizing_phase(self, session: ChatSession, state: dict[str, Any]) -> None:
        while True:
            self._set_stage(session, RunStage.sizing, StageStatus.active, "Preparing deterministic sizing inputs.")
            state.update(as_plain(sizing_planner_node(state)) or {})
            self._set_stage(session, RunStage.sizing, StageStatus.complete, self._sizing_plan_detail(state.get("sizing_plan")))

            self._set_stage(session, RunStage.sizing, StageStatus.active, "Running calculations and catalog selection.")
            state.update(as_plain(sizing_calculator_node(state)) or {})
            self._set_stage(session, RunStage.sizing, StageStatus.complete, self._sizing_result_detail(state.get("sizing")))

            self._set_stage(session, RunStage.sizing, StageStatus.active, "Reviewing sizing against acceptance criteria.")
            state.update(as_plain(sizing_validator_node(state)) or {})
            route = route_after_sizing_validator(state)
            validation = as_plain(state.get("sizing_validation")) or {}
            self._set_stage(session, RunStage.sizing, StageStatus.complete, f"Sizing verdict: {validation.get('verdict', 'unknown')}.")
            if route != "sizing_planner":
                break

        state.update(as_plain(finalize_sizing_node(state)) or {})

    def _run_simulation_phase(self, session: ChatSession, state: dict[str, Any]) -> None:
        while True:
            self._set_stage(session, RunStage.simulation, StageStatus.active, "Framing operating phases and safety scenarios.")
            state.update(as_plain(simulation_framer_node(state)) or {})
            self._set_stage(session, RunStage.simulation, StageStatus.complete, self._simulation_plan_detail(state.get("simulation_plan")))

            self._set_stage(session, RunStage.simulation, StageStatus.active, "Solving phase pressures, velocities and times.")
            state.update(as_plain(numerical_solver_node(state)) or {})
            self._set_stage(session, RunStage.simulation, StageStatus.complete, self._simulation_result_detail(state.get("simulation")))

            self._set_stage(session, RunStage.simulation, StageStatus.active, "Checking solved behavior against requirements.")
            state.update(as_plain(simulation_validator_node(state)) or {})
            validation = as_plain(state.get("simulation_validation")) or {}
            route = route_after_simulation(state)
            self._set_stage(session, RunStage.simulation, StageStatus.complete, f"Solver verdict: {validation.get('verdict', 'unknown')}.")
            if route == "finalize_simulation":
                break
            if route == "sizing_planner":
                self._run_sizing_phase(session, state)
                continue
            if route == "component_planner":
                self._set_stage(session, RunStage.simulation, StageStatus.blocked, "Solver found a topology-level issue; rerun the full graph for topology redesign.")
                break

        state.update(as_plain(finalize_simulation_node(state)) or {})

    def _handle_graph_update(self, session: ChatSession, update: Any) -> None:
        plain = as_plain(update)
        if not isinstance(plain, dict):
            return
        for node_name, node_update in plain.items():
            if node_name == "__interrupt__":
                continue
            stage = NODE_STAGE.get(str(node_name))
            if not stage:
                continue
            self._set_stage(session, stage, StageStatus.active, self._stage_detail(node_name, node_update))
            if isinstance(node_update, dict):
                with session.lock:
                    session.latest_state.update(node_update)
            if stage not in {RunStage.clarification, RunStage.final}:
                self._set_stage(session, stage, StageStatus.complete, self._stage_done_detail(node_name, node_update))

    def _stage_detail(self, node_name: str, node_update: Any) -> str:
        details = {
            "extract": "Normalizing the problem into engineering requirements.",
            "critic": "Checking for blocking gaps before design work starts.",
            "finalize": "Locking requirements and assumptions for downstream stages.",
            "research_planner": "Planning focused web-research tasks.",
            "web_research": "Distilling one research task.",
            "research_synthesizer": "Consolidating research into a design knowledge base.",
            "design_brief": "Condensing requirements into a circuit-facing design brief.",
            "component_planner": "Selecting catalog-compatible components and connection intent.",
            "netlist_builder": "Building a port-valid hydraulic netlist.",
            "topology_validator": "Reviewing component references, ports, and design coverage.",
            "finalize_topology": "Locking the topology for sizing.",
            "sizing_planner": "Choosing engineering inputs for deterministic sizing.",
            "sizing_calculator": "Calculating requirements and selecting catalog parts.",
            "sizing_validator": "Checking achieved sizing against acceptance criteria.",
            "finalize_sizing": "Finalizing sizing and calculations.",
            "simulation_framer": "Framing operating phases and safety scenarios.",
            "numerical_solver": "Solving pressures, velocities and phase times.",
            "simulation_validator": "Checking solved behavior against acceptance criteria.",
            "finalize_simulation": "Finalizing solver verification.",
        }
        return details.get(node_name, "Working on this stage.")

    def _stage_done_detail(self, node_name: str, node_update: Any) -> str:
        if node_name == "research_planner" and isinstance(node_update, dict):
            tasks = node_update.get("research_tasks") or []
            return f"Planned {len(tasks)} research task(s)."
        if node_name == "design_brief" and isinstance(node_update, dict):
            brief = node_update.get("design_brief") or {}
            return f"Prepared brief for {len(brief.get('functions', []) or [])} function(s)."
        if node_name == "component_planner" and isinstance(node_update, dict):
            return self._component_plan_detail(node_update.get("component_plan"))
        if node_name == "netlist_builder" and isinstance(node_update, dict):
            return self._topology_detail(node_update.get("topology"))
        if node_name == "topology_validator" and isinstance(node_update, dict):
            validation = node_update.get("topology_validation") or {}
            return f"Validation verdict: {validation.get('verdict', 'unknown')}."
        if node_name == "sizing_planner" and isinstance(node_update, dict):
            return self._sizing_plan_detail(node_update.get("sizing_plan"))
        if node_name == "sizing_calculator" and isinstance(node_update, dict):
            return self._sizing_result_detail(node_update.get("sizing"))
        if node_name == "sizing_validator" and isinstance(node_update, dict):
            validation = node_update.get("sizing_validation") or {}
            return f"Sizing verdict: {validation.get('verdict', 'unknown')}."
        if node_name == "simulation_framer" and isinstance(node_update, dict):
            return self._simulation_plan_detail(node_update.get("simulation_plan"))
        if node_name == "numerical_solver" and isinstance(node_update, dict):
            return self._simulation_result_detail(node_update.get("simulation"))
        if node_name == "simulation_validator" and isinstance(node_update, dict):
            validation = node_update.get("simulation_validation") or {}
            return f"Solver verdict: {validation.get('verdict', 'unknown')}."
        return "Stage complete."

    def _component_plan_detail(self, component_plan: Any) -> str:
        plan = as_plain(component_plan) or {}
        components = plan.get("components", []) if isinstance(plan, dict) else []
        roles = ", ".join(
            f"{c.get('id')} ({c.get('role')})" for c in components[:5] if isinstance(c, dict)
        )
        pieces = [f"Planned {len(components or [])} component(s)."]
        if roles:
            pieces.append(roles + ("…" if len(components) > 5 else "."))
        reasoning = plan.get("reasoning") if isinstance(plan, dict) else None
        if reasoning:
            snippet = reasoning.strip().splitlines()[0][:160]
            pieces.append(snippet)
        return " ".join(pieces)

    def _topology_detail(self, topology: Any) -> str:
        design = as_plain(topology) or {}
        components = design.get("components", []) if isinstance(design, dict) else []
        connections = design.get("connections", []) if isinstance(design, dict) else []
        narrative = design.get("design_narrative") if isinstance(design, dict) else None
        pieces = []
        if narrative:
            pieces.append(narrative.strip().splitlines()[0][:160])
        pieces.append(f"Prepared {len(components or [])} component(s) and {len(connections or [])} connection(s).")
        return " ".join(pieces)

    def _sizing_plan_detail(self, sizing_plan: Any) -> str:
        plan = as_plain(sizing_plan) or {}
        components = plan.get("components", []) if isinstance(plan, dict) else []
        pressure = plan.get("system_design_pressure_bar")
        if pressure is None:
            return f"Prepared sizing inputs for {len(components or [])} component(s)."
        return f"Prepared sizing inputs for {len(components or [])} component(s) at {pressure:g} bar."

    def _sizing_result_detail(self, sizing: Any) -> str:
        result = as_plain(sizing) or {}
        flow = result.get("system_flow_lpm")
        power = result.get("shaft_power_kw")
        pieces = []
        if flow is None and power is None:
            pieces.append("Completed deterministic sizing calculations.")
        else:
            calc_pieces = []
            if flow is not None:
                calc_pieces.append(f"{flow:g} L/min")
            if power is not None:
                calc_pieces.append(f"{power:g} kW")
            pieces.append("Calculated " + " and ".join(calc_pieces) + ".")
        components = result.get("components", []) or []
        if components:
            matched = sum(1 for c in components if c.get("ok", True))
            pieces.append(f"{matched}/{len(components)} component(s) matched to catalog parts.")
        notes = result.get("notes", []) or []
        for note in notes[:2]:
            pieces.append(str(note))
        return " ".join(pieces)

    def _simulation_plan_detail(self, simulation_plan: Any) -> str:
        plan = as_plain(simulation_plan) or {}
        phases = plan.get("phases", []) if isinstance(plan, dict) else []
        scenarios = plan.get("scenarios", []) if isinstance(plan, dict) else []
        return f"Framed {len(phases or [])} phase(s) and {len(scenarios or [])} scenario check(s)."

    def _simulation_result_detail(self, simulation: Any) -> str:
        result = as_plain(simulation) or {}
        phases = result.get("phases", []) if isinstance(result, dict) else []
        cycle_time = result.get("cycle_time_s")
        peak_pressure = result.get("peak_system_pressure_bar")
        pieces = [f"solved {len(phases or [])} phase(s)"]
        if cycle_time is not None:
            pieces.append(f"{cycle_time:g} s cycle")
        if peak_pressure is not None:
            pieces.append(f"{peak_pressure:g} bar peak")
        line = "Solver " + ", ".join(pieces) + "."

        flag_counts = {"relief_open": 0, "overrunning": 0, "runaway_risk": 0}
        for phase in phases or []:
            for flag in flag_counts:
                if phase.get(flag):
                    flag_counts[flag] += 1
        flagged = [f"{count} phase(s) {name.replace('_', ' ')}" for name, count in flag_counts.items() if count]
        if flagged:
            line += " Flags: " + ", ".join(flagged) + "."

        findings = result.get("scenario_findings", []) or []
        if findings:
            line += " " + str(findings[0])
        return line

    def _extract_interrupt(self, snapshot: Any) -> dict[str, Any] | None:
        if not getattr(snapshot, "next", None):
            return None
        for task in getattr(snapshot, "tasks", []) or []:
            for interrupt in getattr(task, "interrupts", []) or []:
                value = as_plain(getattr(interrupt, "value", None))
                if isinstance(value, dict):
                    return value
        return None

    def _handle_clarification(self, session: ChatSession, payload: dict[str, Any]) -> None:
        raw_questions = payload.get("questions", []) or []
        questions = [
            ClarificationQuestion(
                id=str(item.get("id") or f"q{index + 1}"),
                question=str(item.get("question") or ""),
                why_it_matters=item.get("why_it_matters"),
            )
            for index, item in enumerate(raw_questions)
        ]
        clarification = ClarificationRequest(questions=questions)
        with session.lock:
            session.pending_clarification = clarification
            session.status = SessionStatus.awaiting_clarification
        self._set_stage(session, RunStage.clarification, StageStatus.blocked, "The system needs user clarification.")
        self._append_message(
            session,
            ChatRole.assistant,
            "I need a few engineering details before I can safely continue.",
            kind=ChatMessageKind.clarification_request,
            clarification=clarification,
        )
        self._emit(session, "clarification", {"clarification": clarification})
        self._emit(session, "session", {"status": session.status})

    def _complete_with_result(self, session: ChatSession, state: dict[str, Any]) -> None:
        result = format_design_result(state)
        with session.lock:
            session.result = result
            session.status = SessionStatus.complete
            session.pending_clarification = None
        ready = bool(state.get("ready"))
        final_detail = (
            "Final design passed every executable stage."
            if ready
            else f"Design stopped at {state.get('blocking_stage') or 'an unresolved stage'}; downstream claims were withheld."
        )
        self._set_stage(
            session,
            RunStage.final,
            StageStatus.complete if ready else StageStatus.blocked,
            final_detail,
        )
        self._append_message(
            session,
            ChatRole.assistant,
            (
                "The hydraulic design passed the automated pipeline. Review the release actions "
                "and standards evidence below before engineering release."
                if ready
                else "The run completed, but the hydraulic design is not validated. The blocking stage and reasons are shown below; no downstream success was claimed."
            ),
            kind=ChatMessageKind.result,
            result=result,
        )
        self._emit(session, "result", {"result": result})
        self._emit(session, "session", {"status": session.status})

    def _fail(self, session: ChatSession, exc: Exception) -> None:
        message = str(exc)
        with session.lock:
            session.status = SessionStatus.error
            session.last_error = message
        self._set_stage(session, RunStage.error, StageStatus.error, message)
        self._append_message(session, ChatRole.assistant, message, kind=ChatMessageKind.error)
        self._emit(session, "error", {"message": message})
        self._emit(session, "session", {"status": session.status})

    def _initial_payload(self, user_query: str) -> dict[str, Any]:
        # Retry budgets are no longer restated here.  They lived as literals in
        # this payload and again in two routers, which disagreed with each other;
        # `graph.BUDGETS` is now the single source and the routers read it
        # through `_budget()`, so omitting them here picks up the defaults.
        return {
            "user_query": user_query,
            "clarification_answers": [],
            "round": 0,
            "max_rounds": 3,
            "max_research_tasks": 6,
            "research_distillation": False,
            "semantic_reviews_skipped": 0,
            "inner_retries": 0,
            "topology_round": 0,
            "component_plan_round": 0,
            "sizing_round": 0,
            "simulation_round": 0,
        }

    def _answers_text(self, answers: list[ClarificationAnswer]) -> str:
        return "\n".join(f"{answer.question_id}: {answer.answer}" for answer in answers)

    def _normalize_answers(
        self,
        clarification: ClarificationRequest,
        content: str,
        answers: list[ClarificationAnswer],
    ) -> list[str]:
        if answers:
            by_id = {answer.question_id: answer.answer for answer in answers}
            normalized = []
            for question in clarification.questions:
                answer = by_id.get(question.id, "")
                normalized.append(f"{question.id}: {answer}")
            return normalized
        if content:
            return [content]
        return [f"{question.id}: not specified" for question in clarification.questions]


def sse_pack(event: ChatEvent) -> str:
    return (
        f"id: {event.sequence}\n"
        f"event: {event.type}\n"
        f"data: {event.model_dump_json()}\n\n"
    )


def stream_events(runtime: HydraulicChatRuntime, session_id: str, after: int = 0):
    last = after
    while True:
        events = runtime.events_after(session_id, last)
        for event in events:
            last = event.sequence
            yield sse_pack(event)
        time.sleep(0.5)
