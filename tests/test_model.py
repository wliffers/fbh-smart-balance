from custom_components.fbh_smart_balance.const import DEFAULT_SETTINGS, VALVES
from custom_components.fbh_smart_balance.model import (
    fit_characteristic, flow_fraction, fmt_u, learn_room_factor, room_targets,
)

Q = {v: c["q"] for v, c in VALVES.items()}


def test_fmt_u():
    assert fmt_u(0) == "0 U + 0°"
    assert fmt_u(450) == "1 U + 90°"
    assert fmt_u(247.5) == "0 U + 247,5°"
    assert fmt_u(630) == "1 U + 270°"
    assert fmt_u(None) == "–"


def test_targets_wohnzimmer():
    t = room_targets([12, 14, 16], Q, {8, 12}, 20.0, 8.0, 1.0, DEFAULT_SETTINGS)
    assert t == {12: None, 14: 67.5, 16: 247.5}


def test_targets_no_soll_and_no_q():
    assert room_targets([15], Q, set(), 20.0, 8.0, 1.0, DEFAULT_SETTINGS) == {15: None}
    assert room_targets([13], Q, set(), None, 8.0, 1.0, DEFAULT_SETTINGS) == {13: None}


def test_targets_clamped_to_travel():
    s = dict(DEFAULT_SETTINGS, k_range=900.0)
    t = room_targets([8], Q, set(), 16.0, 8.0, 0.3, s)
    assert t[8] == 630.0


def test_learn_room_factor():
    assert round(learn_room_factor(1.0, 20.0, 22.0, 8.0), 3) == round(12 / 14, 3)
    assert learn_room_factor(1.0, 20.0, 21.0, 18.0) is None


def test_fit_recovers_characteristic():
    true_exp, true_range = 2.0, 405.0
    pts = []
    for a, b in [(0, 90), (90, 180), (180, 270), (45, 135), (0, 225)]:
        pts.append({"a": a, "b": b, "ratio": flow_fraction(b, true_exp, true_range) / flow_fraction(a, true_exp, true_range)})
    k_exp, k_range, rms = fit_characteristic(pts, 1.5, 360, 630)
    assert abs(k_exp - true_exp) < 0.11 and k_range == true_range and rms < 0.05
    assert fit_characteristic(pts[:2], 1.5, 360, 630) is None
