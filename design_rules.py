"""The design contract, rendered for the agent that has to satisfy it.

`pipeline_validation` is the authority on whether the pipeline may advance, and
it can emit around sixty distinct blocking errors.  The prompts used to mention
almost none of them, so the model was graded on a rulebook it had never read.

This module turns those checks into two things:

  * a per-agent **contract card** -- the short list of rules that agent can
    actually violate, rendered from the same constants the checks import so the
    advice cannot drift away from the check; and
  * a per-error **repair** -- what to change, where, and why -- so a rejected
    output comes back with an instruction instead of a complaint.

`tests/test_design_rules.py` asserts that every blocking error string in
`pipeline_validation.py` is claimed by a rule here, so adding a check without
documenting it fails the suite.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Iterable, Sequence

from hydraulic_engine.capabilities import CAPABILITY_COMPONENTS
from hydraulic_engine.units import phase_token, slug
from pipeline_validation import (
    ACTUATOR_TYPES,
    AMENDABLE_TYPES,
    CONTROLLER_TYPES,
    DIRECTIONAL_TYPES,
    FULLY_CONNECTED_TYPES,
    HOLDING_TYPES,
    HYDRAULIC_LINES,
    REQUIRED_SYSTEM_TYPES,
    SENSOR_TYPES,
    motion_functions,
    needs_holding,
)
from rule_extraction import template_to_regex


class Audience(str, Enum):
    PLANNER = "component_planner"
    BUILDER = "netlist_builder"
    SIZING = "sizing_planner"
    SIM = "simulation_framer"


ALL_AUDIENCES = frozenset(Audience)


@dataclass(frozen=True)
class RuleContext:
    """Case data a rule may use to decide whether it applies, and to what."""

    requirements: dict = field(default_factory=dict)
    component_plan: dict | None = None
    topology: dict | None = None
    sizing_plan: dict | None = None
    sizing: dict | None = None
    simulation_plan: dict | None = None

    @property
    def motion_functions(self) -> list[dict]:
        return motion_functions(self.requirements or {})

    @property
    def holding_functions(self) -> list[str]:
        return [
            fn["id"] for fn in self.motion_functions
            if needs_holding(fn, self.requirements or {})
        ]

    @property
    def capabilities(self) -> list[dict]:
        return [
            driver for driver in (self.requirements or {}).get("derived_design_drivers", []) or []
            if driver.get("capability") in CAPABILITY_COMPONENTS
        ]

    @property
    def has_interlocks(self) -> bool:
        logic = (self.requirements or {}).get("operational_logic") or {}
        return bool(logic.get("interlocks")) or any(
            item.get("category") == "emergency_stop"
            for item in (self.requirements or {}).get("safety_requirements", []) or []
        )

    @property
    def sequence(self) -> list[dict]:
        logic = (self.requirements or {}).get("operational_logic") or {}
        return logic.get("sequence") or []

    def component_types(self) -> set[str]:
        source = self.topology or self.component_plan or {}
        return {c.get("comp_type") for c in source.get("components", []) or []}


TextFn = Callable[[RuleContext], "str | None"]
RepairFn = Callable[[Sequence[str], RuleContext], str]


@dataclass(frozen=True)
class Rule:
    id: str
    owner: Audience
    audiences: frozenset[Audience]
    checked_by: str
    error_patterns: tuple[str, ...]
    text: TextFn
    repair: RepairFn

    def matches(self, error: str) -> re.Match[str] | None:
        for template in self.error_patterns:
            match = template_to_regex(template).match(" ".join(error.split()))
            if match:
                return match
        return None


# --------------------------------------------------------------------------- #
# small helpers used by rule bodies                                            #
# --------------------------------------------------------------------------- #
def _lst(values: Iterable[Any]) -> str:
    values = sorted({str(v) for v in values if v})
    return ", ".join(values)


def _always(message: str) -> TextFn:
    return lambda ctx: message


def _fixed(message: str) -> RepairFn:
    return lambda groups, ctx: message


def _first_cylinder_for(ctx: RuleContext, function_id: str) -> str:
    source = ctx.topology or ctx.component_plan or {}
    for comp in source.get("components", []) or []:
        if comp.get("comp_type") in ACTUATOR_TYPES and comp.get("function_id") == function_id:
            return str(comp.get("id"))
    return f"cyl_{function_id}"


def _first_directional_for(ctx: RuleContext, function_id: str) -> str:
    source = ctx.topology or ctx.component_plan or {}
    for comp in source.get("components", []) or []:
        if comp.get("comp_type") in DIRECTIONAL_TYPES and comp.get("function_id") == function_id:
            return str(comp.get("id"))
    return f"dcv_{function_id}"


def _holding_kind(ctx: RuleContext, function_id: str) -> str:
    """Which holding class the requirement actually calls for.

    Only an OVERRUNNING load needs a counterbalance: it exists to meter a load
    that would otherwise run away, and its seat leaks.  Hose-burst retention on
    its own does not call for one -- a pilot-operated check retains the load too,
    and does it leak-free.  Fitting a counterbalance to a horizontal resistive
    clamp both fails the drift check and blocks the retract stroke, which is
    exactly what happened on benchmark 1.
    """
    for fn in ctx.motion_functions:
        if fn.get("id") != function_id:
            continue
        text = " ".join(str(x) for x in (
            fn.get("description") or "", fn.get("load_type") or "", fn.get("orientation") or "",
        )).lower()
        overrunning = (
            "overrun" in text or "vertical" in text or "suspend" in text or "inclined" in text
        )
        if overrunning:
            return "counterbalance_valve"
    return "pilot_check_valve"


def _wiring_recipe(ctx: RuleContext, function_id: str, holder: str | None = None) -> str:
    cyl = _first_cylinder_for(ctx, function_id)
    dcv = _first_directional_for(ctx, function_id)
    kind = _holding_kind(ctx, function_id)
    holder = holder or f"{'cbv' if kind == 'counterbalance_valve' else 'pcv'}_{function_id}"
    return f"{dcv}.A -> {holder}.V, {holder}.C -> {cyl}.A, {holder}.X -> {dcv}.B (pilot, line='pilot')"


PORT_ORIENTATION = (
    "Load-holding cartridge orientation is fixed: the directional valve feeds port V, port C bolts "
    "DIRECTLY onto the cylinder port with nothing in between, and pilot X comes from the OPPOSITE "
    "work line. Any other arrangement is rejected."
)

PHASE_NAMING = (
    "PHASE NAMING CONTRACT (joins sizing to simulation -- getting this wrong blocks the run):\n"
    "  Name every sizing operating case `id` and `phase_id`, and every simulation phase `name`, as\n"
    "  <function_id>_<motion phase name, slugged>  e.g. function 'lift' + motion 'lower' -> 'lift_lower'.\n"
    "  If the motion phase name already starts with the function id, do not repeat it.\n"
    "  The simulation framer copies these tokens verbatim; it never invents a phase name.\n"
    "  A cylinder listed only in another phase's held_actuator_ids is NOT covered by that phase: a\n"
    "  'hold' operating case needs its own phase with is_hold=true naming that same cylinder."
)


# --------------------------------------------------------------------------- #
# the registry                                                                 #
# --------------------------------------------------------------------------- #
#: `checked_by` for a rule that coaches rather than mirroring a gate.  Some
#: mistakes cannot be caught after the fact -- a rapid stroke sized at full
#: process force produces a flow demand no catalog can serve, and the only
#: symptom is every component reporting "no part fits", which reads as a catalog
#: complaint.  Such a rule carries guidance and no error pattern, and the
#: coverage test treats that as deliberate only when it says so here.
ADVISORY_ONLY = "advisory only"

RULES: list[Rule] = []


def _rule(rule_id: str, owner: Audience, audiences: Iterable[Audience], checked_by: str,
          patterns: Iterable[str], text: TextFn, repair: RepairFn) -> Rule:
    rule = Rule(rule_id, owner, frozenset(audiences), checked_by, tuple(patterns), text, repair)
    RULES.append(rule)
    return rule


# ---- component plan ------------------------------------------------------- #
_rule(
    "CP-DUP-IDS", Audience.PLANNER, [Audience.PLANNER, Audience.BUILDER], "component_plan_check",
    ["Component plan has duplicate ids: {}.", "Duplicate component ids: {}"],
    _always("Every component id is unique across the whole design and never changes once assigned."),
    lambda g, ctx: f"Rename the duplicated id(s) {g[0] if g else ''}. Use <role>_<function_id> for "
                   f"function-scoped parts (cyl_lift, dcv_lift) and <role>1 for shared parts (pump1, tank1).",
)

_rule(
    "CP-SYS-TYPES", Audience.PLANNER, [Audience.PLANNER, Audience.BUILDER], "component_plan_check",
    ["Component plan is missing the shared '{}'.",
     "No '{}' in the circuit; power pack / overpressure protection incomplete."],
    _always(f"Every design contains a shared power pack: one each of {_lst(REQUIRED_SYSTEM_TYPES)}. "
            f"Give them function_id \"system\"."),
    lambda g, ctx: f"Add a '{g[0] if g else 'pump/tank/relief_valve'}' with function_id \"system\" and wire it: "
                   f"tank1.T -> pump1.T (suction), pump1.P -> relief1.P, relief1.T -> tank1.T (return).",
)

_rule(
    "CP-FN-ACTUATOR", Audience.PLANNER, [Audience.PLANNER, Audience.BUILDER],
    "component_plan_check / topology_contract_check",
    ["Function '{}' has no function-scoped actuator in the component plan.",
     "Function '{}' has no actuator in the final topology."],
    lambda ctx: (
        f"Every motion function owns an actuator of type {_lst(ACTUATOR_TYPES)} whose function_id is "
        f"exactly that function id: {_lst(f['id'] for f in ctx.motion_functions)}."
        if ctx.motion_functions else None
    ),
    lambda g, ctx: f"Add a cylinder with function_id=\"{g[0] if g else '?'}\" "
                   f"(suggested id {_first_cylinder_for(ctx, g[0] if g else 'fn')}). function_id must match exactly.",
)

_rule(
    "CP-FN-DIRECTIONAL", Audience.PLANNER, [Audience.PLANNER, Audience.BUILDER],
    "component_plan_check / topology_contract_check",
    ["Function '{}' has no function-scoped directional-control element.",
     "Function '{}' has no directional-control element in the final topology.",
     "Function '{}' has {} directional-control elements on its path ({}); exactly one is allowed.",
     "Cylinder present but no DCV / proportional DCV -- no way to control flow direction (extend/retract)."],
    lambda ctx: (
        f"Every motion function owns EXACTLY ONE directional element, one of "
        f"{_lst(DIRECTIONAL_TYPES)}, with the same function_id as its actuator. A proportional or "
        f"servo valve REPLACES the DCV for that function; it never sits in series in front of one. "
        f"Two directional valves on one axis short the supply P->A through the first and B->T "
        f"through the second, and the actuator never sees the oil."
        if ctx.motion_functions else None
    ),
    lambda g, ctx: (
        f"Function '{g[0]}' has {g[1]} directional elements ({g[2]}) in series. Keep the one that "
        f"can do the job on its own -- a proportional or servo valve controls BOTH direction and "
        f"speed, so it replaces the DCV rather than feeding it -- and delete the other. If the "
        f"extra one is scoped \"system\", it sits on every function's path and must go."
        if len(g) >= 3 else
        f"Add a dcv (or proportional_dcv where the speed must be commanded) with "
        f"function_id=\"{g[0] if g else '?'}\", suggested id "
        f"{_first_directional_for(ctx, g[0] if g else 'fn')}."
    ),
)

_rule(
    "CP-HOLD-VALVE", Audience.PLANNER, [Audience.PLANNER, Audience.BUILDER],
    "component_plan_check / netlist_structural_check",
    ["Function '{}' requires positive load/position holding but has no function-scoped actuator-side holding valve.",
     "Overrunning/vertical cylinder(s) {} have no load-holding valve (counterbalance_valve or "
     "pilot_check_valve); the load can drop. A closed-centre DCV alone is insufficient."],
    lambda ctx: (
        f"Functions {ctx.holding_functions} must EACH own an actuator-side holding valve, one of "
        f"{_lst(HOLDING_TYPES)}, with that function_id. A closed-centre DCV is not holding.\n"
        "    Choose by what the valve has to do:\n"
        "    - pilot_check_valve is the DEFAULT. Its seat is leak-free, so it is what holds a load "
        "still, and it retains the load on a hose burst just as well as anything else.\n"
        "    - counterbalance_valve is ONLY for an OVERRUNNING load -- one gravity or an external "
        "force can back-drive, so a vertical, suspended or inclined axis. It exists to meter that "
        "load on the way down. Its seat leaks, so it holds position only approximately.\n"
        "    - Fitting a counterbalance to a horizontal resistive axis is wrong twice over: it fails "
        "the drift check, and it blocks the return stroke because nothing pilots it open.\n"
        "    - A load that must be lowered under control AND held without creep needs BOTH: the "
        "counterbalance meters the descent, the pilot check holds the position.\n    "
        + PORT_ORIENTATION
        if ctx.holding_functions else None
    ),
    lambda g, ctx: (
        lambda fid: f"Add a {_holding_kind(ctx, fid)} with function_id=\"{fid}\" and wire it "
                    f"{_wiring_recipe(ctx, fid)}."
    )(g[0] if g else "fn"),
)

_rule(
    "CP-LEDGER", Audience.PLANNER, [Audience.PLANNER], "component_plan_check",
    ["Function '{}' is missing from the component-plan design ledger."],
    lambda ctx: (
        "design_ledger needs one entry per declared function saying which component realizes it and how."
        if ctx.motion_functions else None
    ),
    lambda g, ctx: f"Add a design_ledger entry with function_id=\"{g[0] if g else '?'}\", the component_id "
                   f"that realizes it, and a one-line `how`.",
)

_rule(
    "CP-CAP-MAP", Audience.PLANNER, [Audience.PLANNER], "component_plan_check",
    ["Derived capability '{}' is not realized for {}; expected one of {}."],
    lambda ctx: (
        "MANDATORY capability realization. Each derived_design_driver below is machine-checked. The "
        "realizing component must carry function_id equal to one of that driver's related_function_ids, "
        "or exactly the string \"system\" -- function_id null counts as realizing NOTHING.\n"
        + "\n".join(
            f"    {d['capability']:<42} -> one of [{_lst(CAPABILITY_COMPONENTS[d['capability']])}]"
            for d in ctx.capabilities
        )
        + "\n  Simplicity NEVER justifies dropping one of these -- and nothing beyond this list, "
          "the shared power pack, and each function's actuator, directional valve, holding valve "
          "and speed-control element is justified unless a requirement names it. Every extra "
          "component is another thing that can be mis-wired: a decompression valve added to a lift "
          "table was wired straight to tank and swallowed the entire pump flow."
        if ctx.capabilities else None
    ),
    lambda g, ctx: f"Add a component of one of these types: {g[2] if len(g) > 2 else '(see error)'}, with "
                   f"function_id set to one of {g[1] if len(g) > 1 else 'the listed functions'} "
                   f"(or \"system\" for shared hardware).",
)

_rule(
    "CP-INTERLOCK-HW", Audience.PLANNER, [Audience.PLANNER], "component_plan_check",
    ["Declared interlocks have no controller/safety-controller in the component plan.",
     "Declared interlocks have no feedback sensor in the component plan."],
    lambda ctx: (
        f"The requirements declare interlocks, so the plan needs BOTH a controller "
        f"({_lst(CONTROLLER_TYPES)}) and at least one feedback sensor ({_lst(SENSOR_TYPES)}), both with "
        f"function_id \"system\" or the interlocked function."
        if ctx.has_interlocks else None
    ),
    lambda g, ctx: "Add a safety_controller (id ctrl1, function_id \"system\") and the sensor that proves the "
                   "interlock condition -- pressure_switch for a force threshold, position_sensor or "
                   "limit_switch for a position.",
)

_rule(
    "CP-ROTARY-GAP", Audience.PLANNER, [Audience.PLANNER], "component_plan_check",
    ["Function '{}' is rotary but the catalog has no hydraulic-motor type; record a blocking catalog "
     "gap instead of omitting the actuator."],
    lambda ctx: (
        "The catalog has no hydraulic-motor type. A rotary function must be recorded as a catalog_gap "
        "with blocking=true, never silently replaced by a cylinder."
        if any(fn.get("actuator_type") == "rotary" for fn in ctx.motion_functions) else None
    ),
    lambda g, ctx: f"Add a catalog_gap entry for function '{g[0] if g else '?'}' with blocking=true naming the "
                   f"missing hydraulic motor and its required torque/speed.",
)

_rule(
    "CP-INTENT", Audience.PLANNER, [Audience.PLANNER], "component_plan_check",
    ["Component plan has no connection intent."],
    _always("connection_intent is PARSED, not decoration. Write every edge as `component.PORT` in "
            "from_hint/to_hint, cover every port of every component, and include a return path to tank."),
    _fixed("Add one connection_intent entry per edge, with from_hint and to_hint in exact "
           "`component_id.PORT` form."),
)

_rule(
    "CP-INTENT-ORIENT", Audience.PLANNER, [Audience.PLANNER, Audience.BUILDER],
    "_connection_intent_errors",
    ["Connection intent points holding valve '{}' port C at directional valve '{}'. Port C must bolt "
     "to the actuator; port V faces the directional valve.",
     "Connection intent points holding valve '{}' port V at actuator '{}'. Port V faces the "
     "directional valve; port C bolts to the actuator.",
     "Connection intent describes holding valve '{}' but gives it no pilot (port X) connection; take "
     "the pilot from the opposite work line."],
    lambda ctx: PORT_ORIENTATION if ctx.holding_functions else None,
    lambda g, ctx: f"Re-state the three edges for holding valve '{g[0] if g else '?'}' in this order: "
                   f"<dcv>.A -> {g[0] if g else 'holder'}.V, {g[0] if g else 'holder'}.C -> <cylinder>.A, "
                   f"{g[0] if g else 'holder'}.X -> <dcv>.B.",
)

_rule(
    "CP-UNKNOWN-TYPE", Audience.PLANNER, [Audience.PLANNER, Audience.BUILDER],
    "netlist_structural_check",
    ["Component '{}' has unknown type '{}'. Allowed: {}"],
    _always("comp_type must come from the allowed list shown in the catalog envelope. Never invent a "
            "type; if a capability has no type, record a catalog_gap instead."),
    lambda g, ctx: f"Replace the invented type '{g[1] if len(g) > 1 else '?'}' on component "
                   f"'{g[0] if g else '?'}' with an allowed comp_type, or drop the component and record a "
                   f"catalog_gap.",
)

# ---- netlist -------------------------------------------------------------- #
_rule(
    "NB-PORT-NAME", Audience.BUILDER, [Audience.BUILDER], "netlist_structural_check",
    ["Connection {}: '{}' ({}) has no port '{}'. Valid ports: {}",
     "Connection {}: references unknown component '{}'."],
    _always("Use only the ports listed in the PORT REFERENCE for each type, and only component ids "
            "that exist in the plan."),
    lambda g, ctx: (
        f"Connection {g[0]}: component '{g[1]}' ({g[2]}) has no port '{g[3]}'. Use one of {g[4]}."
        if len(g) >= 5 else
        f"Connection {g[0] if g else '?'} names a component that does not exist. Use an id from the "
        f"component plan."
    ),
)

_rule(
    "NB-CYL-PORTS", Audience.BUILDER, [Audience.BUILDER], "netlist_structural_check",
    ["Cylinder '{}' port '{}' is not connected."],
    _always("Both cylinder ports A (cap) and B (rod) are always connected -- through the holding and "
            "metering valves where those exist, but never left dangling."),
    lambda g, ctx: f"Connect {g[0] if g else 'the cylinder'} port {g[1] if len(g) > 1 else 'A/B'}: cap side "
                   f"via the holding valve C port, rod side normally straight to the directional valve B port.",
)

_rule(
    "NB-DANGLING", Audience.BUILDER, [Audience.BUILDER], "netlist_structural_check",
    ["{} '{}' has unconnected hydraulic port(s) {}; it is non-functional as wired."],
    lambda ctx: (
        f"These types must have EVERY hydraulic port connected or they are non-functional: "
        f"{_lst(FULLY_CONNECTED_TYPES)}. Solenoid/command terminals (SOL_A, SOL_B, CMD) are optional."
    ),
    lambda g, ctx: f"Wire the dangling port(s) {g[2] if len(g) > 2 else ''} on '{g[1] if len(g) > 1 else '?'}'. "
                   f"A directional valve needs P from the pump, T to tank, and A/B to the work lines; a relief "
                   f"valve needs P on the pump line and T to tank.",
)

_rule(
    "NB-SHORTED", Audience.BUILDER, [Audience.BUILDER], "netlist_structural_check",
    ["{} '{}' has port(s) {} wired to the same node, which shorts the component out; "
     "it controls nothing and the circuit cannot solve. Each hydraulic port must sit "
     "on a different side of it."],
    _always(
        "A series component carries flow THROUGH itself, so its two ports must land on different "
        "nodes. The usual slip is keeping the original direct edge after inserting the element -- "
        "both 'dcv.A -> cbv.V, cbv.C -> cyl.A' AND 'dcv.A -> cyl.A'. That shorts V to C and the "
        "flow bypasses the valve. Inserting an element REPLACES the edge it interrupts."
    ),
    lambda g, ctx: (
        f"'{g[1] if len(g) > 1 else '?'}' has {g[2] if len(g) > 2 else 'two ports'} on one node. "
        f"Find the direct edge that still joins the component upstream of it to the component "
        f"downstream of it and delete that edge, so the only path between them runs through "
        f"'{g[1] if len(g) > 1 else '?'}'."
    ),
)

_rule(
    "NB-SYNC-SIDES", Audience.BUILDER, [Audience.BUILDER, Audience.PLANNER], "netlist_structural_check",
    ["Cylinders {} share function '{}' but their cap sides are fed from OPPOSITE work ports of "
     "'{}' ({}), so one extends while the other retracts. Feed every cap side of one axis from "
     "the SAME work port, and divide the flow between them with a flow_divider_combiner or "
     "per-cylinder holding valves."],
    _always(
        "Cylinders sharing a function_id are ONE axis and move together: every cap side hangs off "
        "the SAME work port of the SAME directional valve, every rod side off the other, and the "
        "flow is split by a flow_divider_combiner (when a synchronisation tolerance is stated) or "
        "by per-cylinder holding valves. Putting the second cylinder on the opposite work port "
        "makes the two oppose each other and neither can move."
    ),
    lambda g, ctx: (
        f"Move the cap side of the second cylinder onto the same work port as the first "
        f"({g[2] if len(g) > 2 else '<dcv>'}.A) and its rod side onto the other, then add a "
        f"flow_divider_combiner on that work line if the requirement states a synchronisation "
        f"tolerance."
    ),
)

_rule(
    "NB-ACTUATOR-SHORT", Audience.BUILDER, [Audience.BUILDER], "netlist_structural_check",
    ["Cylinder '{}' is short-circuited: work port(s) {} reach BOTH its A and its B port, so oil "
     "returns to tank without crossing the piston and the actuator cannot move. Give each "
     "cylinder port exactly one path to one work port -- A-side to one, B-side to the other -- "
     "and delete the duplicate or reversed connections that join them."],
    _always(
        "Oil must pass THROUGH the cylinder: each cylinder port gets ONE path to ONE work port. "
        "The usual slip is wiring the work lines twice, forwards and reversed ('cyl.A -> dcv.B' "
        "alongside 'dcv.A -> fcv -> cyl.A'), joining them around the piston so P->A runs "
        "straight to B->T and the actuator gets nothing."
    ),
    lambda g, ctx: (
        f"Delete the extra connection(s) that let {g[1] if len(g) > 1 else 'that work port'} "
        f"reach both ends of '{g[0] if g else '<cylinder>'}'. Keep one path per cylinder port: "
        f"the A-side through its own metering/holding elements to one work port, the B-side to "
        f"the other."
    ),
)

_rule(
    "NB-DUMP-PORT", Audience.BUILDER, [Audience.BUILDER], "netlist_structural_check",
    ["{} '{}' has its T port on a work line rather than on the tank. It is a tap, not a "
     "component oil passes through: wired in series it blocks the line it sits in, because it "
     "is closed until something opens it. Connect '{}.T' to the tank and take '{}.P' from the "
     "line it is meant to relieve."],
    _always(
        "Relief, unloading and decompression valves are TAPS: P watches a line, T discharges to "
        "tank, and oil never travels through them to reach anything else. In series in a work "
        "line ('dcv.A -> decomp.P, decomp.T -> cylinder') one blocks that line whenever it is "
        "closed, which is its normal state, so the axis never moves."
    ),
    lambda g, ctx: (
        f"Reconnect '{g[1] if len(g) > 1 else '?'}.T' to the tank, and join the two components "
        f"it was sitting between directly. Tee '{g[1] if len(g) > 1 else '?'}.P' off the line it "
        f"is meant to relieve rather than breaking that line open."
    ),
)

_rule(
    "NB-SUPPLY-PORT", Audience.BUILDER, [Audience.BUILDER], "netlist_structural_check",
    ["{} '{}' takes its supply from '{}'.T, which is a tank/dump port and carries no supply. "
     "Feed {}.P from the pump pressure line -- tee off the same node the relief valve sits on."],
    _always(
        "Every directional valve's P port is fed from the PUMP pressure line: tee off the node the "
        "relief valve sits on, however many valves share it. A 'T' port on any component is a "
        "destination, never a source -- nothing downstream is supplied from one."
    ),
    lambda g, ctx: (
        f"Replace the edge into {g[1] if len(g) > 1 else '<dcv>'}.P with one from the pump pressure "
        f"line, and keep '{g[2] if len(g) > 2 else '<block>'}'.T going to tank where it belongs."
    ),
)

_rule(
    "NB-NO-CONNECTIONS", Audience.BUILDER, [Audience.BUILDER], "topology_contract_check",
    ["Topology has no hydraulic connections."],
    _always("A topology without connections is not a circuit; emit the full connection list."),
    _fixed("Emit the connections array. Start from the plan's connection_intent and convert every hint "
           "into a from_component/from_port/to_component/to_port entry."),
)

_rule(
    "NB-PATH", Audience.BUILDER, [Audience.BUILDER], "topology_contract_check",
    ["Actuator '{}' for function '{}' has no hydraulic path to a pump.",
     "Actuator '{}' for function '{}' has no hydraulic return path to tank.",
     "Actuator '{}' for function '{}' is disconnected from its directional control."],
    lambda ctx: (
        f"Every actuator must be reachable from a pump AND from tank through hydraulic connections. "
        f"Only these `line` values count as hydraulic: {_lst(HYDRAULIC_LINES)} -- 'signal' and "
        f"'mechanical' lines are invisible to the hydraulic path check."
    ),
    lambda g, ctx: (
        lambda aid, fid: f"Complete the path for '{aid}': pump1.P -> {_first_directional_for(ctx, fid)}.P, "
                         f"{_first_directional_for(ctx, fid)}.T -> tank1.T, and both work ports of "
                         f"{_first_directional_for(ctx, fid)} out to '{aid}'. Check no edge on that path "
                         f"was given line='signal'."
    )(g[0] if g else "?", g[1] if len(g) > 1 else "fn"),
)

_rule(
    "NB-HOLD-DIRECT", Audience.BUILDER, [Audience.BUILDER, Audience.PLANNER], "topology_contract_check",
    ["Actuator '{}' for function '{}' requires holding protection, but no holding valve C port is "
     "mounted directly on a cylinder port."],
    lambda ctx: (
        "The holding valve's port C must connect DIRECTLY to a cylinder port. Nothing may sit between "
        "them -- no flow control, no pipe, no fitting. A throttle belongs on the other side, between "
        "the directional valve and the holding valve's V port."
        if ctx.holding_functions else None
    ),
    lambda g, ctx: (
        lambda aid, fid: f"Re-wire so the holding valve's C port lands on '{aid}' directly: "
                         f"{_wiring_recipe(ctx, fid)}. Move any metering valve to the V side."
    )(g[0] if g else "?", g[1] if len(g) > 1 else "fn"),
)

_rule(
    "NB-PILOT-X", Audience.BUILDER, [Audience.BUILDER], "topology_contract_check",
    ["Holding valve '{}' has no connected pilot port X."],
    lambda ctx: (PORT_ORIENTATION if ctx.holding_functions else None),
    lambda g, ctx: f"Add the pilot edge for '{g[0] if g else 'the holding valve'}': its X port takes pressure "
                   f"from the OPPOSITE work line of the same directional valve, with line='pilot'.",
)

_rule(
    "NB-FN-IMPL", Audience.BUILDER, [Audience.BUILDER], "topology_contract_check",
    ["Function '{}' has no function_implementation entry."],
    lambda ctx: (
        "function_implementations needs one entry per declared function, listing the component_ids "
        "that realize it and naming the circuit pattern used."
        if ctx.motion_functions else None
    ),
    lambda g, ctx: f"Add a function_implementations entry for '{g[0] if g else '?'}' listing every component "
                   f"whose function_id is '{g[0] if g else '?'}'.",
)

_rule(
    "NB-PLAN-PRESERVE", Audience.BUILDER, [Audience.BUILDER], "topology_contract_check",
    ["Planned component '{}' was lost while building/repairing the topology.",
     "Planned component '{}' changed type from '{}' to '{}'."],
    _always("Never drop or retype a component that is in the approved plan. A component re-inserted "
            "with the rationale 'Restored from the validated component plan' was dropped by an earlier "
            "output of yours and is unwired for that reason only -- wire it per the plan's "
            "connection_intent, do not delete it."),
    lambda g, ctx: f"Restore planned component '{g[0] if g else '?'}' with its original comp_type and wire it "
                   f"according to the plan's connection_intent.",
)

_rule(
    "NB-AMENDMENT", Audience.BUILDER, [Audience.BUILDER], "unplanned_component_errors",
    ["Components {} are not in the approved component plan. Remove them, declare them in "
     "plan_amendments with the reason they are required, or have the component plan revised."],
    lambda ctx: (
        f"You may not silently introduce a component. If a fix genuinely needs new hardware, add it to "
        f"`components` AND declare it in `plan_amendments` with the reason and the rule that forced it. "
        f"Plumbing and capability hardware is auto-approved ({_lst(sorted(AMENDABLE_TYPES)[:12])}, ...); "
        f"a new cylinder, pump or tank is architecture and goes back to the component planner instead."
    ),
    lambda g, ctx: f"For each of {g[0] if g else 'the extra components'}: either delete it and its edges, or "
                   f"declare it in plan_amendments with {{component, reason, required_by}}.",
)

_rule(
    "NB-INTERLOCK-CHAIN", Audience.BUILDER, [Audience.BUILDER], "topology_contract_check",
    ["Declared interlocks are not realized by a complete monitored input -> sensor -> controller -> "
     "valve signal path."],
    lambda ctx: (
        "An interlock needs FOUR things wired, in this exact shape:\n"
        "    1. the sensor's monitored input -- WHAT it measures. This is the step most often "
        "missed. For a pressure_switch or pressure_sensor: <cylinder>.A -> <sensor>.P with "
        "line='work'. For a position_sensor or limit_switch: <cylinder>.MECH -> <sensor>.MECH "
        "with line='mechanical' -- the cylinder's MECH port exists for exactly this and carries "
        "no flow;\n"
        "    2. sensor.OUT -> controller.IN1 with line='signal';\n"
        "    3. controller.OUT (or OUT1/OUT2) -> a directional valve's SOL_A / SOL_B / CMD port with "
        "line='signal';\n"
        f"    4. sensor type from {_lst(SENSOR_TYPES)} and controller type from {_lst(CONTROLLER_TYPES)}."
        if ctx.has_interlocks else None
    ),
    _fixed("Complete the signal chain. The missing edge is almost always the monitored input: wire "
           "<cylinder>.A -> <sensor>.P (line='work') for a pressure sensor, or <cylinder>.MECH -> "
           "<sensor>.MECH (line='mechanical') for a position sensor or limit switch. Then "
           "sensor.OUT -> controller.IN1 (line='signal'), and controller.OUT -> the interlocked "
           "valve's SOL_A or CMD port (line='signal')."),
)

# ---- sizing --------------------------------------------------------------- #
_rule(
    "SZ-CASES", Audience.SIZING, [Audience.SIZING], "sizing_plan_errors",
    ["Sizing plan has cylinders but no explicit operating cases.",
     "Cylinder '{}' has no sizing operating case.",
     "Cylinder '{}' produced no calculated operating-case result."],
    _always("Emit one operating_case for EVERY distinct motion or load state of EVERY cylinder: "
            "extend and retract separately, rapid and working segments separately, loaded and unloaded "
            "separately. Never collapse them into one governing number."),
    lambda g, ctx: f"Add operating_case entries for cylinder '{g[0] if g else '?'}' -- at minimum one extend "
                   f"and one retract, each with actuator_id='{g[0] if g else '?'}', a direction, a load_N and "
                   f"a speed or time target.",
)

def _motion_case_repair(groups: Sequence[str], ctx: RuleContext) -> str:
    motion, function_id = (groups + ("", ""))[:2]
    expected = phase_token(function_id, motion)
    cyl = _first_cylinder_for(ctx, function_id)
    return (
        f"Add an operating case with id and phase_id both exactly '{expected}', "
        f"actuator_id='{cyl}', the direction that motion drives, its load_N, its stroke_mm and a "
        f"speed or time target. A declared motion with no case is a motion the machine was never "
        f"sized to perform."
    )


_rule(
    "SZ-MOTION-COVER", Audience.SIZING, [Audience.SIZING], "sizing_plan_errors",
    ["Declared motion phase '{}' for function '{}' has no sizing operating case."],
    lambda ctx: (
        "Every motion phase the requirements declare needs its own operating case, named "
        "<function_id>_<motion phase name>. Declared motions for this machine:\n"
        + "\n".join(
            f"    {fn['id']}: "
            + ", ".join(str(m.get("name")) for m in (fn.get("motion_phases") or []) if m.get("name"))
            for fn in ctx.motion_functions if fn.get("motion_phases")
        )
        if any(fn.get("motion_phases") for fn in ctx.motion_functions) else None
    ),
    _motion_case_repair,
)

_rule(
    "SZ-STROKE", Audience.SIZING, [Audience.SIZING], "sizing_plan_errors",
    ["Cylinder '{}' has no explicit physical stroke in actuator_strokes_mm."],
    _always("actuator_strokes needs one entry per cylinder with stroke_mm > 0: the PHYSICAL end-to-end "
            "travel. Rapid and slow segments of one motion share a single stroke entry; extend and "
            "retract describe the same travel and are never added together."),
    lambda g, ctx: f"Add {{actuator_id: '{g[0] if g else '?'}', stroke_mm: <total physical travel>}} to "
                   f"actuator_strokes.",
)

_rule(
    "SZ-RAPID-LOAD", Audience.SIZING, [Audience.SIZING], ADVISORY_ONLY,
    [],
    _always(
        "A rapid/approach phase carries only the moving load -- mass, friction, and gravity if "
        "it lifts. It does NOT carry the process force. Put the process force on the working "
        "phase alone. Flow is area x speed and area is force / pressure, so repeating the "
        "process force on the fast phase multiplies both together: a 1500 kN clamp asked to "
        "close at 0.15 m/s at full tonnage demanded 1432 L/min, which no catalog can serve and "
        "no real machine does -- press and moulding machines close fast at near-zero force and "
        "build force slowly afterwards, which is why the two phases exist in the first place. "
        "If the rapid phase genuinely needs high force AND high speed, that is what a "
        "regenerative circuit, a prefill valve or a booster cylinder is for; say so in "
        "special_modes rather than sizing the pump for the product of the two."
    ),
    lambda g, ctx: "Set the rapid phase's load_N to the moving load only and leave the process "
                   "force on the working phase.",
)

_rule(
    "SZ-TARGET", Audience.SIZING, [Audience.SIZING], "sizing_plan_errors",
    ["Operating case '{}' has no target speed, time or flow; pump flow cannot be proved."],
    _always("Every operating case whose direction is not 'hold' or 'float' needs at least one of "
            "target_speed_m_s, target_time_s or target_flow_lpm. A 'hold' case instead needs "
            "hold_duration_s and allowable_drift_mm, which are what make the drift proof evaluable."),
    lambda g, ctx: f"Give case '{g[0] if g else '?'}' a target_speed_m_s (or target_time_s over its "
                   f"stroke_mm). If it is a static hold, set direction='hold' and give hold_duration_s.",
)

_rule(
    "SZ-PRESSURE", Audience.SIZING, [Audience.SIZING], "sizing_plan_errors",
    ["Sizing design pressure exceeds the hard system-pressure limit.",
     "Relief setting exceeds the hard system-pressure limit."],
    lambda ctx: (
        "system_design_pressure_bar and relief_setting_bar must both stay at or below the hard "
        "max_system_pressure. Pick the working pressure at roughly 85-92% of the ceiling: the relief "
        "valve's own flow override is added on top by the engine, so a setting at the ceiling "
        "guarantees the limit is exceeded while relieving."
    ),
    _fixed("Lower system_design_pressure_bar to about 0.9 x the stated max_system_pressure, and leave "
           "relief_setting_bar unset so the engine can place it with the override allowance."),
)

_rule(
    "SZ-ENGINE", Audience.SIZING, [Audience.SIZING], "sizing_result_errors",
    ["Sizing engine status is '{}', not 'complete'.",
     "No sizing result was produced for topology component(s): {}.",
     "Calculated system flow is zero despite required motion cases.",
     "Calculated shaft power is zero despite required motion cases."],
    _always("The sizing engine must reach status 'complete': every topology component gets a catalog "
            "part, and the motion cases must produce a non-zero system flow."),
    lambda g, ctx: "Read the per-component shortfalls in the sizing result. A flow shortfall usually means "
                   "the speed target is too high for the chosen bore -- lower the design pressure so a "
                   "larger bore is selected, or split the motion into rapid and working segments. A "
                   "pressure shortfall means the design pressure exceeds what that component class offers.",
)

# ---- simulation ----------------------------------------------------------- #
_rule(
    "SM-PHASE-JOIN", Audience.SIM, [Audience.SIZING, Audience.SIM],
    "simulation_plan_contract_check",
    ["Sizing operating case '{}' is not represented by a matching simulation phase."],
    _always(PHASE_NAMING),
    lambda g, ctx: f"Add a simulation phase whose `name` is exactly '{g[0] if g else '?'}' and whose "
                   f"actuator_ids contain that case's actuator_id. Do not rename the sizing case.",
)

def _cover_repair(groups: Sequence[str], ctx: RuleContext) -> str:
    """Name the exact phase that is missing, not the shape of its name."""
    if len(groups) >= 2:                                    # motion phase + function
        motion, function_id = groups[0], groups[1]
        expected = phase_token(function_id, motion)
        cyl = _first_cylinder_for(ctx, function_id)
        return (
            f"Add a phase named exactly '{expected}' with actuator_id='{cyl}', covering the declared "
            f"motion phase '{motion}' of function '{function_id}'. Rename an existing phase rather "
            f"than adding a duplicate if one already covers that motion under another name."
        )
    if groups:
        function_id = groups[0]
        cyl = _first_cylinder_for(ctx, function_id)
        return (
            f"Function '{function_id}' has no phase at all. Add one phase per declared motion of that "
            f"function, each with actuator_id='{cyl}' and named <function_id>_<motion phase name>."
        )
    return ("The solver produced nothing because the plan had no usable phases. Emit one phase per "
            "sizing operating case, named with that case's phase_id.")


_rule(
    "SM-PHASE-COVER", Audience.SIM, [Audience.SIM], "simulation_plan_contract_check",
    ["Function '{}' has no simulation phase.",
     "Declared motion phase '{}' for function '{}' is missing from the simulation plan.",
     "Simulation produced no phase results."],
    _always("Cover the full declared cycle: every function and every declared motion phase needs at "
            "least one simulation phase naming that function's cylinder."),
    _cover_repair,
)

_rule(
    "SM-PHASE-FIELDS", Audience.SIM, [Audience.SIM], "simulation_plan_contract_check",
    ["Simulation phase '{}' references non-cylinder actuator '{}'.",
     "Simulation phase '{}' holds unknown/non-cylinder actuator '{}'.",
     "Simulation phase '{}' cannot move and hold actuator '{}' simultaneously.",
     "Simulation result count does not match the framed phase count."],
    _always(
        "Phase field conventions:\n"
        "    moving phase: actuator_id = the cylinder that moves, driving_side 'cap' to extend / 'rod' "
        "to retract, load_N signed (resistive POSITIVE, aiding/overrunning NEGATIVE), stroke_mm > 0.\n"
        "    hold phase:   is_hold=true, stroke_mm=0.0, duration_s set, driving_side = the side carrying "
        "the load, load_N = the static holding load.\n"
        "    stall phase:  is_stall=true, load_N = the resisting force at stall, metered=false; it proves "
        "the relief caps the pressure and is excluded from the cycle.\n"
        "    An actuator may appear in actuator_ids OR held_actuator_ids of a phase, never both, and "
        "held actuators must be cylinders."
    ),
    lambda g, ctx: f"Fix phase '{g[0] if g else '?'}': actuator ids must name cylinders, and "
                   f"'{g[1] if len(g) > 1 else 'the actuator'}' must appear in either actuator_ids or "
                   f"held_actuator_ids, not both.",
)

_rule(
    "SM-HELD", Audience.SIM, [Audience.SIM], "simulation_plan_contract_check",
    ["Sequence step {} requires {} to remain held, but active phase(s) do not declare "
     "held_actuator_ids={}."],
    lambda ctx: (
        "The requirements declare an ordered sequence with preconditions. Any function named in a "
        "precondition must stay positively locked while the later function moves: list its cylinder in "
        "held_actuator_ids of every phase belonging to the later function."
        if ctx.sequence else None
    ),
    lambda g, ctx: f"Set held_actuator_ids={g[2] if len(g) > 2 else '[...]'} on every phase whose actuator "
                   f"belongs to the function that runs after sequence step {g[0] if g else '?'}.",
)

_rule(
    "SM-PHYSICS", Audience.SIZING, [Audience.SIM], "simulation_result_contract_check",
    ["Physics solver status is '{}', not 'complete'.",
     "Simulation did not complete every required cycle phase.",
     "Non-converged simulation phase(s): {}."],
    _always("A phase that does not converge is a design failure, not a reporting problem. The usual "
            "causes are a speed target the supply cannot deliver, an overrunning load with no "
            "actuator-side holding valve, or a metering valve wired so the flow it must pass runs "
            "backwards through it."),
    lambda g, ctx: "Check the per-phase solver diagnostics. 'infeasible' below half the target speed means "
                   "the pump or the valve is too small for that speed; 'runaway' means the overrunning "
                   "phase has no holding valve on the load-carrying side; 'cavitating' means the return "
                   "path is too restrictive.",
)


RULES_BY_ID = {rule.id: rule for rule in RULES}


# --------------------------------------------------------------------------- #
# public API                                                                   #
# --------------------------------------------------------------------------- #
def rules_for(audience: Audience) -> list[Rule]:
    return [rule for rule in RULES if audience in rule.audiences]


def rule_by_error(error: str) -> tuple[Rule | None, tuple[str, ...]]:
    """Find the rule that owns a rendered error string, and its captured holes."""
    for rule in RULES:
        match = rule.matches(error)
        if match:
            return rule, tuple(match.groups())
    return None, ()


def repair_for(error: str, ctx: RuleContext) -> str:
    rule, groups = rule_by_error(error)
    if rule is None:
        return "No registered repair; read the error and correct the named artifact."
    try:
        return rule.repair(groups, ctx)
    except Exception:  # pragma: no cover - a broken repair must not break the run
        return "No registered repair; read the error and correct the named artifact."


def owner_for(error: str) -> Audience | None:
    rule, _ = rule_by_error(error)
    return rule.owner if rule else None


def render_card(audience: Audience, ctx: RuleContext, *, max_chars: int = 7000) -> str:
    """The standing rules this agent can violate, for this particular machine."""
    lines: list[str] = [
        "=== CONTRACT RULES (machine-checked; a single violation rejects your output) ==="
    ]
    for rule in rules_for(audience):
        try:
            body = rule.text(ctx)
        except Exception:  # pragma: no cover - defensive
            body = None
        if not body:
            continue
        first, *rest = body.split("\n")
        lines.append(f"[{rule.id}] {first}")
        lines.extend(f"    {line.strip()}" if line.strip() else "" for line in rest)
    lines.append("=== END CONTRACT RULES ===")
    card = "\n".join(lines)
    if len(card) > max_chars:  # pragma: no cover - budget guard
        # Truncation drops rules the output is still judged against, so it must
        # at least honour the budget it was given: reserving a fixed 40
        # characters for a 48-character suffix returned a card longer than the
        # limit, which is how the guard came to be exceeded silently.
        suffix = "\n... (card truncated)\n=== END CONTRACT RULES ==="
        card = card[: max(0, max_chars - len(suffix))].rstrip() + suffix
    return card


def context_from_state(state: dict) -> RuleContext:
    """Build a RuleContext from the LangGraph state, whatever stage it is at."""
    requirements = state.get("requirements")
    if hasattr(requirements, "model_dump"):
        requirements = requirements.model_dump()
    return RuleContext(
        requirements=requirements if isinstance(requirements, dict) else {},
        component_plan=state.get("component_plan"),
        topology=state.get("topology"),
        sizing_plan=state.get("sizing_plan"),
        sizing=state.get("sizing"),
        simulation_plan=state.get("simulation_plan"),
    )
