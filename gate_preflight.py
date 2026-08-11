"""Run the contract gates BEFORE the next agent call, and return repairs.

Two things were wrong with how gate failures were handled.  They were run late,
so a bad artifact travelled through one or more expensive stages before being
rejected; and they were reported verbatim, so the retry prompt said what was
wrong but never what to do about it.

`preflight_*` fixes both: it runs every check that applies to an artifact as
soon as that artifact exists, repairs in code whatever has exactly one correct
answer, and turns whatever is left into an instruction naming the component,
the port and the change.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from design_rules import Audience, RuleContext, owner_for, repair_for, rule_by_error
from hydraulic_engine.network import UnionFind
from hydraulic_engine.units import phase_token, quantity_value, slug
from pipeline_validation import (
    ACTUATOR_TYPES,
    CONTROLLER_TYPES,
    DIRECTIONAL_TYPES,
    SENSOR_TYPES,
    approve_plan_amendments,
    auto_repair_topology,
    component_plan_check,
    interlock_functions,
    netlist_structural_check,
    simulation_plan_contract_check,
    simulation_result_contract_check,
    sizing_plan_errors,
    sizing_result_errors,
    topology_contract_check,
    unplanned_component_errors,
)

# Escalation order: a failure owned by an earlier stage cannot be fixed by a
# later one, so routing always goes to the earliest owner in this list.
STAGE_ORDER = [Audience.PLANNER, Audience.BUILDER, Audience.SIZING, Audience.SIM]

_STAGE_OWNER = {
    "component_plan": Audience.PLANNER,
    "topology": Audience.BUILDER,
    "sizing_plan": Audience.SIZING,
    "sizing_result": Audience.SIZING,
    "simulation_plan": Audience.SIM,
    "simulation_result": Audience.SIZING,
}


@dataclass
class Finding:
    stage: str
    error: str
    repair: str
    owner: str
    rule_id: str | None = None
    severity: str = "blocking"


@dataclass
class GateReport:
    stage: str
    findings: list[Finding] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    auto_repairs: list[str] = field(default_factory=list)

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "blocking"]

    @property
    def errors(self) -> list[str]:
        return [f.error for f in self.blocking]

    @property
    def repairs(self) -> list[str]:
        return list(dict.fromkeys(f.repair for f in self.blocking if f.repair))

    @property
    def ok(self) -> bool:
        return not self.blocking

    def signature(self) -> str:
        """Identity of the failure set, stable against numeric jitter in messages.

        Comparing raw strings made a stalled repair loop look like progress
        whenever a number inside the message moved.  Comparing (rule, target)
        pairs does not.
        """
        pairs = sorted({(f.rule_id or f.error[:60]) for f in self.blocking})
        return json.dumps(pairs)

    def owners(self) -> list[str]:
        present = {f.owner for f in self.blocking}
        return [stage.value for stage in STAGE_ORDER if stage.value in present]

    def as_retry_block(self, previous: Any = None) -> str:
        """The payload appended to the next prompt: repairs first, errors as evidence."""
        if self.ok:
            return ""
        lines = [
            "GATE PREFLIGHT -- your previous output was REJECTED by machine checks.",
            "Fix exactly these. Change nothing else, and do not undo the auto-repairs.",
            "",
        ]
        for index, finding in enumerate(self.blocking, 1):
            tag = f"[{finding.rule_id}] " if finding.rule_id else ""
            lines.append(f"{index}. {tag}{finding.error}")
            if finding.repair:
                lines.append(f"   FIX: {finding.repair}")
        if self.auto_repairs:
            lines.append("")
            lines.append("ALREADY AUTO-REPAIRED (present in the artifact below -- keep them):")
            lines.extend(f" - {note}" for note in self.auto_repairs)
        if previous is not None:
            lines.append("")
            lines.append("YOUR PREVIOUS OUTPUT:")
            lines.append(json.dumps(previous, separators=(",", ":"), default=str))
        return "\n".join(lines)


def _findings(errors: Iterable[str], stage: str, ctx: RuleContext) -> list[Finding]:
    out: list[Finding] = []
    for error in dict.fromkeys(errors):
        rule, _ = rule_by_error(error)
        owner = owner_for(error) or _STAGE_OWNER.get(stage, Audience.PLANNER)
        out.append(Finding(
            stage=stage,
            error=error,
            repair=repair_for(error, ctx),
            owner=owner.value,
            rule_id=rule.id if rule else None,
        ))
    return out


# =========================================================================== #
# component plan                                                              #
# =========================================================================== #
def preflight_component_plan(plan: dict, requirements: dict) -> GateReport:
    ctx = RuleContext(requirements=requirements or {}, component_plan=plan)
    errors, warnings = component_plan_check(plan or {}, requirements or {})
    return GateReport("component_plan", _findings(errors, "component_plan", ctx), list(warnings))


# =========================================================================== #
# topology                                                                    #
# =========================================================================== #
def _single(components: Sequence[dict], comp_type: str) -> str | None:
    matches = [c.get("id") for c in components if c.get("comp_type") == comp_type]
    return matches[0] if len(matches) == 1 else None


def _has_edge(connections: Sequence[dict], a: str, ap: str, b: str, bp: str) -> bool:
    for conn in connections:
        pair = (conn.get("from_component"), conn.get("from_port"),
                conn.get("to_component"), conn.get("to_port"))
        if pair == (a, ap, b, bp) or pair == (b, bp, a, ap):
            return True
    return False


def _used_ports(connections: Sequence[dict], cid: str) -> set[str]:
    used = set()
    for conn in connections:
        if conn.get("from_component") == cid:
            used.add(str(conn.get("from_port")))
        if conn.get("to_component") == cid:
            used.add(str(conn.get("to_port")))
    return used


def _relocate_holding_intermediate(design: dict) -> list[str]:
    """Move a valve that got wired between a holding valve's C port and the cylinder.

    The gate requires port C to bolt DIRECTLY onto the cylinder, and a builder
    that has been told to place a metering or decompression element on the work
    line very often puts it there.  The fix has exactly one correct answer --
    the element belongs on the V side, between the directional valve and the
    holding valve -- and its orientation relative to the actuator is preserved,
    so the flow still runs through it in its native direction.
    """
    from pipeline_validation import HOLDING_TYPES

    notes: list[str] = []
    components = {c.get("id"): c for c in design.get("components", []) or []}
    connections = design.setdefault("connections", [])

    def hydraulic_edges(cid: str) -> list[dict]:
        return [
            c for c in connections
            if c.get("line") not in {"signal", "mechanical"}
            and cid in (c.get("from_component"), c.get("to_component"))
        ]

    def other_end(conn: dict, cid: str) -> tuple[str, str, str]:
        """(far component, far port, near port) for one edge seen from `cid`."""
        if conn.get("from_component") == cid:
            return str(conn.get("to_component")), str(conn.get("to_port")), str(conn.get("from_port"))
        return str(conn.get("from_component")), str(conn.get("from_port")), str(conn.get("to_port"))

    for holder_id, holder in list(components.items()):
        if holder.get("comp_type") not in HOLDING_TYPES:
            continue
        c_edges = [c for c in hydraulic_edges(holder_id)
                   if other_end(c, holder_id)[2] == "C"]
        if len(c_edges) != 1:
            continue
        c_edge = c_edges[0]
        middle_id, middle_port, _ = other_end(c_edge, holder_id)
        middle = components.get(middle_id) or {}
        if middle.get("comp_type") in {"cylinder", None}:
            continue                                   # already correct, or unknown

        # The intermediate must be a simple two-port pass-through that actually
        # reaches a cylinder; anything else is a design decision, not a slip.
        middle_edges = hydraulic_edges(middle_id)
        onward = [c for c in middle_edges
                  if components.get(other_end(c, middle_id)[0], {}).get("comp_type") == "cylinder"]
        if len(middle_edges) != 2 or len(onward) != 1:
            continue
        cyl_id, cyl_port, middle_far_port = other_end(onward[0], middle_id)

        v_edges = [c for c in hydraulic_edges(holder_id)
                   if other_end(c, holder_id)[2] == "V"]
        if len(v_edges) != 1:
            continue
        v_edge = v_edges[0]
        feeder_id, feeder_port, _ = other_end(v_edge, holder_id)

        connections.remove(c_edge)
        connections.remove(onward[0])
        connections.remove(v_edge)
        line = c_edge.get("line") or "work"
        connections.extend([
            {"from_component": holder_id, "from_port": "C", "to_component": cyl_id,
             "to_port": cyl_port, "line": line, "notes": "auto-repaired"},
            {"from_component": feeder_id, "from_port": feeder_port, "to_component": middle_id,
             "to_port": middle_far_port, "line": v_edge.get("line") or "work", "notes": "auto-repaired"},
            {"from_component": middle_id, "from_port": middle_port, "to_component": holder_id,
             "to_port": "V", "line": v_edge.get("line") or "work", "notes": "auto-repaired"},
        ])
        notes.append(
            f"Auto-repair: '{middle_id}' sat between holding valve '{holder_id}' port C and cylinder "
            f"'{cyl_id}'. Port C now bolts straight onto {cyl_id}.{cyl_port}, and '{middle_id}' was "
            f"moved to the V side ({feeder_id}.{feeder_port} -> {middle_id}.{middle_far_port}, "
            f"{middle_id}.{middle_port} -> {holder_id}.V) keeping its flow direction."
        )
    return notes


#: Flow order through the two-port elements that can legitimately sit in series
#: on a work line.  Used to re-insert one that a parallel edge has shorted out.
SERIES_PORTS: dict[str, tuple[str, str]] = {
    "flow_control_valve": ("P", "A"),
    "pressure_comp_flow_control": ("A", "B"),
    "counterbalance_valve": ("V", "C"),
    "pilot_check_valve": ("V", "C"),
    "hose_rupture_valve": ("V", "C"),
    "check_valve": ("P", "A"),
    "sequence_valve": ("P", "A"),
    "pressure_reducing_valve": ("P", "A"),
    "pipe": ("in", "out"),
    "filter": ("in", "out"),
    "cooler": ("in", "out"),
}


def _unshort_series_elements(design: dict) -> list[str]:
    """Delete the parallel edge that shorts a series element out of the circuit.

    Seen three separate ways in one benchmark run, always the same shape: the
    builder wires the element in series *and* leaves the original direct edge in
    place, so both of the element's ports end up on one node.  It then regulates
    nothing -- flow takes the bypass -- and the phase fails to solve with no
    indication that wiring is the cause.

    The repair is forced rather than chosen: the element is already declared to
    belong between those two points, so the bypass is the one edge that must not
    exist.  Nothing is added and no component is moved, so a wrongly-placed
    element stays visible to the gates instead of being papered over.
    """
    notes: list[str] = []
    components = {c.get("id"): c for c in design.get("components", []) or []}
    connections = design.setdefault("connections", [])

    def hydraulic(conn: dict) -> bool:
        return (conn.get("line") or "work") not in ("signal", "mechanical")

    for _ in range(len(components) + 1):
        nets = UnionFind()
        for conn in connections:
            if not hydraulic(conn):
                continue
            a, b = conn.get("from_component"), conn.get("to_component")
            if a in components and b in components:
                nets.union((a, conn.get("from_port")), (b, conn.get("to_port")))

        bypass = None
        for cid, comp in components.items():
            ports = SERIES_PORTS.get(comp.get("comp_type"))
            if not ports:
                continue
            inlet, outlet = ports
            if nets.find((cid, inlet)) != nets.find((cid, outlet)):
                continue
            # Who is this element supposed to sit between?  Its own two edges
            # say so.  Only the edge joining exactly that pair is the bypass --
            # anything else sharing the node (a relief valve on the pump line,
            # another axis tapping the same supply) belongs there and must not
            # be touched.
            neighbours: dict[str, set[str]] = {inlet: set(), outlet: set()}
            for conn in connections:
                if not hydraulic(conn):
                    continue
                for near, far in (("from", "to"), ("to", "from")):
                    if conn.get(f"{near}_component") != cid:
                        continue
                    port = conn.get(f"{near}_port")
                    if port in neighbours and conn.get(f"{far}_component") != cid:
                        neighbours[port].add(str(conn.get(f"{far}_component")))
            # Only a component that is exclusively upstream, joined to one that
            # is exclusively downstream, identifies a bypass.  Matching on the
            # raw neighbour sets meant that a component appearing on BOTH sides
            # -- which is exactly what happens when the element loops back onto
            # one neighbour -- made every edge touching it look like a bypass,
            # and the repair deleted the pump feed and the tank return.
            upstream = neighbours[inlet] - neighbours[outlet]
            downstream = neighbours[outlet] - neighbours[inlet]
            if not (upstream and downstream):
                # Either wired on one side only, or looping back onto a single
                # neighbour.  No single edge is the right one to remove, and
                # guessing would shred the circuit, so leave it to the builder --
                # the blocking gate names the component and the repair says why.
                continue
            for conn in connections:
                if not hydraulic(conn):
                    continue
                pair = {str(conn.get("from_component")), str(conn.get("to_component"))}
                if cid in pair or len(pair) != 2:
                    continue
                if pair & upstream and pair & downstream:
                    bypass = (conn, cid, comp.get("comp_type"))
                    break
            if bypass:
                break

        if not bypass:
            break
        conn, cid, ctype = bypass
        connections.remove(conn)
        notes.append(
            f"Auto-repair: removed the edge {conn.get('from_component')}.{conn.get('from_port')} -> "
            f"{conn.get('to_component')}.{conn.get('to_port')}, which bypassed {ctype} '{cid}' and "
            f"shorted both of its ports onto one node. Flow now passes through '{cid}' as intended."
        )
    return notes


def autofix_topology(design: dict, requirements: dict) -> list[str]:
    """Deterministic repairs with exactly one correct answer.

    Everything here is bookkeeping or forced by there being a single candidate.
    Anything requiring a design choice is deliberately left to the model.
    """
    notes: list[str] = _relocate_holding_intermediate(design)
    notes += _unshort_series_elements(design)
    components = design.get("components", []) or []
    connections = design.setdefault("connections", [])
    tank = _single(components, "tank")
    pump = _single(components, "pump")

    def add(a: str, ap: str, b: str, bp: str, line: str, why: str) -> None:
        if _has_edge(connections, a, ap, b, bp):
            return
        connections.append({
            "from_component": a, "from_port": ap, "to_component": b, "to_port": bp,
            "line": line, "notes": "auto-repaired",
        })
        notes.append(f"Auto-repair: {why} ({a}.{ap} -> {b}.{bp}).")

    # A2/A3/A4 -- power-pack and tank-return edges have one correct answer when
    # exactly one pump and one tank exist.
    for comp in components:
        cid, ctype = comp.get("id"), comp.get("comp_type")
        used = _used_ports(connections, cid)
        if ctype == "pump" and tank and "T" not in used:
            add(tank, "T", cid, "T", "suction", "landed the pump suction on the reservoir")
        if ctype == "relief_valve":
            if pump and "P" not in used:
                add(pump, "P", cid, "P", "pressure", "put the relief valve on the pump pressure line")
            if tank and "T" not in used:
                add(cid, "T", tank, "T", "return", "returned the relief spill to tank")
        if ctype in DIRECTIONAL_TYPES:
            if pump and "P" not in used:
                add(pump, "P", cid, "P", "pressure", f"supplied {ctype} '{cid}' from the pump")
            if tank and "T" not in used:
                add(cid, "T", tank, "T", "return", f"landed the {ctype} '{cid}' tank port on the reservoir")

    # A10 -- the interlock signal chain, only when there is no ambiguity about
    # which controller and which valve are meant.
    controllers = [c.get("id") for c in components if c.get("comp_type") in CONTROLLER_TYPES]
    sensors = [c for c in components if c.get("comp_type") in SENSOR_TYPES]
    directionals = [c for c in components if c.get("comp_type") in DIRECTIONAL_TYPES]

    # A10a -- the monitored input, i.e. WHAT the sensor measures.  The rest of
    # the chain was already repaired here, so this one missing edge was the sole
    # reason three benchmarks burned every build round on the interlock gate.
    # It is only unambiguous when the sensor carries a function and exactly one
    # cylinder serves that function; otherwise which axis is being watched is a
    # design decision and is left to the builder.
    cylinders = [c for c in components if c.get("comp_type") == "cylinder"]
    for sensor in sensors:
        sid, stype = sensor.get("id"), sensor.get("comp_type")
        port = "MECH" if stype in {"position_sensor", "limit_switch"} else "P"
        line = "mechanical" if port == "MECH" else "work"
        if port in _used_ports(connections, sid):
            continue
        candidates = [c for c in cylinders if c.get("function_id") == sensor.get("function_id")]
        if len(candidates) != 1:
            candidates = cylinders if len(cylinders) == 1 else []
        if len(candidates) != 1:
            continue
        source = candidates[0]
        add(source.get("id"), "MECH" if port == "MECH" else "A", sid, port, line,
            f"gave sensor '{sid}' the monitored input it needs -- it now measures "
            f"'{source.get('id')}'")
    if len(controllers) == 1 and sensors:
        controller = controllers[0]
        signal = [c for c in connections if c.get("line") == "signal"]
        for index, sensor in enumerate(sensors):
            sid = sensor.get("id")
            linked = any(
                {c.get("from_component"), c.get("to_component")} == {sid, controller}
                for c in signal
            )
            if not linked:
                add(sid, "OUT", controller, f"IN{min(index + 1, 2)}", "signal",
                    f"wired sensor '{sid}' into the controller")
        commanded = any(
            c.get("from_component") == controller and c.get("line") == "signal"
            and c.get("to_component") in {d.get("id") for d in directionals}
            for c in connections
        )
        if not commanded:
            # Which valve the controller commands is named by the interlock, not
            # guessed: an interlock lists the functions it governs, and each of
            # those has exactly one directional element by an earlier gate.  A
            # machine with four axes therefore still has one correct answer,
            # where the old "only if there is a single valve" rule gave up and
            # left the chain permanently incomplete.
            governed = interlock_functions(requirements or {})
            targets = [d for d in directionals if d.get("function_id") in governed]
            if not targets and len(directionals) == 1:
                targets = directionals
            out_port = "OUT1" if any(
                c.get("comp_type") == "safety_controller" and c.get("id") == controller
                for c in components
            ) else "OUT"
            for target in targets:
                port = ("CMD" if target.get("comp_type") in {"proportional_dcv", "servo_valve"}
                        else "SOL_A")
                add(controller, out_port, target.get("id"), port, "signal",
                    f"gave the controller command authority over '{target.get('id')}', which "
                    f"carries an interlocked function")

    # A1 -- function_implementations is bookkeeping over ids the model already chose.
    declared = [
        fn.get("id") for fn in (requirements or {}).get("functions", []) or [] if fn.get("id")
    ]
    implementations = design.setdefault("function_implementations", [])
    covered = {item.get("function_id") for item in implementations}
    by_function: dict[str, list[str]] = defaultdict(list)
    for comp in components:
        if comp.get("function_id"):
            by_function[comp["function_id"]].append(str(comp.get("id")))
    for fid in declared:
        if fid in covered or not by_function.get(fid):
            continue
        implementations.append({
            "function_id": fid,
            "component_ids": by_function[fid],
            "how": "Realized by the function-scoped components listed here.",
        })
        notes.append(f"Auto-repair: synthesized the function_implementation entry for '{fid}'.")
    return notes


def preflight_topology(design: dict, requirements: dict, component_plan: dict | None,
                       *, autofix: bool = True) -> GateReport:
    ctx = RuleContext(requirements=requirements or {}, component_plan=component_plan, topology=design)
    notes: list[str] = []
    if autofix:
        design, repair_notes = auto_repair_topology(design, requirements or {})
        notes.extend(repair_notes)
        merged, refused = approve_plan_amendments(design, component_plan)
        notes.extend(merged)
        notes.extend(autofix_topology(design, requirements or {}))
    else:
        refused = []

    errors, warnings = netlist_structural_check(design)
    errors.extend(unplanned_component_errors(design, component_plan))
    contract_errors, contract_warnings = topology_contract_check(design, requirements or {}, component_plan)
    errors.extend(contract_errors)
    report = GateReport("topology", _findings(errors, "topology", ctx),
                        list(warnings) + list(contract_warnings), notes)
    for message in refused:
        report.findings.append(Finding(
            stage="topology", error=message,
            repair="The component plan must be revised to include it; the builder cannot add architecture.",
            owner=Audience.PLANNER.value, rule_id="NB-AMENDMENT",
        ))
    return report


# =========================================================================== #
# sizing                                                                      #
# =========================================================================== #
def _declared_stroke_mm(requirements: dict, function_id: str | None) -> float | None:
    for fn in (requirements or {}).get("functions", []) or []:
        if function_id and fn.get("id") != function_id:
            continue
        value = quantity_value(fn.get("total_travel"), "mm")
        if value:
            return float(value)
    return None


# Matched as whole tokens, never as substrings: "lifting" contains "in", and
# "lowering" contains "low", so substring matching classifies a lift as a
# retract.  Directionally ambiguous words ("up", "down", "in", "out", "forward")
# are deliberately absent -- down is extend on a press and retract on a lift --
# and an unclassifiable name simply returns None, which makes the caller fall
# back on its uniqueness guard instead of guessing.
EXTEND_WORDS = frozenset({
    "extend", "extending", "advance", "advancing", "lift", "lifting", "raise", "raising",
    "close", "closing", "clamp", "clamping", "press", "pressing", "approach", "approaching",
    "compact", "compacting", "push", "pushing", "draw", "drawing", "inject", "injecting",
    "eject", "ejecting", "feed", "sweep", "pack", "packing", "split", "splitting", "curl",
})
RETRACT_WORDS = frozenset({
    "retract", "retracting", "return", "returning", "lower", "lowering", "open", "opening",
    "release", "releasing", "withdraw", "withdrawing", "reverse", "reversing", "unclamp",
    "dump", "reset", "descend", "descending",
})


def _direction_of_motion(motion: dict) -> str | None:
    """Which way a declared motion phase drives the actuator, from its own name."""
    tokens = set(slug(motion.get("name")).split("_"))
    if tokens & RETRACT_WORDS:
        return "retract"
    if tokens & EXTEND_WORDS:
        return "extend"
    return None


def canonicalise_phase_ids(topology: dict, plan: dict, requirements: dict) -> list[str]:
    """Name sizing cases after the motion phases the requirements declare.

    Two separate gates join on these tokens: a sizing case must be represented
    by a simulation phase, and every declared motion phase must appear as a
    simulation phase.  The sizing planner naturally invents its own vocabulary
    ('raise'/'lower') while the requirements say something else ('lifting'/
    'lowering'), and the design is then rejected for a naming mismatch that has
    nothing to do with the hydraulics.  Renaming is only done where the pairing
    is unambiguous.
    """
    notes: list[str] = []
    cylinders_of_function: dict[str, list[str]] = defaultdict(list)
    for comp in topology.get("components", []) or []:
        if comp.get("comp_type") in ACTUATOR_TYPES and comp.get("function_id"):
            cylinders_of_function[comp["function_id"]].append(str(comp.get("id")))
    cases = plan.get("operating_cases", []) or []

    for fn in (requirements or {}).get("functions", []) or []:
        fid = fn.get("id")
        actuators = cylinders_of_function.get(fid) or []
        motions = [m for m in (fn.get("motion_phases") or []) if slug(m.get("name"))]
        if not fid or not actuators or not motions:
            continue
        # The canonical token of every declared motion of this function.  Matching
        # on these rather than on substrings matters: a function called 'clamp'
        # whose motions include one called 'clamp' makes every case named
        # 'clamp_*' look as though it already carries a motion name.
        canonical = {slug(phase_token(fid, m.get("name"))) for m in motions}
        for motion in motions:
            target = phase_token(fid, motion.get("name"))
            related = [c for c in cases if c.get("actuator_id") in actuators]
            if any(slug(c.get("phase_id") or c.get("id")) == slug(target) for c in related):
                continue                                    # already represented
            direction = _direction_of_motion(motion)
            candidates = [
                c for c in related
                if c.get("direction") not in {"hold", "float"}
                and (direction is None or c.get("direction") == direction)
                and slug(c.get("phase_id") or c.get("id")) not in canonical
            ]
            if len(candidates) != 1:
                continue
            case = candidates[0]
            old = case.get("phase_id") or case.get("id")
            case["phase_id"] = target
            case["id"] = target
            notes.append(
                f"Auto-repair: renamed sizing case '{old}' to '{target}' so it carries the declared "
                f"motion phase '{motion.get('name')}' of function '{fid}'."
            )
    return notes


def autofix_sizing_plan(topology: dict, plan: dict, requirements: dict) -> list[str]:
    """Fill only what is mechanically derivable; never invent a design decision."""
    notes: list[str] = canonicalise_phase_ids(topology, plan, requirements)
    components = topology.get("components", []) or []
    function_of = {c.get("id"): c.get("function_id") for c in components}
    cylinders = [c for c in components if c.get("comp_type") in ACTUATOR_TYPES]
    cases = plan.get("operating_cases", []) or []
    strokes = plan.setdefault("actuator_strokes_mm", {})

    # A5 -- a missing physical stroke is recoverable from the requirement's own
    # declared travel, or from the summed extend segments of its own cases.
    for cylinder in cylinders:
        cid = cylinder.get("id")
        if float(strokes.get(cid) or 0.0) > 0.0:
            continue
        related = [c for c in cases if c.get("actuator_id") == cid]
        by_direction: dict[str, float] = defaultdict(float)
        for case in related:
            direction = str(case.get("direction") or "extend")
            if direction in {"hold", "float"}:
                continue
            by_direction[direction] += float(case.get("stroke_mm") or 0.0)
        derived = max(by_direction.values(), default=0.0)
        declared = _declared_stroke_mm(requirements, function_of.get(cid))
        value = declared or derived
        if value and value > 0:
            strokes[cid] = float(value)
            source = "the function's declared total travel" if declared else "its own extend segments"
            notes.append(f"Auto-repair: set actuator stroke for '{cid}' to {value:g} mm from {source}.")

    # A6 -- a moving case with no target can inherit the requirement's own
    # declared speed or duration for that motion phase.
    motions: dict[str, dict] = {}
    for fn in (requirements or {}).get("functions", []) or []:
        for motion in fn.get("motion_phases", []) or []:
            if motion.get("name"):
                motions[f"{slug(fn.get('id'))}_{slug(motion['name'])}"] = motion
                motions[slug(motion["name"])] = motion
    for case in cases:
        if case.get("direction") in {"hold", "float"}:
            continue
        if any(case.get(k) is not None for k in ("target_speed_m_s", "target_time_s", "target_flow_lpm")):
            continue
        motion = motions.get(slug(case.get("phase_id") or case.get("id")))
        if not motion:
            continue
        speed = quantity_value(motion.get("speed"), "m/s")
        duration = quantity_value(motion.get("duration"), "s")
        if speed:
            case["target_speed_m_s"] = float(speed)
            notes.append(f"Auto-repair: took the speed target for case '{case.get('id')}' "
                         f"({speed:g} m/s) from the declared motion phase.")
        elif duration:
            case["target_time_s"] = float(duration)
            notes.append(f"Auto-repair: took the time target for case '{case.get('id')}' "
                         f"({duration:g} s) from the declared motion phase.")

    # Clamp the pressure judgement rather than rejecting the whole plan for it.
    stated_pressure = ((requirements or {}).get("global_constraints") or {}).get("max_system_pressure")
    ceiling = quantity_value(stated_pressure, "bar")
    if ceiling and _is_working_pressure(stated_pressure):
        # ------------------------------------------------------------------ #
        # A stated WORKING pressure is the pressure the machine runs at, not a #
        # ceiling to hide under.  The extractor files it under                 #
        # `max_system_pressure` anyway -- and says so in its own notes -- so    #
        # the clamp below read "around 300 bar" as a limit and wrote a 270 bar  #
        # design pressure.  The acceptance criterion then checked the working   #
        # pressure against the 300 bar the user asked for and failed the        #
        # machine on the number this repair had just chosen.  b20 and b22 both  #
        # lost their runs to that loop.                                         #
        #                                                                       #
        # The working pressure is therefore adopted as the design pressure, and  #
        # the ceiling is placed above it so the relief valve, and its own flow   #
        # override, still have somewhere to sit.                                #
        # ------------------------------------------------------------------ #
        working = float(ceiling)
        if abs(float(plan.get("system_design_pressure_bar") or 0.0) - working) > 1e-6:
            plan["system_design_pressure_bar"] = round(working, 3)
            notes.append(f"Auto-repair: set the design pressure to the stated working pressure "
                         f"{working:g} bar; it was recorded as a constraint but reads as the "
                         f"pressure the machine operates at, not a maximum.")
        headroom = round(working * WORKING_PRESSURE_CEILING_FACTOR, 3)
        if float(plan.get("max_system_pressure_bar") or 0.0) <= working:
            plan["max_system_pressure_bar"] = headroom
            notes.append(f"Auto-repair: placed the pressure ceiling at {headroom:g} bar so the relief "
                         f"valve and its flow override fit above the {working:g} bar working pressure.")
        # A relief setting written for the old, lower design pressure now sits
        # BELOW the working pressure, which means the machine cannot reach its
        # own duty point without lifting the relief.  Clearing it lets the engine
        # place the setting against the pressure that is actually in force.
        if plan.get("relief_setting_bar") is not None and float(plan["relief_setting_bar"]) < working:
            plan["relief_setting_bar"] = None
            notes.append(f"Auto-repair: cleared a relief setting below the {working:g} bar working "
                         f"pressure so the engine can place it above the duty point.")
        ceiling = float(plan["max_system_pressure_bar"])
    if ceiling:
        if float(plan.get("system_design_pressure_bar") or 0.0) > ceiling:
            plan["system_design_pressure_bar"] = round(ceiling * 0.9, 3)
            notes.append(f"Auto-repair: clamped the design pressure to {plan['system_design_pressure_bar']:g} "
                         f"bar, below the {ceiling:g} bar ceiling.")
        if plan.get("relief_setting_bar") is not None and float(plan["relief_setting_bar"]) > ceiling:
            plan["relief_setting_bar"] = None
            notes.append("Auto-repair: cleared a relief setting above the hard ceiling so the engine can "
                         "place it with its own flow-override allowance.")
    return notes


#: How far above a stated working pressure the system ceiling is placed, so the
#: relief setting plus its own override at full flow still fits underneath.
WORKING_PRESSURE_CEILING_FACTOR = 1.15

_WORKING_PRESSURE_WORDS = ("working", "nominal", "operating")
#: Constructions that make a stated pressure a LIMIT rather than a duty point.
_LIMITING_WORDS = (
    "maximum", "max ", "max.", "at most", "no more than", "not exceed",
    "below", "under ", "up to", "ceiling", "proof", "burst", "cap ",
    "within", "keep", "limit",
)


def _is_working_pressure(quantity: Any) -> bool:
    """True when a `max_system_pressure` entry actually states a working pressure.

    The requirements extractor has one field for a stated system pressure and
    uses it for both meanings.  The user's own words settle which: "working
    pressure is about 250 bar" names a duty point, "must stay at or below 160
    bar" names a limit.  Only `raw_text` and `qualifier` are read -- the `notes`
    field is the extractor's commentary and routinely says what the value is
    NOT, which no substring test can be trusted to read correctly.
    """
    if hasattr(quantity, "model_dump"):
        quantity = quantity.model_dump()
    if not isinstance(quantity, dict):
        return False
    text = " ".join(str(quantity.get(key) or "") for key in ("raw_text", "qualifier")).lower()
    if not any(word in text for word in _WORKING_PRESSURE_WORDS):
        return False
    return not any(word in text for word in _LIMITING_WORDS)


#: A phase must be this much faster than the slowest moving phase of the same
#: actuator before it counts as a rapid traverse rather than a working stroke.
RAPID_SPEED_RATIO = 2.0


def rapid_phase_load_warnings(plan: dict) -> list[str]:
    """Flag a rapid phase carrying the same load as the working stroke.

    Flow is area x speed, and area is force / pressure, so repeating the process
    force on the fast phase multiplies the two together.  Observed live: a
    1500 kN clamp asked to close at 0.15 m/s at full tonnage demanded 1432 L/min
    and every component in the circuit came back "no catalog part fits" -- a
    catalog complaint standing in for a sizing mistake.  Real presses and
    moulding machines close fast at near-zero force and build force afterwards,
    which is precisely why the two phases are described separately.

    Rapid is decided by speed, not by the case name: every case of one actuator
    tends to repeat the function name, so a clamp's fast-close reads as a
    "clamp" phase and a name-based test misses exactly the case that matters.

    Advisory, not blocking.  A machine really can need force during a fast move
    -- a suspended load is heavy whatever speed it rises at -- and that is the
    designer's call.  What is never right is doing it by accident.
    """
    warnings: list[str] = []
    by_actuator: dict[str, list[dict]] = defaultdict(list)
    for case in (plan or {}).get("operating_cases", []) or []:
        if case.get("load_N") and quantity_value(case.get("target_speed_m_s")):
            # Group by direction as well: a rapid approach and the working stroke
            # it precedes travel the SAME way.  Comparing across directions
            # flagged a lift table that simply lowers faster than it lifts, which
            # carries the same gravity load at both speeds and is entirely normal.
            by_actuator[f"{case.get('actuator_id')}|{case.get('direction') or 'extend'}"].append(case)

    for key, group in by_actuator.items():
        actuator = key.split("|")[0]
        speeds = [float(c["target_speed_m_s"]) for c in group]
        loads = [abs(float(c["load_N"])) for c in group]
        slowest, peak_load = min(speeds), max(loads)
        if slowest <= 0 or peak_load <= 0:
            continue
        for case in group:
            speed, load = float(case["target_speed_m_s"]), abs(float(case["load_N"]))
            if speed < slowest * RAPID_SPEED_RATIO or load < peak_load * 0.9:
                continue
            warnings.append(
                f"Case '{case.get('id')}' on '{actuator}' runs {speed / slowest:.0f}x faster than that "
                f"actuator's working stroke yet carries the same {load / 1000.0:.0f} kN. Force sets the "
                f"piston area and area x speed sets the flow, so this sizes the supply for the product "
                f"of the two. A rapid traverse normally carries only the moving load; put the process "
                f"force on the working case alone, or realize the combination with a regenerative "
                f"circuit, a prefill valve or a booster and declare it in special_modes."
            )
    return warnings


def preflight_sizing_plan(topology: dict, plan: dict, requirements: dict,
                          *, autofix: bool = True) -> GateReport:
    ctx = RuleContext(requirements=requirements or {}, topology=topology, sizing_plan=plan)
    notes = autofix_sizing_plan(topology, plan, requirements or {}) if autofix else []
    errors = sizing_plan_errors(topology or {}, plan or {}, requirements or {})
    warnings = rapid_phase_load_warnings(plan or {})
    return GateReport("sizing_plan", _findings(errors, "sizing_plan", ctx), warnings, notes)


def preflight_sizing_result(topology: dict, plan: dict, sizing: dict, requirements: dict) -> GateReport:
    ctx = RuleContext(requirements=requirements or {}, topology=topology, sizing_plan=plan, sizing=sizing)
    errors = sizing_result_errors(topology or {}, plan or {}, sizing or {}, requirements or {})
    errors.extend(
        f"{item.get('component_id')} ({item.get('comp_type')}): no catalog part fits -> "
        f"{item.get('shortfalls')}"
        for item in (sizing or {}).get("components", []) or []
        if not item.get("ok")
    )
    report = GateReport("sizing_result", _findings(errors, "sizing_result", ctx))
    for finding in report.findings:
        if "no catalog part fits" in finding.error:
            finding.repair = (
                "This is a catalog envelope limit, not a wiring error. Either lower the demand on that "
                "component (reduce the speed target, split the motion into rapid and working segments, "
                "or feed the rapid approach through a prefill valve), or record a blocking catalog_gap "
                "naming the part class and rating required. Do not shrink the machine to fit the catalog."
            )
    return report


# =========================================================================== #
# simulation                                                                  #
# =========================================================================== #
def autofix_simulation_plan(topology: dict, sizing_plan: dict, plan: dict,
                            requirements: dict) -> list[str]:
    notes: list[str] = []
    phases = plan.get("phases", []) or []
    if not phases:
        return notes
    by_id = {c.get("id"): c for c in topology.get("components", []) or []}

    def actuators(phase: dict) -> list[str]:
        return [x for x in (phase.get("actuator_ids") or [phase.get("actuator_id")]) if x]

    # A8 -- rename a phase onto its sizing case, but only when exactly one phase
    # of that actuator could possibly be meant.  Any ambiguity is reported.
    for case in sizing_plan.get("operating_cases", []) or []:
        token = slug(case.get("phase_id") or case.get("id"))
        if not token:
            continue
        candidates = [p for p in phases if case.get("actuator_id") in actuators(p)]
        if any(token in slug(p.get("name")) or slug(p.get("name")) in token for p in candidates):
            continue
        direction = str(case.get("direction") or "extend")
        side = "rod" if direction == "retract" else "cap"
        if direction in {"hold", "float"}:
            same = [p for p in candidates if p.get("is_hold")]
        else:
            same = [p for p in candidates if p.get("driving_side") == side and not p.get("is_hold")]
        unmatched = [
            p for p in same
            if not any(
                slug(p.get("name")) in slug(c.get("phase_id") or c.get("id"))
                or slug(c.get("phase_id") or c.get("id")) in slug(p.get("name"))
                for c in sizing_plan.get("operating_cases", []) or []
            )
        ]
        if len(unmatched) == 1:
            old = unmatched[0].get("name")
            unmatched[0]["name"] = case.get("phase_id") or case.get("id")
            notes.append(f"Auto-repair: renamed simulation phase '{old}' to "
                         f"'{unmatched[0]['name']}' so it joins its sizing case.")

    # Hold phases have a fixed convention; enforce it rather than rejecting it.
    for phase in phases:
        if phase.get("is_hold") and float(phase.get("stroke_mm") or 0.0) != 0.0:
            phase["stroke_mm"] = 0.0
            notes.append(f"Auto-repair: set stroke_mm=0 on hold phase '{phase.get('name')}'.")
        # An actuator that moves in a phase is not also being held in it. The
        # contradiction has exactly one resolution: the mover wins.
        held = phase.get("held_actuator_ids") or []
        overlap = [x for x in held if x in actuators(phase)]
        if overlap:
            phase["held_actuator_ids"] = [x for x in held if x not in overlap]
            notes.append(
                f"Auto-repair: phase '{phase.get('name')}' listed {overlap} as both moving and "
                f"held; kept them as moving."
            )

    # A phase for a declared motion that has no phase at all, where the sizing
    # case already carries the right token, is a rename the framer missed.
    for case in sizing_plan.get("operating_cases", []) or []:
        token = slug(case.get("phase_id") or case.get("id"))
        if not token or any(slug(p.get("name")) == token for p in phases):
            continue
        candidates = [p for p in phases if case.get("actuator_id") in actuators(p)]
        if len(candidates) == 1 and not any(
            slug(candidates[0].get("name")) == slug(c.get("phase_id") or c.get("id"))
            for c in sizing_plan.get("operating_cases", []) or []
        ):
            old = candidates[0].get("name")
            candidates[0]["name"] = case.get("phase_id") or case.get("id")
            notes.append(f"Auto-repair: renamed the only phase of '{case.get('actuator_id')}' from "
                         f"'{old}' to '{candidates[0]['name']}' to match its sizing case.")

    # Phases emitted out of the declared order fail the sequence check even when
    # every phase is right.  The declared order is a requirement, so restating it
    # is bookkeeping -- but only if the reordering actually satisfies the check,
    # so it is applied, verified, and reverted if it did not help.
    sequence = ((requirements or {}).get("operational_logic") or {}).get("sequence") or []
    if sequence and len(phases) > 1:
        from hydraulic_engine.control import verify_control_logic

        def order_ok(candidate: list[dict]) -> bool:
            result = verify_control_logic(topology, {**plan, "phases": candidate}, requirements)
            return not any(
                c.get("check") == "declared_sequence_order" and c.get("status") == "fail"
                for c in result.get("checks", []) or []
            )

        if not order_ok(phases):
            function_of = {
                cid: item.get("function_id") for cid, item in by_id.items()
                if item.get("comp_type") in ACTUATOR_TYPES
            }
            remaining = list(phases)
            ordered: list[dict] = []
            for step in sorted(sequence, key=lambda s: s.get("order", 0)):
                wanted = set(step.get("function_ids") or [])
                # One phase per step: a function that appears in two steps -- a
                # clamp that engages and later releases -- must not have both of
                # its phases pulled forward onto the first step.
                for phase in list(remaining):
                    functions = {function_of.get(a) for a in actuators(phase)} - {None}
                    if wanted and wanted <= functions:
                        ordered.append(phase)
                        remaining.remove(phase)
                        break
            candidate = ordered + remaining
            if len(candidate) == len(phases) and order_ok(candidate):
                plan["phases"] = candidate
                phases = candidate
                notes.append(
                    "Auto-repair: reordered the simulation phases to follow the declared operating "
                    f"sequence ({[p.get('name') for p in candidate]})."
                )

    # A7 -- held_actuator_ids restates a declared sequence precondition; the
    # contract check already derives the expected set, so writing it back is
    # bookkeeping, not design.
    actuator_function = {
        cid: item.get("function_id") for cid, item in by_id.items()
        if item.get("comp_type") in ACTUATOR_TYPES
    }
    actuators_by_function: dict[str, set[str]] = defaultdict(set)
    for cid, fid in actuator_function.items():
        if fid:
            actuators_by_function[fid].add(cid)
    function_ids = {fn.get("id") for fn in (requirements or {}).get("functions", []) or [] if fn.get("id")}
    for step in ((requirements or {}).get("operational_logic") or {}).get("sequence", []) or []:
        precondition = slug(step.get("precondition"))
        if not precondition:
            continue
        held_functions = {fid for fid in function_ids if fid and slug(fid) in precondition}
        if not held_functions:
            continue
        expected = set().union(*(actuators_by_function[fid] for fid in held_functions)) - set()
        if not expected:
            continue
        active_functions = set(step.get("function_ids", []) or [])
        for phase in phases:
            moving = set(actuators(phase))
            if not (active_functions & {actuator_function.get(cid) for cid in moving}):
                continue
            held = set(phase.get("held_actuator_ids", []) or [])
            addition = (expected - moving) - held
            if addition:
                phase["held_actuator_ids"] = sorted(held | addition)
                notes.append(
                    f"Auto-repair: phase '{phase.get('name')}' now declares held_actuator_ids="
                    f"{phase['held_actuator_ids']}, restating sequence step {step.get('order')}."
                )
    return notes


def _declared_scenarios(topology: dict, requirements: dict) -> set[str]:
    """Scenarios the requirements themselves justify, so declaring them is not a claim."""
    scenarios: set[str] = set()
    categories = {s.get("category") for s in (requirements or {}).get("safety_requirements", []) or []}
    functions = (requirements or {}).get("functions", []) or []
    holdings = [fn.get("holding") or {} for fn in functions]
    if "power_loss_hold" in categories or "uncommanded_motion" in categories or any(
        h.get("hold_on_power_loss") or h.get("must_hold_position") for h in holdings
    ):
        scenarios.add("power_loss_hold")
    if "hose_burst" in categories or any(h.get("retain_on_hose_burst") for h in holdings):
        scenarios.add("runaway_on_hose_burst")
    if any(fn.get("speed_load_independent") for fn in functions):
        scenarios.add("load_independent_speed")
    if "emergency_manual_operation" in categories or "emergency_manual" in categories:
        scenarios.add("emergency_manual")
    # A stated cycle rate is a duty-cycle requirement: it is what decides whether
    # the circuit can shed the heat it makes at that repetition rate.
    if any(fn.get("cycle_time") or fn.get("duty_cycle") for fn in functions) or any(
        str((c.get("binding") or {}).get("quantity_kind") or "") == "cycle_time"
        for c in (requirements or {}).get("acceptance_criteria", []) or []
    ):
        scenarios.add("duty_cycle")
    if "emergency_stop" in categories:
        scenarios.add("emergency_stop")
    types = {c.get("comp_type") for c in (topology or {}).get("components", []) or []}
    drivers = {d.get("capability") for d in (requirements or {}).get("derived_design_drivers", []) or []}
    # Two actuators is not a synchronisation requirement.  A clamp-and-drill
    # station has two and needs them SEQUENCED, not levelled; declaring the
    # scenario there demands closed-loop position hardware no requirement asked
    # for.  The requirement has to actually say so -- a synchronisation driver,
    # or a criterion measuring drift between the axes.
    # A drift criterion on its own is not a synchronisation requirement: a
    # single-axis lift with a no-creep hold measures drift too.  It takes a
    # synchronisation driver, or a drift criterion AND more than one actuator to
    # keep level.
    actuator_count = len([
        c for c in (topology or {}).get("components", []) or []
        if c.get("comp_type") in ACTUATOR_TYPES
    ])
    measures_drift = any(
        str((c.get("binding") or {}).get("quantity_kind") or "") == "drift"
        for c in (requirements or {}).get("acceptance_criteria", []) or []
    )
    synchronised = "synchronization" in drivers or (measures_drift and actuator_count > 1)
    if synchronised:
        scenarios.add("synchronization")
    if "accumulator" in types:
        scenarios.add("accumulator_peak_flow")
    # Only when the requirement asks for controlled decompression. Deriving it
    # from the presence of the component made a lift table, whose planner had
    # added a decompression valve nothing needed, fail a shock-load analysis its
    # requirements never mentioned.
    if "controlled_decompression" in drivers:
        scenarios.add("decompression_transient")
    # `leakage_transient` asks whether the load stays held on STORED energy alone.
    # Only declare it when the requirement actually says so: the function must
    # hold through a loss of power, and the duration must have been STATED rather
    # than assumed as a verification window.  Deriving it from any long hold made
    # every ordinary clamp -- which holds with the pump running -- fail a proof
    # its requirements never asked for.
    power_loss_required = "power_loss_hold" in categories
    for fn in functions:
        holding = fn.get("holding") or {}
        duration = holding.get("hold_duration") or {}
        stated = str(duration.get("source") or "explicit") != "assumed"
        value = quantity_value(duration, "s")
        if (holding.get("hold_on_power_loss") or power_loss_required) and stated and value:
            scenarios.add("leakage_transient")
            break
    return scenarios


# Proofs a design can only volunteer against itself: each asserts the machine
# does something beyond its requirements, and failing one blocks a design that
# meets everything actually asked of it.
VOLUNTEERED_SCENARIOS = {
    "leakage_transient", "decompression_transient", "synchronization",
    "load_independent_speed", "emergency_manual", "emergency_stop",
}


def autofix_scenarios(topology: dict, plan: dict, requirements: dict,
                      benchmark_id: int | None = None) -> list[str]:
    """Make the scenario list follow the requirements, in both directions.

    Adding is the obvious half: a scenario the requirements state outright is not
    a design claim, and omitting it just means the proof never runs.

    Removing matters too.  The framer can volunteer a scenario -- benchmark 1's
    clamp offered to prove it holds for 60 s on stored energy alone -- and then
    the design is rejected for failing a proof nothing asked for.  A scenario the
    benchmark profile requires is never pruned.
    """
    notes: list[str] = []
    declared = set(plan.get("scenarios", []) or [])
    expected = _declared_scenarios(topology, requirements)

    required_modes: set[str] = set()
    if benchmark_id is not None:
        from hydraulic_engine.benchmarks import PROFILES, SCENARIO_MODE_ALIASES

        profile = PROFILES.get(int(benchmark_id)) or {}
        modes = set(profile.get("modes") or [])
        required_modes = {
            scenario for scenario, mode in SCENARIO_MODE_ALIASES.items() if mode in modes
        } | modes

    missing = sorted(expected - declared)
    volunteered = sorted(
        (declared - expected) & VOLUNTEERED_SCENARIOS - required_modes
    )
    if missing:
        notes.append(f"Auto-repair: declared scenario(s) {missing}, which the requirements already state.")
    if volunteered:
        notes.append(
            f"Auto-repair: withdrew volunteered scenario(s) {volunteered}. Nothing in the "
            f"requirements asks for that behaviour, and failing a proof the machine was never "
            f"asked to satisfy would block a compliant design."
        )
    if missing or volunteered:
        plan["scenarios"] = sorted((declared | set(missing)) - set(volunteered))
    return notes


def preflight_simulation_plan(topology: dict, sizing_plan: dict, plan: dict, requirements: dict,
                              *, autofix: bool = True) -> GateReport:
    ctx = RuleContext(requirements=requirements or {}, topology=topology,
                      sizing_plan=sizing_plan, simulation_plan=plan)
    notes: list[str] = []
    if autofix:
        notes.extend(autofix_simulation_plan(topology or {}, sizing_plan or {}, plan or {}, requirements or {}))
        notes.extend(autofix_scenarios(topology or {}, plan or {}, requirements or {},
                                       (plan or {}).get("benchmark_problem_id")))
    errors = simulation_plan_contract_check(topology or {}, sizing_plan or {}, plan or {}, requirements or {})
    return GateReport("simulation_plan", _findings(errors, "simulation_plan", ctx), [], notes)


def preflight_simulation_result(plan: dict, simulation: dict, requirements: dict | None = None) -> GateReport:
    ctx = RuleContext(requirements=requirements or {}, simulation_plan=plan)
    errors = simulation_result_contract_check(plan or {}, simulation or {})
    return GateReport("simulation_result", _findings(errors, "simulation_result", ctx))


# Types that can silently short a work line to tank.  A relief valve is
# deliberately absent: when the actuator cannot move, the pump flow goes over the
# relief by definition, so blaming the relief reports the symptom and hides the
# cause.
BYPASS_PRONE_TYPES = {
    "decompression_valve", "unloading_valve", "flow_control_valve",
    "pressure_reducing_valve", "logic_valve", "check_valve",
}
BLOCKING_PRONE_TYPES = {"counterbalance_valve", "pilot_check_valve", "hose_rupture_valve"}


def phase_repairs(simulation: dict, topology: dict) -> list[str]:
    """Explain a phase that did not solve, from the flows the solver produced.

    "phase 'lift' is infeasible" is not actionable.  The branch flows say why:
    when the pump delivers its flow and the actuator receives almost none of it,
    some branch is carrying the difference to tank, and naming that branch turns
    the failure into a wiring instruction.  Observed live: a decompression valve
    wired from the work line straight to tank swallowed the entire pump flow and
    the lift never moved.
    """
    components = (topology or {}).get("components", []) or []
    types = {c.get("id"): c.get("comp_type") for c in components}
    tanks = {c.get("id") for c in components if c.get("comp_type") == "tank"}
    # A component can only be shorting a work line to tank if it is actually
    # connected to one.  Without this, an ordinary meter-out throttle on the
    # return path -- which is passing flow because that is its job -- gets blamed.
    to_tank = {
        near for conn in (topology or {}).get("connections", []) or []
        if conn.get("line") not in {"signal", "mechanical"}
        for near, far in ((conn.get("from_component"), conn.get("to_component")),
                          (conn.get("to_component"), conn.get("from_component")))
        if far in tanks
    }
    out: list[str] = []
    for phase in (simulation or {}).get("phases", []) or []:
        status = phase.get("status")
        if status in {"converged", None}:
            continue
        name = phase.get("name")
        into_cylinder = abs(float(phase.get("flow_into_cyl_lpm") or 0.0))
        flows = {k: abs(float(v or 0.0)) for k, v in (phase.get("branch_flows_lpm") or {}).items()}
        # A holding valve that passes nothing while the actuator is stuck is
        # blocking the motion: its pilot never opened it, or it sits on a line
        # whose flow it was never meant to see.  Check this first -- it is a
        # stronger signal than any flow that happens to be going somewhere.
        blocked = [
            branch for branch, value in flows.items()
            if types.get(str(branch).split(":")[0]) in BLOCKING_PRONE_TYPES and value < 1e-3
        ]
        if blocked and into_cylinder < 1e-3:
            component = str(blocked[0]).split(":")[0]
            out.append(
                f"Phase '{name}' cannot move: '{component}' ({types.get(component)}) is passing no "
                f"flow while the actuator receives none, so it is blocking this direction. Its pilot "
                f"X must come from the OPPOSITE work line of the same directional valve, so that "
                f"commanding this direction opens it. If the load in this phase is resistive rather "
                f"than overrunning, the holding valve does not belong on this line at all."
            )
        # Something is carrying the pump delivery to tank around the actuator.
        candidates = {
            branch: value for branch, value in flows.items()
            if value > max(into_cylinder * 5.0, 0.5)
            and types.get(str(branch).split(":")[0]) in BYPASS_PRONE_TYPES
            and str(branch).split(":")[0] in to_tank
        }
        if candidates and into_cylinder < 1e-3:
            branch, value = max(candidates.items(), key=lambda kv: kv[1])
            component = str(branch).split(":")[0]
            out.append(
                f"Phase '{name}' cannot move the actuator: '{component}' "
                f"({types.get(component)}) is carrying {value:.3g} L/min to tank while the cylinder "
                f"receives {into_cylinder:.3g} L/min. It is wired as a permanently open bypass "
                f"around the actuator. Either remove it -- if no requirement demands it -- or take "
                f"its inlet from the pump pressure line rather than from the work line."
            )
        # Two directional valves in series on one axis short the supply straight
        # back to tank: the oil goes P->A through the first and B->T through the
        # second without ever reaching the cylinder.
        directional = [
            branch for branch, value in flows.items()
            if types.get(str(branch).split(":")[0]) in DIRECTIONAL_TYPES
            and ":" in str(branch) and str(branch).split(":")[1].endswith("-T")
            and value > max(into_cylinder * 5.0, 0.5)
        ]
        if directional and into_cylinder < 1e-2:
            valves = sorted({str(b).split(":")[0] for b in flows
                             if types.get(str(b).split(":")[0]) in DIRECTIONAL_TYPES})
            returning = str(directional[0]).split(":")[0]
            out.append(
                f"Phase '{name}' short-circuits to tank: '{returning}' is returning "
                f"{max(flows[b] for b in directional):.3g} L/min to tank while the cylinder receives "
                f"{into_cylinder:.3g} L/min."
                + (f" This axis has {len(valves)} directional valves ({', '.join(valves)}) in series, "
                   f"so the supply reaches the second valve's tank port without passing through the "
                   f"actuator. Give the function ONE directional element: a proportional valve "
                   f"REPLACES the DCV, it does not sit in front of it."
                   if len(valves) > 1 else
                   " Check that the work ports actually reach the actuator rather than looping back "
                   "through the same valve.")
            )
        ratio = phase.get("speed_ratio_vs_target")
        if status == "infeasible" and isinstance(ratio, (int, float)) and 0 < ratio < 0.5:
            out.append(
                f"Phase '{name}' reached only {ratio:.0%} of its target speed. Either the pump is "
                f"too small for that speed (raise the flow, or lower the speed target if the "
                f"requirement allows), or a valve on that line is throttling it -- check the "
                f"flow ratings of the components on the driving side."
            )
        elif status == "runaway":
            out.append(
                f"Phase '{name}' runs away: the load is overrunning and there is no holding valve "
                f"on the side the oil leaves from. Mount a counterbalance valve with its C port on "
                f"that cylinder port and its pilot X on the opposite work line."
            )
        elif status == "cavitating":
            out.append(
                f"Phase '{name}' cavitates: a node fell below tank pressure. The return path is too "
                f"restrictive, or the actuator is being pulled faster than oil can fill behind it. "
                f"Enlarge the return line, or meter this motion out rather than in."
            )
        elif status == "stalled":
            out.append(
                f"Phase '{name}' stalls: the available force does not overcome the load. Lower "
                f"system_design_pressure_bar so a larger bore is selected, or reduce the load case."
            )
    return list(dict.fromkeys(out))


def scenario_repairs(simulation: dict, requirements: dict) -> list[str]:
    """Turn failed safety scenarios into design advice.

    A scenario failure is the most useful signal the solver produces and the
    least actionable as reported: "power_loss_hold: fail" says nothing about
    what to change.
    """
    ctx = RuleContext(requirements=requirements or {})
    out: list[str] = []
    for check in (simulation or {}).get("safety_checks", []) or []:
        if check.get("status") != "fail":
            continue
        scenario = check.get("scenario")
        if scenario == "power_loss_hold":
            for actuator in check.get("actuators", []) or []:
                if actuator.get("status") != "fail":
                    continue
                drift, limit = actuator.get("predicted_drift_mm"), actuator.get("limit_mm")
                if drift is not None and limit is not None:
                    out.append(
                        f"Power-loss drift on '{actuator.get('actuator')}' is {drift:.3g} mm against a "
                        f"{limit:.3g} mm limit. Drift is leak volume divided by piston area. The fix "
                        f"is almost always the holding valve class: a counterbalance cartridge has a "
                        f"leaking seat and holds only approximately, so add a pilot_check_valve on "
                        f"the load-carrying port to hold the position (keep the counterbalance if "
                        f"the load also has to be lowered under control -- they do different jobs). "
                        f"Failing that, increase the piston area by lowering "
                        f"system_design_pressure_bar so a larger bore is selected."
                    )
                else:
                    out.append(
                        f"'{actuator.get('actuator')}' has no actuator-mounted holding valve: "
                        f"{actuator.get('detail')}. Mount a counterbalance_valve or pilot_check_valve "
                        f"with its C port directly on the load-carrying cylinder port."
                    )
        elif scenario == "hose_burst":
            unprotected = [a.get("actuator") for a in check.get("actuators", []) or []
                           if not a.get("protected")]
            out.append(
                f"Hose-burst retention fails for {unprotected}. The holding valve must sit between the "
                f"cylinder and the break, i.e. its C port on the load-carrying side of each of those "
                f"cylinders, so a supply-line failure cannot release the load."
            )
        elif scenario == "synchronization":
            out.append(
                "Synchronisation cannot be proven. Passive flow division only yields a bounded error; "
                "for a tight tolerance add a position_sensor per axis, a controller, and proportional "
                "or servo valves, and set control_strategy='closed_loop_position' on the phase."
            )
        elif scenario == "accumulator_peak_flow":
            out.append(
                f"The accumulator cannot sustain the peak flow: {check.get('detail')}. Raise the "
                f"nominal volume, widen the pressure window (lower min_operating_pressure_bar or raise "
                f"max_operating_pressure_bar), or lower the precharge."
            )
        elif scenario == "stall_pressure_containment":
            out.append(
                "The stall phase exceeded the pressure ceiling. Lower system_design_pressure_bar so the "
                "relief setting plus its own flow override stays inside the limit, or select a larger "
                "relief valve whose override at full pump flow is smaller."
            )
        else:
            out.append(f"Scenario '{scenario}' failed: {check.get('detail')}")
    return list(dict.fromkeys(out))
