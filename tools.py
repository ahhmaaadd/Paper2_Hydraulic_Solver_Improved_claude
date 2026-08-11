
from __future__ import annotations
 

import os
import json
from functools import lru_cache
from typing import Any, Dict, List
 
from tavily import TavilyClient
from langchain_core.tools import tool
from dotenv import load_dotenv
from component_catalog import CATALOG
 

load_dotenv()
 
_tavily: TavilyClient | None = None


def _tavily_client() -> TavilyClient:
    global _tavily
    if _tavily is None:
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            raise RuntimeError("TAVILY_API_KEY is required only when web research is executed")
        _tavily = TavilyClient(api_key=api_key)
    return _tavily
 
 
@lru_cache(maxsize=128)
def _cached_web_search(query: str, max_results: int, search_depth: str) -> str:
    resp = _tavily_client().search(
        query=query,
        max_results=max_results,
        search_depth=search_depth,
        include_answer=False,
        include_raw_content=False,
    )
    results: List[Dict[str, Any]] = []
    for r in resp.get("results", []):
        results.append(
            {
                "title": r.get("title"),
                "url": r.get("url"),
                "content": (r.get("content") or "")[:900],
                "score": r.get("score"),
            }
        )
    return json.dumps(results)


def web_search(query: str, max_results: int = 3, search_depth: str = "advanced") -> List[Dict[str, Any]]:
    """
    Run one Tavily search and return normalized, context-lean results.
    `search_depth="advanced"` gives better quality on technical queries.
    Content is truncated to keep the downstream LLM context small.
    """
    return json.loads(_cached_web_search(query, max_results, search_depth))
 
 
@tool
def tavily_search(query: str) -> List[Dict[str, Any]]:
    """Search the web for hydraulics engineering information."""
    return web_search(query)


# --------------------------------------------------------------------------- #
# Derived constants (single source of truth = the catalog)                     #
# --------------------------------------------------------------------------- #
ALLOWED_TYPES: List[str] = sorted({v["type"] for v in CATALOG.values()})
 
# Standard ports per type (all entries of a type share the same port set).
PORTS_BY_TYPE: dict[str, List[str]] = {}
for _v in CATALOG.values():
    current = PORTS_BY_TYPE.setdefault(_v["type"], [])
    for _port in _v["ports"]:
        if _port not in current:
            current.append(_port)

# The physical catalog sheets list hydraulic ports; the system model also
# exposes command/signal terminals needed to prove interlock connectivity.
#
# `cylinder.MECH` is the mechanical mounting point a position sensor or limit
# switch is coupled to.  Without it the interlock gate was unwinnable: it demands
# a monitored input onto the sensor, a position sensor's input port is MECH, and
# no component in the model had anything that could drive it.  Three benchmarks
# spent all six build rounds failing a check no netlist could pass.  It is a
# declaration of what is being measured, not a hydraulic connection, so it
# carries `line='mechanical'` and is excluded from every flow calculation.
for _type, _ports in {
    "dcv": ["SOL_A", "SOL_B"],
    "proportional_dcv": ["CMD"],
    "servo_valve": ["CMD"],
    "cylinder": ["MECH"],
}.items():
    for _port in _ports:
        if _port not in PORTS_BY_TYPE.setdefault(_type, []):
            PORTS_BY_TYPE[_type].append(_port)
 
 
def ports_for_type(comp_type: str) -> List[str]:
    return PORTS_BY_TYPE.get(comp_type, [])
 
 
# --------------------------------------------------------------------------- #
# LLM tools (returned as compact strings to keep context lean)                 #
# --------------------------------------------------------------------------- #
@tool
def list_component_types() -> str:
    """List the hydraulic component TYPES available in the catalog, with a count and the
    standard ports of each. You may ONLY use these types in the design."""
    lines = ["AVAILABLE COMPONENT TYPES (you may use ONLY these):"]
    for t in ALLOWED_TYPES:
        n = sum(1 for v in CATALOG.values() if v["type"] == t)
        lines.append(f"  - {t:<28} ({n} part(s))  ports: {PORTS_BY_TYPE.get(t, [])}")
    lines.append(
        "\nNOTE: If a requirement needs a capability that NO type above can provide "
        "(e.g. hydraulic motor, flow divider/combiner, etc.), do NOT invent a type -- "
        "record a catalog_gap instead."
    )
    return "\n".join(lines)
 
 
@tool
def list_components(comp_type: str) -> str:
    """List catalog parts of one type with short summaries and key ratings.
    Call list_component_types() first to see valid comp_type values."""
    if comp_type not in ALLOWED_TYPES:
        return f"'{comp_type}' is not a valid type. Valid types: {ALLOWED_TYPES}"
    out = [f"PARTS of type '{comp_type}':"]
    for key, v in CATALOG.items():
        if v["type"] != comp_type:
            continue
        p = v.get("params", {})
        rating = p.get("P_cont_bar") or p.get("P_max_bar") or p.get("WP_bar") \
            or p.get("P_max_primary_bar") or "-"
        extra = ""
        if comp_type == "dcv":
            extra = f"  spool={p.get('spool_centre')}"
        elif comp_type == "pump":
            extra = f"  flow@1450rpm={p.get('flow_at_1450rpm_lpm')} L/min"
            if p.get("variable_displacement"):
                extra += f"  control={p.get('control')}"
        elif comp_type == "cylinder":
            extra = f"  bore={p.get('bore_mm')}mm  F@Pmax={p.get('force_at_Pmax_kN', '?')}kN"
        elif comp_type in ("counterbalance_valve", "pilot_check_valve"):
            extra = f"  pilot_ratio={p.get('pilot_ratio') or p.get('pilot_area_ratio')}  Qmax={p.get('max_flow_lpm')}"
        elif comp_type == "accumulator":
            extra = f"  V={p.get('nominal_volume_L')}L"
        summary = (v.get("summary", "") or "")[:90]
        out.append(f"  - {key:<28} Pmax={rating} bar{extra}\n      {summary}")
    return "\n".join(out)
 
 
@tool
def get_component_details(key: str) -> str:
    """Full details (ports, params, governing equations) for one catalog part by its key."""
    if key not in CATALOG:
        return f"'{key}' not found. Use list_components(<type>) to see valid keys."
    v = CATALOG[key]
    lines = [
        f"{key}  (type={v['type']})",
        f"  ports: {v['ports']}   port_types: {v.get('port_types', {})}",
        f"  summary: {v.get('summary', '')}",
        f"  equations: {v.get('equations', '')}",
        "  params:",
    ]
    for pk, pv in v.get("params", {}).items():
        lines.append(f"    {pk}: {pv}")
    if v.get("notes"):
        lines.append(f"  notes: {v['notes']}")
    return "\n".join(lines)
 
 
@tool
def search_catalog(keyword: str) -> str:
    """Search catalog summaries and params for a keyword
    (e.g. 'counterbalance', 'load-sensing', 'closed-centre', 'accumulator', 'NG10')."""
    kw = keyword.lower()
    hits = []
    for key, v in CATALOG.items():
        blob = (v.get("summary", "") + " " + str(v.get("params", {})) + " " + v["type"]).lower()
        if kw in blob:
            hits.append(f"  - {key:<28} ({v['type']})  {(v.get('summary','') or '')[:80]}")
    return "MATCHES:\n" + "\n".join(hits) if hits else f"No catalog entries match '{keyword}'."
 
 
CATALOG_TOOLS = [list_component_types, list_components, get_component_details, search_catalog]

# --------------------------------------------------------------------------- #
# Human-readable class glossary (constrains research to catalog-present classes) #
# --------------------------------------------------------------------------- #
CATALOG_CLASS_GLOSSARY = {
    "pump": "fixed or variable-displacement pump (incl. load-sensing)",
    "relief_valve": "pressure relief valve (direct-acting or pilot-operated)",
    "dcv": "solenoid 4/3 directional control valve (open- or closed-centre)",
    "flow_control_valve": "throttle / flow control valve with integral check",
    "cylinder": "double-acting cylinder",
    "pipe": "pipe / hose",
    "tank": "reservoir / tank",
    "counterbalance_valve": "counterbalance (over-centre) valve",
    "pilot_check_valve": "pilot-operated check valve",
    "pressure_comp_flow_control": "pressure-compensated flow control valve",
    "proportional_dcv": "proportional directional valve",
    "accumulator": "accumulator",
    "pressure_reducing_valve": "pressure-reducing valve",
    "sequence_valve": "sequence valve",
}
 
 
def available_component_classes() -> str:
    """One-line-per-class list of what the catalog can actually provide. Pass this to the
    research synthesizer so it only recommends classes that exist (no hallucinated parts)."""
    return "\n".join(f"  - {CATALOG_CLASS_GLOSSARY.get(t, t)}  (type: {t})" for t in ALLOWED_TYPES)


def compact_catalog_envelope() -> str:
    """Small, deterministic planning context; exact selection remains in sizing_engine."""
    lines = ["type | ports | available envelope | model-only fallback"]
    for comp_type in ALLOWED_TYPES:
        parts = [item for item in CATALOG.values() if item.get("type") == comp_type]
        pressures = []
        flows = []
        bores = []
        model_only = False
        for item in parts:
            params = item.get("params", {})
            model_only = model_only or bool(params.get("model_only"))
            for key in ("P_cont_bar", "P_max_bar", "P_max_primary_bar", "WP_bar"):
                if isinstance(params.get(key), (int, float)):
                    pressures.append(float(params[key]))
                    break
            for key in ("max_flow_lpm", "flow_at_1450rpm_lpm"):
                if isinstance(params.get(key), (int, float)):
                    flows.append(float(params[key]))
                    break
            if isinstance(params.get("bore_mm"), (int, float)):
                bores.append(float(params["bore_mm"]))
        envelope = []
        if pressures:
            envelope.append(f"Pmax<= {max(pressures):g} bar")
        if flows:
            envelope.append(f"Qmax<= {max(flows):g} L/min")
        if bores:
            envelope.append(f"bore {min(bores):g}-{max(bores):g} mm")
        lines.append(
            f"{comp_type} | {PORTS_BY_TYPE.get(comp_type, [])} | "
            f"{', '.join(envelope) or 'non-hydraulic/model-specific'} | {model_only}"
        )
    return "\n".join(lines)
 
 
def port_reference(comp_types) -> str:
    """Exact valid ports for the given component types -- handed to the netlist builder so it
    cannot invent ports or leave them dangling."""
    out = []
    for t in sorted(set(comp_types)):
        out.append(f"  {t}: {PORTS_BY_TYPE.get(t, [])}")
    return "\n".join(out)
