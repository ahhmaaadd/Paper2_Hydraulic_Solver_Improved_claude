from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChatRole(str, Enum):
    user = "user"
    assistant = "assistant"
    system = "system"


class ChatMessageKind(str, Enum):
    text = "text"
    clarification_request = "clarification_request"
    result = "result"
    error = "error"


class RunStage(str, Enum):
    idle = "idle"
    requirements = "requirements"
    clarification = "clarification"
    research = "research"
    topology = "topology"
    validation = "validation"
    sizing = "sizing"
    simulation = "simulation"
    revision = "revision"
    final = "final"
    error = "error"


class StageStatus(str, Enum):
    pending = "pending"
    active = "active"
    complete = "complete"
    blocked = "blocked"
    error = "error"


class SessionStatus(str, Enum):
    idle = "idle"
    running = "running"
    awaiting_clarification = "awaiting_clarification"
    complete = "complete"
    error = "error"


class RevisionRoute(str, Enum):
    presentation_only = "presentation_only"
    topology_only = "topology_only"
    requirements_affecting = "requirements_affecting"


class ClarificationQuestion(BaseModel):
    id: str
    question: str
    why_it_matters: Optional[str] = None


class ClarificationRequest(BaseModel):
    questions: list[ClarificationQuestion] = Field(default_factory=list)


class ClarificationAnswer(BaseModel):
    question_id: str
    answer: str


class DesignResult(BaseModel):
    title: str
    summary: dict[str, Any] = Field(default_factory=dict)
    requirements: dict[str, Any] = Field(default_factory=dict)
    research: dict[str, Any] = Field(default_factory=dict)
    topology: dict[str, Any] = Field(default_factory=dict)
    sizing: dict[str, Any] = Field(default_factory=dict)
    simulation: dict[str, Any] = Field(default_factory=dict)
    validation: dict[str, Any] = Field(default_factory=dict)
    assumptions: list[dict[str, Any] | str] = Field(default_factory=list)
    gaps: list[dict[str, Any] | str] = Field(default_factory=list)
    citations: list[dict[str, Any]] = Field(default_factory=list)
    report_markdown: str = ""
    circuit_diagram_svg: Optional[str] = None
    diagram_error: Optional[str] = None
    raw: dict[str, Any] = Field(default_factory=dict)


class ChatMessage(BaseModel):
    id: str
    role: ChatRole
    content: str
    kind: ChatMessageKind = ChatMessageKind.text
    created_at: str = Field(default_factory=utc_now)
    clarification: Optional[ClarificationRequest] = None
    result: Optional[DesignResult] = None


class StageSnapshot(BaseModel):
    stage: RunStage
    label: str
    status: StageStatus
    detail: Optional[str] = None
    detail_lines: list[str] = Field(default_factory=list)
    updated_at: str = Field(default_factory=utc_now)


class ChatEvent(BaseModel):
    sequence: int
    id: str
    session_id: str
    type: Literal["message", "stage", "result", "clarification", "error", "session"]
    created_at: str = Field(default_factory=utc_now)
    payload: dict[str, Any] = Field(default_factory=dict)


class CreateSessionResponse(BaseModel):
    session_id: str
    status: SessionStatus
    messages: list[ChatMessage]
    stages: list[StageSnapshot]
    pending_clarification: Optional[ClarificationRequest] = None
    result: Optional[DesignResult] = None


class SendMessageRequest(BaseModel):
    content: str = ""
    clarification_answers: list[ClarificationAnswer] = Field(default_factory=list)


class SendMessageResponse(BaseModel):
    session_id: str
    status: SessionStatus
    accepted: bool = True
    route: Optional[RevisionRoute] = None
