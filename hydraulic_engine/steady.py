from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.optimize import least_squares

from .network import Branch, CompiledNetwork
from .types import Diagnostic, SolveStatus


def _phi(a: float, b: float) -> float:
    """Fischer-Burmeister complementarity function for a >= 0, b >= 0, a*b=0."""
    return math.sqrt(a * a + b * b + 1e-18) - a - b


def _area(bore_mm: float, rod_mm: float = 0.0) -> tuple[float, float]:
    cap = math.pi * (bore_mm / 1000.0) ** 2 / 4.0
    ann = cap - math.pi * (rod_mm / 1000.0) ** 2 / 4.0
    return cap, ann


def solve_steady(net: CompiledNetwork) -> dict[str, Any]:
    active_nets = {net.cylinder_a_net, net.cylinder_b_net}
    for b in net.branches: active_nets.update((b.n1, b.n2))
    pressure_nets = sorted(active_nets - net.reference_nets)
    p_index = {n: i for i, n in enumerate(pressure_nets)}
    q_offset = len(pressure_nets)
    q_index = {b.id: q_offset + i for i, b in enumerate(net.branches)}
    v_index = q_offset + len(net.branches)
    nvar = v_index + 1
    q_scale = max([abs(float(b.params.get("q_set", 0.0))) for b in net.branches] + [10.0])
    p_scale = max(net.pressure_limit_bar, 50.0)
    cap, ann = _area(float(net.cylinder_params["bore_mm"]), float(net.cylinder_params.get("rod_mm", 0.0)))
    sign = 1.0 if net.direction == "extend" else -1.0

    def pressure(x: np.ndarray, node: str | None) -> float:
        if node is None or node in net.reference_nets: return 0.0
        # A pilot line can tap a net that carries no branch in this phase -- the
        # work line of an axis whose directional valve is centred, for instance.
        # Such a net is not an unknown of this solve, and it is not pressurised
        # either: reading it as tank pressure is the physically right answer and
        # keeps one axis's idle hardware from aborting another axis's solve.
        index = p_index.get(node)
        return 0.0 if index is None else float(x[index])

    residual_names = [f"kcl:{n}" for n in pressure_nets] + [f"branch:{b.id}" for b in net.branches] + [f"force:{net.cylinder_id}"]

    def residual(x: np.ndarray) -> np.ndarray:
        kcl = {n: 0.0 for n in pressure_nets}
        branch_r = []
        for b in net.branches:
            q = float(x[q_index[b.id]])
            p1, p2 = pressure(x, b.n1), pressure(x, b.n2)
            dp = p1 - p2
            if b.n1 in kcl: kcl[b.n1] -= q
            if b.n2 in kcl: kcl[b.n2] += q
            kind = b.kind
            if kind == "flow_source":
                r = (q - float(b.params.get("q_set", 0.0))) / q_scale
            elif kind == "linear":
                r = (dp - float(b.params.get("R", 0.0)) * q) / p_scale
            elif kind == "resistance":
                r = (dp - float(b.params.get("k", 0.0)) * q * abs(q)) / p_scale
            elif kind == "meter":
                # A metering element LIMITS flow; it cannot force it.  Modelling
                # it as q == q_set made it a flow source in the middle of the
                # circuit: whenever the line had to carry anything other than the
                # valve's setting the network was over-determined, no solution
                # existed, and the phase was reported `infeasible` even though the
                # cylinder was reaching its target speed.
                #
                # The real element has two regimes, exactly one of which is active:
                #   * below the setting it is wide open and behaves as an orifice,
                #     so q < q_set and dp == k*q|q|;
                #   * at the setting it regulates, holding q == q_set and taking
                #     the surplus pressure, so dp >= k*q|q|.
                # That is the complementarity (q_set - q) >= 0, (dp - k*q|q|) >= 0,
                # with at least one of them zero -- the same Fischer-Burmeister
                # form already used for the relief and check valves.
                q_set = float(b.params.get("q_set", 0.0))
                headroom = (q_set - q) / q_scale
                excess_dp = (dp - float(b.params.get("k", 0.0)) * q * abs(q)) / p_scale
                r = _phi(headroom, excess_dp)
            elif kind == "relief":
                a = q / q_scale
                bcomp = (float(b.params["setting_bar"]) + float(b.params.get("k", 0.0)) * q * q - dp) / p_scale
                r = _phi(a, bcomp)
            elif kind in ("check", "sequence"):
                threshold = float(b.params.get("crack_bar", b.params.get("setting_bar", 0.5)))
                a = q / q_scale
                bcomp = (threshold + float(b.params.get("k", 0.0)) * q * q - dp) / p_scale
                r = _phi(a, bcomp)
            elif kind == "counterbalance_reverse":
                reverse_q = -q
                pilot = pressure(x, b.params.get("pilot_net"))
                effective = max(float(b.params.get("crack_bar", 1.0)), float(b.params["setting_bar"]) - float(b.params.get("pilot_ratio", 0.0)) * pilot)
                reverse_dp = p2 - p1
                a = reverse_q / q_scale
                bcomp = (effective + float(b.params.get("k", 0.0)) * reverse_q * reverse_q - reverse_dp) / p_scale
                r = _phi(a, bcomp)
            elif kind == "divider_ratio":
                paired = float(x[q_index[b.params["paired_branch"]]])
                ratio = min(max(float(b.params.get("ratio", 0.5)), 1e-6), 1.0 - 1e-6)
                r = (q - paired * (1.0 - ratio) / ratio) / q_scale
            else:
                r = dp / p_scale
            branch_r.append(r)
        v = float(x[v_index])
        q_a = cap * v * 60_000.0
        q_b = -ann * v * 60_000.0
        if net.cylinder_a_net in kcl: kcl[net.cylinder_a_net] -= q_a
        if net.cylinder_b_net in kcl: kcl[net.cylinder_b_net] -= q_b
        p_a, p_b = pressure(x, net.cylinder_a_net), pressure(x, net.cylinder_b_net)
        hydraulic_force = (p_a * cap - p_b * ann) * 100_000.0
        if net.is_stall:
            # A stall test asks what the circuit does against a load it is not
            # meant to move, so the force balance has no solution by
            # construction.  Leaving it in the residual made the optimiser trade
            # every other equation against it: it pushed the actuator port up to
            # whatever the surrounding cartridges' dead bands allowed, purely to
            # shrink a residual that can never reach zero, and the reported peak
            # pressure drifted past the very limit the phase exists to check.
            # The physical statement is simply that the actuator does not move.
            force_r = v / max(abs(float(net.target_speed_m_s or 0.0)), 0.1)
        else:
            force_r = (sign * hydraulic_force - net.load_N) / max(abs(net.load_N), 1_000.0)
        return np.array([kcl[n] / q_scale for n in pressure_nets] + branch_r + [force_r], dtype=float)

    x0 = np.zeros(nvar)
    load_pressure = abs(net.load_N) / max(cap if sign > 0 else ann, 1e-12) / 100_000.0
    for node in pressure_nets: x0[p_index[node]] = min(max(load_pressure + 10.0, 5.0), net.pressure_limit_bar)
    for b in net.branches: x0[q_index[b.id]] = min(max(float(b.params.get("q_set", 0.0)), b.q_min), b.q_max)
    default_v = (float(net.target_flow_lpm or q_scale) / 60_000.0) / (cap if sign > 0 else ann)
    x0[v_index] = sign * abs(float(net.target_speed_m_s or default_v))
    lower = np.full(nvar, -np.inf); upper = np.full(nvar, np.inf)
    for node in pressure_nets:
        lower[p_index[node]] = -0.9
        upper[p_index[node]] = max(net.pressure_limit_bar * 1.25, 20.0)
    for b in net.branches:
        lower[q_index[b.id]], upper[q_index[b.id]] = b.q_min, b.q_max
    vmax = max(abs(float(net.target_speed_m_s or 0.0)) * 5.0, 2.0)
    if sign > 0: lower[v_index], upper[v_index] = 0.0, vmax
    else: lower[v_index], upper[v_index] = -vmax, 0.0
    x0 = np.minimum(np.maximum(x0, lower + 1e-10), upper - 1e-10)
    try:
        result = least_squares(residual, x0, bounds=(lower, upper), method="trf", x_scale="jac", max_nfev=2_000,
                               ftol=1e-10, xtol=1e-10, gtol=1e-10)
        rvec = residual(result.x)
        max_r = float(np.max(np.abs(rvec))) if len(rvec) else 0.0
        # A trust-region solve on a complementarity system often stops on ftol
        # while the residual is still just above tolerance -- physically a
        # fraction of a bar, but enough to be reported as a failed phase.
        # Restarting from the incumbent point re-forms the trust region and
        # usually completes the descent.  This changes only convergence
        # reporting, never the accepted tolerance.
        for _ in range(3):
            if max_r <= 1e-5:
                break
            polished = least_squares(residual, result.x, bounds=(lower, upper), method="trf",
                                     x_scale="jac", max_nfev=2_000, ftol=1e-12, xtol=1e-12, gtol=1e-12)
            polished_r = residual(polished.x)
            polished_max = float(np.max(np.abs(polished_r))) if len(polished_r) else 0.0
            if polished_max >= max_r:
                break
            result, rvec, max_r = polished, polished_r, polished_max
        converged = bool(max_r <= 1e-5)
        diag = Diagnostic(converged, float(np.linalg.norm(rvec)), max_r, int(result.nfev), str(result.message),
                          residuals={k: float(v) for k, v in zip(residual_names, rvec)})
    except Exception as exc:  # numerical failure must be an explicit result
        diag = Diagnostic(False, message=f"{type(exc).__name__}: {exc}")
        return {"status": SolveStatus.SOLVER_ERROR.value, "diagnostics": diag.to_dict(), "cycle_complete": False}

    pmap = {n: round(pressure(result.x, n), 6) for n in sorted(active_nets)}
    qmap = {b.id: round(float(result.x[q_index[b.id]]), 6) for b in net.branches}
    v_signed = float(result.x[v_index])
    speed = abs(v_signed)
    phase_time = (net.stroke_mm / 1_000.0) / speed if speed > 1e-9 and net.stroke_mm > 0 else (0.0 if net.stroke_mm <= 0 else None)
    # A fixed absolute threshold misreports numerical dust as a lifted relief on
    # large-flow circuits.  Scale the threshold to the flow magnitude of the
    # problem, and also require the node pressure to have actually reached the
    # valve setting before declaring it open.
    relief_threshold = max(1e-4, 1e-4 * q_scale)
    relief_open = False
    for b in net.branches:
        if b.kind != "relief":
            continue
        if qmap[b.id] <= relief_threshold:
            continue
        setting = float(b.params.get("setting_bar", 0.0))
        dp = pressure(result.x, b.n1) - pressure(result.x, b.n2)
        if dp >= setting * 0.98:
            relief_open = True
            break
    min_p = min(pmap.values(), default=0.0)
    overrunning = net.load_N < 0
    if not converged:
        status = SolveStatus.INFEASIBLE
    elif min_p <= -0.8:
        status = SolveStatus.CAVITATING
    elif overrunning and not net.holding_at_actuator:
        status = SolveStatus.RUNAWAY
    elif net.stroke_mm > 0 and speed <= 1e-7:
        status = SolveStatus.STALLED
    else:
        status = SolveStatus.CONVERGED
    if relief_open: diag.active_constraints.append("relief_open")
    if min_p <= 0.0: diag.warnings.append("one or more hydraulic nodes are at or below tank gauge pressure")
    if overrunning and not net.holding_at_actuator: diag.warnings.append("overrunning load lacks actuator-mounted load control")
    p_a, p_b = pmap.get(net.cylinder_a_net, 0.0), pmap.get(net.cylinder_b_net, 0.0)
    available_force = sign * ((p_a * cap - p_b * ann) * 100_000.0)
    pump_p = pmap.get(net.pump_pressure_net, max(pmap.values(), default=0.0))
    return {
        "name": None,
        "status": status.value,
        "system_pressure_bar": round(pump_p, 3),
        "port_pressures_bar": {"A": round(p_a, 3), "B": round(p_b, 3), **pmap},
        "branch_flows_lpm": qmap,
        "velocity_m_s": round(speed, 6),
        "signed_velocity_m_s": round(v_signed, 6),
        "phase_time_s": round(phase_time, 6) if phase_time is not None else None,
        "stroke_mm": net.stroke_mm,
        "flow_into_cyl_lpm": round((cap if sign > 0 else ann) * speed * 60_000.0, 6),
        "driving_area_cm2": round((cap if sign > 0 else ann) * 10_000.0, 4),
        "available_force_kN": round(available_force / 1_000.0, 4),
        "load_pressure_bar": round(load_pressure, 3),
        "relief_open": relief_open,
        "overrunning": overrunning,
        "controlled": not (overrunning and not net.holding_at_actuator),
        "runaway_risk": overrunning and not net.holding_at_actuator,
        "cycle_complete": status == SolveStatus.CONVERGED,
        "diagnostics": diag.to_dict(),
        "notes": list(net.warnings),
    }
