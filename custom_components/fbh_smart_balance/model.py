"""Pure calculation functions (no Home Assistant imports, unit-testable)."""
from __future__ import annotations

import math
from typing import Iterable

from .const import DESIGN_INDOOR, STEP_DEG

MIN_POINTS = 5       # so viele Messpunkte braucht die Kennlinie mindestens
FIT_EVERY = 5        # nur bei jedem n-ten Punkt neu berechnen (sonst springen alle Empfehlungen)


def round_step(deg: float, step: float = STEP_DEG) -> float:
    """Round to the 22.5° raster."""
    return round(float(deg) / step) * step


def fmt_u(deg: float | None) -> str:
    """Angle as 'n U + r°' (German decimal comma)."""
    if deg is None:
        return "–"
    d = round_step(abs(deg))
    turns = int(d // 360)
    rest = d - turns * 360
    rest_txt = f"{rest:.1f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{turns} U + {rest_txt}°"


def flow_fraction(deg: float, k_exp: float, k_range: float) -> float:
    """Valve characteristic: share of full-open flow at an angle (0° = open)."""
    if deg <= 0:
        return 1.0
    if deg >= k_range:
        return 0.0
    return (1.0 - deg / k_range) ** k_exp


def angle_for_fraction(frac: float, k_exp: float, k_range: float) -> float:
    """Inverse of flow_fraction."""
    frac = min(1.0, max(0.0, frac))
    if frac >= 1.0:
        return 0.0
    if frac <= 0.0:
        return k_range
    return k_range * (1.0 - frac ** (1.0 / k_exp))


def demand_factor(soll: float, outdoor: float | None) -> float:
    """Relative heat demand compared to the design point (20 °C inside)."""
    out = 5.0 if outdoor is None else outdoor
    return max(soll - out, 0.0) / max(DESIGN_INDOOR - out, 2.0)


def room_targets(
    valves: Iterable[int],
    q: dict[int, float | None],
    excluded: set[int],
    soll: float | None,
    outdoor: float | None,
    room_factor: float,
    settings: dict,
) -> dict[int, float | None]:
    """Target angle per valve of one room.

    Flow per valve = q (Abgleich) * demand factor * learned room factor.
    None = no recommendation (excluded or no Abgleich value or no target temperature).
    """
    out: dict[int, float | None] = {}
    if soll is None:
        return {v: None for v in valves}
    factor = demand_factor(soll, outdoor) * room_factor
    for v in valves:
        qv = q.get(v)
        if v in excluded or qv is None:
            out[v] = None
            continue
        frac = qv * factor / settings["q_open"]
        deg = angle_for_fraction(frac, settings["k_exp"], settings["k_range"])
        deg = round_step(deg)
        out[v] = min(max(deg, 0.0), settings["travel_deg"])
    return out


def learn_room_factor(old: float, soll: float, ist: float, outdoor: float) -> float | None:
    """New room factor after a measurement phase at the recommended positions.

    Heat loss ~ (inside - outside). If the room ran warmer than wanted, scale the
    flow down by (soll - out) / (ist - out), and up if colder. Clipped to 0.3 … 3.
    Returns None if the temperature difference is too small to learn from.
    """
    if ist - outdoor < 5.0 or soll - outdoor < 3.0:
        return None
    new = old * (soll - outdoor) / (ist - outdoor)
    return min(3.0, max(0.3, new))


def fit_characteristic(
    points: list[dict], k_exp: float, k_range: float, travel: float
) -> tuple[float, float, float] | None:
    """Fit exponent and range of the characteristic to measured flow ratios.

    Each point: {"a": angle before, "b": angle after, "ratio": flow_after / flow_before}
    (ratio estimated from spread_before / spread_after).
    Returns (k_exp, k_range, rms of log error) or None if fewer than MIN_POINTS usable points.
    """
    usable = [p for p in points if p.get("ratio") and 0.05 <= p["ratio"] <= 20 and p["a"] != p["b"]]
    if len(usable) < MIN_POINTS:
        return None
    best: tuple[float, float, float] | None = None
    ranges = [r for r in (270 + 22.5 * i for i in range(25)) if r <= travel] or [k_range]
    for k_range_c in ranges:
        for i in range(8, 81):
            k_exp_c = i * 0.05
            err = 0.0
            n = 0
            for p in usable:
                fa = flow_fraction(p["a"], k_exp_c, k_range_c)
                fb = flow_fraction(p["b"], k_exp_c, k_range_c)
                if fa <= 0.01 or fb <= 0.01:
                    err += 4.0
                    n += 1
                    continue
                err += (math.log(fb / fa) - math.log(p["ratio"])) ** 2
                n += 1
            rms = math.sqrt(err / n)
            if best is None or rms < best[2] - 1e-9:
                best = (round(k_exp_c, 2), k_range_c, rms)
    return best
