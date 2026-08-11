"""Reusable constitutive helpers for hydraulic component models.

Component activation and topology compilation live in ``hydraulic_engine``.
This module remains as a small compatibility import surface for extensions.
"""
from __future__ import annotations

import math


def quadratic_k(q_rated_lpm: float, dp_rated_bar: float) -> float:
    if q_rated_lpm <= 0:
        raise ValueError("rated flow must be positive")
    return float(dp_rated_bar) / float(q_rated_lpm) ** 2


def orifice_flow_lpm(dp_bar: float, cd: float, area_mm2: float, rho_kg_m3: float = 850.0) -> float:
    if rho_kg_m3 <= 0 or cd < 0 or area_mm2 < 0:
        raise ValueError("orifice parameters must be non-negative and density positive")
    sign = 1.0 if dp_bar >= 0 else -1.0
    return sign * cd * area_mm2 * 1e-6 * math.sqrt(2.0 * abs(dp_bar) * 1e5 / rho_kg_m3) * 60_000.0


def pressure_drop_bar(q_lpm: float, k_bar_per_lpm2: float) -> float:
    return float(k_bar_per_lpm2) * float(q_lpm) * abs(float(q_lpm))


def make_element(*_args, **_kwargs):
    raise TypeError(
        "make_element() belonged to the removed series-path solver; use the port-aware "
        "component compiler in hydraulic_engine.network"
    )
