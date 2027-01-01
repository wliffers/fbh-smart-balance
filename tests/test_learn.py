"""Lernkern 0.7.0 ohne Home Assistant: Prüfstand, Raumantwort, Kennlinie aus der Wärmemenge, Haltepunkt."""
import math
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
    # kein Stellwert über 70 % in den Daten: ab wann "voll offen" gilt, bleibt darüber offen. Dann die vorsichtige
    # Annahme (später voll), eine Gerade ab 0 %.
    assert res["best"] == {"g": 1.0, "p0": 0.0, "p1": 100.0}, res
    assert res["r2"] > 0.7 and res["current"] < res["r2"] - 0.1 and res["none"] < res["current"]
    assert L.heat_switch(res, None)
    assert not L.heat_switch(res, dict(res["best"]))            # gilt schon: kein zweites Umschalten
    # 0.7.2: was gilt, weicht nur einer klar besseren Kennlinie (gleich gute Formen wechseln sich sonst ab)
    assert not L.heat_switch(res, {"p0": 0.0, "p1": 80.0, "g": 1.0})
    assert L.heat_switch(res, {"p0": 0.0, "p1": 50.0, "g": 1.0})
    # Daten bis 100 %, voll ab 60 %: die Gerade bis 60 gewinnt, nicht die vorsichtigste und nicht die früheste
    hours2, q2, units2 = _heat_hours(260, true=(0.0, 60.0, 1.0), seed=5)
    rnd = random.Random(9)
    for h in hours2:
        for v in q2:
            if rnd.random() < 0.4:
                h["p"][v] = rnd.choice([80, 90, 100])
        heat = sum(q2[v] * L.shape(h["p"][v], 0.0, 60.0, 1.0) * (h["w"] - h["T"][v]) for v in q2)
        h["Q"] = 40.0 * heat + 500 - 20 * h["out"] + rnd.gauss(0, 150.0)
    res2 = L.heat_learn(hours2, q2, units2)
    assert res2["best"] == {"g": 1.0, "p0": 0.0, "p1": 60.0}, res2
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


# ---------------------------------------------------------------- 0.7.2: Vorgeschichte


def _recorded(days=12, gain=4.0, lag=6.0, noise=0.03, seed=3, air=None, gap=None):
    """Five-minute samples of a room that answers every opening step with a ramp (gain K per 1.0, lag hours)."""
    rnd = random.Random(seed)
    steps, out, opening = [], [], 0.30
    for i in range(days * 288):
        t = 480000.0 + i / 12.0
        if i and i % 96 == 0:                       # alle 8 h ein Schritt
            new = 0.30 if opening > 0.4 else 0.55
            steps.append((t, new - opening))
            opening = new
        temp = 21.0 + sum(d * gain * L.ramp(t - ts, lag) for ts, d in steps) + rnd.gauss(0, noise)
        calm = not (air and air[0] <= i < air[1])
        if gap and gap[0] <= i < gap[1]:
            continue
        out.append((t, opening, temp, calm))
    return out


def test_072_recorded_history_teaches_the_room_response():
    res = L.resp_replay(_recorded())
    state = res["state"]
    assert res["checked"] >= 30 and len(state["rec"]) == res["checked"] and res["first"] == 480000.0
    assert 3.0 < state["gain"]["6"] < 5.0, state["gain"]                  # wahr sind 4 K je 1,0 Öffnung nach 6 h
    view = L.resp_view(state)
    assert view["active"] and view["lag"] == 6 and view["mae"] < view["mae_base"], view
    assert ("on" in [e for _, e in res["events"]]) and res["steps"] and res["steps"][-1][0] <= res["last"]
    # dieselben Messpunkte einzeln nachgerechnet wie im Betrieb: dasselbe Ergebnis wie beim Lernen Schritt für Schritt
    again = L.resp_replay(_recorded())
    assert again["state"] == state
    # Lüften rund um einen Schritt: er zählt nicht. Eine Lücke (Home Assistant stand): offene Vorhersagen verfallen
    aired = L.resp_replay(_recorded(air=(96 - 20, 96 + 20)))
    assert aired["checked"] == res["checked"] - 1
    gapped = L.resp_replay(_recorded(gap=(2 * 96 + 10, 2 * 96 + 22)))
    assert gapped["checked"] < res["checked"] and gapped["state"]["gain"].get("6") is not None
    # ohne Schritte gibt es nichts zu lernen, und nichts geht kaputt
    flat = L.resp_replay([(480000.0 + i / 12.0, 0.4, 21.0, True) for i in range(600)])
    assert flat["checked"] == 0 and flat["state"]["rec"] == [] and L.resp_replay([])["state"] == L.resp_new()


# ---------------------------------------------------------------- 0.7.2: Haltestellung aus den Tagen


def _halt_hours(days=6, opening=0.40, low=-0.2, soll=22.0, out=8.0, w=32.0, t0=480000):
    """Hourly values: the room swings around its mean and has its low at 6 o'clock of every day."""
    import math
    hours = []
    for i in range(days * 24):
        swing = 0.3 * (1 - math.cos(2 * math.pi * ((i % 24) - 6) / 24))        # 0 um 6 Uhr, +0,6 K um 18 Uhr
        hours.append({"t": t0 + i, "T": soll + low + swing, "S": soll, "o": opening, "out": out, "w": w, "heat": 1.0})
    return hours


def test_072_a_day_becomes_a_measuring_point():
    hours = _halt_hours()
    day = hours[: 3 * 24 + 12]                                      # der Tag endet mittags
    rec = L.halt_record(day)
    # das Tief ist das kühlste Mittel über drei Stunden: 5, 6 und 7 Uhr
    low3 = 21.8 + 2 * 0.3 * (1 - math.cos(2 * math.pi / 24)) / 3
    assert rec["t"] % 24 == 6 and rec["o"] == 0.4 and abs(rec["T"] - low3) < 1e-3 and rec["S"] == 22.0
    assert abs(rec["need"] - (22.0 - 8.0) / (32.0 - 22.0)) < 1e-3
    # voll gerechnet hätten 0,4 + 0,19 K / 4 K das Tief aufs Soll gelegt; ein Tag zählt mit der Hälfte davon
    full, half = 0.4 + (22.0 - low3) / 4.0, 0.4 + 0.5 * (22.0 - low3) / 4.0
    assert abs(L.halt_est(rec, 22.0, 4.0, 1.0) - full) < 1e-4 and abs(L.halt_est(rec, 22.0, 4.0) - half) < 1e-4
    assert L.HALT_SHARE == 0.5
    # anderes Soll: nach oben 4 Punkte je 0,1 K (so viel hat das Haus gebraucht), nach unten mit der Raumantwort
    assert abs(L.halt_est(rec, 22.5, 4.0) - (half + 0.5 / 2.5)) < 1e-4
    assert abs(L.halt_est(rec, 21.5, 4.0) - (half - 0.5 / 4.0)) < 1e-4
    assert abs(L.halt_est(rec, 22.5, 2.0) - (0.4 + 0.5 * (22.0 - low3) / 2.0 + 0.5 / 2.0)) < 1e-4   # reagiert der Raum schwächer: damit
    assert abs(L.halt_est(rec, 25.0, 4.0) - (half + 1.5 / 2.5)) < 1e-4       # umgerechnet werden höchstens 1,5 K
    far = dict(rec, T=19.0)
    assert abs(L.halt_est(far, 22.0, 4.0, 1.0) - (0.4 + 1.0 / 4.0)) < 1e-6  # und vom Tief zählt höchstens 1 K
    # der Stellwert zählt aus den Stunden vor dem Tief, nicht aus den letzten drei und nicht vom Rest des Tages
    moved = [dict(h) for h in day]
    low_t = rec["t"]
    for h in moved:
        if low_t - 2 <= h["t"] or h["t"] < low_t - 12:
            h["o"] = 0.9
    assert L.halt_record(moved)["o"] == 0.4
    # eine einzelne kalte Stunde am Nachmittag (Tür offen) ist nicht das Tief
    spike = [dict(h) for h in day]
    for h in spike:
        if h["t"] == low_t + 9:
            h["T"] -= 1.0
    assert L.halt_record(spike)["t"] == low_t and abs(L.halt_record(spike)["T"] - low3) < 1e-3
    # Lüften um 5 Uhr: diese Stunde und die zwei danach zählen nicht. Das Tief liegt dann davor
    aired = [dict(h, air=(h["t"] == low_t - 1)) for h in day]
    got = L.halt_record(aired)
    assert got["t"] == low_t - 3 and got["T"] > low3 + 0.05 and got["o"] == 0.4
    # ohne den Ausschluss wäre der Schwanz nach dem Lüften das Tief geworden
    tail = [dict(h) for h in day]
    for h in tail:
        if h["t"] in (low_t, low_t + 1):
            h["T"] -= 0.8
    assert L.halt_record(tail)["T"] < low3 - 0.4
    assert L.halt_record([dict(h, air=(h["t"] == low_t - 1)) for h in tail])["T"] > low3
    # Wunschtemperatur in den Stunden davor geändert, kaum Heizbetrieb, zu wenig Stunden: der Tag sagt nichts
    changed = [dict(h) for h in day]
    for h in changed:
        if h["t"] >= low_t - 5:
            h["S"] = 22.5
    assert L.halt_record(changed) is None
    assert L.halt_record([dict(h, heat=0.2) for h in day]) is None
    assert L.halt_record(hours[:10]) is None and L.halt_record([]) is None
    assert L.halt_record([dict(h, o=None) for h in day]) is None
    assert L.halt_record([dict(h, air=(h["t"] % 3 == 0)) for h in day]) is None     # nur gelüftet: kein Fenster von 3 h


def test_072_holding_position_is_the_median_of_the_days():
    state = L.halt_new()
    now = 480000 + 8 * 24
    for day, (o, low) in enumerate([(0.40, -0.2), (0.42, -0.1), (0.80, 0.0), (0.44, 0.0), (0.46, 0.1)]):
        assert L.halt_add(state, {"t": 480000 + day * 24 + 6, "o": o, "T": 22.0 + low, "S": 22.0, "need": 1.4}, 4.0) is None
    # die letzten drei Tage sagen 0,80 · 0,44 · 0,4475. Der Ausreißer (Besuch, Fenster) verschiebt den Median nicht
    tgt = L.halt_target(state["days"], 22.0, 4.0, now)
    assert abs(tgt["o"] - 0.4475) < 1e-6 and tgt["n"] == 3 and abs(tgt["hi"] - 0.80) < 1e-6 and L.HALT_DAYS == 3
    assert abs(L.halt_target(state["days"], 22.4, 4.0, now)["o"] - (0.4475 + 0.4 / 2.5)) < 1e-6     # neues Soll: sofort
    assert abs(L.halt_target(state["days"], 21.6, 4.0, now)["o"] - (0.4475 - 0.4 / 4.0)) < 1e-6
    assert L.halt_target(state["days"][:2], 22.0, 4.0, now) is None                  # zwei Tage sind zu wenig
    assert L.halt_target(state["days"], 22.0, 4.0, now + 9 * 24) is None             # und alte Tage zählen nicht mehr
    assert L.halt_add(state, dict(state["days"][-1]), 4.0) is None and len(state["days"]) == 5   # kein Tag doppelt
    view = L.halt_view(state, 22.0, 4.0, now, need=1.4)
    assert view["src"] == "Tage" and abs(view["o"] - 0.4475) < 1e-6 and not view["w"] and view["tage"] == 5
    assert L.halt_view(None, 22.0, 4.0, now)["o"] is None and L.halt_view(state, None, 4.0, now)["o"] is None
    # wie viele der drei Tage am Soll von jetzt gemessen sind (die anderen sind umgerechnet: eine Annahme)
    assert tgt["same"] == 3 and view["same"] == 3 and L.halt_view(None, 22.0, 4.0, now)["same"] == 0
    assert L.halt_target(state["days"], 22.4, 4.0, now)["same"] == 0 and L.halt_view(state, 22.04, 4.0, now)["same"] == 3
    state["days"][-1]["S"] = 22.4
    assert L.halt_target(state["days"], 22.4, 4.0, now)["same"] == 1 and L.halt_target(state["days"], 22.0, 4.0, now)["same"] == 2


def test_072_the_last_24_hours_correct_the_target():
    want = lambda run, dev: L.halt_want(0.45, run, dev, 4.0, 0.5, 0.7, 0.5)  # noqa: E731
    assert want(None, 0.0) == 0.45                                   # sie sagen nichts: die Haltestellung gilt
    assert abs(want(0.51, 0.0) - 0.48) < 1e-9                        # mehr nötig: die Hälfte davon sofort
    assert abs(want(0.90, -0.2) - (0.45 + 0.5 * 0.5 / 4.0)) < 1e-9   # ... höchstens für 0,5 K (offenes Fenster über Nacht)
    assert abs(want(0.35, 0.4) - 0.40) < 1e-9                        # weniger nötig: die Hälfte davon
    assert abs(want(0.35, 0.1) - (0.45 - 0.5 * 0.1 / 4.0)) < 1e-9    # ... aber nur so weit der Raum jetzt über Soll liegt
    assert want(0.35, 0.0) == 0.45 and want(0.35, -0.3) == 0.45
    assert abs(want(None, 1.1) - (0.45 - 0.5 * 0.4 / 4.0)) < 1e-9    # ein Hoch über 0,7 K: der Teil darüber sofort
    assert abs(want(0.51, 1.1) - (0.48 - 0.05)) < 1e-9 and abs(want(0.44, 1.1) - 0.40) < 1e-9


def _day_map(r, days=16, start=0.35, share=0.5):
    """Day after day: the valves stand where the app wants them, the room answers r times as strongly as assumed."""
    gain, truth = 4.0, 0.45
    state, w, lows = L.halt_new(), start, []
    for d in range(days):
        low = r * gain * (w - truth)                                 # Tagestief zum Soll
        rec = {"t": 480000 + d * 24 + 6, "o": round(w, 4), "T": 22.0 + low, "S": 22.0, "need": None}
        L.halt_add(state, rec, gain)
        tgt = L.halt_target(state["days"], 22.0, gain, rec["t"] + 6)
        hold = w if tgt is None else tgt["o"]
        w = min(0.6, max(0.15, L.halt_want(hold, L.halt_est(rec, 22.0, gain, 1.0), low, gain, share, 0.7, 0.5)))
        lows.append(low)
    return lows


def test_072_days_count_with_half_their_deviation_so_nothing_swings_up(monkeypatch):
    """Wie stark ein Raum auf die Ventile reagiert, ist nur grob bekannt. Die Rechnung muss auch dann zur Ruhe
    kommen, wenn er doppelt so stark reagiert wie angenommen."""
    for r in (0.5, 1.0, 1.5, 2.0, 2.5):
        for start in (0.35, 0.55):
            lows = _day_map(r, start=start)
            assert abs(lows[-1]) < 0.02 and max(abs(x) for x in lows[5:]) < 0.1, (r, start, lows)
            assert abs(lows[1]) < abs(lows[0])                       # schon der zweite Tag liegt näher am Soll
    # reagiert er wie angenommen, halbiert sich der Fehler jeden Tag
    lows = _day_map(1.0)
    assert all(abs(lows[i + 1] - lows[i] / 2) < 0.02 for i in range(4)), lows
    # mit dem vollen Wert je Tag und der vollen Korrektur pendelt die Rechnung schon bei doppelter Reaktion
    monkeypatch.setattr(L, "HALT_SHARE", 1.0)
    swing = _day_map(2.0, share=1.0)
    assert min(swing[8:]) < -0.15 and max(swing[8:]) > 0.15, swing


def test_072_formula_with_flow_and_outside_must_prove_itself():
    rnd = random.Random(8)

    def feed(state, days, k=0.30, noise=0.01, start=0):
        events = []
        for d in range(start, start + days):
            need = 1.1 + 0.5 * ((d * 7) % 10) / 10                   # das Wetter wechselt: Bedarf 1,1 bis 1,6
            rec = {"t": 480000 + d * 24 + 6, "o": round(k * need + rnd.gauss(0, noise), 4), "T": 22.0, "S": 22.0,
                   "need": need}
            events.append(L.halt_add(state, rec, 4.0))
        return events

    state = L.halt_new()
    events = feed(state, 40)
    # die nötige Öffnung folgt hier dem Bedarf: die Formel trifft besser als der Median und entscheidet dann
    assert "on" in events and state["w"]
    sc = L.Score(state["score"])
    assert sc.n >= L.SCORE_MIN_N and sc.mae < 0.5 * sc.mae_base
    now = state["days"][-1]["t"] + 6
    view = L.halt_view(state, 22.0, 4.0, now, need=1.6)
    assert view["src"] == "Wetter" and abs(view["o"] - 0.30 * 1.6) < 0.03 and view["plain"] < view["o"]
    assert L.halt_view(state, 22.0, 4.0, now, need=None)["src"] == "Tage"       # ohne Wetter von jetzt: der Median
    assert abs(L.halt_weather(state["days"], 22.0, 3.2, 4.0, now) - 2 * L.halt_weather(state["days"], 22.0, 1.6, 4.0, now)) < 1e-9
    # hängt die nötige Öffnung gar nicht am Bedarf, bleibt es beim Median
    flat = L.halt_new()
    for d in range(40):
        need = 1.1 + 0.5 * ((d * 7) % 10) / 10
        L.halt_add(flat, {"t": 480000 + d * 24 + 6, "o": round(0.45 + rnd.gauss(0, 0.01), 4), "T": 22.0, "S": 22.0,
                          "need": need}, 4.0)
    assert not flat["w"] and L.halt_view(flat, 22.0, 4.0, now, need=1.6)["src"] == "Tage"
    # und eine Formel, die nicht mehr trifft, entscheidet nicht weiter
    for d in range(40, 70):
        L.halt_add(state, {"t": 480000 + d * 24 + 6, "o": 0.45, "T": 22.0, "S": 22.0,
                           "need": 1.1 + 0.5 * ((d * 7) % 10) / 10}, 4.0)
    assert not state["w"]
