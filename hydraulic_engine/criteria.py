from __future__ import annotations

from typing import Any

from .types import CheckStatus
from .units import bridged, dimension, finite, normalize_unit, slug


def enum_value(value: Any) -> Any:
    """The wire value of an enum member, or the value itself.

    The LLM-facing schema declares `Comparator`, `QuantityKind` and friends as
    `(str, Enum)` members.  A pydantic `model_dump()` keeps the member, and
    `str(Comparator.ge)` is `'Comparator.ge'`, not `'>='` -- so a criterion that
    came from a live extraction matched no comparator branch and every check
    failed regardless of the design.  Fixture-based tests never saw it because
    they pass the literal strings.
    """
    return getattr(value, "value", value)


# The smallest band the word "about" can reasonably mean.  Used only to stop an
# `approx` criterion degenerating into exact equality; a stated tolerance larger
# than this still wins.
APPROX_TOLERANCE_FLOOR = 0.02


def _compare(actual: float, comparator: str, target: float, tolerance: float) -> bool:
    if comparator == "<=": return actual <= target + tolerance
    if comparator == "<": return actual < target
    if comparator == ">=": return actual >= target - tolerance
    if comparator == ">": return actual > target
    if comparator == "==": return abs(actual - target) <= tolerance
    if comparator == "approx": return abs(actual - target) <= tolerance
    return False


_CAPABILITY_WORDS = ("adjustab", "selectab", "capab", "presence", "present", "available")


def _metric_kind(metric: str) -> str | None:
    m = slug(metric)
    # Capability first: "extend_speed_adjustability" is a statement about the
    # circuit having a metering element, not about a velocity.  Tested before the
    # speed/pressure branches because it contains both those words and would
    # otherwise be compared, in m/s, against a boolean target.
    if any(word in m for word in _CAPABILITY_WORDS): return "capability"
    if "pressure" in m: return "pressure"
    if "cycle" in m and "time" in m: return "cycle_time"
    if "time" in m or "duration" in m: return "phase_time"
    if "speed" in m or "velocity" in m: return "speed"
    if "flow" in m: return "flow"
    if "force" in m or "thrust" in m: return "force"
    if "drift" in m or "level" in m or "synchron" in m: return "drift"
    if "position" in m or "travel" in m or "stroke" in m: return "length"
    return None


# Words in a criterion's metric name that say WHICH system pressure it means.
# The engine publishes several: the working pressure the machine is designed
# around, and the ceiling the relief valve enforces.  They are different numbers
# and a criterion always means one of them.
_PRESSURE_CEILING_WORDS = ("max", "peak", "relief", "limit", "ceiling", "burst", "peak")
_PRESSURE_NOMINAL_WORDS = ("working", "nominal", "operating", "design", "rated")


def _pressure_role(metric: str) -> str:
    """`ceiling` or `nominal` -- which system pressure a criterion is about."""
    m = slug(metric)
    if any(word in m for word in _PRESSURE_CEILING_WORDS): return "ceiling"
    if any(word in m for word in _PRESSURE_NOMINAL_WORDS): return "nominal"
    # "system_pressure" with no qualifier is the pressure the machine works at.
    return "nominal"


# The engine's only length metric is actuator stroke.  A requirement can state
# plenty of other lengths -- a load radius, a moment arm, a reach envelope --
# which are machine geometry the hydraulic engine never computes.  Binding a
# stroke to one of those would report a 450 mm cylinder as an 8 m load radius
# and fail it, which is worse than the honest `not_evaluated`.
_STROKE_WORDS = ("stroke", "travel", "position", "extension", "retraction", "advance", "displacement")


# `stroke` is a cylinder's total travel; `phase_stroke` is one segment of it.
_STROKE_ROLES = {"stroke", "phase_stroke"}


def _length_role(metric: str) -> str:
    return "stroke" if any(word in slug(metric) for word in _STROKE_WORDS) else "geometry"


#: Kinds that add up across actuators working together.  A total force or flow
#: is the sum of the contributions; a total pressure or speed is not.
_ADDITIVE_KINDS = {"force", "flow"}


def _is_total_across_actuators(criterion: dict, kind: str, converted: list) -> bool:
    """A "total capacity" criterion spanning more than one actuator.

    Deliberately narrow: the criterion has to *say* total, the quantity has to
    be one that adds up, and the metrics matched have to come from genuinely
    different components.  One actuator's worst case is still its worst case.
    """
    if kind not in _ADDITIVE_KINDS or len(converted) < 2:
        return False
    if "total" not in slug(criterion.get("metric", "")):
        return False
    components = {entry.get("component_id") for _, entry in converted}
    return len(components - {None}) > 1


def _candidates(metrics: dict[str, dict[str, Any]], kind: str, criterion: dict,
                target_unit: str = "") -> list[dict[str, Any]]:
    binding = criterion.get("binding") or {}
    phase = slug(binding.get("phase_id"))
    function_id = slug(criterion.get("related_function_id"))
    actuator = slug(binding.get("component_id"))
    found = []
    for key, entry in metrics.items():
        if entry.get("kind") != kind:
            continue
        key_slug = slug(key)
        entry_phase = slug(entry.get("phase_id"))
        entry_function = slug(entry.get("function_id"))
        entry_component = slug(entry.get("component_id"))
        # Exact scope match is preferred.  Substring matching alone lets a
        # criterion bound to phase "lift" also capture metrics from "lift1" or
        # "lifting", silently verifying the wrong axis.  Exact matches are
        # collected first; loose matches are only used when nothing binds
        # exactly, and they are marked so the detail line stays honest.
        exact = True
        if phase:
            if phase == entry_phase:
                pass
            elif phase in key_slug or phase in entry_phase or entry_phase in phase:
                exact = False
            else:
                continue
        if function_id:
            if function_id == entry_function:
                pass
            elif function_id in key_slug or function_id in entry_function or entry_function in function_id:
                exact = False
            else:
                continue
        if actuator:
            if actuator == entry_component:
                pass
            elif actuator in key_slug or actuator in entry_component or entry_component in actuator:
                exact = False
            else:
                continue
        found.append(entry | {"metric_key": key, "exact_scope": exact})
    # ------------------------------------------------------------------ #
    # An unscoped system-pressure criterion used to match EVERY pressure   #
    # metric at once and then aggregate them.  The engine publishes the    #
    # working pressure and the relief ceiling side by side, so a           #
    # `mean` aggregation averaged a 250 bar working pressure with a 276    #
    # bar ceiling AND a 1.7 bar valve override, and reported 200.8 bar as  #
    # the achieved working pressure of a machine designed at exactly 250.  #
    # A `max` aggregation always returned the ceiling.  No design could    #
    # satisfy a stated working pressure.                                   #
    #                                                                      #
    # The metrics now carry the role they play, and the criterion names    #
    # which role it means.  Filtering by role is only applied when it      #
    # leaves something to compare.                                         #
    # ------------------------------------------------------------------ #
    if kind == "pressure" and len(found) > 1:
        role = _pressure_role(criterion.get("metric", ""))
        by_role = [item for item in found if item.get("role") in (None, role)]
        preferred = [item for item in by_role if item.get("role") == role]
        found = preferred or by_role or found
    # A stroke metric answers a stroke question and nothing else; see
    # `_length_role`.  An unscoped geometry criterion keeps its honest
    # `not_evaluated` rather than being failed against a cylinder stroke.
    if kind == "length":
        if _length_role(criterion.get("metric", "")) != "stroke":
            found = [item for item in found if item.get("role") not in _STROKE_ROLES]
        elif not phase:
            # An unscoped "available stroke" question is about the cylinder's
            # total travel, not about one segment of it.  b14's ram makes its
            # 500 mm in a 400 mm rapid approach plus a 100 mm pressing stroke;
            # a `min` aggregation over the segments answered 100 mm and failed
            # a cylinder with exactly the stroke required.
            totals = [item for item in found if item.get("role") == "stroke"]
            found = totals or found
    # ------------------------------------------------------------------ #
    # A criterion whose target the engine cannot express is UNVERIFIED,    #
    # not failed.  "Boom angular travel >= 90 deg" is a length criterion   #
    # by name, and the only length the engine computes is cylinder stroke  #
    # in mm; converting the two needs linkage geometry the engine does not #
    # have.  Dropping the incompatible candidates lets the caller report   #
    # `not_evaluated`.  A criterion that DID bind to its exact scope keeps #
    # its incompatible candidates, so the informative dimension error      #
    # still fires where the binding was genuinely wrong.                   #
    # ------------------------------------------------------------------ #
    if target_unit and found:
        compatible = [
            item for item in found
            if bridged(1.0, normalize_unit(item.get("unit")), target_unit) is not None
        ]
        found = compatible or found
    exact_matches = [item for item in found if item.get("exact_scope")]
    return exact_matches or found


def evaluate(requirements: dict, metrics: dict[str, dict[str, Any]], stage: str) -> list[dict]:
    results: list[dict] = []
    for criterion in (requirements or {}).get("acceptance_criteria", []) or []:
        target = criterion.get("target") or {}
        target_value = target.get("value")
        target_unit = normalize_unit(target.get("unit"))
        comparator = str(enum_value(criterion.get("comparator")) or "")
        kind = enum_value(
            (criterion.get("binding") or {}).get("quantity_kind")
        ) or _metric_kind(criterion.get("metric", ""))
        kind = str(kind) if kind else kind
        base = {
            "criterion_id": criterion.get("id") or slug(criterion.get("metric")),
            "metric": criterion.get("metric"),
            "target": f"{comparator} {target_value} {target_unit}".strip(),
            "achieved": None,
            "passed": False,
            "status": CheckStatus.NOT_EVALUATED.value,
            "detail": None,
        }
        verification_stage = str(
            enum_value((criterion.get("binding") or {}).get("verification_stage", "both"))
        )
        if verification_stage not in {"both", stage}:
            base["detail"] = (
                f"criterion is assigned to the {verification_stage} stage, not {stage}"
            )
            results.append(base)
            continue
        if target_value is None or not kind:
            base["detail"] = "criterion has no typed target or recognised quantity kind"
            results.append(base); continue
        matches = _candidates(metrics, kind, criterion, target_unit)
        if not matches:
            base["detail"] = f"{stage} did not produce a scoped {kind} metric"
            results.append(base); continue
        aggregation = str(enum_value((criterion.get("binding") or {}).get("aggregation", "worst")))
        converted = []
        try:
            for entry in matches:
                unit = normalize_unit(entry.get("unit"))
                # A payload stated in kg and a force computed in N describe the
                # same requirement, so the comparison is made under gravity
                # rather than refused.  `bridged` still returns None for
                # genuinely unrelated dimensions.
                value = bridged(float(entry["value"]), unit, target_unit)
                if value is None:
                    continue
                converted.append((value, entry))
        except (TypeError, ValueError) as exc:
            base.update(status=CheckStatus.ERROR.value, detail=str(exc))
            results.append(base); continue
        if not converted:
            # The engine produced nothing in a comparable dimension, so this
            # criterion is UNVERIFIED -- it is not a statement that the design
            # is wrong.  An excavator's "boom angular travel >= 90 deg" cannot
            # be derived from a cylinder stroke without linkage geometry the
            # engine is never given; reporting that as an error blocked designs
            # for a measurement the pipeline structurally cannot take.
            base.update(
                status=CheckStatus.NOT_EVALUATED.value,
                detail=(
                    f"no {kind} metric is expressed in a dimension comparable with "
                    f"{target_unit!r}; candidates were "
                    f"{sorted({normalize_unit(m.get('unit')) for m in matches})}"
                ),
            )
            results.append(base); continue
        # A capacity the machine delivers with several actuators at once is the
        # SUM of them.  b13's four-point lift is rated 400 t in total; judged by
        # its worst single point it read as 202 t and failed a machine with
        # roughly twice the capacity asked for.  The aggregation is taken from
        # the criterion when stated, and inferred only when the metric says
        # "total" and the metrics really do span more than one actuator.
        if aggregation != "sum" and _is_total_across_actuators(criterion, kind, converted):
            aggregation = "sum"
        if aggregation == "sum":
            actual = sum(v for v, _ in converted); chosen = converted[0][1]
        elif aggregation == "min" or (aggregation == "worst" and comparator in (">=", ">")):
            actual, chosen = min(converted, key=lambda x: x[0])
        elif aggregation == "mean":
            actual = sum(v for v, _ in converted) / len(converted); chosen = converted[0][1]
        else:
            actual, chosen = max(converted, key=lambda x: x[0])
        hard = bool(criterion.get("hard_constraint", comparator in ("<=", ">=", "<", ">")))
        rel_tol = 0.0 if hard else float(criterion.get("relative_tolerance", None) or (0.05 if comparator == "approx" else 0.0))
        abs_tol = float(criterion.get("absolute_tolerance", None) or 0.0)
        tolerance = max(abs_tol, abs(float(target_value)) * rel_tol)
        # "About 250 bar" carries its own tolerance in the word "about".  The
        # extractor nonetheless writes `relative_tolerance: 0.0` on some approx
        # criteria, which turns the comparison into exact equality and fails a
        # machine achieving 247.8 bar.  `approx` therefore has a floor; every
        # other comparator keeps exactly the tolerance that was stated.
        if comparator == "approx":
            tolerance = max(tolerance, abs(float(target_value)) * APPROX_TOLERANCE_FLOOR)
        passed = finite(actual) and _compare(actual, comparator, float(target_value), tolerance)
        base.update(
            achieved=f"{round(actual, 6)} {target_unit}".strip(),
            passed=bool(passed),
            status=(CheckStatus.PASS if passed else CheckStatus.FAIL).value,
            detail=(
                f"from {chosen.get('metric_key')} (hard={hard}, tolerance={tolerance:g}"
                + ("" if chosen.get("exact_scope", True) else "; scope matched loosely, not exactly")
                + ")"
            ),
        )
        results.append(base)
    return results
