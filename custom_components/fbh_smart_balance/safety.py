"""Central safety checks for every percent command: automatic, learning run and the app (pure functions).

The minimum flow of the heat pump itself must be secured hydraulically (overflow valve, buffer or circuits that
cannot be closed). These checks only make sure the app never throttles the house below the configured limits.
"""
from __future__ import annotations

import math

from .control import Curve, unit_u

DEFAULT_MIN_TOTAL = 50.0     # % des Auslegungsdurchflusses aller Kreise: eigene Grenze der App, kein Herstellerwert


def share(parts: list[tuple[float, float]]) -> float:
    """Estimated flow of all circuits as share of the design flow (0..1)."""
    return unit_u(parts) or 0.0


def limit_throttle(new: float, cur: float | None, q: float, curve: Curve, others: list[tuple[float, float]],
                   min_total: float) -> tuple[float, str]:
    """Highest throttling that keeps the estimated total flow at or above min_total (percent of design).

    Opening is always allowed. Returns (allowed percent, reason if limited).
    """
    if cur is None or new >= cur or min_total <= 0:
        return new, ""
    goal = min_total / 100.0
    if share(others + [(q, curve.u(new))]) >= goal - 1e-9:
        return new, ""
    for p in range(int(math.ceil(new)), int(math.ceil(cur)) + 1):
        if share(others + [(q, curve.u(p))]) >= goal - 1e-9:
            return float(p), f"Gesamtdurchfluss würde unter {min_total:.0f} % fallen"
    return float(cur), f"Gesamtdurchfluss schon an der Grenze von {min_total:.0f} %"


def flow_block(configured: bool, value: float | None, minimum: float | None) -> str:
    """Reason to block any further throttling from the measured flow of the heat pump, '' if none."""
    if not configured:
        return ""
    if value is None:
        return "Volumenstrom der Wärmepumpe unbekannt"
    if minimum is not None and value < minimum:
        return f"Volumenstrom {value:.0f} unter der Grenze {minimum:.0f}"
    return ""
