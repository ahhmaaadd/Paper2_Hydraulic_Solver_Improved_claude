"""Transparent tracing wrapper for the structured-output agent runnables.

`graph.py` builds one runnable per agent with ``llm.with_structured_output(...)``
and calls ``.invoke([SystemMessage(...), HumanMessage(...)])``.  Wrapping the
runnable -- rather than editing every node -- means the exact prompt and the
exact parsed answer are captured for free, and the node bodies stay readable.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Sequence

from .trace import get_tracer

# Nodes may annotate the next call with what they fed in and what they asked to
# be repaired.  Optional: without it the wrapper still reports prompt sizes.
_CONTEXT: ContextVar[dict] = ContextVar("agent_call_context", default={})

# Every agent call made in the current run, for artifact dumping.
_TRANSCRIPT: list[dict] = []


@contextmanager
def call_context(*, labels: Sequence[str] = (), repairs: Sequence[str] = ()):
    token = _CONTEXT.set({"labels": list(labels), "repairs": list(repairs)})
    try:
        yield
    finally:
        _CONTEXT.reset(token)


def transcript() -> list[dict]:
    return list(_TRANSCRIPT)


def reset_transcript() -> None:
    _TRANSCRIPT.clear()


def _message_text(messages: Any, role: str) -> str:
    """Pull the concatenated content of one message role out of an invoke input."""
    if not isinstance(messages, (list, tuple)):
        return str(messages) if role == "human" else ""
    parts = []
    for message in messages:
        kind = getattr(message, "type", None) or type(message).__name__.lower()
        is_system = kind in {"system", "systemmessage"}
        if (role == "system") == bool(is_system):
            content = getattr(message, "content", message)
            parts.append(content if isinstance(content, str) else str(content))
    return "\n\n".join(parts)


class TracedAgent:
    """Wraps a structured-output runnable and reports every call."""

    def __init__(self, name: str, runnable: Any) -> None:
        self.name = name
        self._runnable = runnable

    def __getattr__(self, item: str) -> Any:      # delegate anything we don't handle
        return getattr(self._runnable, item)

    def invoke(self, messages: Any, *args: Any, **kwargs: Any) -> Any:
        tracer = get_tracer()
        context = _CONTEXT.get() or {}
        system = _message_text(messages, "system")
        human = _message_text(messages, "human")
        started = time.perf_counter()
        try:
            result = self._runnable.invoke(messages, *args, **kwargs)
        except Exception as exc:
            elapsed = time.perf_counter() - started
            tracer.bad(f"{self.name} call failed after {elapsed:.1f}s: {type(exc).__name__}: {exc}")
            _TRANSCRIPT.append({
                "agent": self.name, "seconds": round(elapsed, 2),
                "system": system, "input": human,
                "error": f"{type(exc).__name__}: {exc}",
            })
            raise
        elapsed = time.perf_counter() - started
        tracer.llm_call(
            self.name, system, human, result, elapsed,
            context_labels=context.get("labels", ()),
            retry_errors=context.get("repairs", ()),
        )
        _TRANSCRIPT.append({
            "agent": self.name, "seconds": round(elapsed, 2),
            "system": system, "input": human,
            "output": result.model_dump() if hasattr(result, "model_dump") else result,
        })
        return result


def traced(name: str, runnable: Any) -> TracedAgent:
    return TracedAgent(name, runnable)
