"""Room model, valve curves and the controller for valves with actuators (pure functions, no Home Assistant)."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Callable, Iterable

from .learn import cv_r2

MIN_PCT_FLOOR = 15.0        # darunter öffnet ein thermischer Antrieb bei 10 min PWM kaum noch
MIN_PCT_SPAN = 10.0         # Kreise mit viel Bedarf laut Abgleich bekommen bis zu 15 + 10 %
MIN_PCT_UNKNOWN = 20.0      # kein Wert im Abgleich
MIN_PCT_TIGHT = 30.0        # Räume mit knapper Reserve laut Heizlast: nie darunter
MODEL_MIN_HOURS = 24        # so viele brauchbare Stunden braucht ein Modell
MODEL_MIN_R2 = 0.25         # darunter erklärt das Modell zu wenig
MODEL_MIN_CV = 0.15         # 0.7.2: so viel muss es auch auf Stunden erklären, die es beim Anpassen nicht gesehen hat
TAU_MAX = 6                 # Totzeit des Estrichs: 0 bis 6 h werden probiert
HORIZON_EXTRA = 3           # so viele Stunden nach der Totzeit wird vorausgerechnet
DEADBAND_K = 0.05           # so nah an Soll ändert die Prognose-Regelung nichts
CHANGE_COST_U = 0.8         # K² je (Wirkung)²: 0,1 Wirkung Änderung kosten so viel wie 0,09 K Abweichung
BASE_COST_U = 0.3           # Zug zurück zur Grundstellung: Korrekturen bleiben klein
U_GRID = 0.01               # Auflösung der Wirkung bei der Suche
FALLBACK_GAIN_U = 0.33      # Wirkung je K, solange kein Modell da ist (entspricht 15 %/K)
FALLBACK_LOOK_H = 2.0       # Trend so viele Stunden vorausgedacht
FALLBACK_MIN_K = 0.1        # kleinste Abweichung, auf die ohne Modell reagiert wird
U_FLOOR = 0.02              # ein Kreis mit Stellwert > 0 gilt nie als ganz zu
RL_ROOM_MIN_K = 1.5         # Rücklauf so nah an Raumtemperatur: Spreizung sagt nichts mehr über den Durchfluss
CURVE_MAX_RMSE = 0.08       # Kennlinie aus dem Lernlauf nur bei so guter Anpassung
# 0.6.14: keine gelernte Kennlinie darf "voll offen" unter diesem Stellwert behaupten. Der Rücklauf sieht das Drosseln
# der getakteten Antriebe kaum (V2: 23,5 °C bei 15 % und 23,4 °C bei 50 %), die Räume und die Wärmepumpe schon:
# ELW 13.12. bei 17 % ausgekühlt, Thea 25.12. von 21 auf 31 % um 0,3 K gestiegen, und über 282 Heizstunden erklärt
# "voll ab 5 bis 30 %" die Wärmeleistung nicht besser als gar keine Ventil-Information (R² 0,49 bis 0,51 gegen
# 0,56 bei gleichmäßig bis 50 % und 0,62 bis 80 %). Nach oben lernt nur der Raumversuch ("Weiter öffnen").
FULL_MIN_PCT = 50.0

# Reserve laut Heizlast (Normleistung der Fußbodenheizung / Raumheizlast)
RESERVE_TIGHT = 1.25
RESERVE_HIGH = 1.8


def _de(x: float, d: int = 1, sign: bool = False) -> str:
    """Number with German decimal comma."""
    return (f"{x:+.{d}f}" if sign else f"{x:.{d}f}").replace(".", ",")


def reserve_class(r: float | None) -> str:
    """knapp / mittel / viel / unbekannt."""
    if r is None:
        return "unbekannt"
    if r < RESERVE_TIGHT:
        return "knapp"
    if r < RESERVE_HIGH:
        return "mittel"
    return "viel"


# Schrittweite und Korrekturspanne je Reserve: knappe Räume langsam und eng, viel Reserve schneller
LIMITS: dict[str, dict[str, float]] = {
    "knapp": {"max_du": 0.08, "corr": 0.25, "start": 60.0},
    "mittel": {"max_du": 0.12, "corr": 0.35, "start": 45.0},
    "viel": {"max_du": 0.15, "corr": 0.5, "start": 35.0},
    "unbekannt": {"max_du": 0.12, "corr": 0.35, "start": 50.0},
}


def min_pct(q: float | None, q_max: float, reserve: float | None = None) -> float:
    """Lowest percent for a valve: never below, so that water keeps flowing (hydraulic calculation + reserve)."""
    if q is None or q_max <= 0:
        base = MIN_PCT_UNKNOWN
    else:
        base = round(MIN_PCT_FLOOR + MIN_PCT_SPAN * min(q / q_max, 1.0))
    if reserve_class(reserve) == "knapp":
        base = max(base, MIN_PCT_TIGHT)
    return base


def hand_flow(pos: float, f: float | None, open_max: float, close_at: float) -> float:
    """Share of full flow of a hand valve: from the measured throttle if known, else from the position."""
    if f is not None:
        return min(max(1.0 - f, U_FLOOR), 1.0)
    if pos <= open_max:
        return 1.0
    if pos >= close_at:
        return U_FLOOR
    return 0.5


def start_pct(state: str | None, lo: float, reserve: float | None = None) -> float:
    """Percent to begin with when a hand valve gets an actuator.

    Open by hand (or not measured): start from the reserve of the room, a room with a lot of floor
    for its heat load starts lower. Throttled starts low, closed at the minimum.
    """
    if state == "zu":
        return lo
    if state == "gedrosselt":
        return max(lo, 35.0)
    return max(lo, LIMITS[reserve_class(reserve)]["start"])


# --------------------------------------------------------------------------- valve curve


@dataclass
class Curve:
    """Percent -> relative effect of one valve with actuator: 0 below p0, 1 from p1, ((p−p0)/(p1−p0))^g between.

    Three numbers are enough: the thermal drive with 10 min PWM averages the steep closing range of the
    valve out (learning run 10./11.12.2026: no knee, gradual from about 40 % down).
    """

    p0: float = 5.0
    p1: float = 50.0
    g: float = 1.0
    src: str = "Annahme"
    rmse: float | None = None
    t: str | None = None
    note: str = ""

    def u(self, pct: float | None) -> float:
        if pct is None:
            return 0.0
        if pct <= 0:
            return 0.0
        if pct >= self.p1:
            return 1.0
        if pct <= self.p0:
            return U_FLOOR
        x = (pct - self.p0) / (self.p1 - self.p0)
        return max(U_FLOOR, min(1.0, x ** self.g))

    def pct(self, u: float) -> float:
        """Smallest percent that gives at least the effect u (not rounded)."""
        if u >= 1.0:
            return self.p1
        if u <= U_FLOOR:
            return self.p0
        return self.p0 + (self.p1 - self.p0) * u ** (1.0 / self.g)

    def as_dict(self) -> dict[str, Any]:
        return {"p0": round(self.p0, 1), "p1": round(self.p1, 1), "g": round(self.g, 2), "src": self.src,
                "rmse": None if self.rmse is None else round(self.rmse, 3), "t": self.t, "note": self.note}

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "Curve":
        if not d:
            return cls()
        return cls(float(d.get("p0", 5.0)), float(d.get("p1", 50.0)), float(d.get("g", 1.0)),
                   d.get("src") or "Annahme", d.get("rmse"), d.get("t"), d.get("note") or "")

    def label(self) -> str:
        return f"{self.p0:.0f}/{self.p1:.0f}/{self.g:.2f}".replace(".", ",")


DEFAULT_CURVE = Curve()


def with_floor(curve: Curve) -> Curve:
    """No learned curve may call a valve fully open below FULL_MIN_PCT (0.6.14)."""
    if curve.p1 < FULL_MIN_PCT:
        curve.p1 = FULL_MIN_PCT
    return curve


def pct_to_u(pct: float, curve: Curve | None = None) -> float:
    """Share of full flow for a percent value (default curve until one is learned)."""
    return (curve or DEFAULT_CURVE).u(pct)


def _grid_fit(points: list[tuple[float, float]], p0s: Iterable[float], p1s: Iterable[float],
              gs: Iterable[float]) -> tuple[Curve, float] | None:
    best: tuple[Curve, float] | None = None
    p1s = list(p1s)
    gs = list(gs)
    for p0 in p0s:
        for p1 in p1s:
            if p1 < p0 + 5:
                continue
            for g in gs:
                c = Curve(p0, p1, g)
                err = math.sqrt(sum((c.u(p) - q) ** 2 for p, q in points) / len(points))
                if best is None or err < best[1] - 1e-9:
                    best = (c, err)
    return best


def curve_from_return(steps: list[dict[str, Any]]) -> tuple[Curve | None, str, list[tuple[float, float]]]:
    """Curve from a learning run: relative heat output per stage, from return, spread and room temperature.

    A floor loop cools the water exponentially towards the room: RL − T = (VL − T)·exp(−k/ṁ). So the relative
    flow is ln θ_ref / ln θ with θ = (VL − T)/(RL − T), and the relative output is that times the spread ratio.
    This is an estimate: there is no flow meter per circuit. Returns (curve or None, why, points).
    """
    pts = []
    for r in steps:
        pct, rl, sp, ist = r.get("pct"), r.get("rl"), r.get("sp"), r.get("ist")
        if None in (pct, rl, sp, ist):
            continue
        pts.append((float(pct), rl + sp, rl, ist, sp))
    if len(pts) < 4:
        return None, "zu wenige auswertbare Stufen (mindestens 4)", []
    ref = max(pts, key=lambda p: p[0])
    if ref[0] < 40:
        return None, "keine offene Vergleichsstufe (mindestens 40 %)", []
    gap = min(p[2] - p[3] for p in pts)
    if gap < RL_ROOM_MIN_K:
        return None, (f"Rücklauf liegt nur {_de(gap)} K über der Raumtemperatur: der Kreis gibt schon alles ab, die "
                      f"Spreizung sagt nichts über den Durchfluss. Kennlinie kommt aus der Raumreaktion."), []
    th_ref = (ref[1] - ref[3]) / (ref[2] - ref[3])
    if th_ref <= 1.05:
        return None, "Rücklauf kaum unter dem Vorlauf: keine Aussage", []
    out = []
    for pct, vl, rl, ist, sp in pts:
        th = (vl - ist) / (rl - ist)
        if th <= 1.05 or sp <= 0 or ref[4] <= 0:
            continue
        q = (math.log(th_ref) / math.log(th)) * sp / ref[4]
        out.append((pct, min(q, 1.2)))
    out.sort()
    for (p_lo, q_lo), (p_hi, q_hi) in zip(out, out[1:]):
        if q_lo > q_hi + 0.15:
            return None, f"widersprüchlich: bei {p_lo:.0f} % mehr Wirkung als bei {p_hi:.0f} %", out
    fit_ = _grid_fit(out, range(0, 31), range(int(FULL_MIN_PCT), 101, 5),
                     (0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.25, 1.5, 2.0, 2.5))
    if fit_ is None:
        return None, "keine Anpassung möglich", out
    curve, err = fit_
    if err > CURVE_MAX_RMSE:
        return None, (f"der Rücklauf zeigt das Drosseln hier nicht: die Messpunkte passen zu keiner Kennlinie mit "
                      f"„voll offen“ ab {FULL_MIN_PCT:.0f} % (Abweichung {_de(err, 2)})"), out
    curve.src, curve.rmse = "Lernlauf", err
    if ref[0] < 100:
        curve.note = f"Vergleichsstufe {ref[0]:.0f} % gilt als voller Durchfluss"
    return curve, "", out


def curve_from_points(steps: list[dict[str, Any]], assume: Curve) -> tuple[Curve | None, str, list[tuple[float, float]]]:
    """Curve from normal operation: the same physics as curve_from_return, but without a stage at full flow.

    The highest percent value seen is the yardstick. If it lies in the plateau of the assumed curve it counts as
    full flow, otherwise it gets the effect the assumed curve gives it and the end point (p1) stays as assumed:
    the shape below is learned, where the valve is fully open is not known yet.
    """
    pts = []
    for r in steps:
        pct, rl, sp, ist = r.get("pct"), r.get("rl"), r.get("sp"), r.get("ist")
        if None in (pct, rl, sp, ist):
            continue
        pts.append((float(pct), rl + sp, rl, ist, sp))
    # Stufen, bei denen der Rücklauf schon fast auf Raumtemperatur liegt, sagen nichts über den Durchfluss
    pts = [p for p in pts if p[2] - p[3] >= RL_ROOM_MIN_K]
    if len(pts) < 3:
        return None, "noch zu wenige auswertbare Stufen im Betrieb (mindestens 3)", []
    ref = max(pts, key=lambda p: p[0])
    th_ref = (ref[1] - ref[3]) / (ref[2] - ref[3])
    if th_ref <= 1.05 or ref[4] <= 0:
        return None, "Rücklauf kaum unter dem Vorlauf: keine Aussage", []
    full = ref[0] >= assume.p1
    u_ref = 1.0 if full else assume.u(ref[0])
    out = []
    for pct, vl, rl, ist, sp in pts:
        th = (vl - ist) / (rl - ist)
        if th <= 1.05 or sp <= 0:
            continue
        out.append((pct, min(u_ref * (math.log(th_ref) / math.log(th)) * sp / ref[4], 1.2)))
    out.sort()
    if len(out) < 3:
        return None, "noch zu wenige auswertbare Stufen im Betrieb", out
    for (p_lo, q_lo), (p_hi, q_hi) in zip(out, out[1:]):
        if q_lo > q_hi + 0.15:
            return None, f"widersprüchlich: bei {p_lo:.0f} % mehr Wirkung als bei {p_hi:.0f} %", out
    qs = [q for _, q in out]
    if max(qs) - min(qs) < 0.1 * max(qs):
        return None, "Rücklauf reagiert in den bisherigen Stufen nicht: noch keine Aussage", out
    gs = (0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.25, 1.5, 2.0, 2.5)
    p1s = range(int(FULL_MIN_PCT), 101, 5) if full else (max(assume.p1, FULL_MIN_PCT),)
    fit_ = _grid_fit(out, range(0, 31), p1s, gs)
    if fit_ is None:
        return None, "keine Anpassung möglich", out
    curve, err = fit_
    if err > CURVE_MAX_RMSE:
        return None, (f"der Rücklauf zeigt das Drosseln hier nicht: die Messpunkte passen zu keiner Kennlinie mit "
                      f"„voll offen“ ab {FULL_MIN_PCT:.0f} % (Abweichung {_de(err, 2)})"), out
    curve.src, curve.rmse = "Betrieb", err
    if not full:
        curve.note = f"bis {ref[0]:.0f} % gelernt, voll offen weiter angenommen bei {assume.p1:.0f} %"
    return curve, "", out


ROOM_GRID_P0 = (0, 5, 10, 15, 20)
ROOM_GRID_P1 = (50, 60, 80)          # 0.6.14: nicht unter FULL_MIN_PCT
ROOM_GRID_G = (0.5, 1.0, 2.0)


# --------------------------------------------------------------------------- room model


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
    cv: float | None = None     # 0.7.2: Güte auf Stunden, die beim Anpassen nicht dabei waren (Blöcke der Zeit nach)

    @property
    def ok(self) -> bool:
        # 0.7.2: erst beweisen, dann benutzen. Bis 0.7.1 reichte die Güte auf den Stunden, an die es angepasst war.
        return (self.n >= MODEL_MIN_HOURS and self.r2 >= MODEL_MIN_R2 and self.a > 0 and self.b >= 0
                and self.cv is not None and self.cv >= MODEL_MIN_CV)

    def as_dict(self) -> dict[str, Any]:
        return {"a": round(self.a, 5), "b": round(self.b, 5), "c": round(self.c, 4), "d": round(self.d, 4),
                "tau": self.tau, "r2": round(self.r2, 3), "rmse": round(self.rmse, 3), "n": self.n,
                "cv": None if self.cv is None else round(self.cv, 3), "ok": self.ok}

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "Model | None":
        if not d:
            return None
        return cls(d["a"], d["b"], d["c"], d["d"], int(d["tau"]), d["r2"], d["rmse"], int(d["n"]), d.get("cv"))

    def step(self, t: float, u: float, vl: float, out: float, pv: float) -> float:
        return t + self.a * u * (vl - t) - self.b * (t - out) + self.c * pv + self.d


def fit(hours: list[dict[str, Any]], slug: str, taus: Iterable[int] | None = None) -> Model | None:
    """Fit the room model on hourly rows. Each row: t (hour index), vl, out, pv, heat (share), T[slug], u[slug].

    Only hours with heating (≥ 60 % of the hour): during hot water and defrost the floor gets no heat at all.
    """
    rows = {int(h["t"]): h for h in hours}
    best: Model | None = None
    best_xy: tuple[list[list[float]], list[float]] = ([], [])
    for tau in (range(TAU_MAX + 1) if taus is None else taus):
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
            best, best_xy = model, (xs, ys)
    if best is not None:
        best.cv = cv_r2(best_xy[0], best_xy[1])
    return best


def unit_u(parts: list[tuple[float, float]]) -> float | None:
    """Effect of a room or zone: flow shares weighted with the design flow of each circuit. parts: (q, u)."""
    if not parts:
        return None
    total = sum(q for q, _ in parts)
    if total <= 0:
        return sum(u for _, u in parts) / len(parts)
    return sum(q * u for q, u in parts) / total


def rows_for(hours: list[dict[str, Any]], unit: str, valves: list[int], weights: dict[int, float],
             curves: dict[int, Curve], fallback_key: str | None = None) -> list[dict[str, Any]]:
    """Hourly rows with T and u of one unit (room or zone), u recomputed from the raw percent with the curves.

    Rows from before 0.5.0 have no raw values: they keep the stored room share (rooms only).
    """
    out = []
    for h in hours:
        p, f = h.get("p") or {}, h.get("f") or {}
        parts = []
        for v in valves:
            key = str(v)
            if key in p:
                parts.append((weights[v], curves.get(v, DEFAULT_CURVE).u(p[key])))
            elif key in f:
                parts.append((weights[v], f[key]))
            else:
                parts = None
                break
        u = unit_u(parts) if parts else None
        if u is None and fallback_key is not None:
            u = (h.get("u") or {}).get(fallback_key)
        t = (h.get("T") or {}).get(unit)
        out.append({"t": h["t"], "heat": h.get("heat"), "vl": h.get("vl"), "out": h.get("out"), "pv": h.get("pv"),
                    "T": {unit: t} if t is not None else {}, "u": {unit: u} if u is not None else {}})
    return out


def _variation(hours: list[dict[str, Any]], knx: list[int]) -> str:
    """'' if the percent values moved enough to say something about the curve, else why not."""
    spread = []
    for h in hours:
        p = h.get("p") or {}
        vals = [p[str(v)] for v in knx if str(v) in p]
        if vals and (h.get("heat") or 0) >= 0.6:
            spread.append(sum(vals) / len(vals))
    if len(spread) < 48:
        return f"erst {len(spread)} Heizstunden mit Stellantrieb (mindestens 48)"
    m = sum(spread) / len(spread)
    sd = math.sqrt(sum((x - m) ** 2 for x in spread) / len(spread))
    if sd < 3.0:
        return "der Stellwert hat sich kaum bewegt: noch keine Aussage über die Kennlinie"
    return ""


def compare_curves(hours: list[dict[str, Any]], unit: str, valves: list[int], weights: dict[int, float],
                   cur: dict[int, Curve], trial: dict[int, Curve], knx: list[int],
                   tau: int | None) -> tuple[float, float, str]:
    """Room model quality with a proposed curve against the current one: (r² new, r² now, why no answer)."""
    why = _variation(hours, knx)
    if why:
        return 0.0, 0.0, why
    taus = None if tau is None else [tau]
    a = fit(rows_for(hours, unit, valves, weights, cur), unit, taus)
    b = fit(rows_for(hours, unit, valves, weights, trial), unit, taus)
    return (b.r2 if b else 0.0), (a.r2 if a else 0.0), ""


def curve_from_room(hours: list[dict[str, Any]], unit: str, valves: list[int], weights: dict[int, float],
                    curves: dict[int, Curve], knx: list[int], tau: int | None) -> tuple[Curve | None, float, float, str]:
    """Which curve explains the room best? Same candidate curve for all actuators of the unit.

    Returns (best curve or None, its r², r² with the current curves, why not).
    """
    why = _variation(hours, knx)
    if why:
        return None, 0.0, 0.0, why
    taus = None if tau is None else [tau]
    cur = fit(rows_for(hours, unit, valves, weights, curves), unit, taus)
    r2_now = cur.r2 if cur else 0.0
    best: tuple[Curve, float] | None = None
    for p0 in ROOM_GRID_P0:
        for p1 in ROOM_GRID_P1:
            if p1 < p0 + 10:
                continue
            for g in ROOM_GRID_G:
                c = Curve(float(p0), float(p1), g, "Raumreaktion")
                trial = dict(curves)
                for v in knx:
                    trial[v] = c
                mdl = fit(rows_for(hours, unit, valves, weights, trial), unit, taus)
                if mdl is not None and mdl.a > 0 and (best is None or mdl.r2 > best[1] + 1e-6):
                    best = (c, mdl.r2)
    if best is None:
        return None, 0.0, r2_now, "kein Modell anpassbar"
    return best[0], best[1], r2_now, ""


# --------------------------------------------------------------------------- controller


def predict(model: Model, t_now: float, u_past: list[float], u_new: float, vl: float, out: float, pv: float) -> float:
    """Room temperature after tau + HORIZON_EXTRA hours if u_new is set now.

    u_past are the shares of the last tau hours (oldest first); they still act during the dead time, so heat
    that is already on its way counts and is not ordered a second time.
    """
    t = t_now
    pending = list(u_past[-model.tau:]) if model.tau else []
    while len(pending) < model.tau:
        pending.insert(0, u_new if not u_past else u_past[0])
    for k in range(model.tau + HORIZON_EXTRA):
        u = pending[k] if k < len(pending) else u_new
        t = model.step(t, u, vl, out, pv)
    return t


def _band(u_now: float, base: float, max_du: float, corr: float) -> tuple[float, float]:
    lo = max(0.0, u_now - max_du, min(u_now, base - corr))
    hi = min(1.0, u_now + max_du, max(u_now, base + corr))
    return lo, hi


def choose(model: Model, soll: float, t_now: float, u_past: list[float], u_now: float, base: float,
           eff: Callable[[float], float], vl: float, out: float, pv: float, max_du: float,
           corr: float, act_band: float = DEADBAND_K) -> tuple[float, float, float]:
    """Best requested effect for the forecast: (effect, forecast with it, forecast if nothing changes).

    eff maps a requested effect to what the valves really deliver (minimum percent, curve plateaus).
    The cost has three parts: distance to soll, size of the change, distance to the base position.
    """
    keep = predict(model, t_now, u_past, eff(u_now), vl, out, pv)
    if abs(keep - soll) <= max(DEADBAND_K, act_band):
        return u_now, keep, keep
    lo, hi = _band(u_now, base, max_du, corr)
    best = (u_now, keep, (keep - soll) ** 2 + BASE_COST_U * (u_now - base) ** 2)
    k = math.ceil(lo / U_GRID - 1e-9)
    while k * U_GRID <= hi + 1e-9:
        u = round(k * U_GRID, 4)
        f = predict(model, t_now, u_past, eff(u), vl, out, pv)
        cost = (f - soll) ** 2 + CHANGE_COST_U * (u - u_now) ** 2 + BASE_COST_U * (u - base) ** 2
        if cost < best[2] - 1e-9:
            best = (u, f, cost)
        k += 1
    return best[0], best[1], keep


def fallback(soll: float, t_now: float, trend: float | None, u_now: float, base: float, max_du: float,
             corr: float, gain: float = 1.0, act_band: float = FALLBACK_MIN_K,
             look_h: float = FALLBACK_LOOK_H) -> tuple[float, float]:
    """Without a model: step proportional to where the room is heading. Returns (effect, projected deviation).

    The projection over look_h brakes before the Soll: a room already moving home gets a small projected
    deviation and no (or only a small) step, so the slow floor heating does not overshoot. Acting only starts
    once the projected deviation leaves the act band; measuring and logging stay at full resolution.
    """
    now_e = t_now - soll
    e = now_e + (trend or 0.0) * look_h
    # schießt der Trend übers Ziel (Projektion hat anderes Vorzeichen als jetzt), nicht dagegen stellen
    if now_e * e < 0:
        return u_now, e
    if abs(e) < act_band:
        return u_now, e
    lo, hi = _band(u_now, base, max_du, corr)
    step = -FALLBACK_GAIN_U * e * gain
    return round(min(hi, max(lo, u_now + step)), 2), e


SHARE_UNKNOWN = 0.1         # Kreis ohne Wert im Abgleich (Diele OG: wird mitgeheizt)
SHARE_FLOOR = 0.03          # kleinster Anteil, damit ein Kreis nie ganz aus der Verteilung fällt


def design_share(q: float | None, q_open: float) -> float:
    """Share of full flow a circuit needs by the hydraulic calculation: design flow / flow of an open valve."""
    if q is None or q_open <= 0:
        return SHARE_UNKNOWN
    return max(SHARE_FLOOR, min(1.0, q / q_open))


def spread_effects(u: float, shares: dict[int, float], weights: dict[int, float]) -> dict[int, float]:
    """Effect per valve for a requested effect of the unit, keeping the hydraulic distribution.

    Every valve gets k × its design share, capped at fully open. k is chosen so that the weighted mean is u.
    Up to k = 1 the house stays balanced as calculated; beyond that the largest circuits are already open and the
    smaller ones follow, until at u = 1 everything is open.
    """
    total = sum(weights[v] for v in shares)
    if total <= 0:
        return {v: min(max(u, 0.0), 1.0) for v in shares}
    u = min(max(u, 0.0), 1.0)

    def mean_at(k: float) -> float:
        return sum(weights[v] * min(1.0, k * shares[v]) for v in shares) / total

    lo, hi = 0.0, 1.0 / min(shares.values())
    if u >= mean_at(hi) - 1e-9:
        return {v: 1.0 for v in shares}
    for _ in range(50):
        mid = (lo + hi) / 2
        if mean_at(mid) < u:
            lo = mid
        else:
            hi = mid
    return {v: min(1.0, hi * shares[v]) for v in shares}


def design_u(shares: dict[int, float], weights: dict[int, float], factor: dict[int, float] | None = None) -> float:
    """Effect of a unit at the hydraulic design point (optionally scaled per valve, e.g. from the hand setting)."""
    total = sum(weights[v] for v in shares)
    if total <= 0:
        return 1.0
    return sum(weights[v] * min(1.0, shares[v] * (factor or {}).get(v, 1.0)) for v in shares) / total


def plan_pcts(u: float, curves: dict[int, Curve], mins: dict[int, float], current: dict[int, float | None],
              shares: dict[int, float] | None = None, weights: dict[int, float] | None = None) -> dict[int, float]:
    """Percent per valve for a requested effect: each through its own curve, never below its minimum.

    With shares (hydraulic calculation) the effect is distributed in that ratio, without them every valve gets the
    same effect. In the plateau (full effect) a valve that is already there stays where it is.
    """
    if shares and weights and len(curves) > 0 and all(v in shares and v in weights for v in curves):
        effects = spread_effects(u, {v: shares[v] for v in curves}, weights)
    else:
        effects = {v: u for v in curves}
    out = {}
    for v, c in curves.items():
        e = effects[v]
        cur = current.get(v)
        if e >= 0.999 and cur is not None and cur >= c.p1:
            out[v] = float(cur)
            continue
        p = math.ceil(c.pct(e) - 1e-6) if e > U_FLOOR else math.ceil(c.p0)
        out[v] = float(min(100.0, max(mins.get(v, 0.0), p)))
    return out


# --------------------------------------------------------------------------- heating curve


@dataclass
class UnitDay:
    """Means of the last day for one room or zone (heating hours only)."""

    unit: str
    name: str
    dev: float          # Raum − Soll
    u: float            # Wirkung der Ventile (1 = alles offen)
    t: float            # Raumtemperatur
    n: int
    at_min: bool = False    # überwiegend am Mindest-Stellwert
    base: float | None = None   # 0.7.0: gelernte Grundstellung (Wirkung, die den Raum über Tage hält)

    @property
    def need(self) -> float:
        """What the room needs: the learned base position counts, not only how far it happened to be open lately.

        28.12.2026: nach einem Sonnentag war das Wohnzimmer 24 h gedrosselt, das Tagesmittel sagte 30 % Wirkung und
        die App riet "Vorlauf 3 K senken". Gehalten hat der Raum davor und danach nur mit 100 %.
        """
        return self.u if self.base is None else max(self.u, float(self.base))


@dataclass
class CurveVerdict:
    verdict: str        # "hoch", "tief", "passt", "" (zu wenig Daten)
    leit: str | None
    dvl: float | None = None
    text: str = ""
    units: list[dict[str, Any]] = field(default_factory=list)


VERDICT_MAX_K = 1.0         # 0.7.0: je Empfehlung höchstens so viel am Vorlauf (vorher bis 3 K)


def heating_verdict(days: list[UnitDay], vl: float | None, out: float | None, tol: float,
                    recent_cold: list[str] | None = None) -> CurveVerdict:
    """Is the heating curve right? Judged by the room that needs the most (the Leitraum).

    Right = the Leitraum is (almost) fully open and just reaches its temperature. All rooms throttled and none
    too cold = Vorlauf higher than needed. Leitraum open and still too cold = curve too low.
    recent_cold: rooms that were too cold with open valves in the last hours; then lowering is never advised.
    """
    units = [{"unit": d.unit, "name": d.name, "dev": round(d.dev, 2), "u": round(d.u, 2),
              "need": round(d.need, 2)} for d in days]
    if len(days) < 3 or vl is None:
        return CurveVerdict("", None, None, "Noch zu wenig Daten (mindestens 3 Räume mit 12 Heizstunden).", units)
    # 0.6.11: Leitraum ist der kälteste unter den (fast) offenen Räumen. Vorher gewann bei gleicher Wirkung der
    # Raum mit 100 %, auch wenn seine Kennlinie schon bei 20 % voll ist und er am Minimum zu warm steht (Thea).
    # 0.6.12: ein Raum am Mindest-Stellwert ist nie Leitraum, egal was seine Kennlinie dort behauptet. Nur wenn alle
    # Räume dort stehen, zählen sie (dann ist der Vorlauf wirklich zu hoch).
    # 0.7.0: "braucht viel" misst die gelernte Grundstellung mit, nicht nur das Mittel des letzten Tages.
    free = [d for d in days if not d.at_min] or days
    open_days = [d for d in free if d.need >= 0.9]
    leit = (min(open_days, key=lambda d: (d.dev, -d.need)) if open_days
            else max(free, key=lambda d: (round(d.need, 2), -d.dev)))
    cold = [d for d in days if d.dev < -tol]
    cold_open = [d for d in free if d.u >= 0.9 and d.dev < -tol]
    if cold_open:
        leit = min(cold_open, key=lambda d: d.dev)
        up = abs(leit.dev)
        if out is not None and leit.t - out > 3:
            up = abs(leit.dev) * (vl - out) / (leit.t - out) * 0.7
        up = min(VERDICT_MAX_K, max(0.5, round(up * 2) / 2))
        return CurveVerdict("tief", leit.unit, -up,
                            f"Leitraum {leit.name}: Ventile offen ({leit.u * 100:.0f} %) und trotzdem "
                            f"{_de(abs(leit.dev))} K zu kalt. Mehr geht nur über die Heizkurve: Vorlauf etwa "
                            f"{_de(up)} K anheben.",
                            units)
    if not cold:
        dvl = 0.0
        if leit.need < 0.75:
            dvl = max(dvl, (1.0 - leit.need) * (vl - leit.t) * 0.5)
        if leit.dev > tol and out is not None and leit.t - out > 3:
            dvl = max(dvl, leit.dev * (vl - out) / (leit.t - out) * 0.7)
        if dvl >= 0.4 and recent_cold:
            return CurveVerdict("passt", leit.unit, None,
                                f"Heizkurve nicht senken: im Tagesmittel wäre Luft, aber in den letzten Stunden war "
                                f"{', '.join(recent_cold)} bei offenen Ventilen zu kalt.", units)
        if dvl >= 0.4:
            dvl = min(VERDICT_MAX_K, max(0.5, round(dvl * 2) / 2))
            why = (f"alle Räume gedrosselt, selbst der Leitraum {leit.name} braucht nur {leit.need * 100:.0f} %"
                   if leit.need < 0.75 else f"selbst der Leitraum {leit.name} ist {_de(leit.dev)} K zu warm")
            return CurveVerdict("hoch", leit.unit, dvl,
                                f"Vorlauf höher als nötig: {why}, kein Raum zu kalt. Vorlauf etwa "
                                f"{_de(dvl)} K senken (Heizkurve flacher oder nach unten verschieben). Spart Strom. "
                                f"Danach ein paar Tage warten, die Bewertung rechnet neu.",
                                units)
    return CurveVerdict("passt", leit.unit, None,
                        f"Heizkurve passt: Leitraum {leit.name} braucht {leit.need * 100:.0f} % Wirkung, "
                        f"{_de(leit.dev, 1, True)} K zum Soll.", units)
