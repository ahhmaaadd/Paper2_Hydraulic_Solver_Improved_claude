from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from component_catalog import CATALOG


CANONICAL_PORTS: dict[str, tuple[str, ...]] = {
    "pump": ("P", "T"), "tank": ("T",), "relief_valve": ("P", "T"),
    "dcv": ("P", "T", "A", "B", "SOL_A", "SOL_B"),
    "proportional_dcv": ("P", "T", "A", "B", "CMD"),
    # MECH is the mechanical mounting point for a position sensor or limit
    # switch.  It never carries flow -- edges onto it are line='mechanical' and
    # are skipped when the hydraulic nets are built.
    "servo_valve": ("P", "T", "A", "B", "CMD"), "cylinder": ("A", "B", "MECH"),
    "pipe": ("in", "out"), "flow_control_valve": ("P", "A"),
    "pressure_comp_flow_control": ("A", "B"), "counterbalance_valve": ("V", "C", "X"),
    "pilot_check_valve": ("V", "C", "X"), "hose_rupture_valve": ("V", "C"),
    "prefill_valve": ("T", "C", "X"),
    "pressure_reducing_valve": ("P", "A", "T"), "sequence_valve": ("P", "A", "Y"),
    "unloading_valve": ("P", "T", "X"), "decompression_valve": ("P", "T"),
    "check_valve": ("P", "A"), "shuttle_valve": ("A", "B", "OUT"),
    "priority_valve": ("P", "CF", "EF"), "flow_divider_combiner": ("P", "A", "B"),
    "filter": ("in", "out"), "cooler": ("in", "out"),
    "accumulator": ("P",), "accumulator_safety_block": ("P", "A", "T"),
    "pressure_switch": ("P", "OUT"), "pressure_sensor": ("P", "OUT"),
    "position_sensor": ("MECH", "OUT"), "limit_switch": ("MECH", "OUT"),
    "controller": ("IN1", "IN2", "OUT"), "safety_controller": ("IN1", "IN2", "OUT1", "OUT2"),
    "logic_valve": ("P", "A", "X"),
}


#: Two-port elements that legitimately sit in series on a work line, between a
#: directional valve and its actuator.  A walk that is tracing "what really
#: feeds this cylinder" must pass through these; a directional valve is never
#: one of them, because crossing one puts you on a different line entirely.
SERIES_PASS_THROUGH = frozenset({
    "counterbalance_valve", "pilot_check_valve", "hose_rupture_valve",
    "flow_control_valve", "pressure_comp_flow_control", "check_valve",
    "pipe", "filter", "cooler", "sequence_valve", "pressure_reducing_valve",
})


class UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def add(self, item: str) -> None:
        self.parent.setdefault(item, item)

    def find(self, item: str) -> str:
        self.add(item)
        if self.parent[item] != item:
            self.parent[item] = self.find(self.parent[item])
        return self.parent[item]

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb: self.parent[rb] = ra


@dataclass
class Branch:
    id: str
    component_id: str
    component_type: str
    n1: str
    n2: str
    kind: str
    params: dict[str, Any] = field(default_factory=dict)
    q_min: float = -1_000.0
    q_max: float = 1_000.0


@dataclass
class CompiledNetwork:
    port_net: dict[str, str]
    reference_nets: set[str]
    branches: list[Branch]
    cylinder_id: str
    cylinder_a_net: str
    cylinder_b_net: str
    cylinder_params: dict[str, Any]
    direction: str
    load_N: float
    stroke_mm: float
    target_speed_m_s: float | None
    target_flow_lpm: float | None
    pressure_limit_bar: float
    pump_pressure_net: str | None
    holding_at_actuator: bool
    warnings: list[str] = field(default_factory=list)
    is_stall: bool = False


# How far past its catalog flow rating a branch may be driven before the solver
# treats the bound as physical.  Wide enough that a marginally over-flowed line
# still solves (and is then judged by the catalog check, which can say by how
# much), narrow enough that the box constraint still regularises the solve.
FLOW_BOUND_HEADROOM = 4.0


def _selected(sizing: dict) -> dict[str, dict[str, Any]]:
    out = {}
    for item in sizing.get("components", []) or []:
        params = dict(item.get("selected_params") or {})
        params["_selected_key"] = item.get("selected_key")
        params["_achieved"] = item.get("achieved") or {}
        out[item.get("component_id")] = params
    return out


def _catalog_ports(selected_key: str | None, comp_type: str) -> tuple[str, ...]:
    if selected_key and selected_key in CATALOG:
        return tuple(CATALOG[selected_key].get("ports") or CANONICAL_PORTS.get(comp_type, ()))
    return CANONICAL_PORTS.get(comp_type, ())


def _k(params: dict, default_dp: float = 3.0) -> float:
    q = params.get("max_flow_lpm") or params.get("q_nom_lpm_at_dp10") or 100.0
    dp = params.get("rated_flow_DP_bar") or params.get("dp_nom_per_edge_bar") or default_dp
    return float(dp) / max(float(q) ** 2, 1e-12)


def _pressure_limit(requirements: dict, sizing: dict) -> float:
    q = ((requirements.get("global_constraints") or {}).get("max_system_pressure") or {})
    if q.get("value") is not None and str(q.get("unit", "bar")).lower() == "bar":
        return float(q["value"])
    return float(sizing.get("max_system_pressure_bar") or sizing.get("system_design_pressure_bar") or 250.0)


def compile_network(topology: dict, sizing: dict, phase: dict, requirements: dict) -> CompiledNetwork:
    components = {c["id"]: c for c in topology.get("components", []) or []}
    selected = _selected(sizing)
    uf = UnionFind()
    ports_by_id: dict[str, tuple[str, ...]] = {}
    for cid, comp in components.items():
        ports = set(_catalog_ports(selected.get(cid, {}).get("_selected_key"), comp.get("comp_type", "")))
        for cn in topology.get("connections", []) or []:
            if cn.get("from_component") == cid: ports.add(str(cn.get("from_port")))
            if cn.get("to_component") == cid: ports.add(str(cn.get("to_port")))
        ports_by_id[cid] = tuple(ports)
        for port in ports: uf.add(f"{cid}.{port}")
    for cn in topology.get("connections", []) or []:
        if cn.get("line") in {"signal", "mechanical"}:
            continue
        a = f"{cn['from_component']}.{cn['from_port']}"
        b = f"{cn['to_component']}.{cn['to_port']}"
        if cn["from_component"] not in components or cn["to_component"] not in components:
            raise ValueError(f"connection references undefined component: {cn}")
        uf.union(a, b)
    roots: dict[str, str] = {}
    port_net: dict[str, str] = {}
    for port in uf.parent:
        root = uf.find(port)
        if root not in roots: roots[root] = f"n{len(roots)}"
        port_net[port] = roots[root]
    references = {
        port_net[f"{cid}.{port}"]
        for cid, comp in components.items() if comp.get("comp_type") == "tank"
        for port in ports_by_id[cid] if f"{cid}.{port}" in port_net
    }
    if not references:
        raise ValueError("network has no tank/reference-pressure node")

    cyl_id = phase.get("actuator_id") or next(iter(phase.get("actuator_ids") or []), None)
    if not cyl_id or components.get(cyl_id, {}).get("comp_type") != "cylinder":
        raise ValueError(f"phase actuator {cyl_id!r} is not a topology cylinder")
    try:
        a_net, b_net = port_net[f"{cyl_id}.A"], port_net[f"{cyl_id}.B"]
    except KeyError as exc:
        raise ValueError(f"cylinder {cyl_id} must have connected A and B ports") from exc
    cyl_params = selected.get(cyl_id, {})
    if not cyl_params.get("bore_mm"):
        raise ValueError(f"cylinder {cyl_id} has no selected bore")
    direction = "extend" if phase.get("driving_side", "cap") == "cap" else "retract"
    returning_net = b_net if direction == "extend" else a_net
    states = phase.get("component_states") or {}
    q_target = phase.get("target_flow_lpm")
    if q_target is None:
        for case in sizing.get("operating_cases", []) or []:
            if case.get("phase_id") == phase.get("name") or case.get("id") == phase.get("name"):
                q_target = case.get("required_inlet_flow_lpm") or case.get("target_flow_lpm")
                break
    branches: list[Branch] = []
    pump_p_net = None
    relief_setting = None
    for item in sizing.get("components", []) or []:
        if item.get("comp_type") == "relief_valve":
            relief_setting = (item.get("achieved") or {}).get("setting_bar")

    def net(cid: str, port: str) -> str:
        key = f"{cid}.{port}"
        if key not in port_net: raise ValueError(f"unconnected or unknown port {key}")
        return port_net[key]

    # ------------------------------------------------------------------ #
    # Which directional valves this phase actually commands.
    #
    # The phase names the actuator(s) that move.  A valve serves one of them
    # if it carries that actuator's function, or -- when the function labels
    # are missing -- if one of its work ports lands on that cylinder's own
    # net.  Everything else is idle and stays centred.  `held_actuator_ids`
    # are deliberately excluded: a held axis is held, not driven.
    # ------------------------------------------------------------------ #
    active_actuators = {phase.get("actuator_id"), *(phase.get("actuator_ids") or [])} - {None}
    active_functions = {
        components.get(a, {}).get("function_id")
        for a in active_actuators
    } - {None, "system"}
    active_nets = set()
    for a in active_actuators:
        for port in ("A", "B"):
            n = port_net.get(f"{a}.{port}")
            if n is not None:
                active_nets.add(n)
    # Widen through the elements that legitimately sit between a directional
    # valve and its cylinder -- holding valves, metering valves, hoses -- so a
    # valve is not judged idle merely because a counterbalance cartridge is in
    # the way.  Directional valves are never traversed: reaching a cylinder
    # *through another axis's valve* does not make this valve that axis's.
    _PASS_THROUGH = SERIES_PASS_THROUGH
    for _ in range(len(components)):
        grown = False
        for other_id, other in components.items():
            if other.get("comp_type") not in _PASS_THROUGH:
                continue
            nets = {port_net.get(f"{other_id}.{port}")
                    for port in CANONICAL_PORTS.get(other.get("comp_type"), ())} - {None}
            if nets & active_nets and not nets <= active_nets:
                active_nets |= nets
                grown = True
        if not grown:
            break

    def commanded_valve(valve_id: str) -> bool:
        fid = components.get(valve_id, {}).get("function_id")
        if fid and fid not in ("system", "shared"):
            return fid in active_functions
        # No usable function label: fall back to whether a work port of this
        # valve reaches an active cylinder directly.
        return any(
            port_net.get(f"{valve_id}.{port}") in active_nets for port in ("A", "B")
        )

    for cid, comp in components.items():
        typ = comp.get("comp_type")
        p = selected.get(cid, {})
        rated_flow = float(p.get("max_flow_lpm") or p.get("flow_at_1450rpm_lpm") or 1_000.0)
        # A valve's catalog flow rating is a RESTRICTION, not a wall.  Passing
        # 105 L/min through a 100 L/min cartridge costs extra pressure drop; it
        # does not make the circuit unsolvable.  Used as a hard box constraint,
        # the flow variable pinned at the rating, the residual could not clear,
        # and an over-flowed line was reported as `infeasible` -- an opaque
        # verdict that hid the one fact worth knowing, which is by how much the
        # part is over-flowed.  The orifice law already limits the flow through
        # its pressure drop; whether the part is adequate is the catalog check's
        # question, and it is asked with the solved flow in hand.
        qmax = rated_flow * FLOW_BOUND_HEADROOM
        if typ == "pump":
            q = float((p.get("_achieved") or {}).get("flow_lpm") or p.get("flow_at_1450rpm_lpm") or 0.0)
            if p.get("variable_displacement") and q_target is not None: q = min(q, float(q_target))
            # In a concurrent phase this axis only receives its share of a
            # shared fixed supply; a variable pump already follows demand.
            share = phase.get("supply_share")
            if share is not None and not p.get("variable_displacement"):
                q *= float(share)
            branches.append(Branch(cid, cid, typ, net(cid, "T"), net(cid, "P"), "flow_source", {"q_set": q}, 0.0, max(qmax, q, 1.0)))
            pump_p_net = net(cid, "P")
        elif typ == "relief_valve":
            setting = float(relief_setting or p.get("cracking_pressure_bar") or _pressure_limit(requirements, sizing))
            branches.append(Branch(cid, cid, typ, net(cid, "P"), net(cid, "T"), "relief", {"setting_bar": setting, "k": _k(p)}, 0.0, qmax))
        elif typ in ("dcv", "proportional_dcv", "servo_valve"):
            state = states.get(cid)
            if not state:
                # A valve the phase does not name is NOT commanded.  Defaulting it
                # to the phase direction opened every idle axis's valve wide, so a
                # machine with three axes had three valves passing supply while
                # only one cylinder could accept it.  The surplus had nowhere to
                # go, KCL could not balance, and the solve was reported as an
                # `infeasible` phase -- a numerical artefact read as a design
                # failure.  An uncommanded spool is centred; only a valve serving
                # an actuator that actually moves in this phase follows the
                # direction.  A centre that unloads the pump is not assumed for an
                # idle valve, because in these parallel circuits that would dump
                # the supply and starve the axis that is moving; a genuinely
                # open-centre design must say so through `component_states`.
                if commanded_valve(cid) and not phase.get("is_hold"):
                    state = "extend" if direction == "extend" else "retract"
                else:
                    state = str(p.get("spool_centre") or "closed_centre")
                    if state in ("open_centre", "tandem_centre") and not phase.get("is_hold"):
                        state = "closed_centre"
            pairs = []
            if state in ("extend", "p_a_b_t"): pairs = [("P", "A"), ("B", "T")]
            elif state in ("retract", "p_b_a_t"): pairs = [("P", "B"), ("A", "T")]
            elif state in ("regenerative", "regen"): pairs = [("P", "A"), ("B", "A")]
            elif state in ("open_centre", "tandem_centre"): pairs = [("P", "T")]
            elif state in ("float", "float_centre"): pairs = [("A", "T"), ("B", "T")]
            # A proportional or servo valve under closed-loop command is a
            # commanded metering element, not a fixed orifice: its spool is
            # positioned to pass the demanded flow.  Modelling it as a plain
            # resistance makes every axis run at whatever the supply pushes
            # through, which is exactly what the synchronisation and
            # load-independence requirements forbid.  The supply-side edge
            # therefore meters to the phase target when one is known.
            commanded = (
                typ in ("proportional_dcv", "servo_valve")
                and q_target is not None
                and state in ("extend", "p_a_b_t", "retract", "p_b_a_t")
                and not phase.get("is_hold")
            )
            for idx, (x, y) in enumerate(pairs):
                supply_edge = x == "P"
                if commanded and supply_edge:
                    branches.append(Branch(
                        f"{cid}:{x}-{y}", cid, typ, net(cid, x), net(cid, y), "meter",
                        {"q_set": float(min(float(q_target), qmax)), "k": _k(p)}, 0.0, qmax,
                    ))
                else:
                    branches.append(Branch(f"{cid}:{x}-{y}", cid, typ, net(cid, x), net(cid, y), "resistance", {"k": _k(p)}, -qmax, qmax))
        elif typ in ("pipe", "filter", "cooler"):
            x, y = ("in", "out")
            k_lin = float(p.get("R_pipe_bar_per_lpm") or p.get("resistance_bar_per_lpm") or 0.0)
            branches.append(Branch(cid, cid, typ, net(cid, x), net(cid, y), "linear" if k_lin else "resistance", {"R": k_lin, "k": _k(p, 1.0)}, -qmax, qmax))
        elif typ in ("flow_control_valve", "pressure_comp_flow_control"):
            x, y = (("P", "A") if typ == "flow_control_valve" else ("A", "B"))
            kind = "meter" if phase.get("metered") and q_target is not None else "resistance"
            # A throttle meters in its controlled direction and is a plain
            # orifice in the other; it is not a one-way element.  Pinning it at
            # q >= 0 left the metering valve of an IDLE line unable to take any
            # flow while its parallel bypass check passed the whole return, so
            # the two branches could not balance: the check needed ~0.5 bar more
            # drop than the node pair could provide.  The residual never fell
            # below tolerance and the phase was reported `infeasible` while the
            # actuator was hitting its speed target exactly.  The same
            # complementarity form yields dp = k*q*|q| for q < 0, which is the
            # orifice law, so only the bound has to change.
            branches.append(Branch(cid, cid, typ, net(cid, x), net(cid, y), kind, {"q_set": float(q_target or qmax), "k": _k(p, 5.0)}, -qmax, qmax))
        elif typ in ("check_valve",):
            branches.append(Branch(cid, cid, typ, net(cid, "P"), net(cid, "A"), "check", {"crack_bar": p.get("cracking_pressure_bar", 0.5), "k": _k(p, 3.0)}, 0.0, qmax))
        elif typ in ("counterbalance_valve", "pilot_check_valve", "hose_rupture_valve"):
            n_v, n_c = net(cid, "V"), net(cid, "C")
            # A load-holding cartridge conducts BOTH ways, by two different
            # internal paths, and it is one physical part with two branches --
            # not one branch whose direction has to be guessed.
            #
            #   V -> C  free flow through the integral check: this is how the
            #           actuator is driven in the direction the valve protects.
            #   C -> V  the load-holding path: closed until the setting is
            #           reached or the pilot opens it.
            #
            # Compiling only one of the two, chosen by asking which side sat
            # nearer the cylinder, meant a cartridge read as return-facing could
            # pass nothing at all in the powered direction.  A counterbalance on
            # the cap side of a lift then blocked the raise stroke as well as the
            # lower stroke, and both phases were reported `infeasible` -- a model
            # artefact indistinguishable from a genuinely undersized circuit.
            #
            # Both paths are emitted, each on its own half of the flow axis, so
            # the complementarity conditions decide which one conducts instead of
            # a topological guess deciding it in advance.  A single dead-band
            # branch would express the same element with one unknown, but its
            # kink falls exactly on a counterbalance's operating point during a
            # controlled lowering, where the solve then stalls; the smooth
            # Fischer-Burmeister pair converges there.
            setting = (p.get("_achieved") or {}).get("setting_bar") or p.get("setting_bar") or p.get("check_cracking_bar") or p.get("cracking_pressure_bar") or 1.0
            shared = {"crack_bar": float(p.get("check_cracking_bar", 1.0)), "setting_bar": float(setting),
                      "pilot_ratio": float(p.get("pilot_ratio") or p.get("pilot_area_ratio") or 0.0),
                      "pilot_net": port_net.get(f"{cid}.X"), "k": _k(p, 5.0)}
            branches.append(Branch(f"{cid}:free", cid, typ, n_v, n_c, "check",
                                   dict(shared), 0.0, qmax))
            branches.append(Branch(f"{cid}:hold", cid, typ, n_v, n_c, "counterbalance_reverse",
                                   dict(shared), -qmax, 0.0))
        elif typ == "prefill_valve":
            # During rapid approach the cap side is filled from the tank through
            # this valve, so the cylinder can move much faster than pump flow
            # alone would allow.  It is a low-loss check from tank to cylinder;
            # when the phase pilots it open (pressing/decompression/return) the
            # same path conducts in reverse.
            n_t, n_c = net(cid, "T"), net(cid, "C")
            state = states.get(cid)
            piloted_open = str(state or "").lower() in {"open", "piloted", "discharge", "decompress"}
            kind = "resistance" if piloted_open else "check"
            branches.append(Branch(
                cid, cid, typ, n_t, n_c, kind,
                {"crack_bar": float(p.get("check_cracking_bar") or 0.15), "k": _k(p, 0.5)},
                -qmax if piloted_open else 0.0, qmax,
            ))
        elif typ in ("sequence_valve", "logic_valve"):
            branches.append(Branch(cid, cid, typ, net(cid, "P"), net(cid, "A"), "sequence", {"setting_bar": p.get("setting_bar", 50.0), "k": _k(p)}, 0.0, qmax))
        elif typ == "decompression_valve":
            # A decompression valve is COMMANDED, not pressure-triggered: it is
            # opened for the controlled release at the top of the cycle and is
            # shut for every other phase.  Modelling it as a permanently live
            # relief made it a hole in the work line -- a catalog part cracking
            # at 20 bar sat on a line that needs 50 bar to lift the load, so it
            # passed the entire pump flow straight to tank and the axis could
            # never move, in every phase of the cycle.
            #
            # It contributes a branch only when this phase says it is open.
            state = str(states.get(cid) or "").lower()
            if state in ("open", "active", "decompress", "decompressing", "venting", "on"):
                branches.append(Branch(
                    cid, cid, typ, net(cid, "P"), net(cid, "T"), "relief",
                    {"setting_bar": float(p.get("setting_bar") or 0.0), "k": _k(p)}, 0.0, qmax,
                ))
        elif typ == "unloading_valve":
            # An unloading valve genuinely is pressure-triggered -- it dumps the
            # pump once the accumulator is charged -- but it unloads at the
            # SYSTEM setting, so an omitted rating must default there and not to
            # an arbitrary 50 bar that opens during normal work.
            setting = p.get("setting_bar") or relief_setting or _pressure_limit(requirements, sizing)
            branches.append(Branch(cid, cid, typ, net(cid, "P"), net(cid, "T"), "relief",
                                   {"setting_bar": float(setting), "k": _k(p)}, 0.0, qmax))
        elif typ == "pressure_reducing_valve":
            branches.append(Branch(cid, cid, typ, net(cid, "P"), net(cid, "A"), "resistance", {"k": _k(p)}, 0.0, qmax))
        elif typ == "accumulator_safety_block":
            branches.append(Branch(cid, cid, typ, net(cid, "P"), net(cid, "A"), "resistance", {"k": _k(p, 1.0)}, -qmax, qmax))
        elif typ == "priority_valve":
            controlled = float(p.get("controlled_flow_lpm") or q_target or qmax / 2.0)
            branches.append(Branch(f"{cid}:priority", cid, typ, net(cid, "P"), net(cid, "CF"), "meter",
                                   {"q_set": min(controlled, qmax)}, 0.0, qmax))
            branches.append(Branch(f"{cid}:excess", cid, typ, net(cid, "P"), net(cid, "EF"), "resistance",
                                   {"k": _k(p, 3.0)}, 0.0, qmax))
        elif typ == "flow_divider_combiner":
            ratio = float(p.get("split_ratio") or 0.5)
            branches.append(Branch(f"{cid}:A", cid, typ, net(cid, "P"), net(cid, "A"), "resistance",
                                   {"k": _k(p, 5.0)}, 0.0, qmax))
            branches.append(Branch(f"{cid}:B", cid, typ, net(cid, "P"), net(cid, "B"), "divider_ratio",
                                   {"paired_branch": f"{cid}:A", "ratio": ratio}, 0.0, qmax))

    adjacent_holding = False
    for cn in topology.get("connections", []) or []:
        left = (cn.get("from_component"), cn.get("from_port"), cn.get("to_component"), cn.get("to_port"))
        right = (cn.get("to_component"), cn.get("to_port"), cn.get("from_component"), cn.get("from_port"))
        for c0, port0, c1, port1 in (left, right):
            protected_net = port_net.get(f"{c0}.{port0}")
            correct_side = protected_net in ({a_net, b_net} if phase.get("is_hold") else {returning_net})
            if c0 == cyl_id and correct_side and components.get(c1, {}).get("comp_type") in {"counterbalance_valve", "pilot_check_valve", "hose_rupture_valve"} and port1 == "C":
                adjacent_holding = True

    return CompiledNetwork(
        port_net, references, branches, cyl_id, a_net, b_net, cyl_params, direction,
        float(phase.get("load_N", 0.0)), float(phase.get("stroke_mm", 0.0)),
        phase.get("target_speed_m_s"), q_target, _pressure_limit(requirements, sizing),
        pump_p_net, adjacent_holding, is_stall=bool(phase.get("is_stall")),
    )
