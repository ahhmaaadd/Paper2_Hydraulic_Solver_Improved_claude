from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class SolveStatus(str, Enum):
    CONVERGED = "converged"
    STALLED = "stalled"
    RUNAWAY = "runaway"
    CAVITATING = "cavitating"
    INFEASIBLE = "infeasible"
    UNSUPPORTED = "unsupported"
    CLARIFICATION_REQUIRED = "clarification_required"
    SOLVER_ERROR = "solver_error"


class CheckStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    NOT_EVALUATED = "not_evaluated"
    UNSUPPORTED = "unsupported"
    ERROR = "error"


@dataclass
class Diagnostic:
    converged: bool = False
    residual_norm: float | None = None
    max_scaled_residual: float | None = None
    iterations: int = 0
    message: str = ""
    active_constraints: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    residuals: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RuleResult:
    rule_id: str
    standard: str
    status: CheckStatus
    description: str
    evidence: list[str] = field(default_factory=list)
    missing_evidence: list[str] = field(default_factory=list)
    source_url: str | None = None
    related: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        return data


def plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "to_dict"):
        return value.to_dict()
    return value
