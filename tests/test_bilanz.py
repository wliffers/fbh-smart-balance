"""Bilanz 0.7.1: Stunden aus der Langzeitstatistik von Home Assistant (reine Rechnung, ohne Home Assistant)."""
from datetime import datetime, timezone

from custom_components.fbh_smart_balance.bilanz import (
    BILANZ_IMPORT, BILANZ_LOAD, BILANZ_STROM, BILANZ_STROM_TAG, BILANZ_WAERME_TAG, from_statistics, merge_history)

H = 3600.0
T0 = datetime(2026, 12, 20, 6, tzinfo=timezone.utc).timestamp()


def key(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H")


def stat(field: str, vals, start: float = T0, step: float = H):
    return [{"start": start + i * step, field: v} for i, v in enumerate(vals) if v is not None]


def test_071_statistics_become_hours_with_the_hourly_grid_share():
    hist = from_statistics({
        BILANZ_STROM: stat("change", [1.0, 2.0, 0.0, 0.5]),
        BILANZ_WAERME_TAG: stat("change", [4.0, 9.0, 0.0, 2.0]),
        BILANZ_IMPORT: stat("mean", [500.0, 0.0, 300.0, None]),
        BILANZ_LOAD: stat("mean", [1000.0, 1200.0, 600.0, None]),
    }, key)
    assert hist == {
        "2026-12-20T06": [1.0, 0.5, 4.0, 0.0],      # halb aus dem Netz
        "2026-12-20T07": [2.0, 0.0, 9.0, 0.0],      # ganz vom Dach
        "2026-12-20T09": [0.5, 0.5, 2.0, 0.5],      # Netzanteil fehlt: zählt als Netz und wird gemeldet
    }, hist                                          # 08 Uhr: nichts verbraucht, keine Zeile


def test_071_counter_errors_do_not_count_but_a_gap_carries_its_energy():
    hist = from_statistics({BILANZ_STROM: stat("change", [1.0, 40.0, -3.0, 1.5])}, key)
    assert {k: v[0] for k, v in hist.items()} == {"2026-12-20T06": 1.0, "2026-12-20T09": 1.5}
    # Home Assistant stand 5 Stunden: die Stunde danach trägt den Verbrauch der Lücke, wie beim laufenden Zähler
    gap = [{"start": T0, "change": 1.0}, {"start": T0 + 6 * H, "change": 20.0}, {"start": T0 + 7 * H, "change": 20.0}]
    hist = from_statistics({BILANZ_STROM: gap}, key)
    assert {k: v[0] for k, v in hist.items()} == {"2026-12-20T06": 1.0, "2026-12-20T12": 20.0}
    # Wärme hat ihre eigene Grenze, und ohne jede Statistik kommt nichts heraus
    assert from_statistics({BILANZ_WAERME_TAG: stat("change", [12.0, 90.0])}, key) == {"2026-12-20T06": [0.0, 0.0, 12.0, 0.0]}
    assert from_statistics({}, key) == {}


def test_071_daily_counter_steps_in_and_a_doubled_hour_adds_up():
    hist = from_statistics({BILANZ_STROM_TAG: stat("change", [0.8, 0.6])}, key)
    assert [v[0] for v in hist.values()] == [0.8, 0.6]
    hist = from_statistics({BILANZ_STROM: stat("change", [5.0]), BILANZ_STROM_TAG: stat("change", [0.8])}, key)
    assert [v[0] for v in hist.values()] == [5.0]                    # der durchzählende Zähler gilt, nicht beide
    # Zeitumstellung im Herbst: zwei Stunden tragen dieselbe Ortszeit
    hist = from_statistics({BILANZ_STROM: stat("change", [1.0, 2.0]), BILANZ_IMPORT: stat("mean", [100.0, 0.0]),
                            BILANZ_LOAD: stat("mean", [100.0, 500.0])}, lambda ts: "2026-10-25T02")
    assert hist == {"2026-10-25T02": [3.0, 1.0, 0.0, 0.0]}


def test_071_history_fills_only_what_the_app_did_not_count_itself():
    own = {"2026-12-28T18": [0.3, 0.3, 1.0], "2026-12-28T19": [1.2, 0.6, 5.0]}
    hist = {
        "2026-12-27T10": [1.0, 0.25, 4.0, 0.0],
        "2026-12-28T17": [2.0, 2.0, 8.0, 2.0],
        "2026-12-28T18": [1.1, 0.9, 4.0, 0.0],      # erste eigene Stunde: nur ab der Installation gezählt
        "2026-12-28T19": [9.0, 9.0, 9.0, 0.0],
        "2026-12-29T03": [9.0, 9.0, 9.0, 0.0],
    }
    hours = {k: list(v) for k, v in own.items()}
    res = merge_history(hours, hist)
    assert res == {"n": 3, "first": "2026-12-27T10", "strom": 4.1, "waerme": 16.0, "unknown": 2.0}, res
    assert hours == {"2026-12-27T10": [1.0, 0.25, 4.0], "2026-12-28T17": [2.0, 2.0, 8.0],
                     "2026-12-28T18": [1.1, 0.9, 4.0], "2026-12-28T19": [1.2, 0.6, 5.0]}, hours
    # zeigt die Statistik für die erste eigene Stunde nicht mehr als die App, bleibt der eigene Wert
    hours = {k: list(v) for k, v in own.items()}
    hist["2026-12-28T18"] = [0.3, 0.0, 1.0, 0.0]
    assert merge_history(hours, hist)["n"] == 2 and hours["2026-12-28T18"] == [0.3, 0.3, 1.0]
    # noch nichts selbst gezählt: alles kommt aus der Statistik
    hours = {}
    assert merge_history(hours, hist)["n"] == 5 and len(hours) == 5
    assert merge_history({}, {}) == {"n": 0, "first": None, "strom": 0.0, "waerme": 0.0, "unknown": 0.0}
