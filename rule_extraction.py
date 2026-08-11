"""Static extraction of every blocking error string `pipeline_validation` can emit.

The design-rule cards exist to tell each agent the rules it is graded on.  That
only stays true if adding a check to `pipeline_validation.py` forces someone to
document it.  Parsing the source for `errors.append(...)` gives a machine-checked
list of what must be documented, so the cards cannot silently fall behind.

Templates are canonicalised: every interpolated expression becomes ``{}``.
"""
from __future__ import annotations

import ast
import re
from functools import lru_cache
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("pipeline_validation.py")

# The collectors whose contents become blocking / advisory findings.
ERROR_SINKS = {"errors"}
WARNING_SINKS = {"warnings"}


def _template(node: ast.AST) -> str | None:
    """Render a string-producing AST node with `{}` in place of every hole."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                parts.append("{}")
            else:  # pragma: no cover - defensive
                return None
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _template(node.left), _template(node.right)
        return None if left is None or right is None else left + right
    return None


def _collect(tree: ast.AST, sinks: set[str]) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr not in {"append", "extend"}:
            continue
        if not isinstance(func.value, ast.Name) or func.value.id not in sinks:
            continue
        for arg in node.args:
            candidates = arg.elts if isinstance(arg, (ast.List, ast.Tuple)) else [arg]
            for candidate in candidates:
                text = _template(candidate)
                if text:
                    found.add(" ".join(text.split()))
    return found


def _collect_returned_lists(tree: ast.AST, suffixes: tuple[str, ...]) -> set[str]:
    """Templates returned directly as a list literal from an error-producing function.

    `unplanned_component_errors` builds its message in a `return [...]` rather
    than appending to a collector, and a coverage test that only walked
    `errors.append` would silently miss it.
    """
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.endswith(suffixes):
            continue
        for inner in ast.walk(node):
            if not isinstance(inner, ast.Return) or not isinstance(inner.value, (ast.List, ast.Tuple)):
                continue
            for element in inner.value.elts:
                text = _template(element)
                if text:
                    found.add(" ".join(text.split()))
    return found


@lru_cache(maxsize=4)
def _parsed(path: str) -> ast.AST:
    return ast.parse(Path(path).read_text(encoding="utf-8"))


def blocking_templates(path: Path | None = None) -> set[str]:
    """Every canonical blocking error template the contract checks can emit."""
    tree = _parsed(str(path or MODULE_PATH))
    return _collect(tree, ERROR_SINKS) | _collect_returned_lists(tree, ("_errors",))


def advisory_templates(path: Path | None = None) -> set[str]:
    return _collect(_parsed(str(path or MODULE_PATH)), WARNING_SINKS)


def template_to_regex(template: str) -> re.Pattern[str]:
    """Turn a `{}`-holed template into a regex that matches a rendered error."""
    escaped = re.escape(template)
    pattern = escaped.replace(re.escape("{}"), r"(.*?)")
    # Rendered messages sometimes differ in internal whitespace (a wrapped
    # f-string joins with a single space); match runs of whitespace loosely.
    pattern = re.sub(r"(?:\\\s)+", r"\\s+", pattern)
    return re.compile(rf"^{pattern}$", re.DOTALL)


if __name__ == "__main__":  # pragma: no cover - developer aid
    blocking = sorted(blocking_templates())
    print(f"{len(blocking)} blocking error templates in {MODULE_PATH.name}:\n")
    for index, item in enumerate(blocking, 1):
        print(f"{index:3d}. {item}")
    advisory = sorted(advisory_templates())
    print(f"\n{len(advisory)} advisory templates:\n")
    for index, item in enumerate(advisory, 1):
        print(f"{index:3d}. {item}")
