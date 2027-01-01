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


# ---------------------------------------------------------------- 0.7.2: Hausnetz (Tageswerte, reine Rechnung)

import csv  # noqa: E402
from datetime import timedelta  # noqa: E402

from custom_components.fbh_smart_balance.bilanz import (  # noqa: E402
    BILANZ_KEEP_DAYS, NET_AZ, NET_STARTS, NET_STEPS, net_days_from_csv, net_merge, net_pct, net_prune, net_view)

NET_UNITS = {
    "eg_offen": {"rooms": ["wohnzimmer", "diele_wohnzimmer"], "name": "Wohnzimmer", "auto": "eg_offen_automatik"},
    "thea": {"rooms": ["thea"], "name": "Thea", "auto": "thea_automatik"},
    "schlafzimmer": {"rooms": ["schlafzimmer"], "name": "Schlafzimmer", "auto": "schlafzimmer_automatik"},
}
NET_HEAD = ["zeit", "typ", "raum", "ventil", "text", "aussen",
            "wohnzimmer_ist", "wohnzimmer_soll", "wohnzimmer_pause", "wohnzimmer_lueften",
            "diele_wohnzimmer_ist", "diele_wohnzimmer_soll", "diele_wohnzimmer_pause", "diele_wohnzimmer_lueften",
            "thea_ist", "thea_soll", "thea_pause", "thea_lueften",
            "schlafzimmer_ist", "schlafzimmer_soll", "schlafzimmer_pause", "schlafzimmer_lueften",
            "eg_offen_automatik", "thea_automatik", "schlafzimmer_automatik",
            "verdichter_starts_heute", "verdichter_laufzeit_heute"]


def net_row(zeit, typ="Messung", raum="", text="", **cells):
    row = dict.fromkeys(NET_HEAD, "")
    row.update({"zeit": zeit, "typ": typ, "raum": raum, "text": text})
    row.update(cells)
    return [row[c] for c in NET_HEAD]


def net_file(tmp_path, lines, head=NET_HEAD):
    path = tmp_path / "protokoll.csv"
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(head)
        writer.writerows(lines)
    return str(path)


def test_072_net_axis_runs_from_the_centre_to_the_outer_ring():
    assert net_pct(2.0, *NET_AZ) == 0.0 and net_pct(7.0, *NET_AZ) == 100.0 and net_pct(4.5, *NET_AZ) == 50.0
    assert net_pct(1.2, *NET_AZ) == 0.0 and net_pct(9.0, *NET_AZ) == 100.0 and net_pct(None, *NET_AZ) is None
    # weniger ist besser: die Achse läuft andersherum
    assert net_pct(60, *NET_STEPS) == 0.0 and net_pct(0, *NET_STEPS) == 100.0 and net_pct(21, *NET_STEPS) == 65.0
    assert net_pct(90, *NET_STEPS) == 0.0
    assert net_pct(26, *NET_STARTS) == 0.0 and net_pct(2, *NET_STARTS) == 100.0 and net_pct(12, *NET_STARTS) == 58.3
    assert net_pct(0, *NET_STARTS) == 100.0                             # kein Start: nicht über den Rand hinaus


def test_072_net_days_are_recounted_from_the_protocol_the_way_the_app_counts(tmp_path):
    both = {"eg_offen_automatik": "1", "thea_automatik": "1"}
    lines = [
        net_row("2026-12-09 23:55:00", **both, wohnzimmer_ist="20,0", wohnzimmer_soll="22,0"),       # vor dem ersten Tag
        # 10.12.: Wohnzimmer zweimal am Soll, einmal zu warm, einmal zu kalt; Thea genau an den Grenzen
        net_row("2026-12-10 00:05:00", **both, aussen="4,0", wohnzimmer_ist="22,0", wohnzimmer_soll="22,0",
                thea_ist="20,9", thea_soll="21,0", verdichter_starts_heute="0", verdichter_laufzeit_heute="5"),
        net_row("2026-12-10 00:10:00", **both, aussen="6,0", wohnzimmer_ist="22,4", wohnzimmer_soll="22,0",
                thea_ist="21,3", thea_soll="21,0", verdichter_starts_heute="2", verdichter_laufzeit_heute="10"),
        net_row("2026-12-10 00:15:00", **both, wohnzimmer_ist="21,8", wohnzimmer_soll="22,0",
                thea_ist="20,8", thea_soll="21,0", verdichter_starts_heute="3", verdichter_laufzeit_heute="12"),
        net_row("2026-12-10 00:20:00", **both, aussen="5,0", wohnzimmer_ist="21,9", wohnzimmer_soll="22,0",
                thea_ist="21,4", thea_soll="21,0", verdichter_starts_heute="1", verdichter_laufzeit_heute="2"),   # Zähler kurz kleiner
        # Lüften oder Pause in einem Raum der Zone: die ganze Zone zählt nicht, Thea schon
        net_row("2026-12-10 00:25:00", **both, wohnzimmer_ist="19,0", wohnzimmer_soll="22,0", diele_wohnzimmer_lueften="1",
                thea_ist="21,0", thea_soll="21,0"),
        net_row("2026-12-10 00:30:00", **both, wohnzimmer_ist="19,0", wohnzimmer_soll="22,0", wohnzimmer_pause="Gäste",
                thea_ist="21,0", thea_soll="21,0"),
        # Automatik aus: zählt nicht. Ohne Fühler im ersten Raum führt der zweite
        net_row("2026-12-10 00:35:00", thea_automatik="1", wohnzimmer_ist="19,0", wohnzimmer_soll="22,0",
                thea_ist="", thea_soll="21,0"),
        net_row("2026-12-10 00:40:00", eg_offen_automatik="1", wohnzimmer_ist="", wohnzimmer_soll="22,0",
                diele_wohnzimmer_ist="23,0", diele_wohnzimmer_soll="22,0"),
        # beide Fühler der Zone da: der erste führt (Wohnzimmer am Soll), die warme Diele ändert nichts
        net_row("2026-12-10 00:45:00", eg_offen_automatik="1", wohnzimmer_ist="22,0", wohnzimmer_soll="22,0",
                diele_wohnzimmer_ist="25,0", diele_wohnzimmer_soll="22,0"),
        # Schritte: nur Zeilen der Automatik, die den neuen Stellwert nennen
        net_row("2026-12-10 01:00:00", "Automatik", "Wohnzimmer", "Trend: Raum 21,80 °C. Stellwert V12 50 % → V12 55 % (Wirkung 80 → 84 %)."),
        net_row("2026-12-10 02:00:00", "Automatik", "Wohnzimmer", "Weiter öffnen: Raum 21,70 °C. Stellwert V12 55 % → V12 65 %."),
        net_row("2026-12-10 03:00:00", "Automatik", "Wohnzimmer", "Grundstellung bleibt V12 50 % (80 % Wirkung)."),
        net_row("2026-12-10 03:05:00", "Automatik", "Wohnzimmer", "Grundstellung angepasst: V12 50 % (80 % Wirkung) → V12 52 % (82 % Wirkung)."),
        net_row("2026-12-10 04:00:00", "Kennlinie", "Thea", "Tastschritt: Stellwert V7 70 % → V7 65 %."),
        net_row("2026-12-10 04:30:00", "Automatik", "Thea", "Sicherheitsgrenze: Stellwert V7 bleibt bei 70 %."),
        net_row("2026-12-10 05:00:00", "Automatik", "Gartenhaus", "Trend: Stellwert V1 10 % → V1 20 %."),
        net_row("2026-12-10 06:00:00", "Automatik", "Schlafzimmer", "Trend: Raum 19,50 °C. Stellwert V9 5 % → V9 15 %."),
        # 11.12.: nur ein Schritt und eine alte, kürzere Zeile
        net_row("2026-12-11 07:00:00", "Automatik", "Thea", "Modell: Stellwert V7 70 % → V7 80 %."),
        ["2026-12-11 07:05:00", "Messung", "", "", "", "3,0"],
        ["kaputt"], [],
    ]
    path = net_file(tmp_path, lines)
    days = net_days_from_csv(path, NET_UNITS, 0.1, 0.3, "2026-12-10")
    assert sorted(days) == ["2026-12-10", "2026-12-11"]
    d = days["2026-12-10"]
    # Wohnzimmer: 4 Messpunkte + 1 über den zweiten Fühler + 1 mit beiden, davon 1 unter (21,8) und 2 über dem Band (22,4
    # und 23,0); 21,9 und 22,0 liegen im Band. Thea: 6 Messpunkte, 20,9 und 21,3 sind noch im Band, 20,8 drunter, 21,4 drüber
    assert d["u"]["eg_offen"] == [6, 1, 2, 2], d["u"]
    assert d["u"]["thea"] == [6, 1, 1, 0], d["u"]
    assert d["u"]["schlafzimmer"] == [0, 0, 0, 1]                        # Automatik aus, aber ein Schritt steht im Protokoll
    assert "Gartenhaus" not in d["u"] and len(d["u"]) == 3
    assert d["c"] == [3, 720.0]                                          # höchster Stand des Tageszählers, Minuten → Sekunden
    assert d["a"] == [15.0, 3]
    assert days["2026-12-11"] == {"u": {"thea": [0, 0, 0, 1]}, "c": None, "a": [3.0, 1]}
    # andere Toleranz: dieselben Zeilen, andere Grenzen
    wide = net_days_from_csv(path, NET_UNITS, 0.3, 0.5, "2026-12-10")["2026-12-10"]["u"]
    assert wide["eg_offen"] == [6, 0, 1, 2] and wide["thea"] == [6, 0, 0, 0]
    # ohne Datei, leere Datei, Kopf ohne die Spalten: nichts, kein Fehler
    assert net_days_from_csv(str(tmp_path / "fehlt.csv"), NET_UNITS, 0.1, 0.3) == {}
    assert net_days_from_csv(net_file(tmp_path, [], head=[]), NET_UNITS, 0.1, 0.3) == {}
    old = net_file(tmp_path, [["2026-12-10 00:05:00", "Messung", "", "", ""]], head=NET_HEAD[:5])
    assert net_days_from_csv(old, NET_UNITS, 0.1, 0.3) == {"2026-12-10": {"u": {}, "c": None, "a": None}}


def test_072_net_history_fills_only_what_the_app_did_not_count():
    days = {
        "2026-12-30": {"u": {"thea": [288, 10, 0, 4]}, "a": [100.0, 20]},           # selbst gezählt, Verdichter fehlt
        "2027-01-01": {"a": [25.0, 5]},                                               # heute, seit dem Update
    }
    hist = {
        "2026-11-20": {"u": {"thea": [1, 0, 0, 0]}, "c": [1, 60.0], "a": [1.0, 1]},  # älter als der Speicher reicht
        "2026-12-29": {"u": {"thea": [280, 0, 3, 2], "eg_offen": [288, 0, 0, 5]}, "c": [2, 80000.4], "a": [2304.0, 288]},
        "2026-12-30": {"u": {"thea": [1, 1, 1, 1]}, "c": [7, 86000.0], "a": [2000.0, 250]},
        "2026-12-31": {"u": {}, "c": None, "a": None},                               # Tag ohne verwertbare Zeilen
        "2027-01-01": {"u": {"thea": [200, 0, 0, 9]}, "c": [12, 61000.0], "a": [940.0, 200]},
    }
    res = net_merge(days, hist, "2027-01-01", "2026-11-27")
    assert res == {"n": 2, "rooms": 1, "comp": 2, "first": "2026-12-29"}, res
    assert "2026-11-20" not in days and "2026-12-31" not in days
    assert days["2026-12-29"] == {"a": [2304.0, 288], "u": {"thea": [280, 0, 3, 2], "eg_offen": [288, 0, 0, 5]}, "c": [2, 80000]}
    # der selbst gezählte Tag behält seine Räume, bekommt den Verdichter und die vollständigere Außentemperatur dazu
    assert days["2026-12-30"] == {"u": {"thea": [288, 10, 0, 4]}, "a": [2000.0, 250], "c": [7, 86000]}
    # heute: Räume und Verdichter zählt die App selbst, nur die Außentemperatur kennt das Protokoll länger
    assert days["2027-01-01"] == {"a": [940.0, 200]}
    # ein zweites Mal ändert nichts
    before = {k: dict(v) for k, v in days.items()}
    assert net_merge(days, hist, "2027-01-01", "2026-11-27")["n"] == 0 and days == before


def test_072_net_view_six_axes_from_the_counted_days():
    names = {"eg_offen": "Wohnzimmer", "thea": "Thea", "kueche": "Küche", "schlafzimmer": "Schlafzimmer", "bad": "Bad"}
    days = {
        "2026-12-30": {"u": {"eg_offen": [288, 0, 144, 6], "thea": [288, 72, 0, 9], "schlafzimmer": [288, 0, 288, 4]},
                       "c": [0, 86400], "a": [2880.0, 288]},
        "2026-12-31": {"u": {"eg_offen": [288, 0, 0, 5], "thea": [288, 144, 0, 0], "kueche": [144, 0, 144, 1], "bad": [10, 1, 1, 2]},
                       "c": [8, 43200], "a": [1440.0, 288]},
        "2027-01-01": {"u": {"eg_offen": [144, 0, 36, 3], "thea": [144, 12, 36, 2], "schlafzimmer": [144, 0, 144, 1]},
                       "c": [12, 36000], "a": [576.0, 144]},
    }
    foreign = {"schlafzimmer"}
    one = net_view(days, ["2027-01-01"], 0.5, foreign, names, 3.9, 4, 5.0)
    # heute bis jetzt: Zählwerte stehen, wie sie sind. Schlafzimmer wird mitgeheizt: zählt bei kalt/warm nicht, seine Schritte schon
    assert one["vals"] == {"az": 3.9, "pv": 4, "kalt": 96, "warm": 75, "steps": 6.0, "starts": 12.0}, one["vals"]
    assert one["pct"] == [38.0, 4.0, 96.0, 75.0, 90.0, 58.3] and one["je_tag"] is False
    assert one["tage"] == {"u": 1, "c": 1, "want": 1} and one["run_h"] == 10.0 and one["aussen"] == 4.0
    assert one["top"] == {"kalt": [["Thea", 1.0]], "warm": [["Wohnzimmer", 3.0], ["Thea", 3.0]],     # gleich lang: Reihenfolge der App
                          "steps": [["Wohnzimmer", 3], ["Thea", 2], ["Schlafzimmer", 1]]}
    flip = net_view(days, ["2027-01-01"], 0.5, foreign, {"thea": "Thea", "eg_offen": "Wohnzimmer"}, 3.9, 4, 5.0)
    assert flip["top"]["warm"] == [["Thea", 3.0], ["Wohnzimmer", 3.0]]
    # drei Tage, heute zählt als halber Tag: 19 + 8 + 6 = 33 Schritte in 2,5 Tagen, 20 Starts in 2,5 Tagen
    three = net_view(days, ["2026-12-30", "2026-12-31", "2027-01-01"], 0.5, foreign, names, 5.4, 11, 5.0)
    cn, cold, hot = 288 * 4 + 144 + 10 + 144 * 2, 72 + 144 + 1 + 12, 144 + 144 + 1 + 36 + 36
    assert three["vals"] == {"az": 5.4, "pv": 11, "kalt": round(100 * (1 - cold / cn)), "warm": round(100 * (1 - hot / cn)),
                             "steps": 13.2, "starts": 8.0}, three["vals"]
    assert three["pct"][4] == 78.0 and three["pct"][5] == 75.0 and three["je_tag"] is True
    assert three["tage"] == {"u": 3, "c": 3, "want": 3} and three["run_h"] == 18.4 and three["aussen"] == 6.8
    assert three["top"]["kalt"] == [["Thea", 19.0], ["Bad", 0.1]]                    # Stunden über alle Tage
    assert three["top"]["warm"] == [["Wohnzimmer", 15.0], ["Küche", 12.0], ["Thea", 3.0]]   # höchstens drei
    assert three["top"]["steps"] == [["Wohnzimmer", 14], ["Thea", 11], ["Schlafzimmer", 5]]
    # Tage ohne Werte zählen nicht als Tage: 7 gewünscht, 3 gezählt
    week = net_view(days, [f"2026-12-{d}" for d in range(26, 32)] + ["2027-01-01"], 0.5, foreign, names, None, None, 5.0)
    assert week["tage"] == {"u": 3, "c": 3, "want": 7} and week["vals"]["steps"] == 13.2 and week["pct"][:2] == [None, None]
    # Verdichter ohne Zähler, Räume ohne Automatik: nichts erfinden
    bare = net_view({"2027-01-01": {"a": [10.0, 2]}}, ["2027-01-01"], 0.5, foreign, names, None, None, 5.0)
    assert bare["vals"] == {"az": None, "pv": None, "kalt": None, "warm": None, "steps": None, "starts": None}
    assert bare["pct"] == [None] * 6 and bare["run_h"] is None and bare["aussen"] == 5.0 and bare["tage"]["u"] == 0
    assert bare["top"] == {"kalt": [], "warm": [], "steps": []}
    empty = net_view({}, ["2027-01-01"], 0.5, foreign, names, None, None, 5.0)
    assert empty["pct"] == [None] * 6 and empty["aussen"] is None
    # nur mitgeheizte Räume: Schritte ja, kalt/warm gibt es nicht
    only = net_view({"2027-01-01": {"u": {"schlafzimmer": [100, 50, 50, 2]}}}, ["2027-01-01"], 0.5, foreign, names, None, None, 5.0)
    assert only["vals"]["kalt"] is None and only["vals"]["warm"] is None and only["vals"]["steps"] == 2.0
    # weit über die Skala hinaus bleibt die Achse in der Mitte stehen
    many = net_view({"2027-01-01": {"u": {"thea": [10, 10, 10, 90]}, "c": [40, 100]}}, ["2027-01-01"], 0.5, set(), names, 1.5, 100, 5.0)
    assert many["pct"] == [0.0, 100.0, 0.0, 0.0, 0.0, 0.0]


def test_072_net_days_are_kept_as_long_as_the_hours():
    today = datetime(2027, 1, 1, 12)
    days = {(today - timedelta(days=d)).strftime("%Y-%m-%d"): {"a": [1.0, 1]} for d in range(0, 60)}
    net_prune(days, today)
    assert len(days) == BILANZ_KEEP_DAYS + 1 and min(days) == (today - timedelta(days=BILANZ_KEEP_DAYS)).strftime("%Y-%m-%d")
