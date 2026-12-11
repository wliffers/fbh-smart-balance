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
    assert ctl.start_pct(None, 21) == 50 and ctl.start_pct("offen", 21) == 50
    assert ctl.start_pct("gedrosselt", 21) == 35 and ctl.start_pct("zu", 21) == 21
    assert ctl.pct_to_u(100) == 1 and ctl.pct_to_u(50) == 1 and ctl.pct_to_u(0) == 0
    assert 0.2 < ctl.pct_to_u(15) < 0.25 and ctl.pct_to_u(40) > ctl.pct_to_u(30)
    assert ctl.hand_flow(180, None, 292.5, 360) == 1 and ctl.hand_flow(400, None, 292.5, 360) == 0.02
    assert ctl.hand_flow(315, 0.6, 292.5, 360) == 0.4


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


def test_choose_heads_for_the_target_with_small_or_no_steps():
    m = ctl.Model(a=0.06, b=0.03, c=0.0, d=0.0, tau=1, r2=0.9, rmse=0.02, n=100)
    # Gleichgewicht bei 20 °C mit VL 35, außen 5: u = 0,5 → 27,5 %
    to_u = ctl.pct_to_u
    p, f, keep = ctl.choose(m, 20.0, 20.0, [0.5], 27.5, 21, 35, 5, 0, to_u)
    assert p == 27.5 and abs(f - 20) < 0.05                           # am Ziel: nichts tun
    p, f, keep = ctl.choose(m, 20.0, 19.4, [0.5], 27.5, 21, 35, 5, 0, to_u)
    assert p > 27.5 and abs(f - 20) < abs(keep - 20)                  # zu kalt: auf
    p2, _, _ = ctl.choose(m, 20.0, 19.9, [0.5], 27.5, 21, 35, 5, 0, to_u)
    assert 27.5 < p2 < p                                              # kleine Abweichung, kleiner Schritt
    p, _, _ = ctl.choose(m, 20.0, 21.0, [0.5], 27.5, 21, 35, 5, 0, to_u)
    assert p == 21                                                    # zu warm: höchstens bis zum Mindestwert
    p, _, _ = ctl.choose(m, 20.0, 15.0, [0.2], 30, 21, 35, 5, 0, to_u)
    assert p <= 30 + ctl.MAX_STEP


def test_fallback_steps_proportional():
    p, e = ctl.fallback(20.0, 20.05, 0.0, 30, 21)
    assert p == 30 and abs(e - 0.05) < 1e-9
    p, e = ctl.fallback(20.0, 20.3, 0.1, 30, 21)                      # zu warm und steigt
    assert p == 22 and abs(e - 0.5) < 1e-9                         # 15 %/K × 0,5 K = 7,5 → 8 %
    p, _ = ctl.fallback(20.0, 19.9, 0.0, 30, 21)
    assert p == 31 or p == 32
