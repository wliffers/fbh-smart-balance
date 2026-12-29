"""Lernkern (0.7.0): jeder gelernte Wert sagt vorher und wird an neuen Daten geprüft, bevor er entscheidet.

Drei Lerner, alle nach demselben Muster:

* Raumantwort   – wie stark und wie schnell ein Raum auf mehr oder weniger Ventilöffnung antwortet.
* Wärmemenge    – welche Ventil-Kennlinie die Wärmeleistung der Wärmepumpe am besten erklärt.
* Haltepunkt    – welche Öffnung einen Raum bei welchem Wetter hält (läuft in 0.7.0 nur mit).

Der Prüfstand (Score) vergleicht jede Vorhersage eines Lerners mit dem, was ohne ihn angenommen worden wäre.
Nur was auf neuen Daten besser ist, wird scharf; wird es schlechter, fällt es zurück. Reines Python, ohne
Home Assistant, damit sich alles einzeln testen lässt.
"""
from __future__ import annotations

from statistics import mean
from typing import Any, Callable, Iterable, Sequence

# ---------------------------------------------------------------- Prüfstand

SCORE_KEEP = 60             # so viele geprüfte Vorhersagen bleiben je Lerner
SCORE_HIT_K = 0.2           # Vorhersage auf so viele K genau = Treffer
SCORE_MIN_N = 20            # so viele Prüfungen, bevor ein Lerner scharf werden kann
SCORE_MIN_DAYS = 3.0        # ... verteilt über mindestens so viele Tage
SCORE_MARGIN = 0.10         # ... und im Mittel so viel genauer als ohne ihn
SCORE_DROP_N = 20           # zurück, wenn die letzten so vielen Prüfungen schlechter waren als ohne ihn
SCORE_DROP_MARGIN = 0.05    # ... und zwar um mehr als so viel (damit ein Lerner nicht ständig an- und ausgeht)


class Score:
    """Running comparison of a learner with its baseline: rows of [time in hours, error learner, error baseline]."""

    def __init__(self, rows: Iterable[Sequence[float]] | None = None, keep: int = SCORE_KEEP) -> None:
        self.rows: list[list[float]] = [[float(a), float(b), float(c)] for a, b, c in (rows or [])][-keep:]
        self.keep = keep

    def add(self, t_h: float, err: float, err_base: float) -> None:
        self.rows.append([round(float(t_h), 2), round(float(err), 3), round(float(err_base), 3)])
        del self.rows[:-self.keep]

    @property
    def n(self) -> int:
        return len(self.rows)

    @property
    def days(self) -> float:
        return (self.rows[-1][0] - self.rows[0][0]) / 24.0 if len(self.rows) > 1 else 0.0

    @staticmethod
    def _mae(rows: list[list[float]], col: int) -> float | None:
        return mean(abs(r[col]) for r in rows) if rows else None

    @property
    def mae(self) -> float | None:
        return self._mae(self.rows, 1)

    @property
    def mae_base(self) -> float | None:
        return self._mae(self.rows, 2)

    @property
    def hit(self) -> float | None:
        """Share of predictions within SCORE_HIT_K (0..1)."""
        return mean(1.0 if abs(r[1]) <= SCORE_HIT_K else 0.0 for r in self.rows) if self.rows else None

    @property
    def hit_base(self) -> float | None:
        return mean(1.0 if abs(r[2]) <= SCORE_HIT_K else 0.0 for r in self.rows) if self.rows else None

    def better(self, min_n: int = SCORE_MIN_N, min_days: float = SCORE_MIN_DAYS, margin: float = SCORE_MARGIN) -> bool:
        if self.n < min_n or self.days < min_days:
            return False
        base = self.mae_base or 0.0
        return base > 0 and (self.mae or 0.0) <= (1.0 - margin) * base

    def worse(self, last: int = SCORE_DROP_N) -> bool:
        rows = self.rows[-last:]
        if len(rows) < last:
            return False
        return (self._mae(rows, 1) or 0.0) > (1.0 + SCORE_DROP_MARGIN) * (self._mae(rows, 2) or 0.0)

    def as_list(self) -> list[list[float]]:
        return [list(r) for r in self.rows]

    def view(self) -> dict[str, Any]:
        rnd = lambda x, d=2: None if x is None else round(x, d)  # noqa: E731
        return {"n": self.n, "days": round(self.days, 1), "mae": rnd(self.mae), "mae_base": rnd(self.mae_base),
                "hit": rnd(self.hit), "hit_base": rnd(self.hit_base)}


# ---------------------------------------------------------------- kleine lineare Algebra

def lstsq(rows: Sequence[Sequence[float]], y: Sequence[float], ridge: float = 1e-9) -> list[float] | None:
    """Least squares through the normal equations (a handful of columns). None if the system is singular."""
    if not rows:
        return None
    k = len(rows[0])
    a = [[0.0] * (k + 1) for _ in range(k)]
    for r, t in zip(rows, y):
        for i in range(k):
            ri = r[i]
            if ri == 0.0:
                continue
            row = a[i]
            for j in range(k):
                row[j] += ri * r[j]
            row[k] += ri * t
    for i in range(k):
        a[i][i] += ridge * (1.0 + a[i][i])
    for i in range(k):
        piv = max(range(i, k), key=lambda m: abs(a[m][i]))
        if abs(a[piv][i]) < 1e-12:
            return None
        a[i], a[piv] = a[piv], a[i]
        d = a[i][i]
        a[i] = [x / d for x in a[i]]
        for m in range(k):
            if m != i and a[m][i]:
                f = a[m][i]
                a[m] = [x - f * z for x, z in zip(a[m], a[i])]
    return [a[i][k] for i in range(k)]


def _dot(b: Sequence[float], r: Sequence[float]) -> float:
    return sum(x * z for x, z in zip(b, r))


def cv_r2(rows: Sequence[Sequence[float]], y: Sequence[float], folds: int = 4) -> float | None:
    """Quality on data the fit has not seen: contiguous blocks are left out one at a time (rows in time order)."""
    n = len(y)
    if n < folds * 8:
        return None
    sse = sst = 0.0
    for f in range(folds):
        lo, hi = n * f // folds, n * (f + 1) // folds
        b = lstsq([r for i, r in enumerate(rows) if not lo <= i < hi], [t for i, t in enumerate(y) if not lo <= i < hi])
        if b is None:
            return None
        test = y[lo:hi]
        m = mean(test)
        sse += sum((t - _dot(b, r)) ** 2 for r, t in zip(rows[lo:hi], test))
        sst += sum((t - m) ** 2 for t in test)
    return 1.0 - sse / sst if sst > 0 else None


# ---------------------------------------------------------------- Raumantwort

RESP_H = 3.0                # so weit wird je Stellschritt vorausgesagt und danach verglichen [h]
RESP_TREND_H = 3.0          # Trend vor dem Schritt über so viele Stunden
RESP_LAGS = (3.0, 6.0, 9.0, 12.0)   # geprüfte Antwortzeiten: nach so vielen Stunden ist ein Schritt ganz im Raum
RESP_MIN_STEP = 0.02        # Öffnung (0..1): ab dieser Änderung zählt ein Schritt
RESP_MIN_X = 0.01           # darunter sagt ein Datensatz nichts über die Antwort
RESP_KEEP = 120             # Datensätze je Raum
RESP_MIN_REC = 8            # so viele Datensätze, bevor eine Antwort geschätzt wird
RESP_GAIN_MIN = 0.5         # K je 1,0 Öffnung: außerhalb dieser Spanne glaubt die App der Schätzung nicht
RESP_GAIN_MAX = 10.0
RESP_Y_CLIP = 1.0           # ein einzelner Datensatz zählt höchstens mit so vielen K (Lüften, Sonne, Besuch)


def ramp(dt_h: float, lag_h: float) -> float:
    """Share of a step that has arrived in the room dt_h hours after it (linear up to lag_h)."""
    if dt_h <= 0:
        return 0.0
    return min(1.0, dt_h / lag_h)


def response_x(steps: Iterable[tuple[float, float]], t_h: float, lag_h: float, horizon_h: float = RESP_H,
               trend_h: float = RESP_TREND_H) -> float:
    """How much step response arrives between t and t+horizon beyond what the trend before t already contains.

    steps: (time in hours, change of opening 0..1). The result is in units of opening; times the learned gain it
    is the temperature the room gains or loses against a straight continuation of its trend.
    """
    x = 0.0
    for ts, d in steps:
        if ts > t_h + horizon_h or ts < t_h - lag_h - trend_h:
            continue
        ahead = ramp(t_h + horizon_h - ts, lag_h) - ramp(t_h - ts, lag_h)
        in_trend = (ramp(t_h - ts, lag_h) - ramp(t_h - trend_h - ts, lag_h)) / trend_h * horizon_h
        x += d * (ahead - in_trend)
    return x


def fit_gain(pairs: Sequence[tuple[float, float]]) -> float | None:
    """Gain [K per 1.0 opening, once a step has fully arrived] from (x, y) pairs; None without enough signal."""
    use = [(x, max(-RESP_Y_CLIP, min(RESP_Y_CLIP, y))) for x, y in pairs if abs(x) >= RESP_MIN_X]
    if len(use) < RESP_MIN_REC:
        return None
    sxx = sum(x * x for x, _ in use)
    if sxx < 1e-4:
        return None
    return sum(x * y for x, y in use) / sxx


def resp_new() -> dict[str, Any]:
    return {"rec": [], "score": {}, "gain": {}, "lag": None, "active": False}


def resp_add(state: dict[str, Any], t_h: float, y: float, xs: dict[float, float]) -> str | None:
    """One finished prediction: y = room change over RESP_H minus the trend before; xs = response_x per lag.

    Scores what the gains learned so far would have said (before this record is learned), then learns it.
    Returns "on" / "off" when the learner starts or stops deciding, else None.
    """
    y = float(y)
    for lag in RESP_LAGS:
        key = str(int(lag))
        gain = state["gain"].get(key)
        x = xs.get(lag, 0.0)
        if gain is not None and abs(x) >= RESP_MIN_X:
            sc = Score(state["score"].get(key))
            yc = max(-RESP_Y_CLIP, min(RESP_Y_CLIP, y))
            sc.add(t_h, yc - gain * x, yc)
            state["score"][key] = sc.as_list()
    state["rec"].append([round(t_h, 2), round(y, 3)] + [round(xs.get(lag, 0.0), 4) for lag in RESP_LAGS])
    del state["rec"][:-RESP_KEEP]
    for i, lag in enumerate(RESP_LAGS):
        g = fit_gain([(r[2 + i], r[1]) for r in state["rec"]])
        key = str(int(lag))
        if g is None:
            state["gain"].pop(key, None)
        else:
            state["gain"][key] = round(g, 3)
    return resp_decide(state)


def resp_decide(state: dict[str, Any]) -> str | None:
    """Pick the lag that predicts best and switch the learner on or off by its record on new data."""
    best, best_mae = None, None
    for lag in RESP_LAGS:
        key = str(int(lag))
        gain = state["gain"].get(key)
        sc = Score(state["score"].get(key))
        if gain is None or not RESP_GAIN_MIN <= gain <= RESP_GAIN_MAX or sc.n < RESP_MIN_REC:
            continue
        if best_mae is None or (sc.mae or 0.0) < best_mae:
            best, best_mae = key, sc.mae or 0.0
    was = bool(state.get("active"))
    # scharf wird die Antwortzeit, die sich auf neuen Daten bewährt hat; unter mehreren die genaueste
    proven = [k for k in (str(int(lag)) for lag in RESP_LAGS)
              if state["gain"].get(k) is not None and RESP_GAIN_MIN <= state["gain"][k] <= RESP_GAIN_MAX
              and Score(state["score"].get(k)).better()]
    if proven:
        best = min(proven, key=lambda k: Score(state["score"].get(k)).mae or 0.0)
    state["lag"] = best
    if best is None:
        state["active"] = False
    elif not was:
        state["active"] = bool(proven)
    else:
        state["active"] = not Score(state["score"].get(best)).worse()
    now = bool(state["active"])
    return None if now == was else ("on" if now else "off")


def resp_view(state: dict[str, Any] | None) -> dict[str, Any]:
    state = state or resp_new()
    lag = state.get("lag")
    gains = state.get("gain") or {}
    show = lag or (max(gains, key=lambda k: Score(state["score"].get(k)).n) if gains else None)
    sc = Score((state.get("score") or {}).get(show)) if show else Score()
    return {"active": bool(state.get("active")), "lag": int(show) if show else None,
            "gain": gains.get(show) if show else None, "records": len(state.get("rec") or []), **sc.view()}


# ---------------------------------------------------------------- Kennlinie aus der Wärmemenge

HEAT_P0 = (0.0, 10.0, 20.0)                         # Wirkung beginnt ab … %
HEAT_P1 = (50.0, 60.0, 70.0, 80.0, 90.0, 100.0)     # voll ab … % (nie unter 50, siehe FULL_MIN_PCT)
HEAT_G = (0.5, 1.0, 2.0)                            # Form
HEAT_MIN_HOURS = 150        # so viele Heizstunden ohne Warmwasser braucht die Prüfung
HEAT_MIN_DAYS = 7.0
HEAT_MARGIN = 0.03          # so viel Güte auf neuen Tagen muss eine Kennlinie besser sein als die bisherige
HEAT_MIN_R2 = 0.30          # darunter erklärt auch die beste Kennlinie die Wärmeleistung nicht
HEAT_TIE = 0.03             # innerhalb dieser Güte gewinnt die einfachere, vorsichtigere Kennlinie
HEAT_FACTOR_MIN = 0.5       # Faktor je Raum nur in dieser Spanne
HEAT_FACTOR_MAX = 2.0


def shape(pct: float, p0: float, p1: float, g: float) -> float:
    if pct <= p0:
        return 0.0
    return min(1.0, (pct - p0) / (p1 - p0)) ** g


def _heat_feature(hour: dict[str, Any], q: dict[int, float], eff: Callable[[int, float], float],
                  only: Iterable[int] | None = None) -> float:
    s = 0.0
    for v in (only if only is not None else q):
        pct, t = hour["p"].get(v), hour["T"].get(v)
        if pct is None or t is None:
            continue
        s += q[v] * eff(v, pct) * max(0.0, hour["w"] - t)
    return s


def heat_usable(hours: Iterable[dict[str, Any]], q: dict[int, float]) -> list[dict[str, Any]]:
    """Hours the heat balance can use: heating, no hot water, heat output and every valve known."""
    out = []
    for h in hours:
        if h.get("Q") is None or h.get("w") is None or h.get("out") is None or h.get("ww"):
            continue
        if any(h["p"].get(v) is None or h["T"].get(v) is None for v in q):
            continue
        out.append(h)
    return out


def heat_learn(hours: Sequence[dict[str, Any]], q: dict[int, float], units: dict[str, list[int]]) -> dict[str, Any]:
    """Which valve curve explains the heat output of the heat pump best on hours the fit has not seen?

    hours: time-ordered dicts {"t": hours, "Q": W, "w": Weiche, "out": outside, "ww": bool, "p": {valve: %},
    "T": {valve: room temperature}, "u": {valve: effect by the curve the app used in that hour}}.
    q: design flow per valve (valves without one are left out). units: valves per room for the factor per room.
    """
    rows = heat_usable(hours, q)
    res: dict[str, Any] = {"n": len(rows), "days": round((rows[-1]["t"] - rows[0]["t"]) / 24.0, 1) if rows else 0.0,
                           "ok": False}
    if len(rows) < HEAT_MIN_HOURS or res["days"] < HEAT_MIN_DAYS:
        res["why"] = (f"erst {len(rows)} Heizstunden über {res['days']:.0f} Tage "
                      f"(nötig {HEAT_MIN_HOURS} über {HEAT_MIN_DAYS:.0f})")
        return res
    y = [float(h["Q"]) for h in rows]
    ctrl = [[float(h["out"]), float(h["w"]), 1.0] for h in rows]

    def score(eff: Callable[[int, float], float]) -> float | None:
        return cv_r2([[_heat_feature(h, q, eff)] + c for h, c in zip(rows, ctrl)], y)

    res["none"] = cv_r2(ctrl, y)
    has_u = all(all(v in (h.get("u") or {}) for v in q) for h in rows)
    if has_u:
        x = [[sum(q[v] * h["u"][v] * max(0.0, h["w"] - h["T"][v]) for v in q)] + c for h, c in zip(rows, ctrl)]
        res["current"] = cv_r2(x, y)
    cands = []
    for p0 in HEAT_P0:
        for p1 in HEAT_P1:
            for g in HEAT_G:
                s = score(lambda v, pct, p0=p0, p1=p1, g=g: shape(pct, p0, p1, g))
                if s is not None:
                    cands.append((s, p0, p1, g))
    if not cands:
        res["why"] = "die Wärmeleistung lässt sich mit keiner Kennlinie rechnen"
        return res
    top = max(c[0] for c in cands)
    # Die Daten trennen ähnliche Formen nicht (Dezember 2026: linear und gewölbt liegen 0,02 auseinander). Innerhalb
    # der Unschärfe gewinnt deshalb die einfachste: gerade, ab 0 %, und so früh "voll offen" wie vertretbar.
    near = [c for c in cands if c[0] >= top - HEAT_TIE]
    best = min(near, key=lambda c: (abs(c[3] - 1.0), c[1], c[2]))
    res.update({"best": {"p0": best[1], "p1": best[2], "g": best[3]}, "r2": round(best[0], 3), "top": round(top, 3)})
    res["ok"] = best[0] >= HEAT_MIN_R2
    if not res["ok"]:
        res["why"] = f"auch die beste Kennlinie erklärt die Wärmeleistung kaum (Güte {best[0]:.2f})"
        return res
    # Faktor je Raum: nur wenn er auf neuen Stunden besser ist als ein gemeinsamer Faktor
    eff = lambda v, pct: shape(pct, best[1], best[2], best[3])  # noqa: E731
    names = [u for u, vs in units.items() if any(v in q for v in vs)]
    xs = [[_heat_feature(h, q, eff, [v for v in units[u] if v in q]) for u in names] + c for h, c in zip(rows, ctrl)]
    per_room = cv_r2(xs, y)
    res["factor_r2"] = None if per_room is None else round(per_room, 3)
    if per_room is not None and per_room >= best[0] + HEAT_MARGIN:
        b = lstsq(xs, y)
        common = lstsq([[_heat_feature(h, q, eff)] + c for h, c in zip(rows, ctrl)], y)
        if b is not None and common is not None and common[0] > 0:
            fac = {u: b[i] / common[0] for i, u in enumerate(names)}
            if all(HEAT_FACTOR_MIN <= f <= HEAT_FACTOR_MAX for f in fac.values()):
                res["factors"] = {u: round(f, 2) for u, f in fac.items()}
    return res


def heat_switch(res: dict[str, Any], active: dict[str, Any] | None) -> bool:
    """Should the curve found by heat_learn replace what the app uses now?"""
    if not res.get("ok") or not res.get("best"):
        return False
    if active and all(abs(active.get(k, -1) - res["best"][k]) < 1e-6 for k in ("p0", "p1", "g")):
        return False
    cur = res.get("current")
    return cur is None or res["r2"] >= cur + HEAT_MARGIN


# ---------------------------------------------------------------- Haltepunkt nach Wetter (läuft mit)

HOLD_KEEP = 80
HOLD_MIN_PTS = 8


def hold_new() -> dict[str, Any]:
    return {"pts": [], "score": [], "coef": None}


def hold_add(state: dict[str, Any], t_h: float, opening: float, need: float, sun_kw: float) -> None:
    """One calm block in which the room held its temperature: opening that did it, weather need, sun.

    need = (room − outside) / (Weiche − room). Scores what the points so far would have predicted against the
    plain mean of the openings so far, then learns the point.
    """
    pts = state["pts"]
    if len(pts) >= HOLD_MIN_PTS:
        b = lstsq([[p[2], p[3], 1.0] for p in pts], [p[1] for p in pts], ridge=1e-6)
        if b is not None:
            sc = Score(state.get("score"))
            sc.add(t_h, opening - _dot(b, [need, sun_kw, 1.0]), opening - mean(p[1] for p in pts))
            state["score"] = sc.as_list()
    pts.append([round(t_h, 2), round(opening, 3), round(need, 3), round(sun_kw, 3)])
    del pts[:-HOLD_KEEP]
    if len(pts) >= HOLD_MIN_PTS:
        b = lstsq([[p[2], p[3], 1.0] for p in pts], [p[1] for p in pts], ridge=1e-6)
        state["coef"] = None if b is None else [round(x, 4) for x in b]


def hold_view(state: dict[str, Any] | None) -> dict[str, Any]:
    state = state or hold_new()
    sc = Score(state.get("score"))
    return {"points": len(state.get("pts") or []), "better": sc.better(), **sc.view()}
