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

from collections import deque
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


RESP_HIST_LEN = 110         # Messpunkte Raumtemperatur im Arbeitsspeicher (gut 9 h bei 5 min)
RESP_GAP_H = 0.34           # Lücke in den Messpunkten: wie nach einem Neustart neu ansetzen


def _near(hist: Iterable[tuple[float, float, bool]], at_h: float) -> float | None:
    """Room temperature around a time: mean of the quarter hour before it (the sensors step in 0.1 K)."""
    vals = [x[1] for x in hist if at_h - 0.26 <= x[0] <= at_h + 0.01]
    return sum(vals) / len(vals) if vals else None


def resp_replay(samples: Iterable[tuple[float, float, float, bool]],
                state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run recorded measurements through the room-response learner exactly as live operation does (0.7.2).

    samples: (time in hours, opening 0..1, room temperature, calm) in time order, one per measurement. Every step
    is predicted and checked on what came after it, so the record on new data means the same as in live operation.
    Returns {"state", "steps", "checked", "events", "first", "last"}.
    """
    state = state or resp_new()
    hist: deque = deque(maxlen=RESP_HIST_LEN)
    steps: list[list[float]] = []
    pends: list[tuple[float, float, float]] = []
    reg: float | None = None
    last_t: float | None = None
    first_t: float | None = None
    checked = 0
    events: list[tuple[float, str]] = []
    horizon = max(RESP_LAGS) + RESP_TREND_H + RESP_H + 1.0
    for t_h, opening, temp, calm in samples:
        if last_t is not None and (t_h - last_t > RESP_GAP_H or t_h < last_t):
            hist.clear()                    # Home Assistant stand (oder die Uhr sprang): neu ansetzen wie nach einem Neustart
            if t_h < last_t:
                steps.clear()
            pends.clear()
            reg = None
        last_t = t_h
        first_t = t_h if first_t is None else first_t
        hist.append((t_h, temp, bool(calm)))
        if reg is None:
            reg = opening
        elif abs(opening - reg) >= RESP_MIN_STEP:
            steps.append([round(t_h, 3), round(opening - reg, 4)])
            reg = opening
            t_now, t_before = _near(hist, t_h), _near(hist, t_h - RESP_TREND_H)
            if t_now is not None and t_before is not None:
                pends.append((t_h, t_now, (t_now - t_before) / RESP_TREND_H))
        steps[:] = [x for x in steps if x[0] >= t_h - horizon]
        for pend in list(pends):
            if t_h < pend[0] + RESP_H:
                continue
            pends.remove(pend)
            win = [x for x in hist if pend[0] - RESP_TREND_H - 0.05 <= x[0] <= pend[0] + RESP_H + 0.05]
            t_end = _near(hist, pend[0] + RESP_H)
            if (t_end is None or t_h > pend[0] + RESP_H + 0.5 or not win or not all(x[2] for x in win)
                    or win[0][0] > pend[0] - RESP_TREND_H + 0.5):
                continue                    # Lüften, Warmwasser, Lücke: der Schritt sagt nichts
            y = t_end - pend[1] - RESP_H * pend[2]
            xs = {lag: response_x([(x[0], x[1]) for x in steps], pend[0], lag) for lag in RESP_LAGS}
            event = resp_add(state, pend[0], y, xs)
            checked += 1
            if event:
                events.append((pend[0], event))
    return {"state": state, "steps": steps, "checked": checked, "events": events, "first": first_t, "last": last_t}


# ---------------------------------------------------------------- Kennlinie aus der Wärmemenge

HEAT_P0 = (0.0, 10.0, 20.0)                         # Wirkung beginnt ab … %
HEAT_P1 = (50.0, 60.0, 70.0, 80.0, 90.0, 100.0)     # voll ab … % (nie unter 50, siehe FULL_MIN_PCT)
HEAT_G = (0.5, 1.0, 2.0)                            # Form
HEAT_MIN_HOURS = 150        # so viele Heizstunden ohne Warmwasser braucht die Prüfung
HEAT_MIN_DAYS = 7.0
HEAT_MARGIN = 0.03          # so viel Güte auf neuen Tagen muss eine Kennlinie besser sein als die bisherige
HEAT_MIN_R2 = 0.30          # darunter erklärt auch die beste Kennlinie die Wärmeleistung nicht
HEAT_TIE = 0.03             # innerhalb dieser Güte gewinnt die einfachere, vorsichtigere Kennlinie
HEAT_LINE_TIE = 0.05        # 0.7.2: eine Gerade gilt, solange sie höchstens so viel schlechter erklärt als die beste Form
HEAT_LINE_SAME = 0.005      # ... und unter gleich guten Geraden die mit dem spätesten „voll offen“ (lieber zu weit auf)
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
    # Die Daten trennen die Form unterhalb von "voll offen" nicht: auf 368 Heizstunden bis 31.12.2026 lagen bauchig
    # (0,51), gerade (0,49) und gewölbt (0,53) so dicht beieinander, dass mit jeder weiteren Woche eine andere vorn
    # war. Was die Daten sicher zeigen, ist nur, ab wann mehr Öffnung keine Wärme mehr bringt. Deshalb gilt eine
    # Gerade, solange sie nicht klar schlechter erklärt; unter gleich guten Geraden die, die später "voll offen"
    # sagt (ein Ventil zu weit offen kostet nichts, eines zu früh für voll gehalten lässt einen Raum kalt).
    lines = [c for c in cands if c[3] == 1.0 and c[0] >= top - HEAT_LINE_TIE]
    if lines:
        line_top = max(c[0] for c in lines)
        p0 = min(c[1] for c in lines if c[0] >= line_top - HEAT_TIE)        # ab 0 %, solange das nicht klar schlechter ist
        same = [c for c in lines if c[1] == p0]
        p0_top = max(c[0] for c in same)
        best = max((c for c in same if c[0] >= p0_top - HEAT_LINE_SAME), key=lambda c: c[2])
    else:
        near = [c for c in cands if c[0] >= top - HEAT_TIE]
        best = min(near, key=lambda c: (abs(c[3] - 1.0), c[1], c[2]))
    res.update({"best": {"p0": best[1], "p1": best[2], "g": best[3]}, "r2": round(best[0], 3), "top": round(top, 3)})
    res["cands"] = [[c[1], c[2], c[3], round(c[0], 3)] for c in cands]     # für den Vergleich mit der geltenden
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
    if active:
        # 0.7.2: was schon gilt, weicht nur einer klar besseren Kennlinie. Sonst wechselt die App zwischen Formen hin
        # und her, die die Daten nicht trennen (und rechnet jedes Mal alle Grundstellungen um).
        held = next((c[3] for c in res.get("cands") or []
                     if all(abs(float(active.get(k, -1)) - c[i]) < 1e-6 for i, k in enumerate(("p0", "p1", "g")))), None)
        if held is not None and res["r2"] < held + HEAT_MARGIN:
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


# ---------------------------------------------------------------- Haltestellung je Raum aus den Tagen (0.7.2)
#
# Jeder Tag liefert einen Messpunkt: wie weit die Ventile in den Stunden vor dem Tagestief offen waren und wo das
# Tief lag. Mit der Raumantwort (K je Öffnung) wird daraus die Öffnung, die das Tief aufs Soll gelegt hätte. Aus
# den letzten Tagen entsteht die Haltestellung: die Stellung, zu der die Ventile zurückkehren.
#
# Nachgerechnet am Protokoll vom 11. bis 31.12. (alle Räume): das Tagestief lässt sich aus der Stellung auf etwa
# ±0,3 K vorhersagen, mehr gibt das Haus nicht her (Besuch, Lüften, Sonne, Nachbarräume). Und wie stark ein Raum
# auf die Ventile reagiert, ist nur grob bekannt. Deshalb zählt jeder Tag mit HALT_SHARE seiner Abweichung: mit dem
# vollen Wert schaukelt sich die Rechnung auf, sobald der Raum doppelt so stark reagiert wie angenommen.

HALT_LAG_H = 9              # ohne bewährte Raumantwort: der Stellwert so vieler Stunden vor dem Tief zählt
HALT_SKIP_H = 3             # die letzten Stunden vor dem Tief sind im Raum noch nicht angekommen
HALT_MIN_HOURS = 18         # so viele Stundenwerte braucht ein Tag
HALT_MIN_WINDOWS = 6        # ... und so viele Drei-Stunden-Fenster ohne Lücke und ohne Lüften
HALT_AIR_AFTER_H = 2        # Lüften: diese Stunde und so viele danach zählen nicht für das Tief
HALT_DAYS = 3               # Median über so viele Tage
HALT_MIN_DAYS = 3           # darunter gibt es noch keine Haltestellung
HALT_MAX_AGE_D = 8          # ältere Tage zählen nicht mehr
HALT_KEEP = 30              # Tage im Speicher
HALT_SOLL_SPAN = 0.05       # Soll in den Stunden vor dem Tief geändert: der Tag sagt nichts
HALT_SHIFT_MAX_K = 1.0      # lag das Tief neben dem Soll des Tages: höchstens so viel davon zählt
HALT_SHARE = 0.5            # ... und davon dieser Anteil
HALT_SOLL_MAX_K = 1.5       # anderes Soll als an dem Tag: so weit wird höchstens umgerechnet (ganz, nicht anteilig)
HALT_SOLL_UP_GAIN = 2.5     # ... nach oben mit so vielen K je 1,0 Öffnung, also 4 Punkte je 0,1 K. So viel haben die
                            # Räume im Haus gebraucht (Thea 20 → 21 °C: 21 → über 60 %, ELW 21,5 → 22 °C: 23 → gut 40 %).
                            # Nach unten gilt die vorsichtigere Raumantwort: lieber etwas zu weit offen.
HALT_MIN_HEAT = 0.6         # Anteil Heizbetrieb in den Stunden vor dem Tief (sonst sagt der Stellwert nichts)
HALT_W_MIN = 5              # Formel mit Vorlauf und Außentemperatur: ab so vielen Tagen sagt sie vorher
HALT_W_DAYS = 10            # ... und nimmt höchstens so viele


def halt_record(hours: Sequence[dict[str, Any]], lag_h: float = HALT_LAG_H) -> dict[str, Any] | None:
    """The last 24 of these hours as a measuring point, or None if they say nothing.

    hours: hourly values in time order, the last 24 are the day; before them at least lag + 3 hours.
    Each {"t": hour, "T": room, "S": Soll, "o": opening 0..1, "out": outside, "w": Weiche, "heat": share heating,
    "air": airing in this hour}.
    The low is the coolest mean over three hours in a row: one cold hour (a door, the tail after airing) is not
    the state the room was held at. Hours with airing and the two after them do not count.
    Returns {"t": middle hour of the low, "o": opening before it, "T": temperature at the low, "S": Soll then,
    "need": (Soll − outside) / (Weiche − Soll) in the hours before}.
    """
    if not hours:
        return None
    end = int(hours[-1]["t"])
    by_t = {int(h["t"]): h for h in hours}
    aired: set[int] = set()
    for h in hours:
        if h.get("air"):
            aired.update(range(int(h["t"]), int(h["t"]) + HALT_AIR_AFTER_H + 1))

    def val(t: int) -> tuple[float, float] | None:
        h = by_t.get(t)
        if h is None or h.get("T") is None or h.get("S") is None or t in aired:
            return None
        return float(h["T"]), float(h["S"])

    have = sum(1 for t in range(end - 23, end + 1)
               if by_t.get(t) is not None and by_t[t].get("T") is not None and by_t[t].get("S") is not None)
    if have < HALT_MIN_HOURS:
        return None
    lows = []
    for t in range(end - 22, end):                  # Mitte des Fensters, das Fenster liegt ganz im Tag
        three = [val(t - 1), val(t), val(t + 1)]
        if None in three:
            continue
        lows.append((mean(x[0] - x[1] for x in three), t, mean(x[0] for x in three), three[1][1]))  # type: ignore[index]
    if len(lows) < HALT_MIN_WINDOWS:
        return None
    _, t_low, temp, soll = min(lows)
    lag = int(round(lag_h))
    before = [by_t.get(t) for t in range(t_low - lag - HALT_SKIP_H, t_low - HALT_SKIP_H + 1)]
    opens = [h["o"] for h in before if h is not None and h.get("o") is not None]
    if len(opens) < 0.7 * len(before):
        return None
    lead = [by_t.get(t) for t in range(t_low - lag - HALT_SKIP_H, t_low + 2)]
    solls = [h["S"] for h in lead if h is not None and h.get("S") is not None]
    if not solls or max(solls) - min(solls) > HALT_SOLL_SPAN:
        return None                             # Wunschtemperatur geändert: der Raum war noch auf dem Weg
    heat = [h["heat"] for h in lead if h is not None and h.get("heat") is not None]
    if heat and mean(heat) < HALT_MIN_HEAT:
        return None
    outs = [h["out"] for h in lead if h is not None and h.get("out") is not None]
    ws = [h["w"] for h in lead if h is not None and h.get("w") is not None]
    need = None
    if outs and ws and mean(ws) - soll >= 2.0:
        need = (soll - mean(outs)) / (mean(ws) - soll)
    return {"t": t_low, "o": round(mean(opens), 4), "T": round(temp, 3), "S": round(soll, 2),
            "need": None if need is None else round(need, 4)}


def halt_est(rec: dict[str, Any], soll: float, gain: float, share: float | None = None) -> float:
    """Opening this measuring point asks for at soll (gain: K per 1.0 opening).

    Two parts. How far the low lay beside the Soll of that day: with share (1.0 = the opening that would have put
    the low exactly at Soll if the room reacts as assumed; the days count with HALT_SHARE, see above). And a Soll
    of now that differs from the Soll of that day: in full, that is a new target and not a measuring error.
    """
    share = HALT_SHARE if share is None else share
    own = max(-HALT_SHIFT_MAX_K, min(HALT_SHIFT_MAX_K, float(rec["S"]) - float(rec["T"])))
    other = max(-HALT_SOLL_MAX_K, min(HALT_SOLL_MAX_K, soll - float(rec["S"])))
    return float(rec["o"]) + share * own / gain + other / (min(gain, HALT_SOLL_UP_GAIN) if other > 0 else gain)


def _median(vals: Sequence[float]) -> float:
    ordered = sorted(vals)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0


def halt_target(days: Sequence[dict[str, Any]], soll: float, gain: float, now_h: float) -> dict[str, Any] | None:
    """Holding position from the last days: the median of what each day says, converted to the Soll of now."""
    use = [d for d in days if now_h - float(d["t"]) <= HALT_MAX_AGE_D * 24][-HALT_DAYS:]
    if len(use) < HALT_MIN_DAYS:
        return None
    ests = [halt_est(d, soll, gain) for d in use]
    same = sum(1 for d in use if abs(float(d["S"]) - soll) <= HALT_SOLL_SPAN)     # am Soll von jetzt gemessen
    return {"o": _median(ests), "n": len(use), "lo": min(ests), "hi": max(ests), "same": same}


def halt_weather(days: Sequence[dict[str, Any]], soll: float, need: float | None, gain: float,
                 now_h: float) -> float | None:
    """The same from flow and outside temperature: opening = k × need, need = (Soll − outside) / (Weiche − Soll).

    k is what the last days say (each at its own Soll and weather). One parameter, fixed by the physics of the
    heat balance: twice the need, twice the opening. None without enough days or without the weather of now.
    """
    if need is None or need <= 0:
        return None
    use = [d for d in days if d.get("need") and d["need"] > 0 and now_h - float(d["t"]) <= 3 * HALT_MAX_AGE_D * 24]
    use = use[-HALT_W_DAYS:]
    if len(use) < HALT_W_MIN:
        return None
    return _median([halt_est(d, float(d["S"]), gain) / d["need"] for d in use]) * need


def halt_want(hold: float, run: float | None, dev: float, gain: float, share: float, free_k: float,
              push_max_k: float) -> float:
    """Opening the valves should have right now.

    hold: holding position from the days. run: what the last 24 hours ask for (halt_est with share 1.0), None if
    they say nothing. dev: room − Soll now.
    The last 24 hours correct the holding position at once, with share of the difference: more opening if the low
    lay under Soll (at most push_max_k of it), less if it lay above, and then only as far as the room is above
    Soll right now. A high above free_k: its part above is taken away at once, with the same share.
    """
    hot = share * max(0.0, dev - free_k) / gain
    if run is None:
        return hold - hot
    if run >= hold:
        return hold + share * min(run - hold, push_max_k / gain) - hot
    return hold - max(share * min(hold - run, max(0.0, dev) / gain), hot)


def halt_new() -> dict[str, Any]:
    return {"days": [], "score": [], "w": False}


def halt_add(state: dict[str, Any], rec: dict[str, Any], gain: float) -> str | None:
    """A new day. First both predictions are checked against it (they have not seen it), then it is learned.

    Returns "on"/"off" when the formula with flow and outside temperature starts or stops deciding.
    """
    if state["days"] and int(rec["t"]) <= int(state["days"][-1]["t"]):
        return None
    truth = halt_est(rec, float(rec["S"]), gain)
    plain = halt_target(state["days"], float(rec["S"]), gain, float(rec["t"]))
    formula = halt_weather(state["days"], float(rec["S"]), rec.get("need"), gain, float(rec["t"]))
    if plain is not None and formula is not None:
        sc = Score(state.get("score"))
        sc.add(float(rec["t"]), truth - formula, truth - plain["o"])
        state["score"] = sc.as_list()
    state["days"].append(dict(rec))
    del state["days"][:-HALT_KEEP]
    sc = Score(state.get("score"))
    was = bool(state.get("w"))
    state["w"] = (not sc.worse()) if was else sc.better()
    return None if state["w"] == was else ("on" if state["w"] else "off")


def halt_view(state: dict[str, Any] | None, soll: float | None, gain: float, now_h: float,
              need: float | None = None) -> dict[str, Any]:
    """What holds now: {"o": opening or None, "n": days, "same": how many of them were measured at the Soll of now,
    "src": "Tage"/"Wetter", "plain", "formula", score …}."""
    state = state or halt_new()
    sc = Score(state.get("score"))
    score = sc.view()
    out: dict[str, Any] = {"o": None, "n": 0, "same": 0, "src": None, "plain": None, "formula": None,
                           "w": bool(state.get("w")),
                           "tage": len(state["days"]), "last": state["days"][-1] if state["days"] else None,
                           "checked": score["n"], "mae": score["mae"], "mae_base": score["mae_base"]}
    if soll is None:
        return out
    plain = halt_target(state["days"], soll, gain, now_h)
    if plain is None:
        return out
    formula = halt_weather(state["days"], soll, need, gain, now_h)
    out.update({"plain": plain["o"], "formula": formula, "n": plain["n"], "same": plain["same"], "lo": plain["lo"],
                "hi": plain["hi"]})
    if state.get("w") and formula is not None:
        out.update({"o": formula, "src": "Wetter"})
    else:
        out.update({"o": plain["o"], "src": "Tage"})
    return out
