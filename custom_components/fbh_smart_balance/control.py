"""Room model and percent controller for valves with actuators (pure functions, no Home Assistant)."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

MIN_PCT_FLOOR = 15.0        # darunter öffnet ein thermischer Antrieb bei 10 min PWM kaum noch
MIN_PCT_SPAN = 10.0         # Kreise mit viel Bedarf laut Abgleich bekommen bis zu 15 + 10 %
MIN_PCT_UNKNOWN = 20.0      # kein Wert im Abgleich
MODEL_MIN_HOURS = 24        # so viele brauchbare Stunden braucht ein Modell
MODEL_MIN_R2 = 0.25         # darunter erklärt das Modell zu wenig
TAU_MAX = 6                 # Totzeit des Estrichs: 0 bis 6 h werden probiert
HORIZON_EXTRA = 3           # so viele Stunden nach der Totzeit wird vorausgerechnet
CHANGE_COST = 0.0004        # K² je (Prozent)²: 10 % Änderung kosten so viel wie 0,2 K Abweichung
MAX_STEP = 25               # Prozent je Entscheidung höchstens
DEADBAND_K = 0.05           # so nah an Soll ändert die Prognose-Regelung nichts
FALLBACK_GAIN = 15.0        # % je K, solange kein Modell da ist
FALLBACK_LOOK_H = 2.0       # Trend so viele Stunden vorausgedacht
FALLBACK_MIN_K = 0.1        # kleinste Abweichung, auf die ohne Modell reagiert wird
FALLBACK_MAX_STEP = 15


def min_pct(q: float | None, q_max: float) -> float:
    """Lowest percent for a valve: never below, so that water keeps flowing (from the hydraulic calculation)."""
    if q is None or q_max <= 0:
        return MIN_PCT_UNKNOWN
    return round(MIN_PCT_FLOOR + MIN_PCT_SPAN * min(q / q_max, 1.0))


def hand_flow(pos: float, f: float | None, open_max: float, close_at: float) -> float:
    """Share of full flow of a hand valve: from the measured throttle if known, else from the position."""
    if f is not None:
        return min(max(1.0 - f, 0.02), 1.0)
    if pos <= open_max:
        return 1.0
    if pos >= close_at:
        return 0.02
    return 0.5


def start_pct(state: str | None, lo: float) -> float:
    """Percent to begin with when a hand valve gets an actuator: open stays open, throttled starts low."""
    if state == "zu":
        return lo
    if state == "gedrosselt":
        return max(lo, 35.0)
    return 50.0


def _solve(a: list[list[float]], b: list[float]) -> list[float] | None:
    """Gaussian elimination for the small normal equations (no numpy in Home Assistant core)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            return None
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                for c in range(col, n + 1):
                    m[r][c] -= f * m[col][c]
    return [m[i][n] / m[i][i] for i in range(n)]


@dataclass
class Model:
    """dT/dt [K/h] = a·u(t−tau)·(VL−T) − b·(T−Außen) + c·PV[kW] + d"""

    a: float
    b: float
    c: float
    d: float
    tau: int
    r2: float
    rmse: float
    n: int

    @property
    def ok(self) -> bool:
        return self.n >= MODEL_MIN_HOURS and self.r2 >= MODEL_MIN_R2 and self.a > 0 and self.b >= 0

    def as_dict(self) -> dict[str, Any]:
        return {"a": round(self.a, 5), "b": round(self.b, 5), "c": round(self.c, 4), "d": round(self.d, 4),
                "tau": self.tau, "r2": round(self.r2, 3), "rmse": round(self.rmse, 3), "n": self.n, "ok": self.ok}

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "Model | None":
        if not d:
            return None
        return cls(d["a"], d["b"], d["c"], d["d"], int(d["tau"]), d["r2"], d["rmse"], int(d["n"]))

    def step(self, t: float, u: float, vl: float, out: float, pv: float) -> float:
        return t + self.a * u * (vl - t) - self.b * (t - out) + self.c * pv + self.d


def fit(hours: list[dict[str, Any]], slug: str) -> Model | None:
    """Fit the room model on hourly rows. Each row: t (hour index), vl, out, pv, heat (share), T[slug], u[slug]."""
    rows = {int(h["t"]): h for h in hours}
    best: Model | None = None
    for tau in range(TAU_MAX + 1):
        xs: list[list[float]] = []
        ys: list[float] = []
        for k, h in rows.items():
            nxt, lag = rows.get(k + 1), rows.get(k - tau)
            if nxt is None or lag is None:
                continue
            t0, t1 = h["T"].get(slug), nxt["T"].get(slug)
            u = lag["u"].get(slug)
            if None in (t0, t1, u, h.get("vl"), h.get("out")) or (h.get("heat") or 0) < 0.6:
                continue
            xs.append([u * (h["vl"] - t0), -(t0 - h["out"]), (h.get("pv") or 0.0) / 1000.0, 1.0])
            ys.append(t1 - t0)
        if len(ys) < 12:
            continue
        n = len(ys)
        ata = [[sum(x[i] * x[j] for x in xs) + (1e-3 if i == j else 0.0) for j in range(4)] for i in range(4)]
        aty = [sum(x[i] * y for x, y in zip(xs, ys)) for i in range(4)]
        sol = _solve(ata, aty)
        if sol is None:
            continue
        pred = [sum(p * q for p, q in zip(sol, x)) for x in xs]
        mean_y = sum(ys) / n
        ss_tot = sum((y - mean_y) ** 2 for y in ys)
        ss_res = sum((y - p) ** 2 for y, p in zip(ys, pred))
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-9 else 0.0
        model = Model(sol[0], sol[1], sol[2], sol[3], tau, r2, math.sqrt(ss_res / n), n)
        if model.a <= 0:
            continue
        if best is None or model.r2 > best.r2 + 0.01:
            best = model
    return best


def predict(model: Model, t_now: float, u_past: list[float], u_new: float, vl: float, out: float, pv: float) -> float:
    """Room temperature after tau + HORIZON_EXTRA hours if u_new is set now.

    u_past are the shares of the last tau hours (oldest first); they still act during the dead time.
    """
    t = t_now
    pending = list(u_past[-model.tau:]) if model.tau else []
    while len(pending) < model.tau:
        pending.insert(0, u_new if not u_past else u_past[0])
    for k in range(model.tau + HORIZON_EXTRA):
        u = pending[k] if k < len(pending) else u_new
        t = model.step(t, u, vl, out, pv)
    return t


def choose(model: Model, soll: float, t_now: float, u_past: list[float], pct_now: float, lo: float,
           vl: float, out: float, pv: float, to_u) -> tuple[float, float, float]:
    """Best percent for the forecast: (percent, forecast with it, forecast if nothing changes)."""
    keep = predict(model, t_now, u_past, to_u(pct_now), vl, out, pv)
    if abs(keep - soll) <= DEADBAND_K:
        return pct_now, keep, keep
    lo_c = max(lo, pct_now - MAX_STEP)
    hi_c = min(100.0, pct_now + MAX_STEP)
    best = (pct_now, keep, (keep - soll) ** 2)
    p = math.ceil(lo_c)
    while p <= hi_c:
        f = predict(model, t_now, u_past, to_u(p), vl, out, pv)
        cost = (f - soll) ** 2 + CHANGE_COST * (p - pct_now) ** 2
        if cost < best[2] - 1e-9:
            best = (float(p), f, cost)
        p += 1
    return best[0], best[1], keep


def fallback(soll: float, t_now: float, trend: float | None, pct_now: float, lo: float) -> tuple[float, float]:
    """Without a model: step proportional to where the room is heading. Returns (percent, expected deviation)."""
    e = t_now - soll + (trend or 0.0) * FALLBACK_LOOK_H
    if abs(e) < FALLBACK_MIN_K:
        return pct_now, e
    step = max(-FALLBACK_MAX_STEP, min(FALLBACK_MAX_STEP, -FALLBACK_GAIN * e))
    step = round(step) or (-1 if e > 0 else 1)
    return float(min(100.0, max(lo, pct_now + step))), e


def pct_to_u(pct: float) -> float:
    """Share of full flow for a percent value. Thermal drives lag: below ~10 % they barely open.

    Measured 10./11.12.2026: return at 40 % equal to 100 %, the drop starts below. Linear above 10 % is a
    first guess; the room model absorbs the scale.
    """
    if pct <= 0:
        return 0.0
    return min(1.0, max(0.02, (pct - 5.0) / 45.0)) if pct < 50 else 1.0
