"""Pure calculation functions (no Home Assistant imports, unit-testable)."""
from __future__ import annotations

from .const import BAND_START, FINE_DEG, STEP_DEG


def round_step(deg: float, step: float = STEP_DEG) -> float:
    """Round to the 22.5° raster."""
    return round(float(deg) / step) * step


def round_fine(deg: float) -> float:
    """Round to half notches (11.25°), the finest position that can be entered."""
    return round(float(deg) / FINE_DEG) * FINE_DEG


def fmt_u(deg: float | None) -> str:
    """Angle as 'n U + r°' (German decimal comma)."""
    if deg is None:
        return "–"
    d = round_fine(abs(deg))
    turns = int(d // 360)
    rest = d - turns * 360
    rest_txt = f"{rest:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{turns} U + {rest_txt}°"


def open_top(close_at: float) -> float:
    """Highest position that still counts as open (no throttling) for a valve."""
    return max(0.0, min(BAND_START, close_at - STEP_DEG))


def start_position(q: float | None, q_open: float, close_at: float) -> float:
    """Start position from the Abgleich: circuits needing less than half the open flow start throttled."""
    if q is None or q / q_open >= 0.5:
        return 0.0
    return step_closer(0.0, close_at)


def ladder_index(pos: float, close_at: float = 360.0) -> int:
    """0 = open (up to the top of the open range), then one per 22.5° step."""
    top = open_top(close_at)
    if pos <= top:
        return 0
    return int(round((pos - top) / STEP_DEG))


def step_closer(pos: float, close_at: float) -> float:
    """Next position towards closed. Unchanged if already closed."""
    if pos >= close_at:
        return pos
    top = open_top(close_at)
    if pos <= top:
        return min(top + STEP_DEG, close_at)
    return min(pos + STEP_DEG, close_at)


def step_closer_keep_flow(pos: float, close_at: float) -> float | None:
    """Next position towards closed that still lets water through, None if there is none.

    A full step that would close the valve becomes a half notch; after that the valve stays.
    """
    if pos >= close_at:
        return None
    nxt = step_closer(pos, close_at)
    if nxt < close_at:
        return nxt
    half = max(pos, open_top(close_at)) + FINE_DEG
    return half if pos < half < close_at else None


def step_open(pos: float, close_at: float) -> float:
    """Next position towards open. Unchanged once the valve is in the open range."""
    top = open_top(close_at)
    if pos <= top:
        return pos
    if pos >= close_at:
        return max(close_at - STEP_DEG, top)
    return max(pos - STEP_DEG, top)


def pick_valve(valves: dict[int, tuple[float, float, float]], direction: int) -> int | None:
    """Which valve of a room to move next.

    valves: {id: (pos, close_at, q)}.  direction +1 = throttle, -1 = open.
    Throttle: the least throttled valve first, among equals the one that needs the
    least flow per Abgleich. Open: the most throttled first, among equals the one
    that needs the most flow.
    """
    best = None
    for v, (pos, close_at, q) in valves.items():
        if direction > 0:
            if pos >= close_at:
                continue
            key = (ladder_index(pos, close_at), q, v)
        else:
            if step_open(pos, close_at) == pos:
                continue
            key = (-ladder_index(pos, close_at), -q, v)
        if best is None or key < best[0]:
            best = (key, v)
    return best[1] if best else None


def closure_fraction(spread: float, spread_open: float, spread_closed: float) -> float | None:
    """0 = behaves like open, 1 = return has cooled to manifold temperature (closed)."""
    denom = spread_closed - spread_open
    if denom < 1.5:
        return None
    return max(-0.2, min(1.2, (spread - spread_open) / denom))


def common_bias(devs: list[float], tol: float) -> float:
    """Deviation shared by all rooms = heating curve, not valves.

    Only if even the room with the highest demand is too warm (or the one with the
    lowest demand too cold). Needs at least 3 rooms.
    """
    if len(devs) < 3:
        return 0.0
    if min(devs) > tol:
        return min(devs)
    if max(devs) < -tol:
        return max(devs)
    return 0.0
