"""Lernkern 0.7.0 ohne Home Assistant: Prüfstand, Raumantwort, Kennlinie aus der Wärmemenge, Haltepunkt."""
import random

from custom_components.fbh_smart_balance import learn as L


def test_lstsq_and_cv():
    rows = [[float(i), float(i % 7), 1.0] for i in range(60)]
    y = [2.0 * r[0] - 3.0 * r[1] + 5.0 for r in rows]
    b = L.lstsq(rows, y)
    assert b is not None and abs(b[0] - 2) < 1e-6 and abs(b[1] + 3) < 1e-6 and abs(b[2] - 5) < 1e-4
    assert L.lstsq([[1.0, 1.0], [2.0, 2.0], [3.0, 3.0]], [1.0, 2.0, 3.0]) is not None   # gleichlaufende Spalten: kein Absturz
    assert L.cv_r2(rows, y) > 0.999
    assert L.cv_r2(rows[:10], y[:10]) is None                                           # zu wenig für vier Blöcke
    rnd = random.Random(1)
    noise = [rnd.gauss(0, 1) for _ in rows]
    assert L.cv_r2([[rnd.gauss(0, 1), 1.0] for _ in rows], noise) < 0.1                 # Rauschen erklärt nichts


def test_score_needs_proof_and_does_not_flap():
    sc = L.Score()
    for i in range(19):
        sc.add(i * 6.0, 0.1, 0.3)
    assert not sc.better()                              # 19 Prüfungen reichen nicht
    sc.add(19 * 6.0, 0.1, 0.3)
    assert sc.n == 20 and sc.days > 3 and sc.better() and sc.hit == 1.0 and sc.hit_base == 0.0
    quick = L.Score([[i * 0.5, 0.1, 0.3] for i in range(30)])
    assert not quick.better()                           # 30 Prüfungen an einem halben Tag sind kein Beweis
    close = L.Score([[i * 6.0, 0.28, 0.30] for i in range(30)])
    assert not close.better()                           # 7 % besser ist zu knapp
    assert not sc.worse()
    for i in range(20, 40):
        sc.add(i * 6.0, 0.31, 0.30)                     # kaum schlechter: bleibt (sonst ginge er ständig an und aus)
    assert not sc.worse()
    for i in range(40, 60):
        sc.add(i * 6.0, 0.5, 0.3)
    assert sc.worse()
    assert L.Score(sc.as_list()).view() == sc.view() and sc.n == L.SCORE_KEEP


def test_response_x_counts_only_what_the_trend_does_not_know():
    # frischer Schritt, Antwort in 6 h: in 3 h kommt die Hälfte an
    assert abs(L.response_x([(10.0, 0.2)], 10.0, 6.0) - 0.1) < 1e-9
    # Schritt 2 h vorher: der Trend der letzten 3 h enthält schon einen Teil, es bleibt weniger Neues
    x = L.response_x([(8.0, 0.2)], 10.0, 6.0)
    assert 0 < x < 0.1 and abs(x - 0.2 * (0.5 - (2 / 6) / 3 * 3)) < 1e-9
    # Schritt längst im Raum und im Trend: nichts Neues
    assert abs(L.response_x([(-20.0, 0.2)], 10.0, 6.0)) < 1e-9
    # Schritt gerade erst ganz angekommen: der Trend rechnet noch mit weiterem Anstieg, es kommt aber nichts mehr
    assert L.response_x([(4.0, 0.2)], 10.0, 6.0) < 0
    # ein späterer Schritt im Fenster zählt mit dem Teil, der bis zum Ende ankommt
    assert abs(L.response_x([(12.0, 0.2)], 10.0, 6.0) - 0.2 / 6) < 1e-9
    assert L.response_x([(14.0, 0.2)], 10.0, 6.0) == 0.0


def _room(gain: float, lag: float, days: int, noise: float, seed: int = 3):
    """A room that answers opening steps with `gain` K per 1.0 opening, fully arrived after `lag` hours."""
    rnd = random.Random(seed)
    steps: list[tuple[float, float]] = []
    t = 0.0
    while t < days * 24:
        t += rnd.choice([1.0, 2.0, 3.0, 5.0])
        steps.append((t, rnd.choice([-0.1, -0.06, 0.05, 0.08, 0.12])))

    def temp(at: float) -> float:
        return 21.0 + 0.01 * at + sum(gain * d * L.ramp(at - ts, lag) for ts, d in steps)

    recs = []
    for ts, _ in steps:
        if ts < 20:
            continue
        trend = (temp(ts) - temp(ts - L.RESP_TREND_H)) / L.RESP_TREND_H
        y = temp(ts + L.RESP_H) - temp(ts) - L.RESP_H * trend + rnd.gauss(0, noise)
        recs.append((ts, y, {lg: L.response_x(steps, ts, lg) for lg in L.RESP_LAGS}))
    return recs


def test_room_response_is_learned_proven_and_dropped():
    state = L.resp_new()
    events = []
    for ts, y, xs in _room(gain=4.0, lag=6.0, days=12, noise=0.03):
        ev = L.resp_add(state, ts, y, xs)
        if ev:
            events.append((ts, ev))
    view = L.resp_view(state)
    assert events and events[0][1] == "on" and events[0][0] > 20 + 24 * L.SCORE_MIN_DAYS    # erst nach Tagen
    assert [e[1] for e in events] == ["on"]                                                 # und dann stabil
    assert view["active"] and view["lag"] == 6 and 3.4 < view["gain"] < 4.6, view
    assert view["mae"] < 0.6 * view["mae_base"] and view["n"] >= L.SCORE_MIN_N
    # der Raum antwortet plötzlich gar nicht mehr (Fenster dauernd offen, Fühler versetzt): der Lerner tritt zurück
    rnd = random.Random(9)
    for i in range(40):
        ev = L.resp_add(state, 400 + i * 3.0, rnd.gauss(0, 0.05), {lg: rnd.choice([-0.08, 0.08]) for lg in L.RESP_LAGS})
        if ev:
            events.append((400 + i * 3.0, ev))
    assert events[-1][1] == "off" and not L.resp_view(state)["active"]


def test_room_without_answer_never_decides():
    """Bad ELW am 28.12.: V5 von 33 auf 58 %, der Raum blieb bei 21,1 °C. Daraus darf keine Schrittgröße werden."""
    state = L.resp_new()
    rnd = random.Random(5)
    for ts, _, xs in _room(gain=4.0, lag=6.0, days=12, noise=0.0):
        assert L.resp_add(state, ts, rnd.gauss(0, 0.1), xs) is None
    assert not L.resp_view(state)["active"]
    few = L.resp_new()
    for ts, y, xs in _room(gain=4.0, lag=6.0, days=2, noise=0.0)[:6]:
        L.resp_add(few, ts, y, xs)
    assert L.resp_view(few)["gain"] is None and L.resp_view(few)["records"] == 6            # unter 8 Schritten: nichts


def _heat_hours(n: int, true=(0.0, 80.0, 1.0), believed=(0.0, 20.0, 0.5), noise: float = 150.0, seed: int = 2):
    rnd = random.Random(seed)
    q = {1: 2.0, 2: 1.0, 3: 2.5, 4: 0.8}
    hours = []
    for i in range(n):
        out = 6 + 4 * rnd.random()
        w = 35 - 0.7 * (out - 6) + rnd.gauss(0, 0.3)
        p = {v: rnd.choice([15, 21, 30, 40, 50, 60, 70]) for v in q}
        temps = {v: 21.0 + rnd.gauss(0, 0.3) for v in q}
        heat = sum(q[v] * L.shape(p[v], *true) * (w - temps[v]) for v in q)
        hours.append({"t": float(i), "Q": 40.0 * heat + 500 - 20 * out + rnd.gauss(0, noise), "w": w, "out": out,
                      "ww": i % 12 == 7, "p": p, "T": temps, "u": {v: L.shape(p[v], *believed) for v in q}})
    return hours, q, {"a": [1, 2], "b": [3], "c": [4]}


def test_heat_curve_is_found_and_beats_the_believed_one():
    hours, q, units = _heat_hours(260)
    res = L.heat_learn(hours, q, units)
    assert res["ok"] and res["n"] == len([h for h in hours if not h["ww"]]) and res["days"] >= L.HEAT_MIN_DAYS
    assert res["best"]["g"] == 1.0 and res["best"]["p0"] == 0.0 and res["best"]["p1"] in (70.0, 80.0), res
    assert res["r2"] > 0.7 and res["current"] < res["r2"] - 0.1 and res["none"] < res["current"]
    assert L.heat_switch(res, None)
    assert not L.heat_switch(res, dict(res["best"]))            # gilt schon: kein zweites Umschalten
    assert "factors" not in res                                 # ein Faktor je Raum erklärt hier nichts zusätzlich


def test_heat_curve_waits_for_enough_hours_and_for_a_clear_gain():
    hours, q, units = _heat_hours(100)
    res = L.heat_learn(hours, q, units)
    assert not res["ok"] and "Heizstunden" in res["why"] and not L.heat_switch(res, None)
    # die App glaubt schon das Richtige: nichts zu wechseln
    hours, q, units = _heat_hours(260, believed=(0.0, 80.0, 1.0))
    res = L.heat_learn(hours, q, units)
    assert res["ok"] and abs(res["current"] - res["r2"]) < L.HEAT_MARGIN and not L.heat_switch(res, None)
    # die Wärmeleistung hängt gar nicht an den Ventilen (reines Rauschen): keine Kennlinie wird übernommen
    hours, q, units = _heat_hours(260, noise=20000.0)
    res = L.heat_learn(hours, q, units)
    assert not res["ok"] and not L.heat_switch(res, None)
    # eine Stunde ohne Wärmeleistung oder mit fehlendem Ventil zählt nicht und stört nicht
    hours, q, units = _heat_hours(260)
    hours[5]["Q"] = None
    hours[6]["p"][1] = None
    assert L.heat_learn(hours, q, units)["n"] == len([h for h in hours if not h["ww"]]) - 2


def test_holding_point_is_scored_against_the_plain_mean():
    rnd = random.Random(4)
    state = L.hold_new()
    for i in range(40):
        need = 1.0 + rnd.random()
        L.hold_add(state, i * 12.0, 0.2 + 0.3 * need + rnd.gauss(0, 0.01), need, 0.0)
    view = L.hold_view(state)
    assert view["points"] == 40 and view["better"] and view["mae"] < 0.5 * view["mae_base"]
    flat = L.hold_new()                                         # die Öffnung hängt nicht am Wetter: nicht besser
    for i in range(40):
        L.hold_add(flat, i * 12.0, 0.5 + rnd.gauss(0, 0.05), 1.0 + rnd.random(), rnd.random())
    assert not L.hold_view(flat)["better"]
