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
    assert step_closer(0, 360) == 270
    assert step_closer(225, 360) == 270
    assert step_closer(270, 360) == 292.5
    assert step_closer(337.5, 360) == 360
    assert step_closer(360, 360) == 360
    assert step_closer(292.5, 315) == 315
    assert step_open(360, 360) == 337.5
    assert step_open(540, 360) == 337.5
    assert step_open(292.5, 360) == 270
    assert step_open(270, 360) == 0
    assert step_open(100, 360) == 0
    assert step_open(270, 270) == 0
    assert [ladder_index(p) for p in (0, 225, 270, 292.5, 360)] == [0, 0, 1, 2, 5]


def test_start_position():
    assert start_position(0.43, 2.3, 360) == 270
    assert start_position(1.55, 2.3, 360) == 0
    assert start_position(None, 2.3, 360) == 0


def test_pick_valve_order():
    room = {12: (0.0, 360.0, 2.27), 14: (45.0, 360.0, 1.70), 16: (225.0, 360.0, 0.43)}
    assert pick_valve(room, 1) == 16            # kleinster Bedarf zuerst drosseln
    room[16] = (270.0, 360.0, 0.43)
    assert pick_valve(room, 1) == 14
    assert pick_valve(room, -1) == 16           # am stärksten gedrosseltes zuerst öffnen
    room[14] = (270.0, 360.0, 1.70)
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
