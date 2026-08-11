"""Artifact renderers: turn each pipeline artifact into readable terminal output.

Every renderer is defensive -- it is fed whatever the pipeline produced, which
during a failing run is often partial.  A renderer must never raise; a missing
field is printed as "-".
"""
from __future__ import annotations

from typing import Any, Sequence

from .trace import Tracer, VERBOSITY_FULL, VERBOSITY_NORMAL


def _plain(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return obj


def _get(obj: Any, key: str, default: Any = None) -> Any:
    obj = _plain(obj)
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _num(value: Any, digits: int = 3) -> str:
    if value is None:
        return "-"
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if f == int(f) and abs(f) < 1e6:
        return str(int(f))
    return f"{f:.{digits}f}"


def _clip(text: Any, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "~"


# --------------------------------------------------------------------------- #
# requirements                                                                 #
# --------------------------------------------------------------------------- #
def render_requirements(t: Tracer, spec: Any, lint_notes: Sequence[str] = ()) -> None:
    spec = _plain(spec) or {}
    t.kv([
        ("title", _get(spec, "title")),
        ("application", _get(spec, "application")),
        ("benchmark id", _get(spec, "benchmark_problem_id")),
    ])
    functions = _get(spec, "functions", []) or []
    rows = []
    for fn in functions:
        holding = _plain(_get(fn, "holding")) or {}
        held = [k for k, v in holding.items() if v is True]
        rows.append([
            _get(fn, "id"),
            _get(fn, "actuator_type") or _get(fn, "motion_type") or "-",
            _clip(_get(fn, "description") or _get(fn, "purpose"), 44),
            ",".join(held) or "-",
            ",".join(str(x) for x in (_get(fn, "special_modes", []) or [])) or "-",
        ])
    t.table(["function", "actuator", "description", "holding", "special modes"], rows,
            title=f"functions ({len(rows)})")

    drivers = _get(spec, "derived_design_drivers", []) or []
    if drivers:
        t.table(["capability", "for functions", "evidence"],
                [[_get(d, "capability"),
                  ",".join(_get(d, "related_function_ids", []) or []) or "-",
                  _clip(_get(d, "evidence") or _get(d, "rationale"), 50)] for d in drivers],
                title=f"derived design drivers ({len(drivers)})")

    criteria = _get(spec, "acceptance_criteria", []) or []
    if criteria:
        rows = []
        for c in criteria:
            target = _plain(_get(c, "target")) or {}
            binding = _plain(_get(c, "binding")) or {}
            rows.append([
                _get(c, "id"),
                _get(c, "metric"),
                f"{_get(c, 'comparator', '')} {_num(target.get('value'))} {target.get('unit') or ''}".strip(),
                binding.get("quantity_kind") or "-",
                binding.get("phase_id") or binding.get("component_id") or binding.get("aggregation") or "-",
                "hard" if _get(c, "hard_constraint") else "soft",
            ])
        t.table(["id", "metric", "target", "kind", "scope", "class"], rows,
                title=f"acceptance criteria ({len(rows)})")

    safety = _get(spec, "safety_requirements", []) or []
    if safety:
        t.table(["id", "category", "functions"],
                [[_get(s, "id"), _get(s, "category"),
                  ",".join(_get(s, "related_function_ids", []) or []) or "all"] for s in safety],
                title=f"safety requirements ({len(safety)})")

    logic = _plain(_get(spec, "operational_logic")) or {}
    sequence = logic.get("sequence") or []
    if sequence:
        t.table(["#", "functions", "precondition"],
                [[_get(s, "order", i + 1), ",".join(_get(s, "function_ids", []) or []),
                  _clip(_get(s, "precondition"), 56)] for i, s in enumerate(sequence)],
                title="declared sequence")
    if logic.get("interlocks"):
        t.info(f"interlocks: {len(logic['interlocks'])}")
        t.bullets([i if isinstance(i, str) else _get(i, "description") or _get(i, "id")
                   for i in logic["interlocks"]], limit=6)
    if lint_notes:
        t.info("requirements lint:")
        t.bullets(lint_notes, style="yellow", limit=12)


# --------------------------------------------------------------------------- #
# component plan / topology                                                    #
# --------------------------------------------------------------------------- #
def render_component_plan(t: Tracer, plan: Any) -> None:
    plan = _plain(plan) or {}
    reasoning = _get(plan, "reasoning") or ""
    if reasoning:
        t.info("reasoning:")
        limit = 4000 if t.verbosity >= VERBOSITY_FULL else 600
        t.note(_clip(reasoning, limit), indent=4)
    components = _get(plan, "components", []) or []
    t.table(["id", "comp_type", "function", "role", "config"],
            [[_get(c, "id"), _get(c, "comp_type"), _get(c, "function_id") or "-",
              _clip(_get(c, "role"), 34), _clip(",".join(_get(c, "config", []) or []), 34)]
             for c in components],
            title=f"planned components ({len(components)})")
    intent = _get(plan, "connection_intent", []) or []
    if intent:
        t.info(f"connection intent ({len(intent)}):")
        t.bullets([f"{_get(i, 'from_hint') or '?'} -> {_get(i, 'to_hint') or '?'}"
                   f"   {_clip(_get(i, 'description'), 46)}" for i in intent],
                  limit=0 if t.verbosity >= VERBOSITY_FULL else 14)
    gaps = _get(plan, "catalog_gaps", []) or []
    if gaps:
        for gap in gaps:
            line = f"{_get(gap, 'capability') or _get(gap, 'comp_type') or 'gap'}: {_clip(_get(gap, 'description') or _get(gap, 'reason'), 70)}"
            (t.bad if _get(gap, "blocking") else t.warn)(f"catalog gap -- {line}")
    for issue in _get(plan, "open_issues", []) or []:
        t.warn(f"open issue -- {_clip(issue, 90)}")


def render_topology(t: Tracer, design: Any) -> None:
    design = _plain(design) or {}
    narrative = _get(design, "design_narrative")
    if narrative:
        t.note(_clip(narrative, 4000 if t.verbosity >= VERBOSITY_FULL else 500), indent=4)
    components = _get(design, "components", []) or []
    connections = _get(design, "connections", []) or []
    t.table(["id", "comp_type", "function", "role"],
            [[_get(c, "id"), _get(c, "comp_type"), _get(c, "function_id") or "-", _clip(_get(c, "role"), 48)]
             for c in components],
            title=f"components ({len(components)})")
    t.table(["from", "port", "to", "port", "line"],
            [[_get(c, "from_component"), _get(c, "from_port"),
              _get(c, "to_component"), _get(c, "to_port"), _get(c, "line") or "-"]
             for c in connections],
            title=f"connections ({len(connections)})",
            limit=0 if t.verbosity >= VERBOSITY_NORMAL else 10)
    impls = _get(design, "function_implementations", []) or []
    if impls:
        t.table(["function", "pattern", "components"],
                [[_get(i, "function_id"), _clip(_get(i, "circuit_pattern") or _get(i, "how"), 30),
                  ",".join(_get(i, "component_ids", []) or [])] for i in impls],
                title="function implementations")
    for issue in _get(design, "open_issues", []) or []:
        t.warn(f"open issue -- {_clip(issue, 90)}")


# --------------------------------------------------------------------------- #
# sizing                                                                       #
# --------------------------------------------------------------------------- #
def render_sizing_plan(t: Tracer, plan: Any) -> None:
    plan = _plain(plan) or {}
    t.kv([
        ("design pressure", f"{_num(_get(plan, 'system_design_pressure_bar'))} bar"),
        ("max pressure", f"{_num(_get(plan, 'max_system_pressure_bar'))} bar"),
        ("relief setting", f"{_num(_get(plan, 'relief_setting_bar'))} bar"),
        ("pump speed", f"{_num(_get(plan, 'pump_speed_rpm'))} rpm"),
        ("simultaneous", _get(plan, "simultaneous_functions")),
    ])
    strokes = _get(plan, "actuator_strokes_mm") or {}
    if strokes:
        t.info("actuator strokes (mm): " + ", ".join(f"{k}={_num(v)}" for k, v in strokes.items()))
    cases = _get(plan, "operating_cases", []) or []
    t.table(["case id", "phase_id", "actuator", "dir", "load N", "stroke", "speed m/s", "time s", "mode"],
            [[_get(c, "id"), _get(c, "phase_id"), _get(c, "actuator_id"), _get(c, "direction"),
              _num(_get(c, "load_N"), 0), _num(_get(c, "stroke_mm"), 0),
              _num(_get(c, "target_speed_m_s"), 4), _num(_get(c, "target_time_s"), 2),
              _get(c, "mode") or "-"] for c in cases],
            title=f"operating cases ({len(cases)})")


def render_sizing(t: Tracer, sizing: Any) -> None:
    sizing = _plain(sizing) or {}
    t.write("  " + "status: " + t.status(_get(sizing, "status")))
    t.kv([
        ("design pressure", f"{_num(_get(sizing, 'system_design_pressure_bar'))} bar"),
        ("max pressure", f"{_num(_get(sizing, 'max_system_pressure_bar'))} bar"),
        ("relief setting", f"{_num(_get(sizing, 'relief_setting_bar'))} bar"),
        ("system flow", f"{_num(_get(sizing, 'system_flow_lpm'))} L/min"),
        ("pump capacity", f"{_num(_get(sizing, 'pump_capacity_flow_lpm'))} L/min"),
        ("shaft power", f"{_num(_get(sizing, 'shaft_power_kw'))} kW"),
    ])
    components = _get(sizing, "components", []) or []
    rows = []
    for item in components:
        achieved = _plain(_get(item, "achieved")) or {}
        summary = ", ".join(f"{k}={_num(v)}" for k, v in achieved.items() if not isinstance(v, (dict, list)))
        rows.append([
            _get(item, "component_id"),
            _get(item, "comp_type"),
            _get(item, "selected_key") or "-",
            t.status("ok" if _get(item, "ok") else "fail"),
            _clip(summary or "; ".join(_get(item, "shortfalls", []) or []), 46),
        ])
    t.table(["id", "type", "selected part", "sel", "achieved / shortfall"], rows,
            title=f"catalog selection ({len(rows)})")
    failures = [i for i in components if not _get(i, "ok")]
    for item in failures:
        t.bad(f"{_get(item, 'component_id')} ({_get(item, 'comp_type')}): "
              + "; ".join(_get(item, "shortfalls", []) or ["no part selected"]))

    cases = _get(sizing, "operating_cases", []) or []
    if cases:
        t.table(["case", "dir", "speed m/s", "Q in", "Q ret", "Q pump", "F avail kN", "A cap cm2"],
                [[_get(c, "id"), _get(c, "direction"), _num(_get(c, "target_speed_m_s"), 4),
                  _num(_get(c, "required_inlet_flow_lpm"), 2), _num(_get(c, "return_flow_lpm"), 2),
                  _num(_get(c, "required_pump_flow_lpm"), 2), _num(_get(c, "available_force_kN"), 1),
                  _num(_get(c, "cap_area_cm2"), 1)] for c in cases],
                title="calculated operating cases")
    for note in _get(sizing, "notes", []) or []:
        t.note(note, indent=4)


# --------------------------------------------------------------------------- #
# simulation                                                                   #
# --------------------------------------------------------------------------- #
def render_simulation_plan(t: Tracer, plan: Any) -> None:
    plan = _plain(plan) or {}
    phases = _get(plan, "phases", []) or []
    rows = []
    for p in phases:
        actuators = _get(p, "actuator_ids") or ([_get(p, "actuator_id")] if _get(p, "actuator_id") else [])
        flags = [k for k in ("is_hold", "is_stall", "metered") if _get(p, k)]
        rows.append([
            _get(p, "name"),
            ",".join(str(a) for a in actuators if a),
            _get(p, "driving_side") or "-",
            _num(_get(p, "load_N"), 0),
            _num(_get(p, "stroke_mm"), 0),
            _num(_get(p, "duration_s"), 2),
            ",".join(flags) or "-",
            ",".join(_get(p, "held_actuator_ids", []) or []) or "-",
        ])
    t.table(["phase", "actuator(s)", "side", "load N", "stroke", "dur s", "flags", "held"], rows,
            title=f"phases ({len(rows)})")
    scenarios = _get(plan, "scenarios", []) or []
    t.info("scenarios: " + (", ".join(scenarios) if scenarios else "(none declared)"))


def render_simulation(t: Tracer, sim: Any) -> None:
    sim = _plain(sim) or {}
    t.write("  status: " + t.status(_get(sim, "status"))
            + "   physics: " + t.status(_get(sim, "physics_status")))
    t.kv([
        ("cycle time", f"{_num(_get(sim, 'cycle_time_s'))} s"),
        ("cycle complete", _get(sim, "cycle_complete")),
        ("peak pressure", f"{_num(_get(sim, 'peak_system_pressure_bar'))} bar"),
    ])
    phases = _get(sim, "phases", []) or []
    rows = []
    for p in phases:
        diagnostics = _plain(_get(p, "diagnostics")) or {}
        rows.append([
            _get(p, "name"),
            t.status(_get(p, "status")),
            _num(_get(p, "phase_time_s"), 3),
            _num(_get(p, "velocity_m_s"), 4),
            _num(_get(p, "system_pressure_bar"), 1),
            _num(_get(p, "available_force_kN"), 1),
            "yes" if _get(p, "relief_open") else "-",
            _clip(diagnostics.get("message"), 34),
        ])
    t.table(["phase", "status", "t (s)", "v (m/s)", "p (bar)", "F (kN)", "relief", "solver"], rows,
            title=f"solved phases ({len(rows)})")

    checks = _get(sim, "safety_checks", []) or []
    if checks:
        t.table(["scenario", "status", "detail"],
                [[_get(c, "scenario"), t.status(_get(c, "status")), _clip(_get(c, "detail"), 62)]
                 for c in checks],
                title="safety scenarios")
    for group, label in (("capability_assessment", "capabilities"), ("control_assessment", "control logic")):
        block = _plain(_get(sim, group)) or {}
        items = block.get("checks") or []
        if not items:
            continue
        t.table(["check", "status", "detail"],
                [[i.get("capability") or i.get("check"), t.status(i.get("status")), _clip(i.get("detail"), 58)]
                 for i in items],
                title=f"{label} (verdict: {block.get('verdict')})")
    bench = _plain(_get(sim, "benchmark_assessment")) or {}
    if bench:
        t.write("  benchmark gate: " + t.status(bench.get("status"))
                + f"   {bench.get('name') or ''}")
        if bench.get("missing_capabilities"):
            t.bad("missing capabilities: " + ", ".join(bench["missing_capabilities"]))
        if bench.get("missing_analysis_modes"):
            t.bad("missing analysis modes: " + ", ".join(bench["missing_analysis_modes"]))
        if bench.get("declared_but_unevaluated_modes"):
            t.warn("declared but never evaluated: " + ", ".join(bench["declared_but_unevaluated_modes"]))
        if bench.get("required_clarifications"):
            t.warn("clarifications required: " + "; ".join(bench["required_clarifications"]))
    compliance = _plain(_get(sim, "compliance")) or {}
    rules = compliance.get("rules") or []
    if rules and t.verbosity >= VERBOSITY_NORMAL:
        interesting = [r for r in rules if r.get("status") != "pass"]
        if interesting:
            t.table(["rule", "standard", "status", "outstanding evidence"],
                    [[r.get("rule_id") or r.get("rule") or r.get("id"),
                      _clip(r.get("standard"), 18),
                      t.status(r.get("status")),
                      _clip("; ".join(r.get("missing_evidence") or []) or r.get("description"), 46)]
                     for r in interesting],
                    title=f"standards screening (verdict: {compliance.get('verdict')})")
    for note in _get(sim, "notes", []) or []:
        t.note(note, indent=4)


def render_acceptance(t: Tracer, checks: Sequence[Any], title: str = "acceptance checks") -> None:
    rows = []
    for c in checks or []:
        rows.append([
            _get(c, "criterion_id"),
            t.status(_get(c, "status")),
            _get(c, "achieved") or "-",
            _get(c, "target") or "-",
            _clip(_get(c, "detail"), 44),
        ])
    t.table(["criterion", "result", "achieved", "target", "detail"], rows, title=title)


# --------------------------------------------------------------------------- #
# final                                                                        #
# --------------------------------------------------------------------------- #
STAGE_KEYS = (
    ("requirements", "requirements_ready"),
    ("topology", "topology_ready"),
    ("sizing", "sizing_ready"),
    ("simulation", "simulation_ready"),
)


def render_final(t: Tracer, state: dict) -> None:
    status = state.get("pipeline_status") or ("validated" if state.get("ready") else "blocked")
    t.write()
    t.write(t.c.paint("=" * t.width, "bright_cyan"))
    t.write("  RESULT: " + t.status(status)
            + t.c.paint(f"    ready={state.get('ready')}  release_ready={state.get('release_ready')}", "grey"))
    ladder = []
    for label, key in STAGE_KEYS:
        mark = t.c.paint("OK", "green") if state.get(key) else t.c.paint("--", "bright_red")
        ladder.append(f"{label} {mark}")
    t.write("  stages: " + "  |  ".join(ladder))
    if state.get("blocking_stage"):
        t.write("  blocked at: " + t.c.paint(str(state["blocking_stage"]), "bright_red", "bold"))
    reasons = state.get("blocking_reasons") or []
    if reasons:
        t.write("  " + t.c.paint("blocking reasons:", "bright_red"))
        t.bullets(reasons, indent=4, style="bright_red", limit=20)
    repairs = state.get("blocking_repairs") or []
    if repairs:
        t.write("  " + t.c.paint("suggested fixes:", "cyan"))
        t.bullets(repairs, indent=4, style="cyan", limit=20)
    stats = state.get("execution_stats") or {}
    if stats:
        t.kv(sorted(stats.items()))
    t.write(t.c.paint("=" * t.width, "bright_cyan"))


def render_scoreboard(t: Tracer, results: Sequence[dict]) -> None:
    """Final table for a multi-problem run."""
    t.banner("BENCHMARK SCOREBOARD", f"{len(results)} problem(s)")
    rows = []
    for r in results:
        state = r.get("state") or {}
        marks = []
        for _, key in STAGE_KEYS:
            marks.append(t.c.paint("OK", "green") if state.get(key) else t.c.paint("--", "bright_red"))
        rows.append([
            r.get("id"),
            _clip(r.get("name"), 30),
            *marks,
            t.status(state.get("pipeline_status") or r.get("error") or "error"),
            f"{r.get('seconds', 0):.0f}s",
            str((state.get("execution_stats") or {}).get("topology_build_attempts", "-")),
        ])
    t.table(["#", "problem", "req", "topo", "size", "sim", "status", "time", "builds"], rows)
    passed = sum(1 for r in results if (r.get("state") or {}).get("ready"))
    blocked = len(results) - passed
    t.write()
    t.write("  " + t.c.paint(f"PASSED {passed}/{len(results)}", "green" if passed == len(results) else "yellow", "bold")
            + t.c.paint(f"   blocked: {blocked}", "grey"))
    for r in results:
        state = r.get("state") or {}
        if state.get("ready"):
            continue
        reason = (state.get("blocking_reasons") or [r.get("error") or "unknown"])[0]
        t.write("    " + t.c.paint(f"#{r.get('id')} {state.get('blocking_stage') or 'error'}: ", "bright_red")
                + _clip(reason, 70))
