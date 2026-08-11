"""Compatibility boundary for the replacement nonlinear solver.

The former ordered-series-path calculation has intentionally been removed.  A
phase must first be compiled from the port-level topology with
``hydraulic_engine.network.compile_network``.
"""
from __future__ import annotations

from typing import Any

from hydraulic_engine.network import CompiledNetwork
from hydraulic_engine.steady import solve_steady


def solve_phase(phase: CompiledNetwork | dict[str, Any]) -> dict[str, Any]:
    if isinstance(phase, CompiledNetwork):
        return solve_steady(phase)
    compiled = phase.get("compiled_network") if isinstance(phase, dict) else None
    if isinstance(compiled, CompiledNetwork):
        return solve_steady(compiled)
    raise TypeError(
        "legacy ordered-path phase dictionaries are no longer supported; "
        "compile the port-level topology with solver_model.build_phase first"
    )


def solve_cycle(phases: list[CompiledNetwork | dict[str, Any]]) -> dict[str, Any]:
    results = [solve_phase(phase) for phase in phases]
    complete = bool(results) and all(r.get("cycle_complete") for r in results)
    return {
        "phases": results,
        "cycle_complete": complete,
        "cycle_time_s": sum(float(r.get("phase_time_s") or 0.0) for r in results) if complete else None,
        "peak_system_pressure_bar": max((r.get("system_pressure_bar") or 0.0 for r in results), default=None),
        "status": "complete" if complete else "failed",
    }
