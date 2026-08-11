from __future__ import annotations

from typing import Any

from component_catalog import CATALOG

_LINE_LABELS = {
    "pressure": "pressure",
    "return": "return",
    "work": "work",
    "pilot": "pilot",
    "suction": "suction",
    "drain": "drain",
    "unspecified": "",
}

_NODE_STYLE = {
    "pump": {"shape": "circle", "style": "filled", "fillcolor": "#dbeafe"},
    "tank": {"shape": "box", "style": "filled", "fillcolor": "#f1f5f9"},
    "cylinder": {"shape": "box", "style": "filled,rounded", "fillcolor": "#dcfce7"},
    "relief_valve": {"shape": "diamond", "style": "filled", "fillcolor": "#fee2e2"},
    "dcv": {"shape": "square", "style": "filled", "fillcolor": "#fef9c3"},
    "proportional_dcv": {"shape": "square", "style": "filled", "fillcolor": "#fef9c3"},
}
_DEFAULT_NODE_STYLE = {"shape": "box", "style": "filled", "fillcolor": "#e2e8f0"}


class DiagramUnavailableError(RuntimeError):
    """Raised when a circuit diagram cannot be rendered (missing Graphviz binary, empty topology, etc.)."""


def _node_label(component: dict[str, Any]) -> str:
    comp_type = component.get("comp_type", "")
    role = component.get("role") or comp_type
    catalog_key = component.get("selected_key")
    entry = CATALOG.get(catalog_key) if catalog_key else None
    draw_key = entry.get("draw_key") if entry else comp_type.replace("_", " ").title()

    lines = [f"{component.get('id', '?')} - {role}"]
    if draw_key:
        lines.append(draw_key)
    if catalog_key:
        lines.append(catalog_key)
    return "\n".join(lines)


def _node_shape(comp_type: str) -> dict[str, str]:
    return _NODE_STYLE.get(comp_type, _DEFAULT_NODE_STYLE)


def build_circuit_dot(topology: dict[str, Any]) -> Any:
    try:
        import graphviz
    except ModuleNotFoundError as exc:
        raise DiagramUnavailableError("Python graphviz package is not installed.") from exc

    dot = graphviz.Digraph(
        "circuit",
        graph_attr={"rankdir": "LR", "fontname": "Helvetica"},
        node_attr={"fontname": "Helvetica", "fontsize": "10"},
        edge_attr={"fontname": "Helvetica", "fontsize": "9"},
    )
    for component in topology.get("components", []) or []:
        dot.node(
            component["id"],
            label=_node_label(component),
            **_node_shape(component.get("comp_type", "")),
        )
    for connection in topology.get("connections", []) or []:
        line = connection.get("line", "unspecified")
        label = _LINE_LABELS.get(line, line or "")
        dot.edge(connection["from_component"], connection["to_component"], label=label)
    return dot


def render_circuit_svg(topology: dict[str, Any]) -> str:
    """Render the given topology (components + connections) to an inline SVG string.

    Raises DiagramUnavailableError if there is nothing to draw or the Graphviz
    binary cannot be found/executed.
    """
    if not topology or not topology.get("components"):
        raise DiagramUnavailableError("No topology available to diagram.")

    dot = build_circuit_dot(topology)
    try:
        raw = dot.pipe(format="svg")
    except Exception as exc:  # graphviz.backend.execute.ExecutableNotFound, CalledProcessError, etc.
        raise DiagramUnavailableError(str(exc)) from exc
    return raw.decode("utf-8")
