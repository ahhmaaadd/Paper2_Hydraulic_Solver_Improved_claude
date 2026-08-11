from __future__ import annotations

import math
import re
from typing import Any


_UNIT_ALIASES = {
    "kn": "kN", "n": "N", "bar": "bar", "pa": "Pa", "mpa": "MPa",
    "mm": "mm", "m": "m", "mm/s": "mm/s", "m/s": "m/s",
    "l/min": "L/min", "lpm": "L/min", "s": "s", "sec": "s",
    "kg": "kg", "t": "tonne", "tonnes": "tonne", "kw": "kW",
    # A requirement routinely states a capability as a flag, an angle in degrees,
    # or a variation as a percentage.  Without an entry here `dimension()` returns
    # None, `bridged()` refuses, and the criterion reports the misleading "no
    # metric is expressed in a comparable dimension" -- see `_DIMENSION` below.
    "bool": "boolean", "boolean": "boolean", "flag": "boolean",
    "deg": "deg", "degree": "deg", "degrees": "deg", "rad": "rad",
    "%": "%", "percent": "%", "pct": "%",
}

_DIMENSION = {
    "N": "force", "kN": "force", "bar": "pressure", "Pa": "pressure", "MPa": "pressure",
    "mm": "length", "m": "length", "mm/s": "speed", "m/s": "speed",
    "L/min": "flow", "s": "time", "kg": "mass", "tonne": "mass", "kW": "power",
    # Dimensionless and angular targets are real requirements, not malformed ones.
    # "Extend speed shall be adjustable" arrives as `== 1.0 boolean`; a luffing
    # range as `>= 70 deg`; a load-dependent speed variation as `<= 0 %`.  Each
    # needs a dimension of its own so it binds to a metric of the same kind and
    # never to a metre-per-second.
    "boolean": "flag", "%": "ratio", "deg": "angle", "rad": "angle",
}


def normalize_unit(unit: str | None) -> str:
    text = (unit or "").strip()
    return _UNIT_ALIASES.get(text.lower(), text)


def dimension(unit: str | None) -> str | None:
    return _DIMENSION.get(normalize_unit(unit))


def convert(value: float, from_unit: str, to_unit: str) -> float:
    f, t = normalize_unit(from_unit), normalize_unit(to_unit)
    if f == t:
        return float(value)
    if dimension(f) != dimension(t):
        raise ValueError(f"dimension mismatch: {f!r} cannot be converted to {t!r}")
    si = float(value)
    if f == "kN": si *= 1_000.0
    elif f == "bar": si *= 100_000.0
    elif f == "MPa": si *= 1_000_000.0
    elif f == "mm": si /= 1_000.0
    elif f == "mm/s": si /= 1_000.0
    elif f == "L/min": si /= 60_000.0
    elif f == "tonne": si *= 1_000.0
    elif f == "kW": si *= 1_000.0
    elif f == "deg": si *= math.pi / 180.0
    if t == "deg": return si * 180.0 / math.pi
    if t == "kN": return si / 1_000.0
    if t == "bar": return si / 100_000.0
    if t == "MPa": return si / 1_000_000.0
    if t == "mm": return si * 1_000.0
    if t == "mm/s": return si * 1_000.0
    if t == "L/min": return si * 60_000.0
    if t == "tonne": return si / 1_000.0
    if t == "kW": return si / 1_000.0
    return si


GRAVITY_M_S2 = 9.80665

# Pairs of dimensions a hydraulic requirement routinely states interchangeably,
# with the factor that carries the first into the second.  A payload written as
# "500 kg" is a statement about the force the actuator must produce, and the
# engine only ever computes forces; without this the criterion could not bind to
# any metric at all and came back as a dimension error, which reads like a
# malformed requirement rather than the ordinary shorthand it is.
_BRIDGES: dict[tuple[str, str], float] = {
    ("mass", "force"): GRAVITY_M_S2,
    ("force", "mass"): 1.0 / GRAVITY_M_S2,
}


def bridged(value: float, from_unit: str, to_unit: str) -> float | None:
    """Convert across dimensions that a load requirement treats as equivalent.

    Returns None when the two dimensions are genuinely unrelated, so a caller
    can still refuse to compare a pressure against a time.
    """
    f, t = dimension(from_unit), dimension(to_unit)
    if f is None or t is None:
        return None
    if f == t:
        return convert(value, from_unit, to_unit)
    factor = _BRIDGES.get((f, t))
    if factor is None:
        return None
    si_units = {"mass": "kg", "force": "N"}
    si = convert(value, from_unit, si_units[f]) * factor
    return convert(si, si_units[t], to_unit)


def quantity_value(item: Any, unit: str | None = None) -> float | None:
    if item is None:
        return None
    if isinstance(item, (int, float)):
        return float(item)
    if hasattr(item, "model_dump"):
        item = item.model_dump()
    if not isinstance(item, dict) or item.get("value") is None:
        return None
    value = float(item["value"])
    source_unit = normalize_unit(item.get("unit"))
    if not (unit and source_unit):
        return value
    try:
        return convert(value, source_unit, unit)
    except ValueError:
        # A malformed unit from the extractor is missing data, not a reason to
        # abort the run.  Observed live: a garbled string in a `unit` field
        # raised out of a sizing call and killed the whole design.  Returning
        # None makes the dependent check report `not_evaluated`, which is the
        # honest outcome and keeps every other check running.  `convert` still
        # raises for callers that need to distinguish a real mismatch.
        return None


def slug(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")


def finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def phase_token(function_id: str | None, motion_name: str | None) -> str:
    """The canonical name shared by a sizing operating case and its solved phase.

    Two separate contract checks join on this token -- a sizing case must be
    represented by a simulation phase, and every declared motion phase must
    appear as one -- so it has exactly one definition, here, used by every
    producer and every repair suggestion.

    The function id is not repeated when the motion name already carries it as a
    leading segment: `lift` + `lift_lower` stays `lift_lower`, while `lift` +
    `lifting` becomes `lift_lifting` rather than being mistaken for prefixed.
    """
    fid, motion = slug(function_id), slug(motion_name)
    if not motion:
        return fid
    if not fid or motion == fid or motion.startswith(f"{fid}_"):
        return motion
    return f"{fid}_{motion}"
