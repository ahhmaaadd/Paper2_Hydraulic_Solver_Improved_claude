"""Deterministic contracts between the LLM planning stages and the physics engine.

Prompts improve generation quality, but these checks are the authority for whether
the pipeline may advance.  The functions deliberately accept plain dictionaries so
they are cheap to unit-test and can also be used by the chat revision workflow.
"""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

from hydraulic_engine.capabilities import CAPABILITY_COMPONENTS, required_capabilities
from hydraulic_engine.network import SERIES_PASS_THROUGH, UnionFind
from hydraulic_engine.units import quantity_value, slug


ACTUATOR_TYPES = {"cylinder"}
DIRECTIONAL_TYPES = {"dcv", "proportional_dcv", "servo_valve"}
# Elements whose T port is a discharge to tank rather than a way through to the
# next component.  Wiring one of them in series inside a work line blocks it.
DUMP_TO_TANK_TYPES = {"relief_valve", "unloading_valve", "decompression_valve"}
HOLDING_TYPES = {"counterbalance_valve", "pilot_check_valve", "hose_rupture_valve"}
HYDRAULIC_LINES = {"pressure", "return", "work", "pilot", "suction", "drain", "unspecified"}

# Constants promoted out of the netlist structural check so the design-rule
# cards can render them instead of restating them in prose that drifts.
REQUIRED_SYSTEM_TYPES = ("pump", "tank", "relief_valve")
FULLY_CONNECTED_TYPES = ("relief_valve", "pump", "dcv", "proportional_dcv")
OPTIONAL_CONTROL_PORTS = {
    "SOL_A", "SOL_B", "CMD", "OUT", "OUT1", "OUT2", "IN1", "IN2", "MECH",
}
SENSOR_TYPES = {"pressure_switch", "pressure_sensor", "position_sensor", "limit_switch"}
CONTROLLER_TYPES = {"controller", "safety_controller"}
# Imported lazily-ish: `hydraulic_engine.network` owns the canonical port map and
# therefore the canonical type list, and it does not import this module back.
from hydraulic_engine.network import CANONICAL_PORTS as _CANONICAL_PORTS  # noqa: E402

CANONICAL_COMPONENT_TYPES = frozenset(_CANONICAL_PORTS)
# Hardware the netlist builder may add on its own initiative when a repair
# genuinely requires it.
#
# The line is architecture versus wiring.  How many actuators the machine has,
# how many pumps feed them and where the oil is stored are the component
# planner's decisions and change what is being built.  Everything else -- a
# throttle to cap a descent speed, a check valve, a pilot line, the sensor that
# closes an interlock -- is how the planned machine is plumbed, which is exactly
# the builder's job.
ARCHITECTURE_TYPES = {"cylinder", "pump", "tank"}
AMENDABLE_TYPES = (
    {t for t in CANONICAL_COMPONENT_TYPES if t not in ARCHITECTURE_TYPES}
    | SENSOR_TYPES
    | set().union(*CAPABILITY_COMPONENTS.values())
) - ARCHITECTURE_TYPES


def _functions(requirements: dict) -> list[dict]:
    return [fn for fn in requirements.get("functions", []) or [] if fn.get("id")]


def _is_motion_function(fn: dict) -> bool:
    return bool(
        fn.get("motion_phases")
        or fn.get("total_travel")
        or fn.get("peak_force")
        or fn.get("holding_force")
        or fn.get("actuator_type") in {"linear", "rotary"}
    )


def _needs_holding(fn: dict, requirements: dict) -> bool:
    hold = fn.get("holding") or {}
    if any(
        hold.get(key)
        for key in ("must_hold_position", "no_creep", "hold_on_power_loss", "retain_on_hose_burst")
    ):
        return True
    fid = fn.get("id")
    return any(
        item.get("category") in {"power_loss_hold", "hose_burst", "uncommanded_motion"}
        and (not item.get("related_function_ids") or fid in item.get("related_function_ids", []))
        for item in requirements.get("safety_requirements", []) or []
    )


def needs_holding(fn: dict, requirements: dict) -> bool:
    """Public form of the holding predicate.

    The design-rule cards must tell the planner exactly which functions need a
    holding valve.  Calling the same predicate the gate calls is the only way
    to guarantee the advice and the check cannot disagree.
    """
    return _needs_holding(fn, requirements)


def motion_functions(requirements: dict) -> list[dict]:
    """Functions the gates treat as requiring an actuator and a directional valve."""
    return [fn for fn in _functions(requirements) if _is_motion_function(fn)]


def interlock_functions(requirements: dict) -> set[str]:
    """Function ids governed by a declared interlock.

    An interlock arrives in two shapes and both are legitimate.  The schema
    types the field as ``List[str]``, which is what the extractor produces, and
    `requirements_lint` promotes sequence preconditions into richer dicts that
    carry `related_function_ids`.  Reading one shape and assuming the other
    crashed a whole run outright -- the shapes vary by model, so a change of
    deployment was enough to expose it.

    A plain string still names the functions it governs, in prose; matching the
    declared function ids against its text recovers them.
    """
    logic = (requirements or {}).get("operational_logic") or {}
    declared = {fn["id"] for fn in _functions(requirements)}
    governed: set[str] = set()
    for item in logic.get("interlocks", []) or []:
        if isinstance(item, dict):
            related = item.get("related_function_ids") or []
            if related:
                governed.update(str(x) for x in related)
                continue
            text = " ".join(str(item.get(k) or "") for k in ("description", "id", "statement"))
        else:
            text = str(item)
        haystack = slug(text)
        governed.update(fid for fid in declared if fid and slug(fid) in haystack)
    return governed


def component_plan_check(plan: dict, requirements: dict) -> tuple[list[str], list[str]]:
    """Check that the component plan covers every declared hydraulic function."""
    errors: list[str] = []
    warnings: list[str] = []
    components = plan.get("components", []) or []
    ids = [item.get("id") for item in components]
    duplicates = sorted({cid for cid in ids if cid and ids.count(cid) > 1})
    if duplicates:
        errors.append(f"Component plan has duplicate ids: {duplicates}.")

    system_types = {item.get("comp_type") for item in components}
    for required in ("pump", "tank", "relief_valve"):
        if required not in system_types:
            errors.append(f"Component plan is missing the shared '{required}'.")

    ledger_functions = {
        entry.get("function_id")
        for entry in plan.get("design_ledger", []) or []
        if entry.get("function_id") not in {None, "system"}
    }
    for fn in _functions(requirements):
        if not _is_motion_function(fn):
            continue
        fid = fn["id"]
        scoped = [item for item in components if item.get("function_id") == fid]
        scoped_types = {item.get("comp_type") for item in scoped}
        actuator_type = fn.get("actuator_type")
        if actuator_type == "rotary":
            gaps = [
                gap for gap in plan.get("catalog_gaps", []) or []
                if fid in gap.get("related_function_ids", []) and gap.get("blocking")
            ]
            if not gaps:
                errors.append(
                    f"Function '{fid}' is rotary but the catalog has no hydraulic-motor type; "
                    "record a blocking catalog gap instead of omitting the actuator."
                )
        elif not (scoped_types & ACTUATOR_TYPES):
            errors.append(f"Function '{fid}' has no function-scoped actuator in the component plan.")
        if not (scoped_types & DIRECTIONAL_TYPES):
            errors.append(f"Function '{fid}' has no function-scoped directional-control element.")
        # More than one directional element on a function's path puts them in
        # series: the supply runs P->A through the first and B->T through the
        # second and the actuator never sees it.  A system-scoped proportional or
        # servo valve sits on every function's path, so it counts here too.  This
        # was the single most common cause of an unsolvable phase.
        on_path = [
            item for item in components
            if item.get("comp_type") in DIRECTIONAL_TYPES
            and item.get("function_id") in {fid, "system"}
        ]
        if len(on_path) > 1:
            errors.append(
                f"Function '{fid}' has {len(on_path)} directional-control elements on its path "
                f"({sorted(str(item.get('id')) for item in on_path)}); exactly one is allowed."
            )
        if _needs_holding(fn, requirements) and not (scoped_types & HOLDING_TYPES):
            errors.append(
                f"Function '{fid}' requires positive load/position holding but has no "
                "function-scoped actuator-side holding valve."
            )
        if fid not in ledger_functions:
            errors.append(f"Function '{fid}' is missing from the component-plan design ledger.")

    interlocks = (requirements.get("operational_logic") or {}).get("interlocks", []) or []
    if interlocks:
        if not (system_types & {"controller", "safety_controller"}):
            errors.append("Declared interlocks have no controller/safety-controller in the component plan.")
        if not (
            system_types
            & {"pressure_switch", "pressure_sensor", "position_sensor", "limit_switch"}
        ):
            errors.append("Declared interlocks have no feedback sensor in the component plan.")

    # The capability set the SIMULATION stage will demand is derived from more
    # than `derived_design_drivers`: a function flag such as
    # `speed_load_independent`, a `special_modes` entry, an interlock list or a
    # cleanliness class each imply one too.  Deriving it differently here meant a
    # capability could be enforced at simulation while the planner was never told
    # about it -- observed live on benchmark 1, which failed
    # `pressure_compensation_load_independence` at the last gate having never
    # been asked for it.  Both stages now read the same function.
    declared = {
        driver.get("capability"): driver
        for driver in requirements.get("derived_design_drivers", []) or []
        if driver.get("capability")
    }
    for capability in sorted(required_capabilities(requirements)):
        driver = declared.get(capability, {"capability": capability, "related_function_ids": []})
        if capability in {"load_holding", "safety_interlock"}:
            continue
        expected = CAPABILITY_COMPONENTS.get(capability, set())
        if not expected:
            warnings.append(f"No deterministic component mapping exists for capability '{capability}'.")
            continue
        related = set(driver.get("related_function_ids", []) or [])
        present = {
            item.get("comp_type")
            for item in components
            if not related or item.get("function_id") in related or item.get("function_id") == "system"
        }
        if not (present & expected):
            errors.append(
                f"Derived capability '{capability}' is not realized for "
                f"{sorted(related) or ['system']}; expected one of {sorted(expected)}."
            )

    if not plan.get("connection_intent"):
        errors.append("Component plan has no connection intent.")
    else:
        errors.extend(_connection_intent_errors(plan))
    if plan.get("open_issues"):
        warnings.extend(f"Planner open issue: {item}" for item in plan.get("open_issues", []))
    return errors, warnings


def _parse_hint(hint: Any) -> tuple[str | None, str | None]:
    """Split a 'component.PORT' hint into its parts."""
    text = str(hint or "").strip()
    if "." not in text:
        return (text or None, None)
    component, _, port = text.partition(".")
    return (component.strip() or None, port.strip() or None)


def _connection_intent_errors(plan: dict) -> list[str]:
    """Catch hydraulically inverted intent before it becomes a netlist.

    A load-holding cartridge has a fixed orientation: free flow enters at V from
    the directional valve, the controlled port C bolts to the cylinder, and the
    pilot X is taken from the opposite work line.  An intent that reverses V and
    C cannot be wired correctly, and a builder asked to honour it will either
    violate the structural rule or invent extra components to satisfy both.
    Rejecting it here costs one cheap planning round instead of exhausting the
    topology repair budget on an unfixable instruction.
    """
    errors: list[str] = []
    by_id = {item.get("id"): item for item in plan.get("components", []) or []}
    holding_ids = {
        cid for cid, item in by_id.items()
        if item.get("comp_type") in {"counterbalance_valve", "pilot_check_valve"}
    }
    actuator_ids = {
        cid for cid, item in by_id.items() if item.get("comp_type") in ACTUATOR_TYPES
    }
    directional_ids = {
        cid for cid, item in by_id.items() if item.get("comp_type") in DIRECTIONAL_TYPES
    }
    piloted: set[str] = set()
    described: set[str] = set()
    for intent in plan.get("connection_intent", []) or []:
        a_id, a_port = _parse_hint(intent.get("from_hint"))
        b_id, b_port = _parse_hint(intent.get("to_hint"))
        for near, near_port, far, far_port in (
            (a_id, a_port, b_id, b_port),
            (b_id, b_port, a_id, a_port),
        ):
            if near not in holding_ids:
                continue
            described.add(near)
            if near_port == "X":
                piloted.add(near)
            # C must face the actuator.
            if near_port == "C" and far in directional_ids:
                errors.append(
                    f"Connection intent points holding valve '{near}' port C at directional "
                    f"valve '{far}'. Port C must bolt to the actuator; port V faces the "
                    "directional valve."
                )
            # V must face the directional valve, never the actuator.
            if near_port == "V" and far in actuator_ids:
                errors.append(
                    f"Connection intent points holding valve '{near}' port V at actuator "
                    f"'{far}'. Port V faces the directional valve; port C bolts to the actuator."
                )
    # A partial intent list is legitimate: the planner records salient wiring and
    # the builder completes the rest.  But if the planner described a holding
    # valve's work ports and omitted its pilot, that omission is the instruction
    # the builder will follow, so it is an error.
    for holder in sorted(described - piloted):
        errors.append(
            f"Connection intent describes holding valve '{holder}' but gives it no pilot "
            "(port X) connection; take the pilot from the opposite work line."
        )
    return errors


def auto_repair_topology(design: dict, requirements: dict) -> tuple[dict, list[str]]:
    """Fix mechanical netlist defects that have exactly one correct answer.

    Some structural errors do not need judgement, only bookkeeping: a holding
    cartridge mounted the wrong way round, or one whose pilot was never landed.
    Sending those to an LLM costs a full repair round and frequently produces a
    worse netlist, because the repair prompt forbids removing whatever the
    builder invented to satisfy the contradiction.  Anything ambiguous is left
    untouched for the model to resolve.
    """
    notes: list[str] = []
    components = {item.get("id"): item for item in design.get("components", []) or []}
    connections = design.get("connections", []) or []

    def endpoints(conn: dict) -> tuple[tuple[str, str], tuple[str, str]]:
        return (
            (conn.get("from_component"), conn.get("from_port")),
            (conn.get("to_component"), conn.get("to_port")),
        )

    holding_ids = [
        cid for cid, item in components.items()
        if item.get("comp_type") in {"counterbalance_valve", "pilot_check_valve"}
    ]
    actuator_ids = {
        cid for cid, item in components.items() if item.get("comp_type") in ACTUATOR_TYPES
    }
    directional_ids = {
        cid for cid, item in components.items() if item.get("comp_type") in DIRECTIONAL_TYPES
    }

    # 1. Reversed V/C orientation: the cartridge is inline but back to front.
    for holder in holding_ids:
        c_faces_dcv = False
        v_faces_actuator = False
        for conn in connections:
            for (near, near_port), (far, _far_port) in (endpoints(conn), endpoints(conn)[::-1]):
                if near != holder:
                    continue
                if near_port == "C" and far in directional_ids:
                    c_faces_dcv = True
                if near_port == "V" and far in actuator_ids:
                    v_faces_actuator = True
        if c_faces_dcv and v_faces_actuator:
            for conn in connections:
                for side in ("from", "to"):
                    if conn.get(f"{side}_component") == holder and conn.get(f"{side}_port") in {"V", "C"}:
                        conn[f"{side}_port"] = "C" if conn[f"{side}_port"] == "V" else "V"
            notes.append(
                f"Auto-repair: swapped reversed V/C ports on holding valve '{holder}' so that "
                "C bolts to the actuator and V faces the directional valve."
            )

    # 2. Dangling pilot: the only correct source is the opposite work line.
    for holder in holding_ids:
        if any(
            (conn.get("from_component") == holder and conn.get("from_port") == "X")
            or (conn.get("to_component") == holder and conn.get("to_port") == "X")
            for conn in connections
        ):
            continue
        protected_actuator = None
        protected_port = None
        for conn in connections:
            for (near, near_port), (far, far_port) in (endpoints(conn), endpoints(conn)[::-1]):
                if near == holder and near_port == "C" and far in actuator_ids:
                    protected_actuator, protected_port = far, far_port
        if not protected_actuator:
            continue
        opposite_port = "B" if protected_port == "A" else "A"
        source = None
        for conn in connections:
            for (near, near_port), (far, far_port) in (endpoints(conn), endpoints(conn)[::-1]):
                if near == protected_actuator and near_port == opposite_port and far in directional_ids:
                    source = (far, far_port)
        if not source:
            continue
        connections.append({
            "from_component": holder, "from_port": "X",
            "to_component": source[0], "to_port": source[1],
            "line": "pilot",
            "rationale": "Auto-repair: pilot taken from the opposite work line.",
        })
        notes.append(
            f"Auto-repair: landed the pilot of holding valve '{holder}' on "
            f"{source[0]}.{source[1]}, the opposite work line of '{protected_actuator}'."
        )

    design["connections"] = connections
    return design, notes


def unplanned_components(design: dict, component_plan: dict | None) -> list[str]:
    """Components present in the netlist that the approved plan never authorised.

    `restore_planned_components` covers omissions; this covers the opposite
    direction.  An invented component is usually a symptom -- the builder adding
    hardware to satisfy two contradictory instructions -- and left unreported it
    becomes a permanent occupant of the design that the validator then demands
    be completed.
    """
    if not component_plan:
        return []
    planned = {item.get("id") for item in component_plan.get("components", []) or []}
    amended = {
        (item.get("component") or {}).get("id")
        for item in design.get("plan_amendments", []) or []
    }
    return sorted(
        str(item.get("id"))
        for item in design.get("components", []) or []
        if item.get("id") not in planned and item.get("id") not in amended
    )


def unplanned_component_errors(design: dict, component_plan: dict | None) -> list[str]:
    """The blocking form of `unplanned_components`.

    The error string used to be assembled in `graph.topology_validator_node`,
    which put it out of reach of the design-rule coverage test.  It lives here
    so that every blocking string this pipeline can emit is emitted from this
    module.
    """
    invented = unplanned_components(design, component_plan)
    if not invented:
        return []
    return [
        f"Components {invented} are not in the approved component plan. Remove them, declare them "
        "in plan_amendments with the reason they are required, or have the component plan revised."
    ]


def approve_plan_amendments(design: dict, component_plan: dict | None) -> tuple[list[str], list[str]]:
    """Merge builder-declared amendments the builder is allowed to make.

    The builder used to be told "ADD the missing component" by its repair
    prompt and then hard-rejected for doing so.  Declaring the addition makes
    the intent explicit and reviewable: plumbing and capability hardware is
    merged into the plan, architecture is escalated to the planner.
    """
    if not component_plan:
        return [], []
    amendments = design.get("plan_amendments", []) or []
    if not amendments:
        return [], []
    planned = component_plan.setdefault("components", [])
    known = {item.get("id") for item in planned}
    merged: list[str] = []
    refused: list[str] = []
    for amendment in amendments:
        component = amendment.get("component") or {}
        cid, ctype = component.get("id"), component.get("comp_type")
        if not cid or cid in known:
            continue
        if ctype in AMENDABLE_TYPES:
            planned.append(dict(component))
            known.add(cid)
            merged.append(
                f"Plan amendment accepted: '{cid}' ({ctype}) added by the netlist builder -- "
                f"{amendment.get('reason') or 'no reason given'}"
            )
        else:
            refused.append(
                f"The netlist builder asked to add '{cid}' ({ctype}), which is architecture, not "
                f"wiring. Reason given: {amendment.get('reason') or 'none'}. The component plan must "
                "be revised to include it, or the design must work without it."
            )
    return merged, refused


def _feeding_work_ports(cylinder_id: str, port: str, comps: list[dict], nets: Any,
                        directional_ids: set) -> set[tuple[str, str]]:
    """Which directional-valve work ports actually feed this cylinder port.

    The valve is rarely on the cylinder's own node -- a counterbalance or a
    metering valve normally sits between them -- so the walk passes through the
    two-port elements that belong on a work line and stops at the first
    directional valve it reaches.
    """
    from tools import PORTS_BY_TYPE

    seen = {nets.find((cylinder_id, port))}
    frontier = set(seen)
    while frontier:
        nxt = set()
        for comp in comps:
            if comp.get("comp_type") not in SERIES_PASS_THROUGH:
                continue
            cid = str(comp.get("id"))
            ends = {nets.find((cid, p))
                    for p in PORTS_BY_TYPE.get(comp.get("comp_type"), []) if p != "X"}
            if ends & frontier:
                nxt |= ends - seen
        seen |= nxt
        frontier = nxt
    return {
        (str(c.get("id")), p)
        for c in comps if c.get("id") in directional_ids
        for p in ("A", "B")
        if nets.find((str(c.get("id")), p)) in seen
    }


def netlist_structural_check(design: dict) -> tuple[list[str], list[str]]:
    """Pure-python netlist integrity check.

    Moved out of `graph.py` so that `gate_preflight` can run it without
    importing the graph, and so `design_rules` can render its constants.
    """
    from tools import ALLOWED_TYPES, PORTS_BY_TYPE

    errors: list[str] = []
    warnings: list[str] = []

    comps = design.get("components", []) or []
    conns = design.get("connections", []) or []
    ids = [c.get("id") for c in comps]
    type_by_id = {c.get("id"): c.get("comp_type") for c in comps}

    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        errors.append(f"Duplicate component ids: {dupes}")

    for c in comps:
        if c.get("comp_type") not in ALLOWED_TYPES:
            errors.append(
                f"Component '{c.get('id')}' has unknown type '{c.get('comp_type')}'. "
                f"Allowed: {ALLOWED_TYPES}"
            )

    types_present = {c.get("comp_type") for c in comps}
    for required in REQUIRED_SYSTEM_TYPES:
        if required not in types_present:
            errors.append(
                f"No '{required}' in the circuit; power pack / overpressure protection incomplete."
            )

    used = {c.get("id"): set() for c in comps}
    for k, conn in enumerate(conns):
        for side in ("from", "to"):
            cid = conn.get(f"{side}_component")
            port = conn.get(f"{side}_port")
            if cid not in type_by_id:
                errors.append(f"Connection {k}: references unknown component '{cid}'.")
                continue
            valid = PORTS_BY_TYPE.get(type_by_id[cid], [])
            if port not in valid:
                errors.append(
                    f"Connection {k}: '{cid}' ({type_by_id[cid]}) has no port '{port}'. "
                    f"Valid ports: {valid}"
                )
            else:
                used[cid].add(port)

    for c in comps:
        cid, ctype = c.get("id"), c.get("comp_type")
        valid = set(PORTS_BY_TYPE.get(ctype, []))
        missing = valid - used.get(cid, set())
        missing_hydraulic = missing - OPTIONAL_CONTROL_PORTS
        if ctype == "cylinder":
            for p in ("A", "B"):
                if p in missing:
                    errors.append(f"Cylinder '{cid}' port '{p}' is not connected.")
            missing -= {"A", "B"}
        elif ctype in FULLY_CONNECTED_TYPES and missing_hydraulic:
            errors.append(
                f"{ctype} '{cid}' has unconnected hydraulic port(s) "
                f"{sorted(missing_hydraulic)}; it is non-functional as wired."
            )
        elif missing_hydraulic:
            warnings.append(
                f"Component '{cid}' has unconnected hydraulic port(s): {sorted(missing_hydraulic)}."
            )

    # ------------------------------------------------------------------ #
    # A component whose own ports land on the same node is a short.
    #
    # Observed live three times: `dcv.B -> fcv.A` together with `fcv.P ->
    # dcv.B` put both ports of a flow-control valve on one node, and the same
    # shape put a counterbalance valve's V and C together.  The element then
    # controls nothing -- it is a stub hanging off a single node -- and the
    # solver cannot balance the flow it is asked to carry, so the phase comes
    # back `infeasible` with no hint that the wiring is the cause.  Two
    # hydraulic ports of one component must always be on opposite sides of it.
    # ------------------------------------------------------------------ #
    nets = UnionFind()
    for conn in conns:
        if (conn.get("line") or "work") in ("signal", "mechanical"):
            continue
        a, b = conn.get("from_component"), conn.get("to_component")
        if a in type_by_id and b in type_by_id:
            nets.union((a, conn.get("from_port")), (b, conn.get("to_port")))
    for c in comps:
        cid, ctype = c.get("id"), c.get("comp_type")
        if ctype in ("tank", "pump"):
            continue  # a tank legitimately ties its own returns together
        by_net: dict[Any, list[str]] = defaultdict(list)
        for port in sorted(used.get(cid, set()) - OPTIONAL_CONTROL_PORTS):
            by_net[nets.find((cid, port))].append(port)
        for shorted in by_net.values():
            if len(shorted) > 1:
                errors.append(
                    f"{ctype} '{cid}' has port(s) {shorted} wired to the same node, which shorts "
                    f"the component out; it controls nothing and the circuit cannot solve. Each "
                    f"hydraulic port must sit on a different side of it."
                )

    # ------------------------------------------------------------------ #
    # Cylinders that move together must be driven the same way.
    #
    # A two-cylinder platform lift was wired with one cylinder's cap side on
    # the valve's A port and the other's on B, so commanding "raise" extended
    # one and retracted the other.  Both branches then fought each other, one
    # cavitated, the other stalled, and the phase reported `infeasible` --
    # which reads as a solver problem rather than as the wiring mistake it is.
    # Cylinders sharing a function are one axis; their cap sides belong on the
    # same work line, split by a divider or per-cylinder holding valves.
    # ------------------------------------------------------------------ #
    by_function: dict[str, list[str]] = defaultdict(list)
    for c in comps:
        if c.get("comp_type") == "cylinder" and c.get("function_id"):
            by_function[str(c["function_id"])].append(str(c.get("id")))
    directional_ids = {c.get("id") for c in comps if c.get("comp_type") in DIRECTIONAL_TYPES}
    for function_id, cyl_ids in by_function.items():
        if len(cyl_ids) < 2:
            continue
        feeds = {cyl: _feeding_work_ports(cyl, "A", comps, nets, directional_ids)
                 for cyl in cyl_ids}
        shared_valves = {valve for ports in feeds.values() for valve, _ in ports}
        for valve in shared_valves:
            sides = {
                port for cyl in cyl_ids
                for v, port in feeds[cyl] if v == valve
            }
            driven = [cyl for cyl in cyl_ids if any(v == valve for v, _ in feeds[cyl])]
            if len(sides) > 1 and len(driven) > 1:
                errors.append(
                    f"Cylinders {sorted(driven)} share function '{function_id}' but their cap sides are "
                    f"fed from OPPOSITE work ports of '{valve}' ({sorted(sides)}), so one extends while "
                    f"the other retracts. Feed every cap side of one axis from the SAME work port, and "
                    f"divide the flow between them with a flow_divider_combiner or per-cylinder holding "
                    f"valves."
                )

    # ------------------------------------------------------------------ #
    # The oil must go THROUGH the actuator, not around it.
    #
    # Observed live on benchmark 3: the builder wired the work lines correctly
    # (`dcv.A -> fcv -> cyl.A`, `dcv.B -> fcv -> cyl.B`) and then wired them a
    # second time, reversed (`cyl.A -> dcv.B`, `cyl.B -> dcv.A`).  Every
    # declarative rule was satisfied -- both cylinder ports connected, one
    # directional valve, holding hardware where required -- and the semantic
    # reviewer called the circuit correct.  But P->A now reaches B->T without
    # crossing the piston, so the whole pump delivery returns to tank and the
    # cylinder receives nothing.  That was only discovered four minutes later,
    # by the solver, as an `infeasible` phase.
    #
    # The condition is purely structural: if one work port of a directional
    # valve can reach BOTH ports of the same cylinder, that cylinder is shorted
    # out of its own work lines.
    # ------------------------------------------------------------------ #
    for c in comps:
        if c.get("comp_type") != "cylinder":
            continue
        cyl = str(c.get("id"))
        feeds_a = _feeding_work_ports(cyl, "A", comps, nets, directional_ids)
        feeds_b = _feeding_work_ports(cyl, "B", comps, nets, directional_ids)
        both = sorted(feeds_a & feeds_b)
        if both:
            named = ", ".join(f"{valve}.{port}" for valve, port in both)
            errors.append(
                f"Cylinder '{cyl}' is short-circuited: work port(s) {named} reach BOTH its A and "
                f"its B port, so oil returns to tank without crossing the piston and the actuator "
                f"cannot move. Give each cylinder port exactly one path to one work port -- "
                f"A-side to one, B-side to the other -- and delete the duplicate or reversed "
                f"connections that join them."
            )

    # ------------------------------------------------------------------ #
    # A valve that dumps to tank must actually reach tank.
    #
    # Observed live on benchmark 6: a decompression valve was wired P->T IN
    # SERIES inside the only supply path (`dcv.A -> decomp.P`, `decomp.T ->
    # pipe -> cylinder`).  It is normally closed, so it blocked the whole line;
    # the supply sat on the relief and neither the raise nor the lower stroke
    # moved.  These elements are taps: the port named T is a discharge to tank,
    # never a way through to the next component.
    # ------------------------------------------------------------------ #
    tank_nets = {nets.find((str(c.get("id")), "T"))
                 for c in comps if c.get("comp_type") == "tank"}
    for c in comps:
        ctype = c.get("comp_type")
        if ctype not in DUMP_TO_TANK_TYPES:
            continue
        cid = str(c.get("id"))
        if "T" not in used.get(c.get("id"), set()):
            continue
        if nets.find((cid, "T")) not in tank_nets:
            errors.append(
                f"{ctype} '{cid}' has its T port on a work line rather than on the tank. It is a "
                f"tap, not a component oil passes through: wired in series it blocks the line it "
                f"sits in, because it is closed until something opens it. Connect '{cid}.T' to the "
                f"tank and take '{cid}.P' from the line it is meant to relieve."
            )

    # ------------------------------------------------------------------ #
    # Supply must come from a pressure port, never from a dump port.
    #
    # A directional valve was fed from an accumulator safety block's T port --
    # the port that exists to bleed the accumulator safely to tank.  Component
    # connectivity is satisfied, so the "no path to a pump" check passed, but no
    # branch carries flow that way and the axis silently never moved.  A tank
    # port is a destination; nothing downstream is supplied from it.
    # ------------------------------------------------------------------ #
    supply_ports = {"P"}
    for conn in conns:
        for near, far in (("from", "to"), ("to", "from")):
            near_id, near_port = conn.get(f"{near}_component"), conn.get(f"{near}_port")
            far_id, far_port = conn.get(f"{far}_component"), conn.get(f"{far}_port")
            if type_by_id.get(near_id) not in DIRECTIONAL_TYPES or near_port not in supply_ports:
                continue
            far_type = type_by_id.get(far_id)
            if far_port == "T" and far_type not in (None, "tank", "pump"):
                errors.append(
                    f"{type_by_id[near_id]} '{near_id}' takes its supply from '{far_id}'.T, which is a "
                    f"tank/dump port and carries no supply. Feed {near_id}.P from the pump pressure "
                    f"line -- tee off the same node the relief valve sits on."
                )

    if "cylinder" in types_present and not (set(DIRECTIONAL_TYPES) & types_present):
        errors.append(
            "Cylinder present but no DCV / proportional DCV -- no way to control flow direction "
            "(extend/retract)."
        )

    overrunning_cyls = [
        c.get("id") for c in comps
        if c.get("comp_type") == "cylinder"
        and any("overrun" in str(x).lower() or "vertical" in str(x).lower() for x in (c.get("config") or []))
    ]
    if overrunning_cyls and not (HOLDING_TYPES & types_present):
        errors.append(
            f"Overrunning/vertical cylinder(s) {overrunning_cyls} have no load-holding valve "
            f"(counterbalance_valve or pilot_check_valve); the load can drop. A closed-centre DCV "
            f"alone is insufficient."
        )

    return errors, warnings


def _component_graph(design: dict) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = defaultdict(set)
    for comp in design.get("components", []) or []:
        graph[str(comp.get("id"))]
    for conn in design.get("connections", []) or []:
        if conn.get("line", "unspecified") not in HYDRAULIC_LINES:
            continue
        left, right = conn.get("from_component"), conn.get("to_component")
        if left and right:
            graph[left].add(right)
            graph[right].add(left)
    return graph


def _reachable(graph: dict[str, set[str]], start: str) -> set[str]:
    seen: set[str] = set()
    queue = deque([start])
    while queue:
        item = queue.popleft()
        if item in seen:
            continue
        seen.add(item)
        queue.extend(graph.get(item, set()) - seen)
    return seen


def _direct_holding_valves(design: dict, actuator_id: str) -> set[str]:
    by_id = {item.get("id"): item for item in design.get("components", []) or []}
    protected: set[str] = set()
    for conn in design.get("connections", []) or []:
        endpoints = (
            (conn.get("from_component"), conn.get("from_port"), conn.get("to_component"), conn.get("to_port")),
            (conn.get("to_component"), conn.get("to_port"), conn.get("from_component"), conn.get("from_port")),
        )
        for left, _left_port, right, right_port in endpoints:
            if (
                left == actuator_id
                and by_id.get(right, {}).get("comp_type") in HOLDING_TYPES
                and right_port == "C"
            ):
                protected.add(str(right))
    return protected


def topology_contract_check(
    design: dict,
    requirements: dict,
    component_plan: dict | None = None,
) -> tuple[list[str], list[str]]:
    """Check coverage, preservation, connectivity and actuator-side protection."""
    errors: list[str] = []
    warnings: list[str] = []
    components = design.get("components", []) or []
    by_id = {item.get("id"): item for item in components}
    graph = _component_graph(design)
    pumps = [item["id"] for item in components if item.get("comp_type") == "pump" and item.get("id")]
    tanks = [item["id"] for item in components if item.get("comp_type") == "tank" and item.get("id")]

    if component_plan is not None:
        planned = {item.get("id"): item for item in component_plan.get("components", []) or []}
        for cid, expected in planned.items():
            if cid not in by_id:
                errors.append(f"Planned component '{cid}' was lost while building/repairing the topology.")
            elif by_id[cid].get("comp_type") != expected.get("comp_type"):
                errors.append(
                    f"Planned component '{cid}' changed type from '{expected.get('comp_type')}' "
                    f"to '{by_id[cid].get('comp_type')}'."
                )

    implementation_ids = {
        item.get("function_id") for item in design.get("function_implementations", []) or []
    }
    for fn in _functions(requirements):
        if not _is_motion_function(fn):
            continue
        fid = fn["id"]
        scoped = [item for item in components if item.get("function_id") == fid]
        actuators = [item for item in scoped if item.get("comp_type") in ACTUATOR_TYPES]
        controls = [item for item in scoped if item.get("comp_type") in DIRECTIONAL_TYPES]
        if not actuators:
            errors.append(f"Function '{fid}' has no actuator in the final topology.")
        if not controls:
            errors.append(f"Function '{fid}' has no directional-control element in the final topology.")
        if fid not in implementation_ids:
            errors.append(f"Function '{fid}' has no function_implementation entry.")

        for actuator in actuators:
            aid = actuator["id"]
            connected = _reachable(graph, aid)
            if pumps and not any(pid in connected for pid in pumps):
                errors.append(f"Actuator '{aid}' for function '{fid}' has no hydraulic path to a pump.")
            if tanks and not any(tid in connected for tid in tanks):
                errors.append(f"Actuator '{aid}' for function '{fid}' has no hydraulic return path to tank.")
            if controls and not any(item["id"] in connected for item in controls):
                errors.append(
                    f"Actuator '{aid}' for function '{fid}' is disconnected from its directional control."
                )
            if _needs_holding(fn, requirements):
                holders = _direct_holding_valves(design, aid)
                if not holders:
                    errors.append(
                        f"Actuator '{aid}' for function '{fid}' requires holding protection, but no "
                        "holding valve C port is mounted directly on a cylinder port."
                    )
                for holder in holders:
                    htype = by_id[holder].get("comp_type")
                    if htype in {"counterbalance_valve", "pilot_check_valve"}:
                        pilot_connected = any(
                            (
                                conn.get("from_component") == holder
                                and conn.get("from_port") == "X"
                            )
                            or (
                                conn.get("to_component") == holder
                                and conn.get("to_port") == "X"
                            )
                            for conn in design.get("connections", []) or []
                        )
                        if not pilot_connected:
                            errors.append(f"Holding valve '{holder}' has no connected pilot port X.")

    if not design.get("connections"):
        errors.append("Topology has no hydraulic connections.")

    interlocks = (requirements.get("operational_logic") or {}).get("interlocks", []) or []
    if interlocks:
        controllers = {
            item.get("id") for item in components
            if item.get("comp_type") in {"controller", "safety_controller"}
        }
        sensors = {
            item.get("id") for item in components
            if item.get("comp_type") in {
                "pressure_switch", "pressure_sensor", "position_sensor", "limit_switch"
            }
        }
        signals = [
            item for item in design.get("connections", []) or []
            if item.get("line") == "signal"
        ]
        sensor_to_controller = any(
            (
                item.get("from_component") in sensors
                and item.get("to_component") in controllers
            )
            or (
                item.get("to_component") in sensors
                and item.get("from_component") in controllers
            )
            for item in signals
        )
        controlled_valves = {
            item.get("id") for item in components
            if item.get("comp_type") in DIRECTIONAL_TYPES | {"logic_valve", "unloading_valve"}
        }
        controller_to_valve = any(
            (
                item.get("from_component") in controllers
                and item.get("to_component") in controlled_valves
            )
            or (
                item.get("to_component") in controllers
                and item.get("from_component") in controlled_valves
            )
            for item in signals
        )
        sensor_input = any(
            (
                item.get("from_component") in sensors
                and item.get("from_port") in {"P", "MECH"}
            )
            or (
                item.get("to_component") in sensors
                and item.get("to_port") in {"P", "MECH"}
            )
            for item in design.get("connections", []) or []
            if item.get("line") != "signal"
        )
        if not (
            controllers
            and sensors
            and sensor_input
            and sensor_to_controller
            and controller_to_valve
        ):
            errors.append(
                "Declared interlocks are not realized by a complete monitored input -> sensor "
                "-> controller -> valve signal path."
            )
    return errors, warnings


def restore_planned_components(design: dict, component_plan: dict) -> tuple[dict, list[str]]:
    """Restore components accidentally omitted by an LLM netlist rewrite.

    Connections are intentionally not invented.  Restored components remain visibly
    unconnected and force the builder through a targeted repair pass.
    """
    existing = {item.get("id") for item in design.get("components", []) or []}
    restored: list[str] = []
    for planned in component_plan.get("components", []) or []:
        if planned.get("id") in existing:
            continue
        design.setdefault("components", []).append(
            {
                "id": planned.get("id"),
                "comp_type": planned.get("comp_type"),
                "role": planned.get("role"),
                "function_id": planned.get("function_id"),
                "config": planned.get("config", []),
                "candidate_catalog_keys": planned.get("candidate_catalog_keys", []),
                "rationale": "Restored from the validated component plan after netlist omission.",
            }
        )
        restored.append(str(planned.get("id")))
    return design, restored


def sizing_plan_errors(topology: dict, plan: dict, requirements: dict) -> list[str]:
    """Everything checkable about a sizing plan BEFORE the engine runs.

    Running `run_sizing` on a plan that already violates these wastes a whole
    validator round, so the planner is corrected first.
    """
    errors: list[str] = []
    components = topology.get("components", []) or []
    cylinders = [item for item in components if item.get("comp_type") == "cylinder"]
    cases = plan.get("operating_cases", []) or []

    if cylinders and not cases:
        errors.append("Sizing plan has cylinders but no explicit operating cases.")
    for cylinder in cylinders:
        cid = cylinder.get("id")
        if float((plan.get("actuator_strokes_mm") or {}).get(cid) or 0.0) <= 0.0:
            errors.append(f"Cylinder '{cid}' has no explicit physical stroke in actuator_strokes_mm.")
        if not any(case.get("actuator_id") == cid for case in cases):
            errors.append(f"Cylinder '{cid}' has no sizing operating case.")

    for case in cases:
        direction = case.get("direction")
        if direction not in {"hold", "float"} and not any(
            case.get(key) is not None for key in ("target_speed_m_s", "target_time_s", "target_flow_lpm")
        ):
            errors.append(
                f"Operating case '{case.get('id')}' has no target speed, time or flow; pump flow cannot be proved."
            )

    # Every declared motion needs a case here, not just a phase later.  A lift
    # table whose plan had no lowering case was only caught at the simulation
    # gate, two stages and several model calls after the omission was made.
    cylinders_of_function: dict[str, set[str]] = defaultdict(set)
    for comp in components:
        if comp.get("comp_type") in ACTUATOR_TYPES and comp.get("function_id"):
            cylinders_of_function[comp["function_id"]].add(str(comp.get("id")))
    for fn in _functions(requirements):
        if not _is_motion_function(fn):
            continue
        actuators = cylinders_of_function.get(fn["id"]) or set()
        if not actuators:
            continue
        for motion in fn.get("motion_phases", []) or []:
            token = slug(motion.get("name"))
            if not token:
                continue
            if not any(
                case.get("actuator_id") in actuators
                and token in slug(case.get("phase_id") or case.get("id"))
                for case in cases
            ):
                errors.append(
                    f"Declared motion phase '{motion.get('name')}' for function '{fn['id']}' has no "
                    "sizing operating case."
                )

    max_pressure = quantity_value(
        (requirements.get("global_constraints") or {}).get("max_system_pressure"), "bar"
    )
    if max_pressure is not None:
        if float(plan.get("system_design_pressure_bar") or 0.0) > max_pressure + 1e-9:
            errors.append("Sizing design pressure exceeds the hard system-pressure limit.")
        if plan.get("relief_setting_bar") is not None and float(plan["relief_setting_bar"]) > max_pressure + 1e-9:
            errors.append("Relief setting exceeds the hard system-pressure limit.")
    return errors


def sizing_result_errors(topology: dict, plan: dict, sizing: dict, requirements: dict) -> list[str]:
    """Everything that can only be judged once `run_sizing` has produced a result."""
    errors: list[str] = []
    components = topology.get("components", []) or []
    cylinders = [item for item in components if item.get("comp_type") == "cylinder"]
    result_cases = sizing.get("operating_cases", []) or []

    if sizing.get("status") != "complete":
        errors.append(f"Sizing engine status is '{sizing.get('status')}', not 'complete'.")
    for cylinder in cylinders:
        cid = cylinder.get("id")
        if not any(case.get("actuator_id") == cid for case in result_cases):
            errors.append(f"Cylinder '{cid}' produced no calculated operating-case result.")

    moving_cases = [case for case in result_cases if case.get("direction") not in {"hold", "float"}]
    if moving_cases and float(sizing.get("system_flow_lpm") or 0.0) <= 0.0:
        errors.append("Calculated system flow is zero despite required motion cases.")
    if moving_cases and float(sizing.get("shaft_power_kw") or 0.0) <= 0.0:
        errors.append("Calculated shaft power is zero despite required motion cases.")

    max_pressure = quantity_value(
        (requirements.get("global_constraints") or {}).get("max_system_pressure"), "bar"
    )
    if max_pressure is not None:
        if float(sizing.get("system_design_pressure_bar") or 0.0) > max_pressure + 1e-9:
            errors.append("Sizing design pressure exceeds the hard system-pressure limit.")
        if float(sizing.get("relief_setting_bar") or 0.0) > max_pressure + 1e-9:
            errors.append("Relief setting exceeds the hard system-pressure limit.")

    expected_ids = {item.get("id") for item in components}
    sized_ids = {item.get("component_id") for item in sizing.get("components", []) or []}
    missing = sorted(str(item) for item in expected_ids - sized_ids if item)
    if missing:
        errors.append(f"No sizing result was produced for topology component(s): {missing}.")
    return errors


def sizing_contract_check(
    topology: dict,
    plan: dict,
    sizing: dict,
    requirements: dict,
) -> list[str]:
    """Both halves, de-duplicated. Preserved for callers that size first."""
    errors = sizing_plan_errors(topology, plan, requirements)
    errors += sizing_result_errors(topology, plan, sizing, requirements)
    return list(dict.fromkeys(errors))


def simulation_plan_contract_check(
    topology: dict,
    sizing_plan: dict,
    plan: dict,
    requirements: dict,
) -> list[str]:
    errors: list[str] = []
    by_id = {item.get("id"): item for item in topology.get("components", []) or []}
    phases = plan.get("phases", []) or []
    if not phases:
        return ["Simulation plan has no phases."]

    for phase in phases:
        ids = phase.get("actuator_ids") or [phase.get("actuator_id")]
        for actuator_id in [item for item in ids if item]:
            if by_id.get(actuator_id, {}).get("comp_type") != "cylinder":
                errors.append(
                    f"Simulation phase '{phase.get('name')}' references non-cylinder actuator '{actuator_id}'."
                )
        for held_id in phase.get("held_actuator_ids", []) or []:
            if by_id.get(held_id, {}).get("comp_type") != "cylinder":
                errors.append(
                    f"Simulation phase '{phase.get('name')}' holds unknown/non-cylinder actuator '{held_id}'."
                )
            if held_id in ids:
                errors.append(
                    f"Simulation phase '{phase.get('name')}' cannot move and hold actuator '{held_id}' simultaneously."
                )

    phase_tokens = {slug(phase.get("name")) for phase in phases}
    for case in sizing_plan.get("operating_cases", []) or []:
        token = slug(case.get("phase_id") or case.get("id"))
        matching_actuator_phases = [
            phase for phase in phases
            if case.get("actuator_id") in (phase.get("actuator_ids") or [phase.get("actuator_id")])
        ]
        if token and not any(
            token in slug(phase.get("name")) or slug(phase.get("name")) in token
            for phase in matching_actuator_phases
        ):
            errors.append(
                f"Sizing operating case '{case.get('id')}' is not represented by a matching simulation phase."
            )

    for fn in _functions(requirements):
        if not _is_motion_function(fn):
            continue
        fid = fn["id"]
        function_actuators = {
            cid for cid, item in by_id.items()
            if item.get("function_id") == fid and item.get("comp_type") == "cylinder"
        }
        represented = any(
            function_actuators
            & set(phase.get("actuator_ids") or [phase.get("actuator_id")])
            for phase in phases
        )
        if not represented:
            errors.append(f"Function '{fid}' has no simulation phase.")

        for motion in fn.get("motion_phases", []) or []:
            name = slug(motion.get("name"))
            if not name:
                continue
            if not any(
                (name in token or token in name)
                and bool(
                    function_actuators
                    & set(phase.get("actuator_ids") or [phase.get("actuator_id")])
                )
                for phase, token in zip(phases, [slug(item.get("name")) for item in phases])
            ):
                errors.append(
                    f"Declared motion phase '{motion.get('name')}' for function '{fid}' "
                    "is missing from the simulation plan."
                )

    # Preserve active interlocks in the dynamic frame.  A precondition such as
    # "clamp locked before injection" means the clamp is an explicit held axis
    # during the injection phase, not merely an earlier completed step.
    functions_by_id = {fn["id"]: fn for fn in _functions(requirements)}
    actuator_function = {
        cid: item.get("function_id")
        for cid, item in by_id.items()
        if item.get("comp_type") == "cylinder"
    }
    actuators_by_function: dict[str, set[str]] = defaultdict(set)
    for cid, fid in actuator_function.items():
        if fid:
            actuators_by_function[fid].add(cid)
    for step in (requirements.get("operational_logic") or {}).get("sequence", []) or []:
        precondition = slug(step.get("precondition"))
        if not precondition:
            continue
        active_functions = set(step.get("function_ids", []) or [])
        # ---------------------------------------------------------------- #
        # A function cannot be required to hold itself while it is the one   #
        # moving.  The precondition is free prose and this match is a naive  #
        # substring, so on a single-function machine "Workpiece is loaded    #
        # and ready to be clamped" named the clamp as a held axis of the     #
        # clamp's own phases.  Satisfying that means listing cyl_clamp in    #
        # both actuator_ids and held_actuator_ids, which SM-PHASE-FIELDS     #
        # forbids -- the two rules were mutually unsatisfiable, the plan     #
        # contract never passed, and b01 solved zero phases across its whole #
        # budget.  Cross-actuator interlocks are unaffected.                 #
        # ---------------------------------------------------------------- #
        held_functions = {
            fid for fid in functions_by_id
            if slug(fid) in precondition
        } - active_functions
        if not held_functions:
            continue
        active_phases = [
            phase for phase in phases
            if active_functions
            & {
                actuator_function.get(cid)
                for cid in (phase.get("actuator_ids") or [phase.get("actuator_id")])
            }
        ]
        expected_held = set().union(
            *(actuators_by_function[fid] for fid in held_functions)
        )
        # A dedicated hold phase on the interlocked actuator states the same
        # fact the held_actuator_ids list does, and is the more natural framing
        # when the held axis is proved over a duration.
        explicitly_held = {
            cid
            for phase in phases
            if phase.get("is_hold")
            for cid in ([phase.get("actuator_id")] + list(phase.get("actuator_ids") or []))
            if cid
        }
        if active_phases and not any(
            expected_held <= (set(phase.get("held_actuator_ids", []) or []) | explicitly_held)
            for phase in active_phases
        ):
            errors.append(
                f"Sequence step {step.get('order')} requires {sorted(held_functions)} to remain "
                f"held, but active phase(s) do not declare held_actuator_ids={sorted(expected_held)}."
            )
    return errors


def simulation_result_contract_check(plan: dict, simulation: dict) -> list[str]:
    errors: list[str] = []
    phases = simulation.get("phases", []) or []
    if not phases:
        errors.append("Simulation produced no phase results.")
    if simulation.get("physics_status", simulation.get("status")) != "complete":
        errors.append(
            f"Physics solver status is '{simulation.get('physics_status', simulation.get('status'))}', "
            "not 'complete'."
        )
    if not simulation.get("cycle_complete"):
        errors.append("Simulation did not complete every required cycle phase.")
    failed = [
        f"{item.get('name')}={item.get('status')}"
        for item in phases
        if item.get("status") != "converged"
    ]
    if failed:
        errors.append(f"Non-converged simulation phase(s): {failed}.")
    if plan.get("phases") and len(phases) != len(plan.get("phases", [])):
        errors.append("Simulation result count does not match the framed phase count.")
    return errors
