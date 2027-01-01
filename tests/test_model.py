from custom_components.fbh_smart_balance.model import (
    closure_fraction, common_bias, fmt_u, ladder_index, pick_valve, start_position, step_closer, step_open,
)


def test_fmt_u():
    assert fmt_u(0) == "0 U + 0°"
    assert fmt_u(450) == "1 U + 90°"
    assert fmt_u(292.5) == "0 U + 292,5°"
    assert fmt_u(630) == "1 U + 270°"
    assert fmt_u(None) == "–"


def test_steps():
    assert step_closer(0, 360) == 315               # bis 292,5° ist offen, erster Schritt mit Wirkung
    assert step_closer(270, 360) == 315
    assert step_closer(292.5, 360) == 315
    assert step_closer(315, 360) == 337.5
    assert step_closer(337.5, 360) == 360
    assert step_closer(360, 360) == 360
    assert step_closer(292.5, 315) == 315
    assert step_closer(0, 292.5) == 292.5           # Ventil, das schon bei 292,5° zu ist
    assert step_open(360, 360) == 337.5
    assert step_open(540, 360) == 337.5
    assert step_open(315, 360) == 292.5
    assert step_open(292.5, 360) == 292.5           # offen bleibt offen, kein Zurückdrehen auf 0
    assert step_open(270, 360) == 270
    assert step_open(315, 315) == 292.5
    assert step_open(292.5, 292.5) == 270
    assert [ladder_index(p) for p in (0, 270, 292.5, 315, 360)] == [0, 0, 0, 1, 3]


def test_start_position():
    assert start_position(0.43, 2.3, 360) == 315
    assert start_position(1.55, 2.3, 360) == 0
    assert start_position(None, 2.3, 360) == 0


def test_pick_valve_order():
    room = {12: (0.0, 360.0, 2.27), 14: (45.0, 360.0, 1.70), 16: (270.0, 360.0, 0.43)}
    assert pick_valve(room, 1) == 16            # alle offen: kleinster Bedarf zuerst drosseln
    assert pick_valve(room, -1) is None         # 270° ist offen, nichts zu öffnen
    room[16] = (315.0, 360.0, 0.43)
    assert pick_valve(room, 1) == 14
    assert pick_valve(room, -1) == 16           # am stärksten gedrosseltes zuerst öffnen
    room[14] = (315.0, 360.0, 1.70)
    assert pick_valve(room, -1) == 14           # bei Gleichstand das mit mehr Bedarf
    assert pick_valve({1: (360.0, 360.0, 0.4)}, 1) is None
    assert pick_valve({1: (0.0, 360.0, 0.4)}, -1) is None


def test_closure_fraction_and_bias():
    assert closure_fraction(15.0, 10.0, 15.0) == 1.0
    assert round(closure_fraction(11.0, 10.0, 15.0), 2) == 0.2
    assert closure_fraction(11.0, 14.0, 15.0) is None
    assert common_bias([1.5, 1.0, 3.0], 0.3) == 1.0
    assert common_bias([1.5, 0.1, 3.0], 0.3) == 0.0
    assert common_bias([-1.0, -2.0, -0.5], 0.3) == -0.5
    assert common_bias([1.5, 1.0], 0.3) == 0.0


# ---------------------------------------------------------------- 0.4.1: Raummodell und Regler

from custom_components.fbh_smart_balance import control as ctl


def test_min_pct_follows_the_hydraulic_calculation():
    assert ctl.min_pct(0.08, 2.68) == 15 and ctl.min_pct(0.43, 2.68) == 17
    assert ctl.min_pct(1.55, 2.68) == 21 and ctl.min_pct(2.44, 2.68) == 24 and ctl.min_pct(2.68, 2.68) == 25
    assert ctl.min_pct(None, 2.68) == 20


def test_start_values_and_flow_shares():
    assert ctl.start_pct(None, 21) == 50 and ctl.start_pct("offen", 21) == 50       # Reserve unbekannt
    assert ctl.start_pct(None, 21, 2.0) == 35 and ctl.start_pct(None, 30, 1.1) == 60  # viel / knapp
    assert ctl.start_pct("gedrosselt", 21) == 35 and ctl.start_pct("zu", 21) == 21
    assert ctl.pct_to_u(100) == 1 and ctl.pct_to_u(50) == 1 and ctl.pct_to_u(0) == 0
    assert 0.2 < ctl.pct_to_u(15) < 0.25 and ctl.pct_to_u(40) > ctl.pct_to_u(30)
    assert ctl.hand_flow(180, None, 292.5, 360) == 1 and ctl.hand_flow(400, None, 292.5, 360) == 0.02
    assert ctl.hand_flow(315, 0.6, 292.5, 360) == 0.4


def test_min_pct_with_reserve():
    assert ctl.min_pct(2.44, 2.68, 1.1) == 30          # Küche: knapp, nie unter 30 %
    assert ctl.min_pct(1.55, 2.68, 2.0) == 21          # Thea: viel Reserve, Wert aus dem Abgleich
    assert ctl.reserve_class(None) == "unbekannt" and ctl.reserve_class(1.4) == "mittel"


def test_curve_and_inverse():
    c = ctl.Curve(10, 40, 2.0)
    assert c.u(5) == ctl.U_FLOOR and c.u(40) == 1 and c.u(100) == 1 and c.u(0) == 0
    assert abs(c.u(25) - 0.25) < 1e-9
    for u in (0.1, 0.25, 0.5, 0.9):
        assert abs(c.u(c.pct(u)) - u) < 1e-9
    assert ctl.Curve.from_dict(c.as_dict()).g == 2.0 and ctl.Curve.from_dict(None).p1 == 50
    assert c.label() == "10/40/2,00"


def test_plan_keeps_plateau_and_minimum():
    curves = {7: ctl.Curve(5, 50, 1.0), 13: ctl.Curve(10, 30, 1.0)}
    p = ctl.plan_pcts(0.5, curves, {7: 21, 13: 30}, {7: 40, 13: 40})
    assert p == {7: 28.0, 13: 30.0}                     # gleiche Wirkung, unterschiedliche Stellwerte; V13 am Minimum
    p = ctl.plan_pcts(1.0, curves, {7: 21, 13: 30}, {7: 80, 13: 35})
    assert p == {7: 80.0, 13: 35.0}                     # im Plateau: nicht bewegen
    p = ctl.plan_pcts(1.0, curves, {7: 21, 13: 30}, {7: 30, 13: 20})
    assert p == {7: 50.0, 13: 30.0}


V7_NIGHT = [  # Lernlauf 10./11.12.2026, Thea hielt 20,2–20,3 °C
    {"pct": 100, "rl": 23.3, "sp": 7.7, "ist": 20.25}, {"pct": 40, "rl": 23.1, "sp": 7.9, "ist": 20.25},
    {"pct": 35, "rl": 22.8, "sp": 8.4, "ist": 20.25}, {"pct": 30, "rl": 22.7, "sp": 8.7, "ist": 20.25},
    {"pct": 25, "rl": 22.7, "sp": 8.8, "ist": 20.25}, {"pct": 20, "rl": 22.4, "sp": 9.3, "ist": 20.25},
    {"pct": 15, "rl": 22.2, "sp": 9.7, "ist": 20.25},
]
V13_NIGHT = [  # Küche: Rücklauf liegt praktisch auf Raumtemperatur
    {"pct": 100, "rl": 21.6, "sp": 9.4, "ist": 21.1}, {"pct": 40, "rl": 21.6, "sp": 9.4, "ist": 21.1},
    {"pct": 30, "rl": 21.6, "sp": 9.8, "ist": 21.0}, {"pct": 20, "rl": 21.3, "sp": 10.4, "ist": 20.9},
    {"pct": 15, "rl": 21.0, "sp": 10.9, "ist": 20.9},
]


def test_curve_from_the_learning_run():
    c, why, pts = ctl.curve_from_return(V7_NIGHT)
    q = dict(pts)
    assert q[100] == 1 and 0.85 < q[15] < 0.92 and q[40] > q[20]   # laut Rücklauf fällt die Wirkung nur langsam …
    # … 0.6.14: genau das glaubt die App nicht mehr. "Bei 15 % noch 88 %" passt zu keiner Kennlinie mit "voll offen"
    # ab 50 %, und Räume wie Wärmepumpe haben gezeigt, dass 15 bis 20 % stark gedrosselt ist
    assert c is None and "Rücklauf zeigt das Drosseln hier nicht" in why and "50 %" in why
    assert ctl.FULL_MIN_PCT == 50 and min(ctl.ROOM_GRID_P1) >= ctl.FULL_MIN_PCT
    assert ctl.with_floor(ctl.Curve(0, 20, 0.5)).p1 == 50 and ctl.with_floor(ctl.Curve(5, 65, 1.0)).p1 == 65
    c, why, _ = ctl.curve_from_return(V13_NIGHT)
    assert c is None and "Raumreaktion" in why                        # Spreizung sagt hier nichts
    c, why, _ = ctl.curve_from_return(V7_NIGHT[:3])
    assert c is None and "mindestens 4" in why
    bad = [dict(r) for r in V7_NIGHT]
    bad[-1]["rl"], bad[-1]["sp"] = 24.5, 5.5                          # bei 15 % angeblich mehr als bei 20 %
    c, why, _ = ctl.curve_from_return(bad)
    assert c is None and "widersprüchlich" in why


def synth(a=0.06, b=0.03, c=0.2, d=0.0, tau=2, hours=120, seed=3):
    import random

    rnd = random.Random(seed)
    rows, t, us = [], 20.0, []
    for k in range(hours):
        u = 0.3 + 0.7 * ((k // 9) % 3) / 2          # Stellwert wechselt alle 9 h
        us.append(u)
        vl, out = 33 + 2 * rnd.random(), 2 + 6 * rnd.random()
        pv = 1500 * rnd.random() if 9 <= k % 24 <= 15 else 0.0
        rows.append({"t": 1000 + k, "heat": 1.0, "vl": vl, "out": out, "pv": pv, "T": {"x": round(t, 3)}, "u": {"x": u}})
        lag = us[k - tau] if k >= tau else us[0]
        t = t + a * lag * (vl - t) - b * (t - out) + c * pv / 1000 + d + rnd.gauss(0, 0.01)
    return rows


def test_fit_finds_dead_time_and_gains():
    m = ctl.fit(synth(), "x")
    assert m is not None and m.ok and m.tau == 2
    assert abs(m.a - 0.06) < 0.01 and abs(m.b - 0.03) < 0.01 and abs(m.c - 0.2) < 0.05 and m.r2 > 0.8
    assert ctl.Model.from_dict(m.as_dict()).tau == 2
    assert ctl.fit(synth(hours=10), "x") is None                      # zu wenig Stunden
    # 0.7.2: erst beweisen, dann benutzen. Das Modell gilt nur, wenn es auch Stunden erklärt, die es nicht gesehen hat
    assert m.cv is not None and m.cv > 0.7 and ctl.Model.from_dict(m.as_dict()).cv == round(m.cv, 3)
    stored = m.as_dict()
    stored.pop("cv")                                                  # so steht es aus 0.7.1 im Speicher
    assert not ctl.Model.from_dict(stored).ok
    weak = ctl.Model(a=0.06, b=0.03, c=0.0, d=0.0, tau=1, r2=0.6, rmse=0.02, n=100, cv=0.05)
    assert not weak.ok and ctl.Model(a=0.06, b=0.03, c=0.0, d=0.0, tau=1, r2=0.6, rmse=0.02, n=100, cv=0.3).ok


def _eff(u):
    return u


def test_choose_heads_for_the_target_with_small_or_no_steps():
    m = ctl.Model(a=0.06, b=0.03, c=0.0, d=0.0, tau=1, r2=0.9, rmse=0.02, n=100)
    # Gleichgewicht bei 20 °C mit VL 35, außen 5: u = 0,5
    u, f, keep = ctl.choose(m, 20.0, 20.0, [0.5], 0.5, 0.5, _eff, 35, 5, 0, 0.15, 0.5)
    assert u == 0.5 and abs(f - 20) < 0.05                            # am Ziel: nichts tun
    u, f, keep = ctl.choose(m, 20.0, 19.4, [0.5], 0.5, 0.5, _eff, 35, 5, 0, 0.15, 0.5)
    assert u > 0.5 and abs(f - 20) < abs(keep - 20) and u <= 0.65 + 1e-9   # zu kalt: auf, höchstens ein Schritt
    u2, _, _ = ctl.choose(m, 20.0, 19.9, [0.5], 0.5, 0.5, _eff, 35, 5, 0, 0.15, 0.5)
    assert 0.5 < u2 < u                                               # kleine Abweichung, kleiner Schritt
    u, _, _ = ctl.choose(m, 20.0, 21.0, [0.5], 0.5, 0.5, _eff, 35, 5, 0, 0.5, 0.2)
    assert abs(u - 0.3) < 1e-9                                        # zu warm: höchstens bis Grundstellung − Korrektur
    floor = lambda x: max(x, 0.4)                                     # noqa: E731 - Mindest-Stellwert
    u, f, keep = ctl.choose(m, 20.0, 21.0, [0.5], 0.5, 0.5, floor, 35, 5, 0, 0.5, 0.5)
    assert u >= 0.4 - 1e-9                                            # unter dem Minimum bringt nichts


def test_base_pulls_corrections_back():
    m = ctl.Model(a=0.06, b=0.03, c=0.0, d=0.0, tau=1, r2=0.9, rmse=0.02, n=100)
    far, _, _ = ctl.choose(m, 20.0, 19.5, [0.5], 0.5, 0.5, _eff, 35, 5, 0, 0.15, 0.5)
    near, _, _ = ctl.choose(m, 20.0, 19.5, [0.5], 0.5, 0.3, _eff, 35, 5, 0, 0.15, 0.5)
    assert near < far                                                 # Grundstellung tiefer: Korrektur nach oben kleiner


def test_fallback_steps_proportional():
    u, e = ctl.fallback(20.0, 20.05, 0.0, 0.5, 0.5, 0.15, 0.5)
    assert u == 0.5 and abs(e - 0.05) < 1e-9
    u, e = ctl.fallback(20.0, 20.3, 0.1, 0.5, 0.5, 0.15, 0.5)        # zu warm und steigt
    assert abs(u - 0.35) < 1e-9 and abs(e - 0.5) < 1e-9               # 0,33 × 0,5 K = 0,165, begrenzt auf 0,15
    u, _ = ctl.fallback(20.0, 19.9, 0.0, 0.5, 0.5, 0.15, 0.5)
    assert 0.5 < u < 0.6
    u, _ = ctl.fallback(20.0, 19.0, 0.0, 0.9, 0.5, 0.15, 0.3)
    assert u == 0.9                                                   # schon über Grundstellung + Korrektur: kein weiterer Schritt


def test_safety_limits_throttling():
    from custom_components.fbh_smart_balance import safety as sf

    c = ctl.Curve()
    others = [(1.0, 0.4), (1.0, 0.4)]
    p, why = sf.limit_throttle(20, 50, 1.0, c, others, 50)
    assert p == 37 and why                                            # Gesamt bliebe sonst unter 50 %
    assert sf.limit_throttle(20, 50, 1.0, c, [(1.0, 0.2), (1.0, 0.2)], 50)[0] == 50   # schon an der Grenze
    assert sf.share(others + [(1.0, c.u(p))]) >= 0.5 - 1e-9
    assert sf.limit_throttle(80, 50, 1.0, c, others, 50) == (80, "")  # öffnen geht immer
    assert sf.limit_throttle(20, 50, 1.0, c, [(5.0, 1.0)], 50) == (20, "")
    assert sf.flow_block(True, None, 10) and sf.flow_block(True, 5, 10) and not sf.flow_block(True, 12, 10)
    assert not sf.flow_block(False, None, None)


def test_heating_verdict():
    D = ctl.UnitDay
    v = ctl.heating_verdict([D("a", "A", 0.0, 0.5, 20, 20), D("b", "B", 0.1, 0.6, 20, 20), D("c", "C", 0.2, 0.4, 20, 20)],
                            31, 5, 0.3)
    assert v.verdict == "hoch" and v.leit == "b" and 0.5 <= v.dvl <= 3 and "senken" in v.text
    v = ctl.heating_verdict([D("a", "A", -0.6, 1.0, 19.4, 20), D("b", "B", 0.0, 0.7, 20, 20), D("c", "C", 0.1, 0.5, 20, 20)],
                            31, 5, 0.3)
    assert v.verdict == "tief" and v.leit == "a" and "anheben" in v.text
    v = ctl.heating_verdict([D("a", "A", 0.0, 1.0, 20, 20), D("b", "B", 0.2, 0.7, 20, 20), D("c", "C", 0.1, 0.5, 20, 20)],
                            31, 5, 0.3)
    assert v.verdict == "passt" and v.leit == "a"
    v = ctl.heating_verdict([D("a", "A", 0.6, 1.0, 20.6, 20), D("b", "B", 0.5, 1.0, 20.5, 20), D("c", "C", 0.4, 0.9, 20.4, 20)],
                            31, 5, 0.3)
    assert v.verdict == "hoch" and "zu warm" in v.text               # selbst der offene Leitraum zu warm
    assert ctl.heating_verdict([D("a", "A", 0, 1, 20, 20)], 31, 5, 0.3).verdict == ""
    # 0.6.11: 20.12.: Thea am Minimum mit voller Kennlinie (+0,5 K) darf nicht Leitraum sein, das Wohnzimmer
    # (99 % offen, −0,15 K) ist es
    v = ctl.heating_verdict([D("th", "Thea", 0.5, 1.0, 20.5, 20), D("wz", "Wohnzimmer", -0.15, 0.99, 21.85, 20),
                             D("k", "Küche", 0.3, 0.6, 20.8, 20)], 33, 7, 0.1)
    assert v.leit == "wz" and v.verdict == "tief", v.text
    # 0.6.12: 23.12.: Thea am Mindest-Stellwert ist nicht Leitraum, auch wenn sonst kein Raum 90 % erreicht
    v = ctl.heating_verdict([D("th", "Thea", 0.5, 1.0, 20.5, 20, True), D("wz", "Wohnzimmer", 0.0, 0.87, 22.0, 20),
                             D("k", "Küche", 0.2, 0.85, 20.7, 20)], 32.7, 7, 0.1)
    assert v.leit == "wz" and v.verdict == "passt", v.text
    v = ctl.heating_verdict([D(x, x, 0.6, 1.0, 20.6, 20, True) for x in "abc"], 33, 7, 0.1)
    assert v.verdict == "hoch"


def test_heating_verdict_070_learned_base_recent_cold_and_one_kelvin():
    D = ctl.UnitDay
    tight = [D("wz", "Wohnzimmer", 0.05, 0.30, 22.05, 20), D("k", "Küche", 0.1, 0.4, 20.1, 20), D("b", "Büro", 0.2, 0.3, 19.2, 20)]
    v = ctl.heating_verdict(tight, 33, 8, 0.1)
    assert v.verdict == "hoch" and v.dvl == 1.0 and "1,0 K senken" in v.text      # vorher: bis 3,0 K
    # 28.12.2026: das Wohnzimmer war nach einem Sonnentag gedrosselt, hält sonst aber nur voll offen
    learned = [D("wz", "Wohnzimmer", 0.05, 0.30, 22.05, 20, False, 1.0)] + tight[1:]
    v = ctl.heating_verdict(learned, 33, 8, 0.1)
    assert v.verdict == "passt" and v.leit == "wz" and "braucht 100 %" in v.text, v.text
    assert learned[0].need == 1.0 and tight[0].need == 0.30 and v.units[0]["need"] == 1.0
    # gelernte Grundstellung unter dem Tagesmittel ändert nichts: es zählt, was der Raum höchstens braucht
    assert D("x", "X", 0.0, 0.8, 20, 20, False, 0.4).need == 0.8
    v = ctl.heating_verdict(tight, 33, 8, 0.1, ["Bad ELW"])
    assert v.verdict == "passt" and v.dvl is None and "nicht senken" in v.text and "Bad ELW" in v.text
    # offen und kalt bleibt "anheben", auch wenn es zuletzt so war, und ebenfalls höchstens 1 K
    cold = [D("e", "ELW", -2.0, 1.0, 19.5, 20), D("k", "Küche", 0.1, 0.4, 20.1, 20), D("b", "Büro", 0.2, 0.3, 19.2, 20)]
    v = ctl.heating_verdict(cold, 31, 5, 0.1, ["ELW"])
    assert v.verdict == "tief" and v.dvl == -1.0 and "1,0 K anheben" in v.text
    # ein Raum, der laut Grundstellung viel braucht, im Mittel aber gedrosselt war und nicht kalt ist: kein "anheben"
    v = ctl.heating_verdict([D("wz", "Wohnzimmer", -0.3, 0.5, 21.7, 20, False, 1.0)] + tight[1:], 33, 8, 0.1)
    assert v.verdict == "passt"


def test_hydraulic_distribution_is_kept():
    from custom_components.fbh_smart_balance.control import design_share, design_u, plan_pcts, spread_effects, Curve
    q = {2: 0.66, 3: 0.64, 4: 2.68}
    shares = {v: design_share(x, 2.3) for v, x in q.items()}
    assert shares[4] == 1.0 and round(shares[2], 2) == 0.29 and design_share(None, 2.3) == 0.1
    base = design_u(shares, q)
    eff = spread_effects(base, shares, q)
    assert all(abs(eff[v] - shares[v]) < 1e-6 for v in q)                 # Grundstellung = Abgleich
    half = spread_effects(base / 2, shares, q)
    assert abs(half[2] / half[4] - shares[2] / shares[4]) < 1e-6          # Verhältnis bleibt beim Drosseln
    more = spread_effects((base + 1) / 2, shares, q)
    assert more[4] == 1.0 and shares[2] < more[2] < 1.0                   # darüber ziehen die kleinen Kreise nach
    assert spread_effects(1.0, shares, q) == {2: 1.0, 3: 1.0, 4: 1.0}
    curves = {v: Curve() for v in q}
    p = plan_pcts(base, curves, {v: 15.0 for v in q}, {}, shares, q)
    assert p[4] == 50 and p[2] == 18 and p[3] == 18
    assert plan_pcts(0.5, curves, {}, {}) == {2: 28.0, 3: 28.0, 4: 28.0}  # ohne Anteile wie bisher
    assert round(design_u(shares, q, {2: 0.0, 3: 0.5, 4: 1.0}), 3) < round(base, 3)


def test_curve_from_operating_points_without_full_flow():
    import math
    from custom_components.fbh_smart_balance.control import Curve, curve_from_points, fallback
    true = Curve(10.0, 50.0, 1.0)
    vl, room, k = 35.0, 21.0, 0.25

    def point(pct):
        m = true.u(pct)
        rl = room + (vl - room) * math.exp(-k / m)
        return {"pct": pct, "rl": round(rl, 2), "sp": round(vl - rl, 2), "ist": room}

    curve, why, pts = curve_from_points([point(p) for p in (15, 20, 25, 30)], Curve())
    assert curve is not None and why == "" and curve.src == "Betrieb" and curve.p1 == 50
    assert "angenommen" in curve.note and len(pts) == 4
    assert 0.05 < curve.u(15) < curve.u(20) < curve.u(30) < 0.7    # Form gelernt, Maßstab aus der Annahme
    full, _, _ = curve_from_points([point(p) for p in (20, 30, 40, 55)], Curve())
    assert full is not None and full.note == "" and 40 <= full.p1 <= 55
    assert curve_from_points([point(p) for p in (15, 20)], Curve())[0] is None
    flat = [{"pct": p, "rl": 30.0, "sp": 5.0, "ist": 21.0} for p in (20, 25, 30)]
    assert "reagiert" in curve_from_points(flat, Curve())[1]
    slow, _ = fallback(22.0, 21.0, 0.0, 0.5, 0.5, 0.12, 0.35)
    fast, _ = fallback(22.0, 21.0, 0.0, 0.5, 0.5, 0.18, 0.35, 1.5)
    assert fast > slow


def test_curve_too_low_names_a_number():
    from custom_components.fbh_smart_balance.control import UnitDay, heating_verdict
    import inspect
    fields = list(inspect.signature(UnitDay).parameters)
    def day(unit, dev, u, t=21.0):
        vals = {"unit": unit, "name": unit, "dev": dev, "u": u, "t": t}
        return UnitDay(**{k: vals.get(k, 24.0) for k in fields})
    res = heating_verdict([day("elw", -0.8, 1.0, 21.2), day("a", 0.0, 0.5), day("b", 0.1, 0.4)], 35.0, 5.0, 0.3)
    assert res.verdict == "tief" and res.dvl is not None and res.dvl <= -0.5 and "anheben" in res.text


def test_deadband_and_overshoot_damping():
    from custom_components.fbh_smart_balance.control import fallback
    # innerhalb des Totbands: kein Schritt
    u, e = fallback(22.0, 22.2, 0.0, 0.5, 0.5, 0.12, 0.35, act_band=0.3)
    assert u == 0.5 and abs(e) < 0.3
    # zu warm, aber fällt schon kräftig: Projektion schießt unter Soll -> nicht dagegenstellen
    u2, e2 = fallback(22.0, 22.4, -0.5, 0.5, 0.5, 0.12, 0.35, act_band=0.3, look_h=3.0)
    assert u2 == 0.5 and e2 < 0
    # klar zu warm und bleibt zu warm: drosseln
    u3, _ = fallback(22.0, 23.0, 0.0, 0.5, 0.5, 0.12, 0.35, act_band=0.3, look_h=3.0)
    assert u3 < 0.5
