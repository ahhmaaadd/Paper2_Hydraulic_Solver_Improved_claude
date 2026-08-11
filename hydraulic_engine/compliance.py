from __future__ import annotations

from typing import Any

from .types import CheckStatus, RuleResult
from .units import quantity_value, slug
from .network import CANONICAL_PORTS
from component_catalog import CATALOG


ISO_4413 = "https://www.iso.org/standard/44781.html"
ISO_1219_2 = "https://www.iso.org/standard/51200.html"
ISO_13849_1 = "https://www.iso.org/standard/73481.html"
ISO_20430 = "https://www.iso.org/standard/68000.html"


def _types(topology: dict) -> set[str]:
    return {c.get("comp_type", "") for c in topology.get("components", [])}


def _components(topology: dict, *types: str) -> list[dict]:
    wanted = set(types)
    return [c for c in topology.get("components", []) if c.get("comp_type") in wanted]


def _result(rule_id: str, standard: str, status: CheckStatus, description: str,
            evidence: list[str] | None = None, missing: list[str] | None = None,
            source: str | None = None, related: list[str] | None = None) -> RuleResult:
    return RuleResult(rule_id, standard, status, description, evidence or [], missing or [], source, related or [])


def _finding_status(finding: dict | None) -> CheckStatus:
    if not finding:
        return CheckStatus.NOT_EVALUATED
    try:
        return CheckStatus(finding.get("status"))
    except ValueError:
        return CheckStatus.ERROR


def evaluate_compliance(topology: dict, sizing: dict, simulation: dict, requirements: dict) -> dict[str, Any]:
    """Deterministic design-rule screening.

    This deliberately does not issue a certificate or claim conformity.  ISO 13849
    performance levels require reliability and diagnostic data that a hydraulic
    circuit netlist normally does not contain.
    """
    rules: list[RuleResult] = []
    types = _types(topology)
    components = {c.get("component_id"): c for c in sizing.get("components", [])}
    max_q = quantity_value((requirements.get("global_constraints") or {}).get("max_system_pressure"), "bar")
    reliefs = _components(topology, "relief_valve")
    rules.append(_result(
        "ISO4413_OVERPRESSURE_PROTECTION", "ISO 4413:2010",
        CheckStatus.PASS if reliefs else CheckStatus.FAIL,
        "The pressure supply has an overpressure protection path.",
        [f"relief components: {[c.get('id') for c in reliefs]}"] if reliefs else [],
        [] if reliefs else ["relief valve connected from pressure supply to tank"], ISO_4413,
    ))
    if reliefs and max_q is not None:
        settings = [
            (components.get(c.get("id"), {}).get("achieved") or {}).get("setting_bar")
            for c in reliefs
        ]
        known = [float(v) for v in settings if isinstance(v, (int, float))]
        ok = bool(known) and max(known) <= max_q
        rules.append(_result(
            "ISO4413_PRESSURE_LIMIT", "ISO 4413:2010", CheckStatus.PASS if ok else CheckStatus.FAIL,
            "Relief settings do not exceed the stated hard system-pressure limit.",
            [f"settings={known} bar; limit={max_q} bar"] if known else [],
            [] if known else ["selected relief setting and tolerance"], ISO_4413,
        ))
    unrated = []
    model_only = []
    for cid, item in components.items():
        req = (item.get("computed_requirements") or {}).get("min_pressure_bar")
        params = item.get("selected_params") or {}
        rating = next((params.get(k) for k in ("P_cont_bar", "P_max_bar", "P_max_primary_bar", "WP_bar") if params.get(k) is not None), None)
        if req and (rating is None or rating < req): unrated.append(cid)
        if params.get("model_only"): model_only.append(cid)
    rules.append(_result(
        "ISO4413_COMPONENT_PRESSURE_RATING", "ISO 4413:2010",
        CheckStatus.PASS if not unrated else CheckStatus.FAIL,
        "Selected components are rated for their calculated pressure exposure.",
        ["all selected pressure ratings meet requirements"] if not unrated else [],
        [f"adequate rating for {x}" for x in unrated], ISO_4413, unrated,
    ))
    if model_only:
        rules.append(_result(
            "ENGINEERING_MODEL_PART_EVIDENCE", "Engineering release evidence", CheckStatus.NOT_EVALUATED,
            "Generic physics models must be replaced by selected manufacturer parts before release.",
            [], [f"manufacturer data sheet, part number and ratings for {cid}" for cid in model_only],
            related=model_only,
        ))

    safety = requirements.get("safety_requirements", []) or []
    hose_ids = [s.get("id") for s in safety if s.get("category") == "hose_burst"]
    hold_ids = [s.get("id") for s in safety if s.get("category") in ("power_loss_hold", "uncommanded_motion")]
    load_control = bool(types & {"counterbalance_valve", "pilot_check_valve", "hose_rupture_valve"})
    if hose_ids:
        finding = next((f for f in simulation.get("safety_checks", []) if f.get("scenario") == "hose_burst"), None)
        status = _finding_status(finding)
        rules.append(_result("ISO4413_HOSE_FAILURE_LOAD_RETENTION", "ISO 4413:2010", status,
                             "A hose failure cannot release a gravity or suspended load.",
                             [finding.get("detail")] if finding else [],
                             [] if finding else ["actuator-mounted load-control fault simulation"], ISO_4413, hose_ids))
    if hold_ids:
        finding = next((f for f in simulation.get("safety_checks", []) if f.get("scenario") == "power_loss_hold"), None)
        status = _finding_status(finding)
        rules.append(_result("ISO4413_UNCOMMANDED_MOTION", "ISO 4413:2010", status,
                             "Loss of power does not produce hazardous uncommanded motion.",
                             [finding.get("detail")] if finding else [],
                             [] if finding else ["hold duration, leakage and allowable drift"], ISO_4413, hold_ids))

    if "accumulator" in types:
        isolation = bool(types & {"accumulator_safety_block", "decompression_valve"})
        rules.append(_result("ISO4413_STORED_ENERGY_ISOLATION", "ISO 4413:2010",
                             CheckStatus.PASS if isolation else CheckStatus.FAIL,
                             "Stored hydraulic energy can be isolated and discharged safely.",
                             ["accumulator isolation/decompression component present"] if isolation else [],
                             [] if isolation else ["accumulator safety block or verified isolation and discharge arrangement"], ISO_4413))

    invalid_ports = []
    by_id = {c.get("id"): c for c in topology.get("components", [])}
    ids = set(by_id)
    for cn in topology.get("connections", []) or []:
        if cn.get("from_component") not in ids or cn.get("to_component") not in ids:
            invalid_ports.append(str(cn))
            continue
        for side in ("from", "to"):
            cid, port = cn.get(f"{side}_component"), cn.get(f"{side}_port")
            comp = by_id[cid]
            candidates = set(CANONICAL_PORTS.get(comp.get("comp_type"), ()))
            for key in comp.get("candidate_catalog_keys", []) or []:
                candidates.update(CATALOG.get(key, {}).get("ports", []))
            if candidates and port not in candidates:
                invalid_ports.append(f"{cid}.{port} is not a declared {comp.get('comp_type')} port")
    rules.append(_result("ISO1219_NETLIST_INTEGRITY", "ISO 1219-2:2012",
                         CheckStatus.PASS if not invalid_ports else CheckStatus.FAIL,
                         "Circuit connections reference defined components and explicit ports.",
                         ["all connection endpoints resolve"] if not invalid_ports else [], invalid_ports, ISO_1219_2))

    interlocks = (requirements.get("operational_logic") or {}).get("interlocks", []) or []
    estop = [s for s in safety if s.get("category") == "emergency_stop"]
    if interlocks or estop:
        control = simulation.get("control_assessment") or {}
        architecture = next((x for x in control.get("checks", []) if x.get("check") == "safety_interlock_architecture"), None)
        controllers = bool(types & {"controller", "safety_controller"})
        sensors = bool(types & {"pressure_switch", "pressure_sensor", "position_sensor", "limit_switch"})
        structural = bool(architecture and architecture.get("status") == "pass")
        rules.append(_result("ISO13849_SAFETY_FUNCTION_ARCHITECTURE", "ISO 13849-1:2023",
                             CheckStatus.PASS if structural else CheckStatus.FAIL,
                             "Safety-related interlocks have sensing and logic elements in the design model.",
                             [f"controller={controllers}, sensors={sensors}"] if structural else [],
                             [] if structural else ["safety controller and monitored input devices"], ISO_13849_1))
        rules.append(_result("ISO13849_PERFORMANCE_LEVEL", "ISO 13849-1:2023", CheckStatus.NOT_EVALUATED,
                             "Required and achieved Performance Level cannot be calculated from topology alone.",
                             [], ["PLr risk assessment", "category", "MTTFd", "DCavg", "CCF", "PFHd and validation evidence"], ISO_13849_1))

    cleanliness = (requirements.get("global_constraints") or {}).get("fluid_cleanliness")
    if cleanliness:
        filters = _components(topology, "filter")
        rules.append(_result("ISO4413_CONTAMINATION_CONTROL", "ISO 4413:2010",
                             CheckStatus.PASS if filters else CheckStatus.FAIL,
                             "The design includes filtration for the stated cleanliness requirement.",
                             [f"cleanliness target={cleanliness}; filters={[x.get('id') for x in filters]}"] if filters else [],
                             [] if filters else ["filter beta ratio, rating, dirt capacity and verified cleanliness target"], ISO_4413))

    application = slug(requirements.get("application") or requirements.get("title"))
    machine_keywords = {
        "crane", "excavator", "forklift", "telehandler", "press", "lift",
        "injection_molding", "milling", "baler", "refuse_truck",
    }
    if any(word in application for word in machine_keywords):
        explicit = [s.get("standard") for s in safety if s.get("standard")]
        researched = requirements.get("researched_standards", []) or []
        built_in = []
        if "injection_molding" in application:
            built_in.append("ISO 20430:2020")
        identified = list(dict.fromkeys(
            built_in
            + [item for item in explicit if item]
            + [item.get("name") for item in researched if item.get("name")]
        ))
        rules.append(_result("MACHINE_TYPE_C_STANDARD", "Application-specific machinery standard",
                             CheckStatus.NOT_EVALUATED if not identified else CheckStatus.PASS,
                             "An application-specific machinery standard has been identified; its clauses still require project-level verification.",
                             [f"identified standards={identified}"] if identified else [],
                             [] if identified else ["identify applicable machine type-C standard, jurisdiction and edition"],
                             related=identified))
        if identified:
            rules.append(_result(
                "MACHINE_TYPE_C_CLAUSE_VALIDATION",
                ", ".join(identified),
                CheckStatus.NOT_EVALUATED,
                "Identification is not clause-by-clause conformity verification.",
                [],
                [
                    "machine risk assessment and hazard-zone definition",
                    "guarding/interlocking safety functions and required performance levels",
                    "manufacturer validation and test evidence",
                    "jurisdiction-specific legal requirements",
                ],
                ISO_20430 if "ISO 20430:2020" in identified else None,
                identified,
            ))

    statuses = [r.status for r in rules]
    if CheckStatus.FAIL in statuses or CheckStatus.ERROR in statuses:
        verdict = "fail"
    elif CheckStatus.NOT_EVALUATED in statuses or CheckStatus.UNSUPPORTED in statuses:
        verdict = "incomplete"
    else:
        verdict = "pass"
    return {
        "claim": "design-rule screening only; not certification or a declaration of conformity",
        "verdict": verdict,
        "rules": [r.to_dict() for r in rules],
        "standards": list(dict.fromkeys(
            ["ISO 4413:2010", "ISO 1219-2:2012", "ISO 13849-1:2023"]
            + (["ISO 20430:2020"] if "injection_molding" in application else [])
            + [
                item.get("name")
                for item in requirements.get("researched_standards", []) or []
                if item.get("name")
            ]
        )),
    }
