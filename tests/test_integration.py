from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
import pytest

from custom_components.fbh_smart_balance.const import (
    DEFAULT_HEATING, DEFAULT_OUTDOOR, DEFAULT_VL, DOMAIN, EXTRA_SENSORS, ROOM_BY_SLUG, ROOMS, VALVES, VERSION,
)

HEAT = "heatpump_operationmode_heating"


def set_base(hass, ist=21.0, rl=25.0, vl=35.0):
    hass.states.async_set(DEFAULT_VL, str(vl))
    hass.states.async_set(DEFAULT_OUTDOOR, "5.0")
    hass.states.async_set(DEFAULT_HEATING, HEAT)
    for r in ROOMS:
        hass.states.async_set(r["temp"], str(ist))
    for v, c in VALVES.items():
        hass.states.async_set(c["rl"], "20.0" if v in (8, 12) else str(rl))   # V8/V12 sind zu


def set_ist(hass, slug, value):
    hass.states.async_set(ROOM_BY_SLUG[slug]["temp"], str(value))


@pytest.fixture
def cfgdir(monkeypatch, tmp_path, hass):
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    return tmp_path


async def setup(hass, preset=False):
    set_base(hass)
    from custom_components.fbh_smart_balance.const import WINDOWS as contacts
    for ents in contacts.values():
        for e in ents:
            if hass.states.get(e) is None:
                hass.states.async_set(e, "off")     # wie im Haus: die Kontakte der ELW gibt es, und sie melden
    entry = MockConfigEntry(domain=DOMAIN, data={"vl_entity": DEFAULT_VL, "outdoor_entity": DEFAULT_OUTDOOR,
                                                 "heating_entity": DEFAULT_HEATING, "preset": preset})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, hass.data[DOMAIN]["manager"]


async def run(mgr, hass, start, minutes, step=5, freezer=None):
    t = start
    for _ in range(int(minutes / step)):
        t += timedelta(minutes=step)
        if freezer:
            freezer.move_to(t)
        await mgr.async_sample(t)
    await hass.async_block_till_done()
    return t


def rows(cfgdir):
    lines = (cfgdir / "fbh_smart_balance" / "protokoll.csv").read_text(encoding="utf-8").strip().splitlines()
    head = lines[0].split(";")
    return head, [dict(zip(head, ln.split(";"))) for ln in lines[1:]]


def logs(mgr, typ):
    return [e for e in mgr.data["log"] if e["typ"] == typ]


async def test_config_flow_prefilled(hass: HomeAssistant, cfgdir):
    res = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert res["type"] is FlowResultType.FORM
    res = await hass.config_entries.flow.async_configure(
        res["flow_id"], {"vl_entity": DEFAULT_VL, "outdoor_entity": DEFAULT_OUTDOOR, "heating_entity": DEFAULT_HEATING}
    )
    assert res["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert "fbh-balance" in hass.data["frontend_panels"]


async def test_fresh_start_and_ws(hass: HomeAssistant, cfgdir, hass_ws_client):
    await setup(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/state"})
    snap = (await ws.receive_json())["result"]
    v = {x["id"]: x for x in snap["valves"]}
    assert v[8]["excluded"] and v[12]["excluded"] and v[12]["pos"] == 630 and v[12]["target"] is None
    assert v[1]["target_txt"] == "0 U + 315°" and v[1]["move_txt"] == "0 U + 315° zudrehen"   # 0,43 l/min
    assert v[13]["target"] == 0 and v[13]["move"] == 0                                          # 2,44 l/min
    assert v[6]["close_at"] == 315 and v[6]["close_learned"] and not v[7]["close_learned"]
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/set_soll", "room": "diele_wohnzimmer", "value": 21})
    snap = (await ws.receive_json())["result"]
    assert next(r for r in snap["rooms"] if r["slug"] == "diele_wohnzimmer")["status"] == "adjust"
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/apply_room", "room": "diele_wohnzimmer"})
    snap = (await ws.receive_json())["result"]
    v = {x["id"]: x for x in snap["valves"]}
    assert v[1]["pos"] == 315 and v[1]["move"] == 0 and v[8]["pos"] == 630


async def test_migration_keeps_positions(hass: HomeAssistant, cfgdir, hass_storage):
    hass_storage[f"{DOMAIN}_v2"] = {
        "version": 1, "minor_version": 1, "key": f"{DOMAIN}_v2",
        "data": {
            "settings": {"travel_deg": 630.0, "excluded": [], "k_exp": 0.4, "k_range": 630.0, "q_open": 2.3,
                         "tolerance": 0.3, "phase_hours": 24.0, "phase_heating_hours": 12.0, "ref_outdoor": 5.0},
            "valves": {str(v): 0.0 for v in VALVES} | {"1": 225.0, "6": 315.0, "15": 540.0},
            "soll": {"thea": 20.0}, "room_factor": {}, "kennlinie": {"points": [1, 2]}, "log": [], "checks": [],
            "phases": {}, "room_status": {},
        },
    }
    _, mgr = await setup(hass)
    assert mgr.target(1) == 225 and mgr.target(6) == 315 and mgr.target(15) == 540
    assert "kennlinie" not in mgr.data and "k_exp" not in mgr.settings
    assert mgr.data["soll"]["thea"] == 20.0 and mgr.at_targets("diele_wohnzimmer")
    snap = {x["id"]: x for x in mgr.snapshot()["valves"]}
    assert snap[6]["pos_closed"] and snap[15]["pos_closed"] and not snap[1]["pos_closed"]


async def test_one_csv_file_and_export(hass: HomeAssistant, cfgdir, hass_client):
    _, mgr = await setup(hass)
    for val in (20.0, 20.5, 21.0, 20.5, 20.0, 19.5):      # sechsmal getippt: eine Zeile
        mgr.set_soll("kueche", val)
    mgr.set_valve(13, 270.0)
    mgr.add_note("=SUMME(A1)\nzweite; Zeile")
    await run(mgr, hass, dt_util.utcnow(), 20)
    head, data = rows(cfgdir)
    assert head[:8] == ["zeit", "typ", "raum", "ventil", "text", "vorher", "nachher", "empfohlen"]
    assert "kueche_soll" in head and "V16_ziel" in head
    soll = [r for r in data if r["typ"] == "Soll"]
    assert len(soll) == 1 and soll[0]["vorher"] == "" and soll[0]["nachher"] == "19,5 °C"
    ventil = next(r for r in data if r["typ"] == "Ventil")
    assert ventil["ventil"] == "V13" and ventil["nachher"] == "270,0" and ventil["V13_grad"] == "270,0"
    assert ventil["vorlauf"] == "35,0" and ventil["V13_spreizung"] == "10,0" and ventil["kueche_soll"] == "19,5"
    assert next(r for r in data if r["typ"] == "Notiz")["text"] == "'=SUMME(A1) zweite, Zeile"
    mess = [r for r in data if r["typ"] == "Messung"]
    assert all(r["text"] == "" for r in mess)             # kein Hochkomma in leeren Zeilen
    assert len(mess) == 4 and mess[0]["V1_ruecklauf"] == "25,0" and mess[0]["V8_ruecklauf"] == "20,0"   # alle 5 min
    assert all(len(r) == len(head) for r in data)
    client = await hass_client()
    res = await client.get("/api/fbh_smart_balance/export?tage=7")
    assert res.status == 200
    body = (await res.read()).decode("utf-8")
    assert body.startswith("﻿zeit;typ") and "Messung" in body and "V13" in body
    assert 'filename="fbh_protokoll_7tage.csv"' in res.headers["Content-Disposition"]


async def test_manual_position_becomes_target(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.set_soll("thea", 20.0)
    mgr.set_valve(7, 315.0)
    assert mgr.target(7) == 315 and mgr.at_targets("thea")


async def test_room_too_warm_steps_one_valve(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.set_excluded(12, False)
    mgr.set_valve(12, 0.0)
    hass.states.async_set(VALVES[12]["rl"], "25.0")
    mgr.set_soll("wohnzimmer", 20.0)
    mgr.apply_room("wohnzimmer")                # V16 auf 315 (Start aus Abgleich), V12/V14 offen
    set_ist(hass, "wohnzimmer", 22.0)
    t = await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    assert (mgr.target(12), mgr.target(14), mgr.target(16)) == (0, 315, 315)   # V14 vor V12 (weniger Bedarf)
    room = mgr.snapshot()["rooms"][0]
    assert room["status"] == "adjust" and "2,0 K zu warm" in room["note"] and len(logs(mgr, "Empfehlung")) == 1
    mgr.apply_room("wohnzimmer")
    t = await run(mgr, hass, t, 24 * 60 + 10)
    assert (mgr.target(12), mgr.target(14), mgr.target(16)) == (315, 315, 315)
    mgr.apply_room("wohnzimmer")
    t = await run(mgr, hass, t, 24 * 60 + 10)
    assert (mgr.target(12), mgr.target(14), mgr.target(16)) == (315, 315, 337.5)
    # jetzt zu kalt: am stärksten gedrosseltes wieder auf
    mgr.apply_room("wohnzimmer")
    set_ist(hass, "wohnzimmer", 19.0)
    await run(mgr, hass, t, 24 * 60 + 10)
    assert (mgr.target(12), mgr.target(14), mgr.target(16)) == (315, 315, 315)


async def test_room_ok_and_limit(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.set_soll("kueche", 21.0)
    mgr.set_soll("thea", 23.0)                  # zu kalt, Ventil schon offen
    await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    st = {r["slug"]: r["status"] for r in mgr.snapshot()["rooms"]}
    assert st["kueche"] == "ok" and st["thea"] == "limit"
    assert mgr.target(13) == 0 and "Heizkurve" in logs(mgr, "Grenze")[0]["text"]
    thea = next(r for r in mgr.snapshot()["rooms"] if r["slug"] == "thea")
    assert "alle Ventile sind schon offen" in thea["note"]


async def test_all_rooms_warm_is_heating_curve(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    for slug in ("kueche", "badezimmer", "buero_fia", "thea"):
        mgr.set_soll(slug, 20.0)
    for r in ROOMS:
        set_ist(hass, r["slug"], 23.0 if r["slug"] == "thea" else 21.5)
    await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    assert mgr.target(13) == 0 and mgr.target(11) == 0          # 1,5 K gemeinsam: Heizkurve, nicht Ventil
    assert mgr.target(7) == 315                                  # Thea zusätzlich 1,5 K wärmer: drosseln
    assert "Heizkurve" in logs(mgr, "Empfehlung")[0]["text"]


async def test_no_common_bias_if_one_room_fits(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    for slug in ("kueche", "badezimmer", "buero_fia", "thea"):
        mgr.set_soll(slug, 20.0)
    for r in ROOMS:
        set_ist(hass, r["slug"], 20.0 if r["slug"] == "badezimmer" else 21.5)
    await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    assert mgr.target(11) == 0 and mgr.target(13) == 315 and mgr.target(7) == 315


async def test_evaluate_now(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.set_soll("thea", 20.0)
    set_ist(hass, "thea", 22.0)
    mgr.evaluate_room("thea")
    assert mgr.target(7) == 315 and "Jetzt bewertet" in logs(mgr, "Empfehlung")[0]["text"]
    with pytest.raises(ValueError):
        mgr.evaluate_room("thea")               # erst einstellen


async def test_closing_point_learned(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    t = await run(mgr, hass, t0, 30, freezer=freezer)
    mgr.set_soll("thea", 20.0)
    mgr.set_valve(7, 337.5)                     # soll drosseln
    hass.states.async_set(VALVES[7]["rl"], "20.0")   # Rücklauf fällt auf Verteilertemperatur: zu
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.close_at(7) == 337.5 and mgr.target(7) == 337.5      # gemerkt, Stellung bleibt
    assert "schon zu" in logs(mgr, "Schließpunkt")[0]["text"]
    snap = {x["id"]: x for x in mgr.snapshot()["valves"]}
    assert snap[7]["state"] == "zu" and snap[7]["pos_closed"] and snap[7]["move"] == 0
    assert snap[13]["state"] == "offen"
    wirkung = logs(mgr, "Wirkung")
    assert len(wirkung) == 1 and "Rücklauf 25,0 → 20,0 °C (-5,0 K)" in wirkung[0]["text"]
    # zurückgedreht, Wasser kommt wieder: kein neuer Eintrag
    mgr.set_valve(7, 315.0)
    hass.states.async_set(VALVES[7]["rl"], "24.0")
    await run(mgr, hass, t, 70, freezer=freezer)
    assert len(logs(mgr, "Schließpunkt")) == 1 and mgr.close_at(7) == 337.5
    assert {x["id"]: x for x in mgr.snapshot()["valves"]}[7]["state"] == "gedrosselt"


async def test_closing_point_with_few_open_valves(hass: HomeAssistant, cfgdir, freezer):
    """Stand 07.12.2026: fast alle Ventile im Regelbereich. Schließen wird trotzdem erkannt."""
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    for v in VALVES:
        if v not in (6, 8, 12):                         # V6 ist bei 315° schon zu
            mgr.set_valve(v, 315.0)
    t = await run(mgr, hass, t0, 60, freezer=freezer)
    assert not logs(mgr, "Schließpunkt")
    mgr.set_valve(9, 337.5)
    hass.states.async_set(VALVES[9]["rl"], "19.6")
    await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.close_at(9) == 337.5 and "V9 ist bei 0 U + 337,5° schon zu" in logs(mgr, "Schließpunkt")[0]["text"]


async def test_believed_closed_but_flowing(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    t = await run(mgr, hass, t0, 30, freezer=freezer)
    mgr.set_valve(7, 360.0)                     # Annahme: zu. Rücklauf bleibt aber warm
    await run(mgr, hass, t, 100, freezer=freezer)
    assert mgr.close_at(7) == 382.5 and mgr.target(7) == 360       # Annahme korrigiert, Stellung bleibt
    text = logs(mgr, "Schließpunkt")[0]["text"]
    assert "lässt bei 1 U + 0° noch durch" in text and "Die Stellung bleibt" in text
    assert {x["id"]: x for x in mgr.snapshot()["valves"]}[7]["move"] == 0


async def test_assignment_check(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    t = await run(mgr, hass, t0, 30, freezer=freezer)
    mgr.set_valve(13, 450.0)
    hass.states.async_set(VALVES[11]["rl"], "24.0")      # Bad schwankt um 1 K: kein Alarm
    t = await run(mgr, hass, t, 45, freezer=freezer)
    assert not logs(mgr, "Auffällig")
    mgr.set_valve(5, 450.0)
    hass.states.async_set(VALVES[9]["rl"], "21.0")       # fremder Rücklauf fällt 4 K
    await run(mgr, hass, t, 45, freezer=freezer)
    assert "S09" in logs(mgr, "Auffällig")[0]["text"]


async def test_swapped_sensors_found_on_small_step(hass: HomeAssistant, cfgdir, freezer):
    """06.12.2026 19:58: V1 von 337,5° auf 1 U + 0°, reagiert hat der Fühler an V16."""
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    mgr.set_valve(1, 337.5)
    mgr.set_valve(16, 337.5)
    hass.states.async_set(VALVES[1]["rl"], "27.2")
    hass.states.async_set(VALVES[16]["rl"], "23.9")
    t = await run(mgr, hass, t0, 90, freezer=freezer)
    assert not logs(mgr, "Auffällig")
    mgr.set_valve(1, 360.0)
    hass.states.async_set(VALVES[16]["rl"], "20.3")
    await run(mgr, hass, t, 45, freezer=freezer)
    text = logs(mgr, "Auffällig")[0]["text"]
    assert "Nach Änderung an V1 reagierte S16" in text and "Zuordnung prüfen" in text
    assert "V1: 0 U + 337,5° → 1 U + 0°. Rücklauf 27,2 → 27,2 °C" in logs(mgr, "Wirkung")[-1]["text"]


async def test_small_move_in_open_range_is_silent(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    t = await run(mgr, hass, t0, 30, freezer=freezer)
    mgr.set_valve(13, 247.5)
    await run(mgr, hass, t, 45, freezer=freezer)
    assert not logs(mgr, "Wirkung") and not logs(mgr, "Auffällig")


async def test_open_but_cold_is_flagged_not_learned(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    t = await run(mgr, hass, t0, 30, freezer=freezer)
    mgr.set_excluded(12, False)
    mgr.set_valve(12, 0.0)                      # in der App offen, Rücklauf bleibt kalt
    await run(mgr, hass, t, 70, freezer=freezer)
    assert mgr.close_at(12) == 360 and "Kein Durchfluss" in logs(mgr, "Auffällig")[0]["text"]


async def test_airing_is_not_evaluated(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    mgr.set_soll("thea", 21.0)
    mgr.set_soll("kueche", 21.0)
    t = await run(mgr, hass, t0, 30, freezer=freezer)
    set_ist(hass, "thea", 20.2)                  # Fenster auf: 0,8 K in 5 min
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert "Lüften erkannt: 21,0 → 20,2 °C" in logs(mgr, "Lüften")[0]["text"]
    room = {r["slug"]: r for r in mgr.snapshot()["rooms"]}
    assert room["thea"]["airing"] and not room["kueche"]["airing"]
    n = mgr.data["phases"]["thea"]["n"]
    with pytest.raises(ValueError, match="Lüften"):
        mgr.evaluate_room("thea")
    t = await run(mgr, hass, t, 30, freezer=freezer)
    assert mgr.data["phases"]["thea"]["n"] == n  # zählt nicht
    assert mgr.data["phases"]["kueche"]["n"] > n
    set_ist(hass, "thea", 20.9)                  # wieder warm
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert len(logs(mgr, "Lüften")) == 2 and "vorbei" in logs(mgr, "Lüften")[1]["text"]
    assert mgr.data["phases"]["thea"]["n"] > n
    # bleibt kalt (Kippfenster): nach 45 min regelt die Automatik wieder (bis 0.6.5: erst nach 6 h)
    set_ist(hass, "thea", 20.0)
    t = await run(mgr, hass, t, 30, freezer=freezer)
    assert mgr.airing("thea")
    t = await run(mgr, hass, t, 25, freezer=freezer)
    assert len(logs(mgr, "Lüften")) == 4 and "die Automatik regelt wieder" in logs(mgr, "Lüften")[3]["text"]
    assert not mgr.airing("thea")


async def test_slow_cooling_is_not_airing(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t = dt_util.utcnow()
    freezer.move_to(t)
    mgr.set_soll("thea", 21.0)
    for step in range(12):                               # 0,1 K je 10 min
        set_ist(hass, "thea", 21.0 - 0.1 * step)
        t = await run(mgr, hass, t, 10, freezer=freezer)
    assert not logs(mgr, "Lüften")


async def test_defrost_by_value_does_not_count(hass: HomeAssistant, cfgdir, freezer):
    """Die Wärmepumpe meldet beim Abtauen manchmal weiter 'heating'. Der Vorlauf verrät es."""
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    mgr.set_soll("kueche", 21.0)
    t = await run(mgr, hass, t0, 60, freezer=freezer)
    n = mgr.data["phases"]["kueche"]["n"]
    hass.states.async_set(DEFAULT_VL, "26.7")            # Abtauung, Betriebsart bleibt heating
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert mgr.data["phases"]["kueche"]["n"] == n and mgr.snapshot()["heating"]
    hass.states.async_set(DEFAULT_VL, "34.0")
    t = await run(mgr, hass, t, 10, freezer=freezer)
    n2 = mgr.data["phases"]["kueche"]["n"]
    assert n2 >= n + 2
    hass.states.async_set(DEFAULT_HEATING, "heatpump_operationmode_hotwater")
    hass.states.async_set(DEFAULT_VL, "48.0")
    await run(mgr, hass, t, 30, freezer=freezer)
    assert mgr.data["phases"]["kueche"]["n"] == n2


async def test_foreign_heat_room(hass: HomeAssistant, cfgdir, hass_ws_client):
    _, mgr = await setup(hass)
    mgr.set_valve(6, 315.0)                              # Büro Fia: zu ab 315°
    hass.states.async_set(VALVES[6]["rl"], "19.5")
    mgr.set_soll("buero_fia", 19.0)
    for slug in ("kueche", "badezimmer", "thea"):
        mgr.set_soll(slug, 21.0)
    set_ist(hass, "buero_fia", 20.3)
    mgr.evaluate_room("buero_fia")
    room = {r["slug"]: r for r in mgr.snapshot()["rooms"]}["buero_fia"]
    assert room["status"] == "limit" and "alle Ventile sind schon zu" in room["note"] and not room["foreign"]
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/set_foreign", "room": "buero_fia", "foreign": True})
    snap = (await ws.receive_json())["result"]
    room = {r["slug"]: r for r in snap["rooms"]}["buero_fia"]
    assert room["status"] == "foreign" and room["foreign"]
    grenzen = len(logs(mgr, "Grenze"))
    await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    assert len(logs(mgr, "Grenze")) == grenzen
    room = {r["slug"]: r for r in mgr.snapshot()["rooms"]}["buero_fia"]
    assert room["status"] == "foreign" and "Fremdwärme" in room["note"]
    mgr.set_foreign("buero_fia", False)
    assert {r["slug"]: r for r in mgr.snapshot()["rooms"]}["buero_fia"]["status"] == "measuring"


async def test_evaluate_uses_mean_of_last_hour(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    mgr.set_soll("badezimmer", 23.0)
    set_ist(hass, "badezimmer", 23.1)
    await run(mgr, hass, t0, 60, freezer=freezer)
    set_ist(hass, "badezimmer", 23.4)                    # kurzer Ausreißer nach dem Duschen
    mgr.evaluate_room("badezimmer")
    assert mgr.target(11) == 0 and "Mittel 60 min" in logs(mgr, "Messphase")[-1]["text"]


async def test_update_from_030_keeps_everything(hass: HomeAssistant, cfgdir, hass_storage):
    """Speicher wie am 07.12.2026 unter 0.3.0: nichts geht beim Update verloren."""
    pos = {1: 360.0, 2: 270.0, 3: 337.5, 4: 270.0, 5: 90.0, 6: 315.0, 7: 360.0, 8: 360.0, 9: 337.5, 10: 337.5,
           11: 292.5, 12: 270.0, 13: 247.5, 14: 270.0, 15: 540.0, 16: 337.5}
    soll = {"wohnzimmer": 23.0, "diele_wohnzimmer": 23.0, "kueche": 21.0, "schlafzimmer": 19.0, "badezimmer": 23.0,
            "buero_fia": 19.0, "thea": 20.0, "diele_og": 19.0, "wohnzimmer_elw": 22.0, "bad_elw": 22.0}
    old_log = [{"t": "2026-12-06T18:58:00+00:00", "typ": "Ventil", "raum": "Diele Wohnzimmer", "text": "V1 alt"}]
    hass_storage[f"{DOMAIN}_v2"] = {
        "version": 1, "minor_version": 1, "key": f"{DOMAIN}_v2",
        "data": {
            "version": "0.3.0", "target_init": True,
            "settings": {"travel_deg": 630.0, "q_open": 2.3, "tolerance": 0.3, "phase_hours": 24.0,
                         "phase_heating_hours": 12.0, "excluded": []},
            "valves": {str(v): p for v, p in pos.items()}, "target": {str(v): p for v, p in pos.items()},
            "close_at": {str(v): (315.0 if v == 6 else None) for v in VALVES},
            "offs": {str(v): 0.1 for v in VALVES}, "amb": 19.6, "changed": {}, "chk": {}, "fstate": {},
            "soll": soll, "phases": {"kueche": {"start": "2026-12-07T03:43:00+00:00", "n": 5, "ist": 104.0}},
            "checks": [], "log": old_log, "room_status": {"diele_wohnzimmer": "limit", "kueche": "measuring"},
        },
    }
    _, mgr = await setup(hass)
    assert {v: mgr.pos(v) for v in VALVES} == pos and {v: mgr.target(v) for v in VALVES} == pos
    assert mgr.data["soll"] == soll and mgr.data["amb"] == 19.6 and mgr.data["offs"]["3"] == 0.1
    assert mgr.close_at(6) == 315 and mgr.excluded() == set() and mgr.settings["foreign"] == []
    assert mgr.data["phases"]["kueche"]["n"] == 5 and mgr.data["log"][0]["text"] == "V1 alt"
    assert mgr.data["version"] == VERSION and f"Version {VERSION}" in logs(mgr, "System")[0]["text"]
    assert all(mgr.at_targets(r["slug"]) for r in ROOMS)             # keine neue Drehaufforderung
    snap = mgr.snapshot()
    assert {r["slug"]: r["status"] for r in snap["rooms"]}["diele_wohnzimmer"] == "limit"
    assert all(v["move"] == 0 for v in snap["valves"])


# ------------------------------------------------------------------ 0.3.2

async def test_half_notch(hass: HomeAssistant, cfgdir):
    """V6 am 07.12.2026: 292,5° ist offen, 315° zu, gehalten wird dazwischen."""
    _, mgr = await setup(hass)
    mgr.set_valve(6, 304.0)
    assert mgr.pos(6) == 303.75 and mgr.target(6) == 303.75 and mgr.at_targets("buero_fia")
    v6 = {x["id"]: x for x in mgr.snapshot()["valves"]}[6]
    assert v6["pos_txt"] == "0 U + 303,75°" and v6["move"] == 0 and v6["dir"] == "zu"
    await hass.async_block_till_done()
    ventil = next(r for r in rows(cfgdir)[1] if r["typ"] == "Ventil")
    assert ventil["nachher"] == "303,75" and ventil["V6_grad"] == "303,75" and ventil["V6_richtung"] == "zu"
    mgr.set_valve(6, 292.5)
    assert {x["id"]: x for x in mgr.snapshot()["valves"]}[6]["dir"] == "auf"


async def test_never_close_completely(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    assert mgr.settings["keep_flow"] is True
    for slug in ("kueche", "badezimmer", "thea"):
        mgr.set_soll(slug, 21.0)
    mgr.set_valve(7, 337.5)                              # eine Raste vor zu (Annahme 1 U + 0°)
    set_ist(hass, "thea", 22.5)
    mgr.evaluate_room("thea")
    assert mgr.target(7) == 348.75                       # halbe Raste statt zu
    assert "V7: 0 U + 337,5° → 0 U + 348,75°" in logs(mgr, "Empfehlung")[-1]["text"]
    mgr.apply_room("thea")
    mgr.evaluate_room("thea")
    room = {r["slug"]: r for r in mgr.snapshot()["rooms"]}["thea"]
    assert room["status"] == "limit" and "ganz schließen" in room["note"] and mgr.target(7) == 348.75
    mgr.set_settings({"keep_flow": False})
    mgr.evaluate_room("thea")
    assert mgr.target(7) == 360 and "→ 1 U + 0° (zu)" in logs(mgr, "Empfehlung")[-1]["text"]


async def test_pause_room(hass: HomeAssistant, cfgdir, hass_ws_client, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    mgr.set_soll("thea", 21.0)
    mgr.set_soll("kueche", 21.0)
    t = await run(mgr, hass, t0, 30, freezer=freezer)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/set_pause", "room": "thea", "paused": True, "why": "Fenster gekippt"})
    snap = (await ws.receive_json())["result"]
    room = {r["slug"]: r for r in snap["rooms"]}["thea"]
    assert room["status"] == "paused" and room["paused"]["why"] == "Fenster gekippt"
    with pytest.raises(ValueError, match="pausiert"):
        mgr.evaluate_room("thea")
    set_ist(hass, "thea", 19.0)                          # fällt stark: kein Lüften-Eintrag, keine Bewertung
    t = await run(mgr, hass, t, 26 * 60, freezer=freezer)
    assert not logs(mgr, "Lüften") and not [e for e in mgr.data["log"] if e["raum"] == "Thea" and e["typ"] in ("Empfehlung", "Grenze")]
    assert "thea" not in mgr.data["phases"] and mgr.data["phases"]["kueche"]["n"] > 0
    head, data = rows(cfgdir)
    assert data[-1]["thea_pause"] == "Fenster gekippt" and data[-1]["thea_status"] == "paused"
    mgr.set_pause("thea", False)
    assert {r["slug"]: r for r in mgr.snapshot()["rooms"]}["thea"]["status"] == "measuring"
    assert "Pause beendet" in logs(mgr, "Pause")[-1]["text"]


async def test_slow_circuit_is_not_learned_as_closed(hass: HomeAssistant, cfgdir, freezer):
    """V7 am 07.12.2026: nach 40 min 21,1 °C und steigend. Das ist nicht zu."""
    _, mgr = await setup(hass)
    t = dt_util.utcnow()
    freezer.move_to(t)
    mgr.set_valve(7, 360.0)
    hass.states.async_set(VALVES[7]["rl"], "19.6")
    t = await run(mgr, hass, t, 120, freezer=freezer)
    mgr.set_valve(7, 337.5)
    for step in range(48):                               # 4 h: Rücklauf steigt langsam von 19,6 auf 23
        hass.states.async_set(VALVES[7]["rl"], str(round(19.6 + min(3.4, 0.25 * step), 2)))
        t = await run(mgr, hass, t, 5, freezer=freezer)
    assert not logs(mgr, "Schließpunkt") and mgr.data["close_at"]["7"] is None
    assert {x["id"]: x for x in mgr.snapshot()["valves"]}[7]["state"] == "gedrosselt"


async def test_closed_is_learned_once_the_return_is_steady(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t = dt_util.utcnow()
    freezer.move_to(t)
    t = await run(mgr, hass, t, 60, freezer=freezer)
    mgr.set_valve(7, 337.5)
    for temp in (23.5, 22.0, 21.0, 20.4, 20.1, 20.0):    # fällt in 30 min aus, dann ruhig
        hass.states.async_set(VALVES[7]["rl"], str(temp))
        t = await run(mgr, hass, t, 5, freezer=freezer)
    assert not logs(mgr, "Schließpunkt")                 # noch in Bewegung
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.close_at(7) == 337.5 and "seit 30 min ruhig" in logs(mgr, "Schließpunkt")[0]["text"]


async def test_effect_is_evaluated_after_a_defrost(hass: HomeAssistant, cfgdir, freezer):
    """08.12.2026: Abtauung um 16:17 fiel ins Fenster, alle vier Schritte waren 'nicht auswertbar'."""
    _, mgr = await setup(hass)
    t = dt_util.utcnow()
    freezer.move_to(t)
    t = await run(mgr, hass, t, 60, freezer=freezer)
    mgr.set_valve(7, 337.5)
    hass.states.async_set(VALVES[7]["rl"], "21.0")
    t = await run(mgr, hass, t, 15, freezer=freezer)
    hass.states.async_set(DEFAULT_VL, "27.0")            # Abtauung 15 bis 40 min nach dem Drehen
    t = await run(mgr, hass, t, 25, freezer=freezer)
    assert not logs(mgr, "Wirkung")                      # wartet, statt aufzugeben
    hass.states.async_set(DEFAULT_VL, "35.0")
    t = await run(mgr, hass, t, 20, freezer=freezer)
    assert not logs(mgr, "Wirkung")                      # 15 min Nachschwingen zählen auch noch nicht
    await run(mgr, hass, t, 15, freezer=freezer)
    text = logs(mgr, "Wirkung")[0]["text"]
    assert "Rücklauf 25,0 → 21,0 °C (-4,0 K) nach 20–65 min" in text


async def test_opening_dip_is_explained(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t = dt_util.utcnow()
    freezer.move_to(t)
    mgr.set_valve(3, 337.5)
    hass.states.async_set(VALVES[3]["rl"], "23.6")
    t = await run(mgr, hass, t, 90, freezer=freezer)
    mgr.set_valve(3, 315.0)
    hass.states.async_set(VALVES[3]["rl"], "22.4")       # nach dem Öffnen erst kälter (08.12. 15:45)
    await run(mgr, hass, t, 45, freezer=freezer)
    assert "kein Drosseln" in logs(mgr, "Wirkung")[-1]["text"] and not logs(mgr, "Auffällig")


async def test_phase_judges_recent_hours_not_the_day(hass: HomeAssistant, cfgdir, freezer):
    """Thea am 07.12.2026: 24-h-Mittel 21,0 °C, zuletzt aber 20,3 °C. Das passt."""
    _, mgr = await setup(hass)
    t = dt_util.utcnow()
    freezer.move_to(t)
    for slug in ("kueche", "badezimmer", "thea"):
        mgr.set_soll(slug, 20.0)
        set_ist(hass, slug, 20.0)
    set_ist(hass, "thea", 21.8)
    t = await run(mgr, hass, t, 12 * 60, freezer=freezer)
    set_ist(hass, "thea", 20.3)
    await run(mgr, hass, t, 12 * 60 + 10, freezer=freezer)
    assert not [e for e in logs(mgr, "Empfehlung") if e["raum"] == "Thea"]
    assert mgr.target(7) == 0
    assert {r["slug"]: r for r in mgr.snapshot()["rooms"]}["thea"]["status"] == "ok"


async def test_room_still_moving_towards_target_is_not_chased(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t = dt_util.utcnow()
    freezer.move_to(t)
    for slug in ("kueche", "badezimmer", "thea"):
        mgr.set_soll(slug, 20.0)
        set_ist(hass, slug, 20.0)
    for hour in range(25):                               # kühlt 0,1 K/h ab, ist am Ende noch 0,6 K zu warm
        set_ist(hass, "thea", round(23.0 - 0.1 * hour, 1))
        t = await run(mgr, hass, t, 60, freezer=freezer)
    assert "Bewertung verschoben" in logs(mgr, "Messphase")[-1]["text"] and mgr.target(7) == 0
    assert not [e for e in logs(mgr, "Empfehlung") if e["raum"] == "Thea"]
    for _ in range(8):                                   # bleibt dann stehen: jetzt wird gehandelt
        t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.target(7) == 315 and [e for e in logs(mgr, "Empfehlung") if e["raum"] == "Thea"]


async def test_heating_curve_hint(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t = dt_util.utcnow()
    freezer.move_to(t)
    for slug in ("kueche", "badezimmer", "thea"):
        mgr.set_soll(slug, 21.0)
    t = await run(mgr, hass, t, 20, freezer=freezer)
    assert mgr.snapshot()["curve_hint"] == [] and not logs(mgr, "Heizkurve")
    set_ist(hass, "kueche", 20.3)                        # fällt schnell: gilt erst 45 min lang als Lüften
    t = await run(mgr, hass, t, 400, freezer=freezer)
    assert not logs(mgr, "Heizkurve")                    # ein Raum allein ist kein Hinweis
    set_ist(hass, "badezimmer", 20.5)
    t = await run(mgr, hass, t, 400, freezer=freezer)
    hint = mgr.snapshot()["curve_hint"]
    assert {h["slug"] for h in hint} == {"kueche", "badezimmer"} and hint[0]["diff"] < 0
    assert "Küche -0,7 K" in logs(mgr, "Heizkurve")[0]["text"]
    mgr.set_valve(13, 337.5)                             # gedrosselt: dann ist es das Ventil, nicht die Kurve
    t = await run(mgr, hass, t, 60, freezer=freezer)
    hints = [e for e in logs(mgr, "Heizkurve") if not e["text"].startswith("Bewertung am Leitraum")]
    assert len(hints) == 1                               # Hinweis flattert nicht, er bleibt erst einmal stehen
    await run(mgr, hass, t, 70, freezer=freezer)
    assert mgr.snapshot()["curve_hint"] == [] and "erledigt" in logs(mgr, "Heizkurve")[-1]["text"]


async def test_export_has_heat_pump_and_internal_columns(hass: HomeAssistant, cfgdir, hass_ws_client):
    hass.states.async_set("sensor.wh_warmepumpe_evoblock_warmeleistung", "5313.0")
    hass.states.async_set("sensor.heizung_gesamtleistung", "1700.19")
    hass.states.async_set("sensor.wh_warmepumpe_evoblock_rucklauftemperatur", "29.5")
    hass.states.async_set("sensor.hmip_wandthermostat_kuche_humidity", "48")
    hass.states.async_set("sensor.pv_leistung", "812.4")
    _, mgr = await setup(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/set_settings", "settings": {"pv_entity": "sensor.pv_leistung"}})
    assert (await ws.receive_json())["result"]["settings"]["pv_entity"] == "sensor.pv_leistung"
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/set_settings", "settings": {"pv_entity": "kein sensor"}})
    assert not (await ws.receive_json())["success"]
    mgr.set_soll("kueche", 21.0)
    await run(mgr, hass, dt_util.utcnow(), 10)
    head, data = rows(cfgdir)
    for name, _, _ in EXTRA_SENSORS:
        assert name in head
    mess = [r for r in data if r["typ"] == "Messung"][-1]
    assert mess["wp_waermeleistung"] == "5313" and mess["heizung_strom"] == "1700" and mess["wp_ruecklauf"] == "29,5"
    assert mess["wp_spreizung"] == "" and mess["pv"] == "812" and mess["app_heizbetrieb"] == "1"
    assert mess["kueche_feuchte"] == "48" and mess["kueche_status"] == "measuring" and mess["kueche_mittel"] == "21,00"
    assert mess["V6_schliesspunkt"] == "315,0" and mess["V7_schliesspunkt"] == ""
    assert all(len(r) == len(head) for r in data)


async def test_old_protocol_file_gets_the_new_header(hass: HomeAssistant, cfgdir):
    """Die Datei von 0.3.1 hat weniger Spalten. Alte Zeilen bleiben, die Kopfzeile wächst."""
    from custom_components.fbh_smart_balance import manager as mod

    folder = cfgdir / "fbh_smart_balance"
    folder.mkdir()
    old_head = ["zeit", "typ", "raum", "ventil", "text", "vorher", "nachher", "empfohlen", "aussen", "vorlauf", "betrieb"]
    for r in ROOMS:
        old_head += [f"{r['slug']}_ist", f"{r['slug']}_soll"]
    for v in VALVES:
        old_head += [f"V{v}_ruecklauf", f"V{v}_spreizung", f"V{v}_grad", f"V{v}_ziel"]
    old_row = ["2026-12-08 19:07:52", "Messung", "", "", "", "", "", "", "3,0", "35,8", "heatpump_operationmode_heating"]
    old_row += ["21,0"] * (len(old_head) - len(old_row))
    (folder / "protokoll.csv").write_text(";".join(old_head) + "\n" + ";".join(old_row) + "\n", encoding="utf-8")
    mod._HEADER_OK.clear()
    _, mgr = await setup(hass)
    mgr.add_note("nach dem Update")
    await hass.async_block_till_done()
    lines = (folder / "protokoll.csv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split(";")
    assert head[: len(old_head)] == old_head and head[-1] == "wm_stunden" and "verdichter_laufzeit_heute" in head and "durchfluss_bestaetigt" in head and "heizstab" in head and "bad_elw_grund" in head and "weiche" in head and "V16_schritt" in head and "V16_mindest" in head and "V16_richtung" in head and "V16_lernstufe" in head and "wp_waermeleistung" in head
    assert lines[1] == ";".join(old_row)                               # alte Zeile unverändert
    assert all(len(ln.split(";")) == len(head) for ln in lines[2:])
    body = (await mgr.async_export(None)).decode("utf-8")
    assert "2026-12-08 19:07:52" in body and "nach dem Update" in body


async def test_update_from_031_drops_the_wrong_closing_point(hass: HomeAssistant, cfgdir, hass_storage):
    pos = {1: 360.0, 2: 270.0, 3: 315.0, 4: 270.0, 5: 90.0, 6: 292.5, 7: 315.0, 8: 337.5, 9: 337.5, 10: 337.5,
           11: 292.5, 12: 270.0, 13: 180.0, 14: 270.0, 15: 540.0, 16: 337.5}
    close = {str(v): None for v in VALVES} | {"6": 315.0, "7": 337.5, "8": 337.5, "9": 337.5, "10": 337.5}
    soll = {r["slug"]: 21.0 for r in ROOMS}
    hass_storage[f"{DOMAIN}_v2"] = {
        "version": 1, "minor_version": 1, "key": f"{DOMAIN}_v2",
        "data": {
            "version": "0.3.1", "target_init": True,
            "settings": {"travel_deg": 630.0, "q_open": 2.3, "tolerance": 0.3, "phase_hours": 24.0,
                         "phase_heating_hours": 12.0, "excluded": [], "foreign": ["schlafzimmer", "diele_og"]},
            "valves": {str(v): p for v, p in pos.items()}, "target": {str(v): p for v, p in pos.items()},
            "close_at": close, "offs": {str(v): 0.1 for v in VALVES}, "amb": 19.4, "changed": {}, "chk": {},
            "fstate": {}, "soll": soll, "phases": {"kueche": {"start": "2026-12-08T10:00:00+00:00", "n": 40, "ist": 824.0}},
            "checks": [], "log": [], "room_status": {"schlafzimmer": "foreign"}, "room_note": {}, "air": {},
        },
    }
    _, mgr = await setup(hass)
    assert {v: mgr.pos(v) for v in VALVES} == pos and {v: mgr.target(v) for v in VALVES} == pos
    assert mgr.data["close_at"]["7"] is None and mgr.close_at(7) == 360          # falscher Schließpunkt ist weg
    assert mgr.close_at(6) == 315 and mgr.close_at(9) == 337.5 and mgr.close_at(8) == 337.5
    assert mgr.data["soll"] == soll and mgr.settings["foreign"] == ["schlafzimmer", "diele_og"]
    assert mgr.settings["keep_flow"] is True and mgr.settings["pv_entity"] == "sensor.gesamt_pv_erzeugniss"
    assert mgr.data["phases"]["kueche"]["n"] == 40                               # laufende Messphase bleibt
    assert all(v["move"] == 0 for v in mgr.snapshot()["valves"])
    assert f"Version {VERSION}" in logs(mgr, "System")[0]["text"]
    await run(mgr, hass, dt_util.utcnow(), 15)                                   # alte Phase ohne Stundenwerte rechnet weiter
    assert mgr.data["phases"]["kueche"]["n"] == 43


# ---------------------------------------------------------------- 0.4.0: Ventile mit KNX-Stellantrieb

REG7 = "number.v7_thea_stellgrosse"
REG13 = "number.v13_kuche_stellgrosse"


def knx_backend(hass, values):
    """Stand-in for the KNX number entities: set_value ends up as the state, like the actuator's status."""
    calls = []

    async def set_value(call):
        calls.append((call.data["entity_id"], call.data["value"]))
        hass.states.async_set(call.data["entity_id"], str(call.data["value"]))

    hass.services.async_register("number", "set_value", set_value)
    for entity, value in values.items():
        hass.states.async_set(entity, str(value))
    return calls


async def attach(mgr, hass, v, entity, value):
    """Put a valve on an actuator and bring it to a known percent (the start value is tested separately)."""
    mgr.set_knx(v, entity)
    await hass.async_block_till_done()
    hass.states.async_set(entity, str(value))
    mgr.data["knx_last"][str(v)] = float(value)
    mgr.data["knx_set"][str(v)] = float(value)


async def test_knx_valve_is_set_in_percent(hass: HomeAssistant, cfgdir, hass_ws_client):
    _, mgr = await setup(hass)
    calls = knx_backend(hass, {REG7: 50.2})
    mgr.set_soll("thea", 20.0)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/set_knx", "valve": 7, "entity": "sensor.falsch"})
    assert not (await ws.receive_json())["success"]
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/set_knx", "valve": 7, "entity": REG7})
    snap = (await ws.receive_json())["result"]
    v7 = next(v for v in snap["valves"] if v["id"] == 7)
    await hass.async_block_till_done()
    assert calls == [(REG7, 35.0)]                                     # Startwert: ohne Messung, Reserve 2,0 = viel
    assert "Startwert 35 %" in logs(mgr, "Einstellung")[-1]["text"] and "Reserve laut Heizlast viel" in logs(mgr, "Einstellung")[-1]["text"]
    v7 = next(v for v in mgr.snapshot()["valves"] if v["id"] == 7)
    assert v7["knx"] == REG7 and v7["pct"] == 35.0 and v7["target"] is None and v7["move"] is None
    assert v7["min_pct"] == 21 and not v7["min_own"]                  # 15 + 10 × 1,55 / 2,68
    assert next(r for r in snap["rooms"] if r["slug"] == "thea")["status"] == "knx"
    assert next(r for r in snap["rooms"] if r["slug"] == "kueche")["status"] != "knx"
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/set_knx", "valve": 13, "entity": REG7})   # schon vergeben
    assert not (await ws.receive_json())["success"]
    await ws.send_json({"id": 4, "type": f"{DOMAIN}/set_pct", "valve": 7, "pct": 30})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    assert calls[-1] == (REG7, 30.0) and mgr.pct(7) == 30
    assert "35 → 30 %" in logs(mgr, "Stellwert")[-1]["text"]
    await ws.send_json({"id": 5, "type": f"{DOMAIN}/set_pct", "valve": 6, "pct": 30})          # Handventil
    assert not (await ws.receive_json())["success"]
    await run(mgr, hass, dt_util.utcnow(), 10)
    assert mgr.data["room_status"]["thea"] == "knx" and "thea" not in mgr.data["phases"]
    head, data = rows(cfgdir)
    mess = [r for r in data if r["typ"] == "Messung"][-1]
    assert mess["V7_modus"] == "knx" and mess["V7_stellwert"] == "30" and mess["V6_modus"] == "hand"
    assert mess["V6_stellwert"] == "" and mess["V7_lernstufe"] == ""
    assert all(len(r) == len(head) for r in data)
    mgr.set_knx(7, "")                                                                         # wieder von Hand
    assert not mgr.is_knx(7) and mgr.target(7) == mgr.pos(7)
    assert mgr.snapshot()["rooms"][6]["status"] != "knx"


async def test_learning_run_steps_when_the_return_is_steady(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    calls = knx_backend(hass, {REG7: 50.0})
    await attach(mgr, hass, 7, REG7, 50.0)
    rl_at = {100: 27.0, 70: 26.0, 50: 24.5, 30: 22.0}
    t = await run(mgr, hass, dt_util.utcnow(), 30, freezer=freezer)
    mgr.start_learning(7)
    await hass.async_block_till_done()
    assert calls[-1] == (REG7, 100.0) and mgr.snapshot()["valves"][6]["learn"]["pct"] == 100
    with pytest.raises(ValueError):
        mgr.set_pct(7, 40)                                   # während des Lernlaufs nicht von Hand
    seen = []
    for _ in range(60):
        st = mgr.data["learn"].get("7")
        if st is None:
            break
        pct = st["steps"][st["i"]]
        if not seen or seen[-1] != pct:
            seen.append(pct)
        hass.states.async_set(VALVES[7]["rl"], str(rl_at[pct]))
        t = await run(mgr, hass, t, 5, freezer=freezer)
    assert seen == [100, 70, 50, 30] and "7" not in mgr.data["learn"]
    curve = mgr.data["curve"]["7"]
    assert curve["done"] and [(r["pct"], r["rl"]) for r in curve["steps"]] == [(100, 27.0), (70, 26.0), (50, 24.5), (30, 22.0)]
    assert all(r["steady"] and 60 <= r["min"] <= 70 for r in curve["steps"])        # 60 min Minimum, dann ruhig
    assert curve["steps"][0]["sp"] == 8.0
    assert calls[-1] == (REG7, 50.0) and mgr.pct(7) == 50                           # zurück auf den Wert davor
    text = logs(mgr, "Lernlauf")[-1]["text"]
    assert "100 % → 27,0 °C" in text and "30 % → 22,0 °C" in text and "Zurück auf 50 %" in text
    assert not logs(mgr, "Stellwert")                                               # eigene Stufen sind kein Fremdeingriff
    assert not logs(mgr, "Auffällig") and not logs(mgr, "Schließpunkt")
    kl = logs(mgr, "Kennlinie")[-1]["text"]                   # Raum 21 °C, Rücklauf bei 30 % nur 1 K darüber
    assert "keine Kennlinie aus dem Lernlauf" in kl and "Raumreaktion" in kl
    _, data = rows(cfgdir)
    assert {r["V7_lernstufe"] for r in data if r["typ"] == "Messung"} >= {"100", "70", "50", "30", ""}


async def test_learning_waits_for_a_moving_return_and_ignores_hot_water(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    knx_backend(hass, {REG13: 100.0})
    await attach(mgr, hass, 13, REG13, 100.0)
    mgr.set_settings({"learn_steps": "100, 50", "learn_min": 40, "learn_max": 60})
    assert mgr.settings["learn_steps"] == [100, 50]
    t = await run(mgr, hass, dt_util.utcnow(), 30, freezer=freezer)
    mgr.start_learning(13)
    rl = 25.0
    for _ in range(9):                                       # 45 min: Rücklauf fällt weiter, also nicht ruhig
        rl -= 0.3
        hass.states.async_set(VALVES[13]["rl"], str(rl))
        t = await run(mgr, hass, t, 5, freezer=freezer)
    assert mgr.data["learn"]["13"]["i"] == 0
    hass.states.async_set(DEFAULT_HEATING, "heatpump_operationmode_hotwater")
    calm = mgr.data["learn"]["13"]["calm"]
    t = await run(mgr, hass, t, 30, freezer=freezer)         # Warmwasser zählt nicht zur Stufenzeit
    assert mgr.data["learn"]["13"]["calm"] == calm and mgr.data["learn"]["13"]["i"] == 0
    hass.states.async_set(DEFAULT_HEATING, HEAT)
    for _ in range(8):
        rl -= 0.3
        hass.states.async_set(VALVES[13]["rl"], str(rl))
        t = await run(mgr, hass, t, 5, freezer=freezer)
    st = mgr.data["learn"]["13"]
    assert st["i"] == 1 and st["res"][0]["steady"] is False  # nach 60 min Heizbetrieb trotzdem weiter
    assert "Noch nicht ruhig" in logs(mgr, "Lernlauf")[-1]["text"]
    mgr.stop_learning(13)
    await hass.async_block_till_done()
    assert mgr.pct(13) == 100 and mgr.data["curve"]["13"]["done"] is False and len(mgr.data["curve"]["13"]["steps"]) == 1
    assert "gestoppt bei 50 %" in logs(mgr, "Lernlauf")[-1]["text"]


async def test_learning_restores_the_step_and_logs_outside_changes(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    calls = knx_backend(hass, {REG7: 40.0})
    await attach(mgr, hass, 7, REG7, 40.0)
    t = await run(mgr, hass, dt_util.utcnow(), 10, freezer=freezer)
    hass.states.async_set(REG7, "60.0")                      # Schieberegler in Home Assistant
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert "40 → 60 % (außerhalb der App gestellt)" in logs(mgr, "Stellwert")[-1]["text"]
    mgr.start_learning(7)
    t = await run(mgr, hass, t, 10, freezer=freezer)
    hass.states.async_set(REG7, "20.0")                      # jemand verstellt während des Lernlaufs
    n = len(calls)
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert calls[n:] == [(REG7, 100.0)] and mgr.pct(7) == 100
    hass.states.async_set(REG7, "unavailable")
    with pytest.raises(ValueError):
        mgr.start_learning(13)                               # kein Stellantrieb
    mgr.stop_learning(7)
    await hass.async_block_till_done()
    assert calls[-1] == (REG7, 60.0)


async def test_update_from_032_keeps_everything(hass: HomeAssistant, cfgdir, hass_storage):
    pos = {v: 270.0 for v in VALVES} | {7: 315.0, 13: 180.0, 15: 540.0}
    hass_storage[f"{DOMAIN}_v2"] = {
        "version": 1, "minor_version": 1, "key": f"{DOMAIN}_v2",
        "data": {
            "version": "0.3.2", "target_init": True,
            "settings": {"travel_deg": 630.0, "q_open": 2.3, "tolerance": 0.3, "phase_hours": 24.0,
                         "phase_heating_hours": 12.0, "excluded": [], "foreign": ["diele_og"], "keep_flow": True,
                         "pv_entity": ""},
            "valves": {str(v): p for v, p in pos.items()}, "target": {str(v): p for v, p in pos.items()},
            "close_at": {str(v): None for v in VALVES} | {"6": 315.0}, "offs": {str(v): 0.1 for v in VALVES},
            "amb": 19.4, "changed": {}, "chk": {}, "fstate": {}, "soll": {r["slug"]: 21.0 for r in ROOMS},
            "phases": {}, "checks": [], "log": [], "room_status": {}, "room_note": {}, "air": {}, "paused": {},
            "dir": {"7": "zu"}, "curve_hint": 0,
        },
    }
    _, mgr = await setup(hass)
    assert {v: mgr.pos(v) for v in VALVES} == pos and {v: mgr.target(v) for v in VALVES} == pos
    assert mgr.settings["knx"] == {} and mgr.settings["learn_steps"] == [100, 70, 50, 30]
    assert mgr.settings["learn_min"] == 60 and mgr.settings["learn_max"] == 120     # 40 → 60 beim Update
    assert mgr.settings["pv_entity"] == "sensor.gesamt_pv_erzeugniss" and mgr.settings["min_pct"] == {}
    assert mgr.data["dir"] == {"7": "zu"} and mgr.close_at(6) == 315
    assert f"Version {VERSION}" in logs(mgr, "System")[0]["text"]
    snap = mgr.snapshot()
    assert all(v["knx"] is None and v["learn"] is None for v in snap["valves"])


# ---------------------------------------------------------------- 0.4.1: Automatik

def room_sim(t_now, pct_hist, tau_steps, vl=35.0, out=5.0, a=0.06, b=0.03):
    """One 5-min step of a slab room: a·u·(VL−T) − b·(T−out) per hour, u acts after a dead time."""
    from custom_components.fbh_smart_balance.control import pct_to_u

    u = pct_to_u(pct_hist[-1 - tau_steps] if len(pct_hist) > tau_steps else pct_hist[0])
    return t_now + (a * u * (vl - t_now) - b * (t_now - out)) / 12


async def test_automatic_brings_a_room_to_target_and_holds_it(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    calls = knx_backend(hass, {REG7: 50.0})
    await attach(mgr, hass, 7, REG7, 50.0)
    mgr.set_soll("thea", 20.0)
    hass.states.async_set(DEFAULT_OUTDOOR, "5.0")
    with pytest.raises(ValueError):
        mgr.set_auto("kueche", True)                          # Küche hat noch Handventil
    mgr.set_auto("thea", True)
    assert mgr.snapshot()["rooms"][6]["status"] == "auto"
    t_room, pcts, t = 21.5, [50.0], dt_util.utcnow()
    temps = []
    for _ in range(int(72 * 12)):                             # 72 h
        pcts.append(mgr.pct(7))
        t_room = room_sim(t_room, pcts, tau_steps=12)
        set_ist(hass, "thea", round(t_room, 1))               # Fühler misst in 0,1-K-Stufen
        t += timedelta(minutes=5)
        freezer.move_to(t)
        await mgr.async_sample(t)
        await hass.async_block_till_done()
        temps.append(t_room)
    last = temps[-12 * 12:]
    # asymmetrisch (0.6.9): leicht ins Warme lehnend, breiteres Halteband, Mittel nah am Soll
    assert -0.1 < sum(last) / len(last) - 20.0 < 0.35 and max(last) - min(last) < 0.9
    assert all(p >= 21 for p in pcts[1:])                     # nie unter dem Mindest-Stellwert
    auto = logs(mgr, "Automatik")
    assert len(auto) >= 3 and len(auto) < 30 and any("Stellwert" in e["text"] for e in auto[-3:])
    assert mgr.data["models"].get("thea") is not None         # Modell aus den eigenen Stundenwerten
    assert len(mgr.data["hist"]) >= 70
    head, data = rows(cfgdir)
    mess = [r for r in data if r["typ"] == "Messung"][-1]
    assert mess["thea_automatik"] == "1" and mess["V7_mindest"] == "21" and mess["thea_durchfluss"] != ""
    assert all(len(r) == len(head) for r in data)
    assert any(c == (REG7, mgr.pct(7)) for c in calls[-5:])   # wird regelmäßig neu gesendet
    st = mgr.data["auto"]["thea"]
    assert 0.75 <= st["base"] < 1.0                           # Grundstellung folgt langsam, höchstens 0,1 je Tag
    assert sum("Grundstellung angepasst" in e["text"] for e in auto) >= 2


async def test_hand_change_pauses_the_automatic(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    knx_backend(hass, {REG7: 50.0})
    await attach(mgr, hass, 7, REG7, 50.0)
    mgr.set_soll("thea", 20.0)
    mgr.set_auto("thea", True)
    set_ist(hass, "thea", 22.0)
    t = await run(mgr, hass, dt_util.utcnow(), 30, freezer=freezer)
    assert mgr.pct(7) < 50                                    # zu warm: zu
    hass.states.async_set(REG7, "80.0")                       # Schieberegler in HA
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.pct(7) == 80 and "pausiert bis" in logs(mgr, "Stellwert")[-1]["text"]
    assert "pausiert" in mgr.data["auto"]["thea"]["why"]
    t = await run(mgr, hass, t, 4 * 60, freezer=freezer)
    assert mgr.pct(7) < 80                                    # nach 4 h regelt sie wieder
    mgr.set_auto("thea", False)
    p = mgr.pct(7)
    await run(mgr, hass, t, 3 * 60, freezer=freezer)
    assert mgr.pct(7) == p and logs(mgr, "Automatik")[-1]["text"].startswith("Automatik aus")


async def test_no_decision_without_heating_and_min_pct_override(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    knx_backend(hass, {REG13: 60.0})
    await attach(mgr, hass, 13, REG13, 60.0)
    mgr.set_soll("kueche", 21.0)
    mgr.set_auto("kueche", True)
    set_ist(hass, "kueche", 23.0)
    hass.states.async_set(DEFAULT_HEATING, "heatpump_operationmode_hotwater")
    t = await run(mgr, hass, dt_util.utcnow(), 60, freezer=freezer)
    assert mgr.pct(13) == 60 and "Kein Heizbetrieb" in mgr.data["auto"]["kueche"]["why"]
    hass.states.async_set(DEFAULT_HEATING, HEAT)
    mgr.set_min_pct(13, 40)
    assert mgr.min_pct(13) == 40
    t = await run(mgr, hass, t, 12 * 60, freezer=freezer)
    assert mgr.pct(13) == 40                                  # zu warm, aber nicht unter den eigenen Mindestwert
    mgr.set_min_pct(13, None)
    assert mgr.min_pct(13) == 30                              # Küche: Reserve laut Heizlast knapp (1,1)


async def test_reject_recommendation_and_status_after_turning(hass: HomeAssistant, cfgdir, hass_ws_client):
    _, mgr = await setup(hass)
    mgr.set_soll("diele_wohnzimmer", 21.0)
    assert mgr.snapshot()["rooms"][1]["status"] == "adjust"   # Startstellung aus dem Abgleich offen
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/reject", "room": "diele_wohnzimmer"})
    snap = (await ws.receive_json())["result"]
    assert next(r for r in snap["rooms"] if r["slug"] == "diele_wohnzimmer")["status"] == "measuring"
    assert mgr.target(1) == mgr.pos(1) and "Abgelehnt: V1" in logs(mgr, "Empfehlung")[-1]["text"]
    mgr.data["room_status"]["thea"] = "limit"
    mgr.set_soll("thea", 20.0)
    mgr.data["room_status"]["thea"] = "limit"
    mgr.set_valve(7, 337.5)
    assert mgr.data["room_status"]["thea"] == "measuring"


async def test_hourly_values_from_the_old_protocol(hass: HomeAssistant, cfgdir):
    """First start of 0.4.1: the model starts with the hours that are already in the protocol file."""
    import csv as _csv
    from custom_components.fbh_smart_balance import manager as mod

    folder = cfgdir / "fbh_smart_balance"
    folder.mkdir()
    head = mod.Manager._header(type("X", (), {})()) if False else None   # noqa: F841
    cols = ["zeit", "typ", "aussen", "vorlauf", "betrieb", "app_heizbetrieb", "pv", "thea_ist", "thea_lueften",
            "thea_pause", "V7_grad", "V7_zustand", "V7_modus", "V7_stellwert"]
    start = dt_util.as_local(dt_util.utcnow()).replace(minute=0, second=0, microsecond=0) - timedelta(hours=50)
    lines = []
    t_room = 20.0
    for k in range(50 * 12):
        when = start + timedelta(minutes=5 * k)
        knx = k >= 30 * 12
        pct = 30.0 if knx else None
        lines.append([when.strftime("%Y-%m-%d %H:%M:%S"), "Messung", "5,0", "35,0", HEAT, "1", "0",
                      f"{t_room:.1f}".replace(".", ","), "", "", "315,0", "0,10", "knx" if knx else "hand",
                      "" if pct is None else "30"])
        t_room += 0.002 if not knx else -0.001
    with open(folder / "protokoll.csv", "w", encoding="utf-8", newline="") as h:
        w = _csv.writer(h, delimiter=";")
        w.writerow(cols)
        w.writerows(lines)
        w.writerow([start.strftime("%Y-%m-%d %H:%M:%S"), "Notiz"] + [""] * (len(cols) - 2))
    mod._HEADER_OK.clear()
    _, mgr = await setup(hass)
    await hass.async_block_till_done()
    hist = mgr.data["hist"]
    assert 48 <= len(hist) <= 51
    early, late = hist[2], hist[-2]
    assert abs(early["u"]["thea"] - 0.9) < 1e-6 and abs(late["u"]["thea"] - (30 - 5) / 45) < 1e-3
    assert early["vl"] == 35.0 and early["heat"] == 1.0 and abs(early["T"]["thea"] - 20.0) < 0.2
    assert "Stundenwerte aus dem Protokoll" in logs(mgr, "System")[-1]["text"]


async def test_humidity_of_the_flat(hass: HomeAssistant, cfgdir):
    hass.states.async_set("sensor.hmip_wall_mounted_thermostat_basic_humidity_humidity_2", "50")
    hass.states.async_set("sensor.hmip_wandthermostat_katzenwohnzimmer_humidity", "65")
    _, mgr = await setup(hass)
    assert mgr.humidity("wohnzimmer_elw") == 50 and mgr.humidity("thea") == 65


# ---------------------------------------------------------------- 0.5.0: Grundstellung, Zone, Kennlinie, Sicherheit, Heizkurve


async def test_open_zone_is_judged_as_one(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    for slug in ("wohnzimmer", "diele_wohnzimmer"):
        mgr.set_soll(slug, 20.0)
        mgr.apply_room(slug)
    set_ist(hass, "wohnzimmer", 20.5)
    set_ist(hass, "diele_wohnzimmer", 19.5)                   # einzeln: einer zu warm, einer zu kalt
    t = await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    assert not logs(mgr, "Empfehlung")                        # im Mittel passt die Zone
    st = {r["slug"]: r for r in mgr.snapshot()["rooms"]}
    assert st["wohnzimmer"]["status"] == "ok" and st["diele_wohnzimmer"]["status"] == "ok"
    assert st["wohnzimmer"]["zone"] == "Wohnzimmer" and st["wohnzimmer"]["unit"] == "eg_offen"
    assert "Zone Wohnzimmer" in logs(mgr, "Messphase")[-1]["text"] and logs(mgr, "Messphase")[-1]["raum"] == "Wohnzimmer"
    set_ist(hass, "wohnzimmer", 21.0)
    set_ist(hass, "diele_wohnzimmer", 19.8)                   # Mittel 0,4 K zu warm
    await run(mgr, hass, t, 24 * 60 + 10)
    reco = logs(mgr, "Empfehlung")
    assert len(reco) == 1 and "Mittel der Zone" in reco[0]["text"] and mgr.target(14) == 315
    st = {r["slug"]: r["status"] for r in mgr.snapshot()["rooms"]}
    assert st["wohnzimmer"] == "adjust" and st["diele_wohnzimmer"] == "measuring"


async def test_base_position_and_trend_waiting(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    calls = knx_backend(hass, {REG7: 50.0})
    await attach(mgr, hass, 7, REG7, 50.0)
    mgr.set_soll("thea", 20.0)
    mgr.set_auto("thea", True)
    st = mgr.data["auto"]["thea"]
    assert st["base"] == 1.0 and "Grundstellung V7 50 %" in logs(mgr, "Automatik")[-1]["text"]
    set_ist(hass, "thea", 21.0)                               # zu warm, kein Modell: Trend-Modus
    t = await run(mgr, hass, dt_util.utcnow(), 30, freezer=freezer)
    first = mgr.pct(7)
    assert first < 50 and "Korrektur" in logs(mgr, "Automatik")[-1]["text"]
    t = await run(mgr, hass, t, 150, freezer=freezer)
    assert mgr.pct(7) == first                                # derselbe Richtung erst nach 180 min
    assert "frühestens nach 180 min" in st["why"]
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.pct(7) < first
    for _ in range(30):                                       # 30 h zu warm: Korrektur stößt an die Spanne
        t = await run(mgr, hass, t, 60, freezer=freezer)
    assert st["base"] < 1.0 and "Grundstellung angepasst" in " ".join(e["text"] for e in logs(mgr, "Automatik"))
    assert abs(st["base"] - 0.9) < 1e-6                       # höchstens 0,1 je Tag
    assert mgr.pct(7) >= mgr.min_pct(7)
    snap = next(r for r in mgr.snapshot()["rooms"] if r["slug"] == "thea")
    assert snap["auto"]["base_txt"].startswith("V7") and snap["reserve_class"] == "viel"
    v7 = next(v for v in mgr.snapshot()["valves"] if v["id"] == 7)
    assert v7["base_pct"] == 46 and v7["vcurve"]["active"]["src"] == "Annahme"
    assert calls


async def test_safety_limits_throttling(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    knx_backend(hass, {REG7: 50.0})
    await attach(mgr, hass, 7, REG7, 50.0)
    mgr.set_safety({"min_total": 95})
    mgr.set_pct(7, 20)
    await hass.async_block_till_done()
    assert 20 < mgr.pct(7) < 50 and "Gesamtdurchfluss" in logs(mgr, "Sicherheit")[-1]["text"]
    assert mgr.total_share() >= 0.95 - 1e-6
    mgr.set_safety({"min_total": 50, "flow_entity": "sensor.wp_volumenstrom", "flow_min": 600})
    with pytest.raises(ValueError):
        mgr.set_pct(7, 15)                                    # Volumenstrom unbekannt: nicht weiter drosseln
    hass.states.async_set("sensor.wp_volumenstrom", "900")
    mgr.set_pct(7, 15)
    await hass.async_block_till_done()
    assert mgr.pct(7) == 15
    mgr.set_pct(7, 80)                                        # öffnen geht immer
    await hass.async_block_till_done()
    assert mgr.pct(7) == 80
    with pytest.raises(ValueError):
        mgr.set_safety({"flow_entity": "kein sensor"})


async def test_curve_proposal_manual_accept_and_reset(hass: HomeAssistant, cfgdir):
    from custom_components.fbh_smart_balance.control import Curve

    _, mgr = await setup(hass)
    knx_backend(hass, {REG7: 50.0})
    await attach(mgr, hass, 7, REG7, 50.0)
    with pytest.raises(ValueError):
        mgr.set_curve(7, "accept")                            # noch kein Vorschlag
    mgr.data["vcurve"]["7"] = {"cand": Curve(0, 20, 0.3, "Lernlauf", 0.05).as_dict()}
    view = next(v for v in mgr.snapshot()["valves"] if v["id"] == 7)["vcurve"]
    assert view["cand_text"].startswith("Wirkung ab 0 %, voll ab 50 %")   # 0.6.14: "voll offen" nie unter 50 %
    mgr.set_curve(7, "accept")
    assert mgr.vcurve(7).p1 == 50 and mgr.vcurve(7).src == "Lernlauf" and "übernommen" in logs(mgr, "Kennlinie")[-1]["text"]
    mgr.set_curve(7, "reset")
    assert mgr.vcurve(7).p1 == 50 and "Annahme" in logs(mgr, "Kennlinie")[-1]["text"]
    await hass.async_block_till_done()
    head, data = rows(cfgdir)
    assert data[-1]["V7_kennlinie"] == "5/50/1,00" and all(len(r) == len(head) for r in data)


async def test_curve_learned_from_the_room(hass: HomeAssistant, cfgdir):
    """The room follows a curve that is full from 25 %: the daily check finds it and takes it over."""
    from custom_components.fbh_smart_balance.control import Curve

    _, mgr = await setup(hass)
    knx_backend(hass, {REG7: 50.0})
    await attach(mgr, hass, 7, REG7, 50.0)
    true = Curve(0, 25, 0.5)
    seq = [15, 50, 20, 80, 10, 30, 18, 60]
    rows_, t_room, us = [], 20.0, []
    for k in range(160):
        p = seq[(k // 5) % len(seq)]
        us.append(true.u(p))
        rows_.append({"t": 1000 + k, "heat": 1.0, "vl": 33.0, "out": 5.0 + (k % 7) * 0.5, "pv": 0.0,
                      "T": {"thea": round(t_room, 3)}, "u": {}, "p": {"7": float(p)}, "f": {}})
        lag = us[k - 1] if k >= 1 else us[0]
        t_room = t_room + 0.06 * lag * (33.0 - t_room) - 0.03 * (t_room - (5.0 + (k % 7) * 0.5))
    mgr.data["hist"] = rows_
    mgr._fit_models()
    await mgr._curve_job()
    c = mgr.vcurve(7)
    assert c.src == "Raumreaktion" and c.p1 == 50             # der Raum sagt "früh voll", tiefer als 50 % geht es nicht
    assert "Raumreaktion übernommen" in logs(mgr, "Kennlinie")[-1]["text"]


async def test_heating_curve_judged_by_the_leitraum(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    for slug in ("thea", "kueche", "buero_fia"):
        mgr.set_soll(slug, 20.0)
    rows_ = []
    for k in range(24):
        rows_.append({"t": 2000 + k, "heat": 1.0, "vl": 31.0, "out": 5.0, "pv": 0.0,
                      "T": {"thea": 20.0, "kueche": 20.1, "buero_fia": 20.0},
                      "u": {"thea": 0.5, "kueche": 0.6, "buero_fia": 0.4}})
    mgr.data["hist"] = rows_
    mgr._eval_curve(dt_util.utcnow())
    ev = mgr.snapshot()["curve_eval"]
    assert ev["verdict"] == "hoch" and ev["leit"] == "kueche" and ev["dvl"] >= 0.5
    assert "senken" in logs(mgr, "Heizkurve")[-1]["text"]
    n = len(logs(mgr, "Heizkurve"))
    mgr._eval_curve(dt_util.utcnow())
    assert len(logs(mgr, "Heizkurve")) == n                   # gleiche Bewertung: kein neuer Eintrag
    mgr.set_leitraum("thea")
    assert mgr.settings["leitraum"] == "thea"
    with pytest.raises(ValueError):
        mgr.set_leitraum("wohnzimmer")                        # Teil der Zone: die Zone heißt eg_offen
    mgr.set_leitraum("eg_offen")


async def test_update_from_041_keeps_the_automatic(hass: HomeAssistant, cfgdir, hass_storage):
    hass_storage[f"{DOMAIN}_v2"] = {
        "version": 1, "minor_version": 1, "key": f"{DOMAIN}_v2",
        "data": {
            "version": "0.4.1", "target_init": True,
            "settings": {"travel_deg": 630.0, "q_open": 2.3, "tolerance": 0.3, "phase_hours": 24.0,
                         "phase_heating_hours": 12.0, "excluded": [8, 12], "foreign": [], "keep_flow": True,
                         "pv_entity": "sensor.gesamt_pv_erzeugniss", "knx": {"7": REG7, "13": REG13}, "min_pct": {},
                         "learn_steps": [40, 35, 30, 25, 20, 15], "learn_min": 60, "learn_max": 120},
            "valves": {str(v): 0.0 for v in VALVES}, "target": {str(v): 0.0 for v in VALVES},
            "soll": {r["slug"]: None for r in ROOMS} | {"thea": 20.0, "kueche": 21.0},
            "auto": {"thea": {"on": True, "since": "2026-12-11T05:00:00+00:00"},
                     "kueche": {"on": True, "since": "2026-12-11T05:00:00+00:00"}},
            "knx_set": {"7": 21.0, "13": 30.0}, "knx_last": {"7": 21.0, "13": 30.0},
            "curve": {"7": {"t": "2026-12-11T05:00:00+00:00", "done": True, "steps": [
                {"pct": 40, "rl": 23.1, "sp": 7.9, "ist": 20.25}, {"pct": 35, "rl": 22.8, "sp": 8.4, "ist": 20.25},
                {"pct": 30, "rl": 22.7, "sp": 8.7, "ist": 20.25}, {"pct": 25, "rl": 22.7, "sp": 8.8, "ist": 20.25},
                {"pct": 20, "rl": 22.4, "sp": 9.3, "ist": 20.25}, {"pct": 15, "rl": 22.2, "sp": 9.7, "ist": 20.25}]}},
            "learn": {}, "hist": [], "models": {},
        },
    }
    knx_backend(hass, {REG7: 21.0, REG13: 30.0})
    _, mgr = await setup(hass)
    assert mgr.settings["safety"]["min_total"] == 50 and mgr.settings["leitraum"] == ""
    assert mgr.settings["learn_steps"] == [40, 35, 30, 25, 20, 15]
    text = logs(mgr, "System")[0]["text"]
    assert f"Version {VERSION}" in text
    assert mgr.auto_on("thea") and mgr.min_pct(13) == 30 and mgr.min_pct(7) == 21
    # 0.6.14: der Lernlauf der Nacht sah bis 15 % kaum eine Drosselung. Daraus wird kein Vorschlag mehr
    entry = mgr.data["vcurve"]["7"]
    assert not entry.get("cand") and "voll offen" in entry["why"] and "50 %" in entry["why"] and mgr.vcurve(7).src == "Annahme"
    await run(mgr, hass, dt_util.utcnow(), 20)
    st = mgr.data["auto"]["thea"]
    assert st["base"] is not None and len(st["acc"]) == 3     # Grundstellung aus dem jetzigen Stellwert


# ----------------------------------------------------------------------------- 0.6.0: alles mit Stellantrieb

from custom_components.fbh_smart_balance.const import KNX_DEFAULT, SHALLOW_MAX_H, WINDOWS  # noqa: E402


def storage_050(hass_storage, soll=22.0):
    """Stand vor dem Update: V7 und V13 mit Stellantrieb und Automatik, der Rest von Hand eingestellt."""
    hand = {str(v): 0.0 for v in VALVES} | {"1": 360.0, "6": 303.75, "8": 630.0, "12": 630.0}
    hass_storage[f"{DOMAIN}_v2"] = {
        "version": 1, "minor_version": 1, "key": f"{DOMAIN}_v2",
        "data": {
            "version": "0.5.0", "target_init": True,
            "settings": {"travel_deg": 630.0, "q_open": 2.3, "tolerance": 0.3, "phase_hours": 24.0,
                         "phase_heating_hours": 12.0, "excluded": [8, 12], "foreign": ["schlafzimmer"],
                         "keep_flow": True, "pv_entity": "sensor.gesamt_pv_erzeugniss",
                         "knx": {"7": REG7, "13": REG13}, "min_pct": {},
                         "learn_steps": [40, 35, 30, 25, 20, 15], "learn_min": 60, "learn_max": 120},
            "valves": hand, "target": dict(hand),
            "soll": {r["slug"]: soll for r in ROOMS} | {"buero_fia": 19.0},
            "auto": {"thea": {"on": True, "since": "2026-12-11T05:00:00+00:00", "base": 0.8, "u": 0.8,
                              "base_t": "2026-12-11T05:00:00+00:00", "acc": [0.0, 0]},
                     "kueche": {"on": True, "since": "2026-12-11T05:00:00+00:00", "base": 1.0, "u": 1.0,
                                "base_t": "2026-12-11T05:00:00+00:00", "acc": [0.0, 0]}},
            "knx_set": {"7": 41.0, "13": 50.0}, "knx_last": {"7": 41.0, "13": 50.0},
            "curve": {"7": {"t": "2026-12-11T05:00:00+00:00", "done": True, "steps": [
                {"pct": 40, "rl": 23.1, "sp": 7.9, "ist": 20.25}, {"pct": 35, "rl": 22.8, "sp": 8.4, "ist": 20.25},
                {"pct": 30, "rl": 22.7, "sp": 8.7, "ist": 20.25}, {"pct": 25, "rl": 22.7, "sp": 8.8, "ist": 20.25}]},
                      "13": {"t": "2026-12-11T05:00:00+00:00", "done": True, "steps": [{"pct": 100, "rl": 30.0}]}},
            "learn": {}, "hist": [{"t": 1, "heat": 1.0}], "models": {},
        },
    }


async def test_update_to_060_sets_everything_up(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    storage_050(hass_storage)
    calls = knx_backend(hass, {e: 100.0 for e in KNX_DEFAULT.values()} | {REG7: 41.0, REG13: 50.0})
    _, mgr = await setup(hass, preset=True)
    mgr.settings["auto_learn"] = False
    assert mgr.settings["knx"] == {str(v): e for v, e in KNX_DEFAULT.items()} and mgr.settings["excluded"] == []
    assert all(mgr.auto_on(r["slug"]) for r in ROOMS)
    assert mgr.data["auto"]["thea"]["base"] == 0.8                      # Erfahrung bleibt
    assert mgr.data["hist"] and mgr.settings["foreign"] == ["schlafzimmer"]
    assert mgr.vcurve(7).src == "Annahme"                               # 0.6.14: keine Kennlinie aus diesem Lernlauf
    assert sorted(mgr.data["boot"], key=int) == [str(v) for v in VALVES if v not in (7, 13)]
    t = dt_util.utcnow()
    freezer.move_to(t)
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert not mgr.data["boot"]
    sent = {e: p for e, p in calls}
    # Verteilung wie im Abgleich: ELW V4 (2,68 l/min) offen, V2 und V3 (0,66 / 0,64) deutlich weniger
    assert mgr.pct(4) == 50 and mgr.pct(2) < 25 and mgr.pct(3) < 25
    # von Hand zu (V1, V8, V12) startet am Mindestwert, von Hand gedrosselt (V6) bei der Hälfte
    assert mgr.pct(1) == mgr.min_pct(1) and mgr.pct(8) == mgr.min_pct(8) and mgr.pct(12) == mgr.min_pct(12)
    assert mgr.min_pct(6) <= mgr.pct(6) < 30
    assert mgr.pct(7) == 41 and REG7 not in sent or sent[REG7] == 41    # laufende Automatik bleibt, wo sie war
    assert not [e for e in logs(mgr, "Stellwert") if "außerhalb" in e["text"]]
    snap = mgr.snapshot()
    assert all(r["status"] == "auto" for r in snap["rooms"]) and all(v["knx"] for v in snap["valves"])
    head, data = rows(cfgdir)
    assert head[-1] == "wm_stunden" and "verdichter_laufzeit_heute" in head and "durchfluss_bestaetigt" in head and "heizstab" in head and "bad_elw_grund" in head and "weiche" in head and "V16_schritt" in head and data[-1]["wohnzimmer_elw_fenster"] in ("0", "")
    assert data[-1]["V4_anteil"] == "1,00" and data[-1]["V2_anteil"] == "0,29"


async def test_window_contact_pauses_the_elw(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    storage_050(hass_storage)
    knx_backend(hass, {e: 100.0 for e in KNX_DEFAULT.values()})
    door, roof = WINDOWS["wohnzimmer_elw"]
    hass.states.async_set(door, "off")
    hass.states.async_set(roof, "off")
    hass.states.async_set("binary_sensor.hmip_fenster_und_turkontakt_dachfenster_elw_tur_2", "on")   # Schlafbereich
    _, mgr = await setup(hass, preset=True)
    mgr.settings["auto_learn"] = False
    for r in ROOMS:
        set_ist(hass, r["slug"], 22.0)
    t = dt_util.utcnow()
    freezer.move_to(t)
    t = await run(mgr, hass, t, 30, freezer=freezer)
    assert not mgr.airing("wohnzimmer_elw") and not logs(mgr, "Lüften")       # Schlafbereich zählt nicht
    hass.states.async_set(roof, "on")
    set_ist(hass, "wohnzimmer_elw", 19.0)
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert mgr.airing("wohnzimmer_elw") and mgr.airing("bad_elw") and not mgr.airing("thea")
    assert mgr.data["air"]["wohnzimmer_elw"]["win"] and mgr.data["air"]["bad_elw"]["win"]
    assert any("Fenster offen bei 22,0 °C" in e["text"] for e in logs(mgr, "Lüften"))
    before = mgr.pct(4)
    t = await run(mgr, hass, t, 480, freezer=freezer)                          # 8 h offen: bleibt Lüften
    assert mgr.airing("wohnzimmer_elw") and mgr.pct(4) == before
    assert "Lüften" in mgr.data["auto"]["wohnzimmer_elw"]["why"]
    snap = {r["slug"]: r for r in mgr.snapshot()["rooms"]}
    assert snap["wohnzimmer_elw"]["window"] is True and snap["thea"]["window"] is None
    assert rows(cfgdir)[1][-1]["wohnzimmer_elw_fenster"] == "1"
    hass.states.async_set(roof, "off")
    t = await run(mgr, hass, t, 30, freezer=freezer)
    assert mgr.airing("wohnzimmer_elw")                                        # zu, aber noch kalt
    set_ist(hass, "wohnzimmer_elw", 21.9)
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert not mgr.airing("wohnzimmer_elw") and "vorbei" in logs(mgr, "Lüften")[-1]["text"]


async def test_learning_in_operation_with_probe_steps(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    storage_050(hass_storage)
    knx_backend(hass, {e: 100.0 for e in KNX_DEFAULT.values()} | {REG7: 41.0, REG13: 50.0})
    _, mgr = await setup(hass, preset=True)
    mgr.set_safety({"min_total": 0})
    for r in ROOMS:
        set_ist(hass, r["slug"], mgr.data["soll"][r["slug"]])
    t = dt_util.utcnow()
    freezer.move_to(t)
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert not mgr.data["learn"]                                              # keine Lernläufe von selbst
    assert set(mgr.data["probe"]) <= {"thea", "kueche"}                       # frisch gestellte Ventile warten 3 h
    for unit in list(mgr.data["probe"]):
        mgr._probe_end(unit)
    mgr.data["probe_t"].clear()
    t = await run(mgr, hass, t, 150, freezer=freezer)
    probes = mgr.data["probe"]
    assert 1 <= len(probes) <= 4
    unit, st = next(iter(probes.items()))
    key = next(iter(st["seq"]))
    home = st["home"][key]
    assert st["phase"] == 1 and mgr.pct(int(key)) == st["seq"][key][0] != home
    assert any("Tastschritt: " in e["text"] for e in logs(mgr, "Kennlinie"))
    t = await run(mgr, hass, t, 20, freezer=freezer)
    assert "Tastschritt" in mgr.data["auto"][unit]["why"]
    snap = {r["slug"]: r for r in mgr.snapshot()["rooms"]}
    assert snap[mgr.unit_rooms(unit)[0]]["wait"]["kind"] == "probe"
    t = await run(mgr, hass, t, 80, freezer=freezer)
    assert mgr.data["probe"][unit]["phase"] == 2 and mgr.pct(int(key)) == st["seq"][key][1]
    t = await run(mgr, hass, t, 95, freezer=freezer)
    assert unit not in mgr.data["probe"] and mgr.pct(int(key)) == home         # zurück auf den Wert von vorher
    assert len(mgr.passive_steps(int(key))) >= 2                              # Stufen aus dem Betrieb
    head, data = rows(cfgdir)
    assert data[-1][f"V{key}_messpunkte"].count(":") >= 6
    # weit weg vom Soll: der laufende Tastschritt bricht ab, ein neuer startet nicht
    other = next(iter(mgr.data["probe"]), None)
    if other is not None:
        for r in mgr.unit_rooms(other):
            set_ist(hass, r, mgr.data["soll"][r] + 1.0)
        t = await run(mgr, hass, t, 10, freezer=freezer)
        assert other not in mgr.data["probe"] and any("abgebrochen" in e["text"] for e in logs(mgr, "Kennlinie"))
    mgr.set_settings({"auto_learn": False})
    assert mgr.settings["auto_learn"] is False


def _mark_learned(mgr, v):
    """V bekommt eine fertige Betriebs-Kennlinie und genug Stützstellen → curve_done(v) True."""
    from custom_components.fbh_smart_balance.control import Curve
    mgr.data["vcurve"][str(v)] = {"active": Curve(5, 50, 1.0, "Betrieb", 0.05).as_dict()}
    mgr.data["passive"][str(v)] = {"20": [9, 9 * 25.0, 9 * 8.0, 9 * 21.0], "25": [9, 9 * 24.0, 9 * 9.0, 9 * 21.0],
                                   "30": [9, 9 * 23.0, 9 * 10.0, 9 * 21.0]}


async def test_065_learned_valve_not_probed(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    storage_050(hass_storage)
    knx_backend(hass, {e: 100.0 for e in KNX_DEFAULT.values()} | {REG7: 41.0, REG13: 50.0})
    _, mgr = await setup(hass, preset=True)
    mgr.set_safety({"min_total": 0})
    for r in ROOMS:
        set_ist(hass, r["slug"], mgr.data["soll"][r["slug"]])
    # Thea (V7) als fertig gelernt markieren, Küche (V13) nicht
    _mark_learned(mgr, 7)
    assert mgr.curve_done(7) is True and mgr.curve_done(13) is False
    t = dt_util.utcnow()
    freezer.move_to(t)
    for unit in list(mgr.data["probe"]):
        mgr._probe_end(unit)
    mgr.data["probe_t"].clear()
    t = await run(mgr, hass, t, 210, freezer=freezer)
    # das gelernte Ventil wird nie angetastet, ein nicht gelerntes darf
    assert "thea" not in mgr.data["probe"]
    assert not any("thea" in (e.get("slug") or "") and "Tastschritt: " in e["text"]
                   for e in logs(mgr, "Kennlinie"))


async def test_065_soll_jump_bumps_unit(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass, preset=True)
    mgr.set_soll("thea", 20.0)
    st = mgr.data["auto"]["thea"]
    st["last"] = dt_util.utcnow().isoformat()
    st["last_dir"] = 1
    st["chk"] = dt_util.utcnow().isoformat()
    mgr.data["probe"]["thea"] = {"t": dt_util.utcnow().isoformat(), "phase": 1, "seq": {}, "home": {}}
    mgr.set_soll("thea", 21.0)
    # Sollsprung überspringt Wartezeit und beendet einen laufenden Tastschritt
    assert st["last"] is None and st["last_dir"] is None and st["chk"] is None
    assert "thea" not in mgr.data["probe"]


async def test_update_from_060_repairs_base_and_keeps_it(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    storage_050(hass_storage)
    d = hass_storage[f"{DOMAIN}_v2"]["data"]
    d["version"], d["preset_060"] = "0.6.0", True
    d["settings"]["knx"] = {str(v): e for v, e in KNX_DEFAULT.items()}
    d["settings"]["excluded"], d["settings"]["auto_learn"] = [], False
    d["auto"]["thea"]["base"] = 1.0                       # in 0.6.0 aus- und eingeschaltet bei 100 %
    d["knx_set"] = {str(v): 30.0 for v in VALVES}
    knx_backend(hass, {e: 30.0 for e in KNX_DEFAULT.values()})
    _, mgr = await setup(hass, preset=True)
    assert mgr.data["auto"]["thea"]["base"] == 0.674 and mgr.settings["auto_learn"] is True
    assert any("Grundstellung zurückgesetzt: Thea" in e["text"] for e in logs(mgr, "System"))
    assert mgr.min_pct(9) == 5 and mgr.min_pct(7) > 15                        # fremdbeheizt darf fast zu
    mgr.set_auto("thea", False)
    mgr.set_auto("thea", True)
    assert mgr.data["auto"]["thea"]["base"] == 0.674                          # aus und an behält die Grundstellung
    # ein Lernlauf endet auf dem Wert der Automatik, nicht auf dem von vorher
    t = dt_util.utcnow()
    freezer.move_to(t)
    t = await run(mgr, hass, t, 10, freezer=freezer)
    mgr.data["auto"]["thea"]["u"] = 0.674
    mgr.start_learning(7)
    mgr.data["learn"]["7"]["prev"] = 100.0
    mgr.stop_learning(7)
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert mgr.pct(7) == mgr._plan([7], 0.674, {})[7] != 100
    snap = {r["slug"]: r for r in mgr.snapshot()["rooms"]}
    assert snap["wohnzimmer_elw"]["windows"] == WINDOWS["wohnzimmer_elw"]
    mgr.set_settings({"windows": {"kueche": "binary_sensor.fenster_kueche"}})
    assert mgr.windows("kueche") == ["binary_sensor.fenster_kueche"] and mgr.windows("bad_elw") == WINDOWS["bad_elw"]


async def test_new_room_starts_automatic_with_its_wunschtemperatur(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    storage_050(hass_storage)
    hass_storage[f"{DOMAIN}_v2"]["data"]["soll"]["badezimmer"] = None
    knx_backend(hass, {e: 100.0 for e in KNX_DEFAULT.values()})
    _, mgr = await setup(hass, preset=True)
    mgr.settings["auto_learn"] = False
    assert not mgr.auto_on("badezimmer")
    mgr.set_soll("badezimmer", 23.0)
    assert mgr.auto_on("badezimmer")
    t = dt_util.utcnow()
    freezer.move_to(t)
    await run(mgr, hass, t, 10, freezer=freezer)
    assert mgr.pct(11) == 49                                                  # 2,22 / 2,3 l/min = 97 % Wirkung


async def test_062_short_airing_forecast_step_and_zone_trim(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    from homeassistant.core import SupportsResponse
    storage_050(hass_storage)
    d = hass_storage[f"{DOMAIN}_v2"]["data"]
    d["version"], d["preset_060"] = "0.6.1", True
    d["settings"]["knx"] = {str(v): e for v, e in KNX_DEFAULT.items()}
    d["settings"]["excluded"], d["settings"]["safety"] = [], {"min_total": 50, "flow_entity": "", "flow_min": None}
    d["knx_set"] = {str(v): 30.0 for v in VALVES}
    d["auto"] = {u: {"on": True, "since": "2026-12-11T05:00:00+00:00", "base": 0.6, "u": 0.6,
                     "base_t": "2026-12-12T05:00:00+00:00", "acc": [0.0, 0]}
                 for u in ("eg_offen", "kueche", "schlafzimmer", "badezimmer", "buero_fia", "thea", "diele_og",
                           "wohnzimmer_elw", "bad_elw")}
    knx_backend(hass, {e: 30.0 for e in KNX_DEFAULT.values()})
    door, roof = WINDOWS["wohnzimmer_elw"]
    hass.states.async_set(door, "off")
    hass.states.async_set(roof, "off")
    hass.states.async_set("sensor.solcast_pv_forecast_prognose_morgen", "5.4")
    t = dt_util.utcnow()

    async def forecast(call):
        return {"weather.forecast_home": {"forecast": [
            {"datetime": (t + timedelta(hours=h)).isoformat(), "temperature": 5.0 - h * 0.25} for h in range(0, 48)]}}

    hass.services.async_register("weather", "get_forecasts", forecast, supports_response=SupportsResponse.ONLY)
    _, mgr = await setup(hass, preset=True)
    mgr.settings["auto_learn"] = False
    assert mgr.settings["safety"]["min_total"] == 30                          # Weiche: Grenze gesenkt
    for r in ROOMS:
        set_ist(hass, r["slug"], mgr.data["soll"][r["slug"]])
    set_ist(hass, "diele_wohnzimmer", 23.3)                                   # Zone: Diele viel wärmer als Wohnzimmer
    set_ist(hass, "wohnzimmer", 21.9)
    set_ist(hass, "badezimmer", 21.0)                                         # 1 K zu kalt: die Automatik stellt
    freezer.move_to(t)
    t = await run(mgr, hass, t, 40, freezer=freezer)
    # Vorhersage steht im Protokoll, gestellt wird danach nichts
    fc = mgr.data["forecast"]
    assert fc["6"] == 3.5 and fc["24"] == -1.0 and fc["min24"] == -1.0
    head, data = rows(cfgdir)
    assert head[-1] == "wm_stunden" and "verdichter_laufzeit_heute" in head and "durchfluss_bestaetigt" in head and "heizstab" in head and "bad_elw_grund" in head and "weiche" in head and "V16_schritt" in head and data[-1]["prognose_aussen_12h"] == "2,0" and data[-1]["pv_prognose_morgen"] == "5,4"
    # letzter Schritt je Ventil
    step = mgr.data["step"]["11"]
    assert step["d"] > 0 and data[-1]["V11_schritt"] == f"+{step['d']}"
    assert {v["id"]: v for v in mgr.snapshot()["valves"]}[11]["step"]["d"] == step["d"]
    # Zone (ab 0.6.6): der Fühler Wohnzimmer führt, die Verteilung bleibt wie im Abgleich
    assert mgr.data["auto"]["eg_offen"]["trim"] == {}
    assert mgr.data["auto"]["eg_offen"]["ist"] == 21.9 and "Fühler Wohnzimmer" in mgr.data["auto"]["eg_offen"]["why"]
    # Stoßlüften: Fenster 10 min offen, Raum fällt kaum -> nach dem Schließen gleich vorbei
    hass.states.async_set(roof, "on")
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert mgr.airing("wohnzimmer_elw")
    set_ist(hass, "wohnzimmer_elw", 21.75)
    hass.states.async_set(roof, "off")
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert not mgr.airing("wohnzimmer_elw") and any("kurz gelüftet" in e["text"] for e in logs(mgr, "Lüften"))
    set_ist(hass, "wohnzimmer_elw", 22.0)
    t = await run(mgr, hass, t, 30, freezer=freezer)
    # länger offen und deutlich kälter: wartet weiter, bis der Raum wieder warm ist
    hass.states.async_set(roof, "on")
    t = await run(mgr, hass, t, 10, freezer=freezer)
    set_ist(hass, "wohnzimmer_elw", 20.5)
    t = await run(mgr, hass, t, 10, freezer=freezer)
    hass.states.async_set(roof, "off")
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert mgr.airing("wohnzimmer_elw")


async def test_wunschtemperatur_syncs_with_homematic(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    from custom_components.fbh_smart_balance.const import CLIMATE
    storage_050(hass_storage)
    knx_backend(hass, {e: 100.0 for e in KNX_DEFAULT.values()})
    for e in CLIMATE.values():
        hass.states.async_set(e, "heat", {"temperature": 21.0})
    hass.states.async_set("climate.hmip_wohnzimmer_elw", "auto", {"temperature": 20.0})
    sent = []

    async def set_temperature(call):
        sent.append((call.data["entity_id"], call.data["temperature"]))
        hass.states.async_set(call.data["entity_id"], "heat", {"temperature": call.data["temperature"]})

    hass.services.async_register("climate", "set_temperature", set_temperature)
    _, mgr = await setup(hass, preset=True)
    mgr.settings["auto_learn"] = False
    t = dt_util.utcnow()
    freezer.move_to(t)
    t = await run(mgr, hass, t, 5, freezer=freezer)
    await hass.async_block_till_done()
    # einmalig: die Wunschtemperatur der App steht jetzt an allen Raumreglern (außer ELW)
    assert hass.states.get(CLIMATE["kueche"]).attributes["temperature"] == 22.0
    assert hass.states.get(CLIMATE["buero_fia"]).attributes["temperature"] == 19.0
    assert hass.states.get("climate.hmip_wohnzimmer_elw").attributes["temperature"] == 20.0
    assert len(sent) == 8
    # Thermostat -> App
    hass.states.async_set(CLIMATE["kueche"], "heat", {"temperature": 20.5})
    await hass.async_block_till_done()
    assert mgr.data["soll"]["kueche"] == 20.5 and len(sent) == 8          # kein Echo zurück
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert "20,5 °C (am Thermostat)" in logs(mgr, "Soll")[-1]["text"]
    # App -> Thermostat
    mgr.set_soll("thea", 21.0)
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE["thea"]).attributes["temperature"] == 21.0 and mgr.data["soll"]["thea"] == 21.0
    assert len(sent) == 9
    # Wohnzimmer und Diele Wohnzimmer sind ein Raum: ein Dreh gilt für beide
    hass.states.async_set(CLIMATE["diele_wohnzimmer"], "heat", {"temperature": 23.0})
    await hass.async_block_till_done()
    assert mgr.data["soll"]["wohnzimmer"] == mgr.data["soll"]["diele_wohnzimmer"] == 23.0
    assert hass.states.get(CLIMATE["wohnzimmer"]).attributes["temperature"] == 23.0 and len(sent) == 10
    # die ELW bleibt bei der App: ein Dreh am Thermostat ändert nichts
    hass.states.async_set("climate.hmip_wohnzimmer_elw", "auto", {"temperature": 25.0})
    await hass.async_block_till_done()
    assert mgr.data["soll"]["wohnzimmer_elw"] == 22.0
    # Neustart des Reglers (Wert taucht wieder auf) ist kein Dreh
    hass.states.async_set(CLIMATE["badezimmer"], "unavailable", {})
    hass.states.async_set(CLIMATE["badezimmer"], "heat", {"temperature": 18.0})
    await hass.async_block_till_done()
    assert mgr.data["soll"]["badezimmer"] == 22.0
    assert hass.states.get(CLIMATE["badezimmer"]).attributes["temperature"] == 22.0   # die App stellt ihn wieder richtig


async def test_064_zone_airing_endair_minstep_and_day_metric(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    storage_050(hass_storage)
    d = hass_storage[f"{DOMAIN}_v2"]["data"]
    d["version"], d["preset_060"] = "0.6.3", True
    d["settings"]["knx"] = {str(v): e for v, e in KNX_DEFAULT.items()}
    d["settings"]["excluded"] = []
    d["knx_set"] = {str(v): 30.0 for v in VALVES}
    knx_backend(hass, {e: 30.0 for e in KNX_DEFAULT.values()})
    for e, slug in [("climate.hmip_wohnzimmer", "wohnzimmer"), ("climate.hmip_diele_wohnzimmer", "diele_wohnzimmer")]:
        hass.states.async_set(e, "heat", {"temperature": 22.0})
    hass.services.async_register("climate", "set_temperature", lambda c: None)
    _, mgr = await setup(hass, preset=True)
    mgr.settings["auto_learn"] = False
    for r in ROOMS:
        set_ist(hass, r["slug"], mgr.data["soll"][r["slug"]])
    set_ist(hass, "wohnzimmer", 22.0)
    set_ist(hass, "diele_wohnzimmer", 22.0)
    t = dt_util.utcnow()
    freezer.move_to(t)
    t = await run(mgr, hass, t, 30, freezer=freezer)
    # nur ein Fühler der Zone fällt: das Mittel fällt halb so stark -> kein Lüften
    set_ist(hass, "diele_wohnzimmer", 21.2)
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert not mgr.airing("wohnzimmer") and not mgr.airing("diele_wohnzimmer")
    # beide Fühler fallen: Lüften, an beiden Räumen der Zone
    set_ist(hass, "wohnzimmer", 20.5)
    set_ist(hass, "diele_wohnzimmer", 20.3)
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert mgr.airing("wohnzimmer") and mgr.airing("diele_wohnzimmer")
    # von Hand beenden
    mgr.end_airing("diele_wohnzimmer")
    assert not mgr.airing("wohnzimmer") and not mgr.airing("diele_wohnzimmer")
    assert "von Hand beendet" in logs(mgr, "Lüften")[-1]["text"]


async def test_064_min_step_skips_tiny_moves(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    storage_050(hass_storage)
    d = hass_storage[f"{DOMAIN}_v2"]["data"]
    d["version"], d["preset_060"] = "0.6.3", True
    d["settings"]["knx"] = {str(v): e for v, e in KNX_DEFAULT.items()}
    d["settings"]["excluded"] = []
    d["knx_set"] = {str(v): 40.0 for v in VALVES}
    knx_backend(hass, {e: 40.0 for e in KNX_DEFAULT.values()})
    _, mgr = await setup(hass, preset=True)
    mgr.settings["auto_learn"] = False
    mgr.set_safety({"min_total": 0})
    for r in ROOMS:
        set_ist(hass, r["slug"], mgr.data["soll"][r["slug"]] + 0.15)   # nur 0,15 K zu warm: unter dem Totband
    t = dt_util.utcnow()
    freezer.move_to(t)
    before = {v: mgr.pct(v) for v in VALVES}
    t = await run(mgr, hass, t, 120, freezer=freezer)
    assert all(mgr.pct(v) == before[v] for v in VALVES)                # kein Zappeln bei kleiner Abweichung


# ---------------------------------------------------------------- 0.6.6: nichts bleibt hängen, kein Unterschwingen

ELW = "wohnzimmer_elw"


async def elw_setup(hass, hass_storage, freezer, pcts=(17.0, 17.0, 29.0), u=0.0, base=0.57, ist=20.9):
    """ELW wie am 13.12. morgens: Kennlinien aus dem Betrieb, Ventile am Anschlag, Wirkung rechnerisch auf 0."""
    from custom_components.fbh_smart_balance.control import Curve

    storage_050(hass_storage)
    knx_backend(hass, {e: 50.0 for e in KNX_DEFAULT.values()} | {REG7: 41.0, REG13: 50.0})
    for e in WINDOWS[ELW]:
        hass.states.async_set(e, "off")
    _, mgr = await setup(hass, preset=True)
    mgr.settings["auto_learn"] = False
    mgr._probe_tick = lambda now: None                       # Tastschritte stören diese Tests nur
    mgr.set_safety({"min_total": 0})
    for r in ROOMS:
        set_ist(hass, r["slug"], mgr.data["soll"][r["slug"]])
    set_ist(hass, ELW, ist)                                   # von Anfang an: sonst sieht der Sprung wie Lüften aus
    t = dt_util.utcnow()
    freezer.move_to(t)
    t = await run(mgr, hass, t, 10, freezer=freezer)          # Startwerte sind gesendet, die Automatik läuft
    assert ELW in mgr.data["auto"], sorted(mgr.data["auto"])
    mgr.data["vcurve"]["3"] = {"active": Curve(5, 45, 0.30, "Betrieb", 0.0).as_dict()}
    mgr.data["vcurve"]["4"] = {"active": Curve(29, 50, 0.5, "Betrieb", 0.01).as_dict()}
    mgr.settings["min_pct"] = {"2": 17, "3": 17, "4": 25}
    for v, p in zip((2, 3, 4), pcts):
        hass.states.async_set(KNX_DEFAULT[v], str(p))
        mgr.data["knx_set"][str(v)] = p
        mgr.data["knx_last"][str(v)] = p
    mgr.data["auto"][ELW].update({"on": True, "u": u, "base": base, "base_t": t.isoformat(), "acc": [0.0, 0, 0],
                                  "last": (t - timedelta(hours=15)).isoformat(), "last_dir": -1})
    mgr.set_soll(ELW, 22.0)
    mgr.data["auto"][ELW].update({"u": u, "last": (t - timedelta(hours=15)).isoformat(), "last_dir": -1})
    set_ist(hass, ELW, ist)
    return mgr, t


async def test_066_cold_room_at_the_stop_is_not_stuck(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """13.12.: Wirkung 0 %, Raum 1,1 K zu kalt. Der erste Schritt (+2 %) war zu klein und verfiel jedes Mal."""
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    t = await run(mgr, hass, t, 50, freezer=freezer)
    assert mgr.pct(4) >= 32                                              # kleinster Schritt, den der Antrieb fährt
    assert "Wohnzimmer ELW" == logs(mgr, "Automatik")[-1]["raum"] and not logs(mgr, "Lüften")
    assert logs(mgr, "Automatik")[-1]["text"].startswith("Trend: Raum 20,90 °C")
    first = mgr.pct(4)
    t = await run(mgr, hass, t, 50, freezer=freezer)
    assert mgr.pct(4) > first                                            # zu kalt: nächster Schritt schon nach 45 min
    t = await run(mgr, hass, t, 5 * 60, freezer=freezer)
    assert mgr.pct(4) >= 50 and mgr.pct(2) >= 45 and mgr.pct(3) >= 40    # geht bis ganz auf, Grundstellung bremst nicht
    assert "Weiter geöffnet" in mgr.data["auto"][ELW]["why"]             # 0.6.12: "voll" laut Kennlinie ist nicht das Ende
    assert not [e for e in logs(mgr, "Auffällig") if "erzwungen" in e["text"]]   # der Wächter wurde nicht gebraucht
    head, data = rows(cfgdir)
    assert "Weiter geöffnet" in data[-1]["wohnzimmer_elw_grund"]              # der Grund steht im Protokoll


async def test_066_catch_after_a_high_from_outside(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Sonne hebt den Raum, die Ventile drosseln. Fällt er wieder, geht es zurück, bevor er unter Soll liegt."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(19.0, 17.0, 50.0), u=0.77, base=0.77, ist=22.0)
    st = mgr.data["auto"][ELW]
    t = await run(mgr, hass, t, 150, freezer=freezer)                    # steht ruhig am Soll: Stellung gemerkt
    assert st["steady"][0] == 0.77 and mgr.pct(4) == 50
    for temp in (22.4, 22.8, 23.2, 23.3, 23.3, 23.3):                    # Sonne
        set_ist(hass, ELW, temp)
        t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.pct(4) < 40 and st["ep"]["ext"] and st["ep"]["peak"] >= 1.2
    low = mgr.pct(4)
    acc = list(st["acc"])
    for temp in (23.1, 22.9, 22.7, 22.5):                                # fällt 0,2 K je 30 min
        set_ist(hass, ELW, temp)
        t = await run(mgr, hass, t, 30, freezer=freezer)
    assert not [e for e in logs(mgr, "Automatik") if e["text"].startswith("Abfang")]     # 0.6.12: noch zu warm
    acc = list(st["acc"])
    for temp in (22.3, 22.1):
        set_ist(hass, ELW, temp)
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert mgr.pct(4) >= 50 and mgr.pct(4) > low                         # zurück, bevor der Raum unter Soll liegt
    catch = [e for e in logs(mgr, "Automatik") if e["text"].startswith("Abfang")]
    assert len(catch) == 1 and "nach dem Hoch" in catch[0]["text"]
    assert not (st.get("ep") or {}).get("ext")                           # ein Rücksprung je Hoch, danach kein zweiter
    assert st["acc"][:2] == acc[:2]                                      # Grundstellung hat aus dem Hoch nichts gelernt
    assert st["base"] == 0.77
    set_ist(hass, ELW, 22.2)
    t = await run(mgr, hass, t, 6 * 60, freezer=freezer)
    assert len([e for e in logs(mgr, "Automatik") if e["text"].startswith("Abfang")]) == 1   # kein Hin und Her


async def test_066_no_catch_when_the_heating_itself_overshot(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Ein Hoch kurz nach einem Öffnungsschritt kommt von der Heizung: kein Sprung zurück, sonst pendelt der Raum."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(19.0, 17.0, 50.0), u=0.77, base=0.77, ist=22.0)
    st = mgr.data["auto"][ELW]
    st.update({"last": (t - timedelta(minutes=60)).isoformat(), "last_dir": 1})
    for temp in (22.5, 22.9, 22.9, 22.9, 22.9):
        set_ist(hass, ELW, temp)
        t = await run(mgr, hass, t, 60, freezer=freezer)
    assert st["ep"]["ext"] is False and mgr.pct(4) < 50
    for temp in (22.7, 22.5, 22.3, 22.1):
        set_ist(hass, ELW, temp)
        t = await run(mgr, hass, t, 30, freezer=freezer)
    assert not [e for e in logs(mgr, "Automatik") if e["text"].startswith("Abfang")]


async def test_066_airing_without_contact_ends_after_45_min(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """13.12. 00:40: Sturz um 1,3 K ohne offenen Kontakt sperrte die Automatik 6 h, mit den Ventilen am Anschlag."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(17.0, 17.0, 29.0), u=0.0, base=0.77, ist=22.6)
    st = mgr.data["auto"][ELW]
    st["steady"] = [0.77, t.isoformat()]
    t = await run(mgr, hass, t, 30, freezer=freezer)
    assert mgr.pct(4) == 29                                              # über Soll: bleibt gedrosselt
    set_ist(hass, ELW, 21.3)
    t = await run(mgr, hass, t, 20, freezer=freezer)
    assert mgr.airing(ELW) and mgr.pct(4) == 50                          # Lüften, aber nicht am Anschlag stehen bleiben
    assert "damit der Raum nicht auskühlt" in logs(mgr, "Automatik")[-1]["text"]
    t = await run(mgr, hass, t, 40, freezer=freezer)
    assert not mgr.airing(ELW) and "die Automatik regelt wieder" in logs(mgr, "Lüften")[-1]["text"]
    t = await run(mgr, hass, t, 3 * 60, freezer=freezer)
    assert mgr.pct(2) > 19 and "Lüften" not in st["why"]                 # und sie regelt wirklich weiter


async def test_066_open_window_contact_keeps_the_valves(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(17.0, 17.0, 29.0), u=0.0, base=0.77, ist=22.6)
    mgr.data["auto"][ELW]["steady"] = [0.77, t.isoformat()]
    t = await run(mgr, hass, t, 30, freezer=freezer)
    hass.states.async_set(WINDOWS[ELW][0], "on")
    set_ist(hass, ELW, 20.0)
    t = await run(mgr, hass, t, 4 * 60, freezer=freezer)
    assert mgr.airing(ELW) and mgr.pct(4) == 29                          # Fenster offen: nicht hinausheizen


async def test_066_actuator_that_never_confirms_does_not_block(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    mgr.data["knx_set"]["4"] = 25.0                                      # gesendet 25, der Aktor meldet 29
    mgr._send_pct = lambda v, p: mgr.data["knx_set"].__setitem__(str(v), p) if v != 4 else None
    t = await run(mgr, hass, t, 25, freezer=freezer)
    assert "Wartet auf die Bestätigung" in mgr.data["auto"][ELW]["why"]
    t = await run(mgr, hass, t, 30, freezer=freezer)
    assert mgr.data["knx_set"]["4"] == 29.0
    assert any("rechnet mit 29 % weiter" in e["text"] for e in logs(mgr, "Auffällig"))
    assert "Bestätigung" not in mgr.data["auto"][ELW]["why"]


async def test_066_no_heating_signal_for_hours_does_not_block(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Zu warm und kein Heizbetrieb gemeldet: geschlossen wird erst nach 3 h, dann aber doch."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(19.0, 17.0, 50.0), u=0.77, base=0.77, ist=23.0)
    hass.states.async_set(DEFAULT_HEATING, "unavailable")
    t = await run(mgr, hass, t, 150, freezer=freezer)
    assert mgr.pct(4) == 50 and "Kein Heizbetrieb" in mgr.data["auto"][ELW]["why"]
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.pct(4) < 50 and any("kein Heizbetrieb gemeldet" in e["text"] for e in logs(mgr, "Auffällig"))


async def test_067_cold_room_opens_during_hot_water(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """13.12. 11:33: Warmwasser begann genau zur ersten Prüfung, der zu kalte Raum wartete fast eine Stunde."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(17.0, 17.0, 35.0), u=0.4, base=0.57, ist=20.9)
    st = mgr.data["auto"][ELW]
    hass.states.async_set(DEFAULT_HEATING, "heatpump_operationmode_hotwater")
    hass.states.async_set(DEFAULT_VL, "47.5")
    acc = list(st["acc"])
    t = await run(mgr, hass, t, 35, freezer=freezer)
    assert mgr.pct(4) > 35                                               # öffnet, obwohl die Heizung Warmwasser macht
    assert "öffnet schon" in logs(mgr, "Automatik")[-1]["text"] and logs(mgr, "Automatik")[-1]["raum"] == "Wohnzimmer ELW"
    assert st["acc"][:2] == acc[:2] and "steady" not in st               # gelernt wird in der Pause nichts
    # ein zu warmer Raum schließt in der Pause nicht
    set_ist(hass, "kueche", 22.5)
    before = mgr.pct(13)
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.pct(13) == before and "Kein Heizbetrieb" in mgr.data["auto"]["kueche"]["why"]
    # Pause vorbei: sofort geprüft, nicht erst nach bis zu 15 min
    for unit_st in mgr.data["auto"].values():
        unit_st["chk"] = t.isoformat()
    hass.states.async_set(DEFAULT_HEATING, HEAT)
    hass.states.async_set(DEFAULT_VL, "35.0")
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert "Kein Heizbetrieb" not in mgr.data["auto"]["kueche"]["why"]


async def test_066_watchdog_forces_a_step(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(19.0, 17.0, 41.0), u=0.57, base=0.57, ist=21.5)
    st = mgr.data["auto"][ELW]
    st.update({"last": t.isoformat(), "last_dir": 1, "stuck": (t - timedelta(hours=5)).isoformat()})
    hass.states.async_set(ROOM_BY_SLUG[ELW]["temp"], "21.5")
    mgr._room_trend = lambda slug, minutes=120: 0.0
    import custom_components.fbh_smart_balance.manager as mod
    old = mod.COLD_STEP_MIN
    mod.COLD_STEP_MIN = 600                                              # eine Wartezeit, die zu lange dauert
    try:
        t = await run(mgr, hass, t, 35, freezer=freezer)
        assert any("erzwungen" in e["text"] for e in logs(mgr, "Auffällig")) and mgr.pct(4) > 41
    finally:
        mod.COLD_STEP_MIN = old


async def test_066_error_in_one_room_does_not_stop_the_others(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    real = mgr._lead

    def broken(unit, since):
        if unit == "thea":
            raise ZeroDivisionError("kaputt")
        return real(unit, since)

    mgr._lead = broken
    t = await run(mgr, hass, t, 50, freezer=freezer)
    assert mgr.pct(4) >= 32                                              # die ELW regelt trotzdem
    assert any("Fehler in der Automatik" in e["text"] and e["raum"] == "Thea" for e in logs(mgr, "Auffällig"))
    assert "Fehler" in mgr.data["auto"]["thea"]["why"]


async def test_066_zone_follows_the_living_room_sensor(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    st = mgr.data["auto"]["eg_offen"]
    set_ist(hass, "wohnzimmer", 22.0)
    set_ist(hass, "diele_wohnzimmer", 20.6)                              # Diele viel kälter: zählt nicht
    before = {v: mgr.pct(v) for v in (1, 8, 12, 14, 16)}
    t = await run(mgr, hass, t, 90, freezer=freezer)
    assert st["ist"] == 22.0 and "Fühler Wohnzimmer" in st["why"]
    assert {v: mgr.pct(v) for v in before} == before
    hass.states.async_set(ROOM_BY_SLUG["wohnzimmer"]["temp"], "unavailable")
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert st["ist"] == 20.6 and "Fühler Diele Wohnzimmer" in st["why"]  # fällt der Fühler aus, springt die Diele ein
    snap = {r["slug"]: r for r in mgr.snapshot()["rooms"]}
    assert snap["wohnzimmer"]["unit"] == "eg_offen"


async def test_066_effect_lookup_never_exceeds_the_valves(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    from custom_components.fbh_smart_balance.control import Curve, plan_pcts

    mgr, t = await elw_setup(hass, hass_storage, freezer)
    curves = {2: Curve(5, 50, 1.0), 3: Curve(5, 45, 0.30), 4: Curve(29, 50, 0.5), 13: Curve(5, 50, 1.0)}
    mins = {2: 17.0, 3: 17.0, 4: 25.0, 13: 40.0}
    shares = {v: mgr.share(v) for v in curves}
    weights = {v: mgr.weight(v) for v in curves}
    for cur in ({2: 17.0, 3: 17.0, 4: 29.0}, {2: 19.0, 3: 17.0, 4: 41.0}, {2: 50.0, 3: 45.0, 4: 50.0}, {13: 41.0},
                {13: 40.0}, {2: 30.0, 3: 29.0, 4: 50.0}):
        sub = {k: {v: d[v] for v in cur} for k, d in (("c", curves), ("m", mins), ("s", shares), ("w", weights))}
        u = mgr._u_for(cur, sub["c"], sub["m"], sub["s"], sub["w"])
        plan = plan_pcts(u, sub["c"], sub["m"], cur, sub["s"], sub["w"])
        assert sum(plan.values()) <= sum(cur.values()) + 0.5 and 0.0 <= u <= 1.0


async def test_066_elw_two_days_closed_loop(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Zwei Tage wie 12./13.12. gegen ein einfaches Raummodell: Sonne, abends belegt, Sturz um 00:40, wieder Sonne.

    Geprüft wird nicht die Temperatur auf das Zehntel, sondern dass die Automatik nie gedrosselt stehen bleibt,
    während der Raum unter Soll liegt, und dass sie dabei nicht ins Pendeln kommt.
    """
    from custom_components.fbh_smart_balance.control import unit_u

    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(19.0, 17.0, 50.0), u=0.77, base=0.77, ist=21.6)
    q = {2: 0.66, 3: 0.64, 4: 2.68}

    def real():
        return unit_u([(q[v], mgr.vcurve(v).u(mgr.pct(v))) for v in q]) or 0.0

    floor = unit_u([(q[2], mgr.vcurve(2).u(17)), (q[3], mgr.vcurve(3).u(17)), (q[4], mgr.vcurve(4).u(29))])
    t_min, t_open = 20.85, 21.70
    slab, d = 21.6, 0.0
    hist = [real()] * 7
    cold_closed, temps, start = 0, [], t
    for k in range(52 * 12):
        h = 6.0 + k / 12
        hh = h % 24
        sun = 0.62 * (4 * ((hh - 9) / 7.5) * (1 - (hh - 9) / 7.5)) ** 0.7 if 9 <= hh <= 16.5 else 0.0
        guests = 0.42 if 17.0 <= h < 24.67 else 0.0
        hist.append(real())
        x = max(0.0, min(1.0, (hist[-7] - floor) / (1 - floor)))
        slab += ((t_min + (t_open - t_min) * x) - slab) / 12 / 3.0
        d += (-d / 3.5 + sun + guests) / 12
        if k == int((24.67 - 6) * 12):
            d *= 0.25                                                    # Tür oder Fenster ohne Kontakt
        temp = slab + d
        set_ist(hass, ELW, round(temp, 1))
        t += timedelta(minutes=5)
        freezer.move_to(t)
        await mgr.async_sample(t)
        await hass.async_block_till_done()
        temps.append(temp)
        if temp < 21.9 and real() < 0.5:
            cold_closed += 1
    auto = [e for e in logs(mgr, "Automatik") if e["raum"] == "Wohnzimmer ELW" and e["t"] > start.isoformat()]
    steps = [e for e in auto if "Stellwert" in e["text"] or "zurück auf" in e["text"]]
    catches = [e for e in auto if e["text"].startswith("Abfang")]
    night = temps[int((24.67 - 6) * 12) + 12: int((33 - 6) * 12)]        # 01:40 bis 09:00
    print("LOOP", f"gedrosselt+kalt {cold_closed / 12:.1f} h, Schritte {len(steps)}, Abfang {len(catches)}, "
                  f"Nacht min {min(night):.2f} Mittel {sum(night) / len(night):.2f}, max {max(temps):.2f}, "
                  f"Grundstellung {mgr.data['auto'][ELW]['base']:.2f}")
    assert cold_closed / 12 <= 1.0                                       # 0.6.5: über 6 h
    assert len(steps) <= 30 and len(catches) <= 3
    assert min(night) >= 21.3 and sum(night) / len(night) >= 21.5
    assert mgr.data["auto"][ELW]["base"] >= 0.77                         # aus dem Hoch nichts Falsches gelernt
    assert not [e for e in logs(mgr, "Auffällig") if "erzwungen" in e["text"]]


async def test_068_room_above_soll_at_minimum_never_opens(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """13.12.: Küche 0,4 K über Soll, V13 am Mindest-Stellwert. Die Rechnung schlug einen Öffnungsschritt vor."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    mgr.settings["min_pct"]["13"] = 30
    hass.states.async_set(KNX_DEFAULT[13], "30")
    mgr.data["knx_set"]["13"] = 30.0
    mgr.set_soll("kueche", 20.5)
    st = mgr.data["auto"]["kueche"]
    st.update({"u": 0.52, "base": 0.60, "last": (t - timedelta(hours=10)).isoformat(), "last_dir": -1})
    st["stall"] = {"ist": (t - timedelta(hours=2)).isoformat()}
    for temp in (20.9, 20.9, 20.6, 20.7, 20.8, 20.9):                    # über Soll, dann im Band und steigend
        set_ist(hass, "kueche", temp)
        t = await run(mgr, hass, t, 45, freezer=freezer)
        assert mgr.pct(13) == 30, st["why"]
        assert "gegen die Abweichung" not in st["why"]
    assert "Mindest-Stellwert" in st["why"]
    assert not [e for e in logs(mgr, "Automatik") if e["raum"] == "Küche" and "Stellwert V13" in e["text"]]


async def test_068_restart_does_not_raise_a_sensor_alarm(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """13.12. 12:28: nach dem Update meldeten acht Räume „seit über 60 min kein Wert vom Raumfühler“."""
    storage_050(hass_storage)
    old = "2026-12-11T05:00:00+00:00"
    for st in hass_storage[f"{DOMAIN}_v2"]["data"]["auto"].values():
        st.update({"stall": {"ist": old, "heat": old}, "stuck": old})
    knx_backend(hass, {e: 50.0 for e in KNX_DEFAULT.values()} | {REG7: 41.0, REG13: 50.0})
    _, mgr = await setup(hass, preset=True)
    for r in ROOMS:
        set_ist(hass, r["slug"], mgr.data["soll"][r["slug"]])
    t = dt_util.utcnow()
    freezer.move_to(t)
    t = await run(mgr, hass, t, 40, freezer=freezer)
    assert not [e for e in logs(mgr, "Auffällig") if "Raumfühler" in e["text"] or "Heizbetrieb" in e["text"]]
    st = mgr.data["auto"]["thea"]
    assert st.get("stuck") != old and old not in (st.get("stall") or {}).values()    # alte Marken sind weg


# ---------------------------------------------------------------- 0.6.9: asymmetrisch regeln, alles loggen

async def test_069_mild_overshoot_is_not_throttled(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Raum knapp über Soll (+0,2 K): nicht drosseln, der Boden bleibt geladen. Auch der Wächter greift nicht."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(19.0, 17.0, 50.0), u=0.77, base=0.77, ist=22.0)
    mgr.set_soll("thea", 20.0)
    st = mgr.data["auto"]["thea"]
    st.update({"u": 0.6, "base": 0.45, "last": (t - timedelta(hours=10)).isoformat(), "last_dir": -1})
    before = mgr.pct(7)
    for _ in range(7):                                                   # über 5 h bei +0,4 K (zwischen 0,3 und 0,5)
        set_ist(hass, "thea", 20.4)
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert mgr.pct(7) == before, (mgr.pct(7), before, st["why"])        # nicht gedrosselt
    assert "warmen Halteband" in st["why"], st["why"]
    assert not [e for e in logs(mgr, "Auffällig") if e["raum"] == "Thea"]   # kein Wächter-Fehlalarm


async def test_069_strong_overshoot_still_throttles_to_minimum(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Ein stark fremdbeheizter Raum (Schlafzimmer +2 K) wird weiter bis zum Mindest-Stellwert gedrosselt."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    mgr.set_soll("kueche", 20.5)
    st = mgr.data["auto"]["kueche"]
    st.update({"u": 0.8, "base": 0.8, "last": (t - timedelta(hours=10)).isoformat(), "last_dir": 1})
    before = mgr.pct(13)
    for _ in range(10):
        set_ist(hass, "kueche", 22.5)                                   # Soll 20,5 → +2 K, weit über dem warmen Band
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert mgr.pct(13) < before and "Halteband" not in st["why"]        # echtes Hoch: wird gedrosselt


async def test_069_cold_side_stays_tight(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Unter Soll bleibt die Regelung eng: schon bei −0,2 K wird geöffnet (Toleranz 0,1)."""
    from custom_components.fbh_smart_balance.control import Curve
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(19.0, 17.0, 40.0), u=0.5, base=0.5, ist=22.0)
    mgr.set_soll("thea", 20.0)
    mgr.settings["tolerance"] = 0.1
    mgr.data["vcurve"]["7"] = {"active": Curve(5, 60, 1.0).as_dict()}    # Luft nach oben zum Öffnen
    hass.states.async_set(REG7, "20")
    mgr.data["knx_set"]["7"] = 20.0
    mgr.data["knx_last"]["7"] = 20.0
    st = mgr.data["auto"]["thea"]
    st.update({"u": 0.25, "base": 0.25, "last": (t - timedelta(hours=10)).isoformat(), "last_dir": 1})
    st.pop("hold", None)
    before = mgr.pct(7)
    for _ in range(4):
        set_ist(hass, "thea", 19.8)                                     # −0,2 K
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert mgr.pct(7) > before, (mgr.pct(7), before, st["why"])         # geöffnet


async def test_069_logs_all_weishaupt_values(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    hass.states.async_set("sensor.wh_warmepumpe_evoblock_weichentemperatur", "34.2")
    hass.states.async_set("sensor.wh_statistik_evoblock_tagesarbeitszahl_heute", "3.42")
    hass.states.async_set("sensor.wh_statistik_evoblock_gesamt_energie_heute", "138.0")
    hass.states.async_set("sensor.battery_level_nominal", "54")
    hass.states.async_set("sensor.battery_power_2", "-1200")
    hass.states.async_set("sensor.wh_system_evoblock_fehlerfrei", "on")
    hass.states.async_set("sensor.wh_2_warmeerzeuger_evoblock_status_2_wez", "aus")
    hass.states.async_set("sensor.wh_warmwasser_evoblock_warmwassersolltemperatur", "50.0")
    t = await run(mgr, hass, t, 15, freezer=freezer)
    head, data = rows(cfgdir)
    row = data[-1]
    for col in ("weiche", "az_heute", "waerme_heute", "akku_prozent", "akku_leistung", "ww_soll",
                "strom_heute", "abtauen_heute", "stoerung", "heizstab"):
        assert col in head, col
    assert row["weiche"] == "34,2" and row["az_heute"] == "3,42" and row["waerme_heute"] == "138,00"
    assert row["akku_prozent"] == "54" and row["akku_leistung"] == "-1200" and row["ww_soll"] == "50,0"
    assert row["stoerung"] == "on" and row["heizstab"] == "aus"
    assert mgr.weiche() == 34.2


# ---------------------------------------------------------------- 0.6.10: kein Überdrosseln, Haltepunkte sammeln

async def test_0610_tiny_trend_does_not_throttle(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """14.12.: Raum +0,1 K, Trend +0,07 K/h. Über 3 h hochgerechnet knapp über +0,3 — das darf nicht drosseln."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(19.0, 17.0, 50.0), u=0.77, base=0.77, ist=22.0)
    mgr.set_soll("thea", 20.0)
    st = mgr.data["auto"]["thea"]
    st.update({"u": 0.6, "base": 0.5, "last": (t - timedelta(hours=10)).isoformat(), "last_dir": -1})
    mgr._room_trend = lambda slug, minutes=120: 0.07 if slug == "thea" else 0.0
    before = mgr.pct(7)
    for _ in range(6):
        set_ist(hass, "thea", 20.1)
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert mgr.pct(7) == before and "warmen Halteband" in st["why"]     # nicht gedrosselt

    # 0.6.11: auch ein echter Anstieg drosselt im warmen Band nicht (Vorhersage allein reicht nie)
    mgr._room_trend = lambda slug, minutes=120: 0.25 if slug == "thea" else 0.0
    for _ in range(4):
        set_ist(hass, "thea", 20.2)
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert mgr.pct(7) == before and "warmen Halteband" in st["why"]
    # erst wirklich über dem warmen Band (+0,3 + 0,2 K) wird gedrosselt
    for _ in range(4):
        set_ist(hass, "thea", 20.7)
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert mgr.pct(7) < before


async def test_0610_fresh_solar_high_throttles_only_shallow(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Ein frisches Sonnen-Hoch drosselt nur flach (Boden geladen); Dauerwärme später voll bis zum Minimum."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(19.0, 17.0, 50.0), u=0.77, base=0.77, ist=22.0)
    mgr.set_soll("kueche", 20.0)
    mgr.settings["tolerance"] = 0.1                                     # warmes Band = 0,3 K
    st = mgr.data["auto"]["kueche"]
    st.update({"u": 0.8, "base": 0.8, "last": (t - timedelta(hours=10)).isoformat(), "last_dir": -1})
    mgr._room_trend = lambda slug, minutes=120: 0.0
    for _ in range(3):                                                   # +0,5 K, von außen (kein eigener Schritt davor)
        set_ist(hass, "kueche", 20.5)
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert st.get("ep") and st["ep"]["ext"]
    shallow = mgr.pct(13)
    assert shallow < 50 and mgr.vcurve(13).u(shallow) > mgr.vcurve(13).u(mgr.min_pct(13)) + 0.05   # nicht bis zum Minimum
    # Hoch hält über SHALLOW_MAX_H an → jetzt voll bis zum Minimum
    t = await run(mgr, hass, t, SHALLOW_MAX_H * 60 + 30, freezer=freezer)
    for _ in range(8):
        set_ist(hass, "kueche", 20.5)
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert mgr.pct(13) < shallow - 1                                     # Dauerwärme: tiefer als der flache Deckel


async def test_0610_records_holding_points(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Steht ein Raum ruhig am Soll, merkt sich die App Außentemperatur + Weiche → Ventilstellung."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(19.0, 17.0, 50.0), u=0.5, base=0.5, ist=22.0)
    mgr.set_soll("thea", 20.0)
    hass.states.async_set(DEFAULT_OUTDOOR, "3.0")
    hass.states.async_set("sensor.wh_warmepumpe_evoblock_weichentemperatur", "34.5")
    st = mgr.data["auto"]["thea"]
    st.update({"u": 0.5, "base": 0.5, "last": (t - timedelta(hours=10)).isoformat(), "last_dir": -1})
    mgr._room_trend = lambda slug, minutes=120: 0.0
    for _ in range(40):                                                  # länger als STEADY_HOLD_MIN exakt am Soll
        set_ist(hass, "thea", 20.0)
        t = await run(mgr, hass, t, 10, freezer=freezer)
    holds = mgr.data["auto"]["thea"].get("holds") or {}
    assert "3" in holds                                                 # Bucket für 3 °C außen
    assert holds["3"]["weiche"] == 34.5 and 0.0 < holds["3"]["u"] <= 1.0 and holds["3"]["n"] >= 1
    assert any(e["raum"] == "Thea" and "Haltepunkt gelernt" in e["text"] for e in logs(mgr, "Haltepunkt"))


def zone_like_1812(hass, mgr):
    """Wohnzimmer-Zone wie am 18.12.: Kennlinien aus dem Betrieb (voll ab 50 %), Ventile offen."""
    from custom_components.fbh_smart_balance.control import Curve
    pcts = {12: 50.0, 14: 50.0, 16: 60.0, 1: 55.0, 8: 50.0}
    for v, p in pcts.items():
        mgr.data["vcurve"][str(v)] = {"active": Curve(0, 50, 0.3, "Betrieb", 0.04).as_dict()}
        mgr.settings.setdefault("min_pct", {})[str(v)] = 15
        hass.states.async_set(KNX_DEFAULT[v], str(p))
        mgr.data["knx_set"][str(v)] = p
        mgr.data["knx_last"][str(v)] = p
    st = mgr.data["auto"]["eg_offen"]
    st.pop("hold", None)
    st.update({"u": 1.0, "base": 1.0})
    return pcts


# ---------------------------------------------------------------- 0.6.11: kein Vorhersage-Drosseln, kleine Schritte zu

async def test_0611_zone_prediction_does_not_throttle(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """18./19.12.: Wohnzimmer 22,1 (+0,1), Trend +0,15 K/h, Toleranz 0,1 → früher drei Ventile auf 17 %. Jetzt nicht."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    mgr.settings["tolerance"] = 0.1
    st = mgr.data["auto"]["eg_offen"]
    st.update({"last": (t - timedelta(hours=10)).isoformat(), "last_dir": 1})
    mgr._room_trend = lambda slug, minutes=120: 0.2 if slug == "wohnzimmer" else 0.0
    zone_like_1812(hass, mgr)
    before = {v: mgr.pct(v) for v in (1, 8, 12, 14, 16)}
    for _ in range(6):
        set_ist(hass, "wohnzimmer", 22.15)
        set_ist(hass, "diele_wohnzimmer", 22.15)
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert {v: mgr.pct(v) for v in before} == before, st["why"]
    assert "warmen Halteband" in st["why"]


async def test_0611_throttle_step_is_capped_per_valve(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Ein Drosselschritt fährt kein Ventil mehr als 10 %-Punkte zu, auch wenn die Kennlinie mehr erlaubt."""
    from custom_components.fbh_smart_balance.const import MAX_DOWN_PCT
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    mgr.settings["tolerance"] = 0.1
    st = mgr.data["auto"]["eg_offen"]
    st.update({"last": (t - timedelta(hours=10)).isoformat(), "last_dir": 1})
    mgr._room_trend = lambda slug, minutes=120: 0.0
    zone_like_1812(hass, mgr)
    seen = []
    for _ in range(10):
        before = {v: mgr.pct(v) for v in (1, 8, 12, 14, 16)}
        set_ist(hass, "wohnzimmer", 23.0)                               # +1 K: muss drosseln
        set_ist(hass, "diele_wohnzimmer", 23.0)
        t = await run(mgr, hass, t, 45, freezer=freezer)
        for v, p in before.items():
            assert p - mgr.pct(v) <= MAX_DOWN_PCT + 0.5, (v, p, mgr.pct(v), st["why"])
            seen.append(p - mgr.pct(v))
    assert max(seen) > 0                                                 # es wurde wirklich gedrosselt


async def test_0611_watchdog_quiet_when_valves_fully_open(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """17.12. 07:04: ELW −0,2 K, Wirkung 100 % (V2 38 % knapp unter 'voll ab 40'): kein 'Auffällig' mehr."""
    from custom_components.fbh_smart_balance.control import Curve
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(38.0, 70.0, 55.0), u=1.0, base=0.57, ist=21.8)
    mgr.settings["tolerance"] = 0.1
    mgr.data["vcurve"]["2"] = {"active": Curve(20, 40, 2.0, "Betrieb", 0.01).as_dict()}
    mgr.data["vcurve"]["3"] = {"active": Curve(1, 70, 0.3, "Betrieb", 0.01).as_dict()}
    mgr.data["vcurve"]["4"] = {"active": Curve(0, 55, 0.3, "Betrieb", 0.01).as_dict()}
    st = mgr.data["auto"][ELW]
    st.update({"u": 1.0, "last": (t - timedelta(hours=4)).isoformat(), "last_dir": 1,
               "stuck": (t - timedelta(hours=5)).isoformat()})
    mgr._room_trend = lambda slug, minutes=120: 0.07 if slug == ELW else 0.0
    for _ in range(4):
        hass.states.async_set(ROOM_BY_SLUG[ELW]["temp"], "21.8")
        t = await run(mgr, hass, t, 45, freezer=freezer)
    assert not [e for e in logs(mgr, "Auffällig") if "erzwungen" in e["text"]], st["why"]
    assert st.get("stuck") is None


# ---------------------------------------------------------------- 0.6.12: langsamer zu, weiter auf als die Kennlinie sagt

async def thea_like_2412(hass, hass_storage, freezer, ist=19.8, pct=50.0, full=50.0):
    """Thea 0,2 K unter Soll, V7 steht dort, wo die Kennlinie "voll offen" sagt (seit 0.6.14 frühestens 50 %)."""
    from custom_components.fbh_smart_balance.control import Curve
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    mgr.settings["tolerance"] = 0.1
    mgr.set_soll("thea", 20.0)
    mgr.data["vcurve"]["7"] = {"active": Curve(0, full, 0.5, "Betrieb", 0.01).as_dict()}
    mgr.settings["min_pct"]["7"] = 21
    hass.states.async_set(KNX_DEFAULT[7], str(pct))
    mgr.data["knx_set"]["7"] = mgr.data["knx_last"]["7"] = float(pct)
    st = mgr.data["auto"]["thea"]
    st.pop("hold", None)
    st.update({"on": True, "u": 0.65, "base": 0.65, "base_t": t.isoformat(), "acc": [0.0, 0, 0],
               "last": (t - timedelta(hours=15)).isoformat(), "last_dir": -1})
    mgr._room_trend = lambda slug, minutes=120: 0.0
    mgr._passive_fit = lambda now: None                       # hier geht es um den Versuch, nicht um neue Kennlinien
    set_ist(hass, "thea", ist)
    t = await run(mgr, hass, t, 90, freezer=freezer)          # der Sprung sieht erst wie Lüften aus: abwarten
    st.pop("over", None)
    st.pop("full_t", None)
    return mgr, t, st


async def test_0612_opens_past_full_and_learns(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Zu kalt bei 'voll' (50 %): nach 2 h weiter auf. Der Raum steigt: 'voll ab' geht hoch und bleibt."""
    mgr, t, st = await thea_like_2412(hass, hass_storage, freezer)
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.pct(7) == 50 and "laut Kennlinie voll offen" in st["why"]
    t = await run(mgr, hass, t, 90, freezer=freezer)
    assert mgr.pct(7) == 60, st["why"]
    t = await run(mgr, hass, t, 120, freezer=freezer)
    assert mgr.pct(7) == 70, st["why"]
    set_ist(hass, "thea", 20.0)
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert "over" not in st and mgr.vcurve(7).p1 == 70, st["why"]
    assert mgr.pct(7) == 70
    assert [e for e in logs(mgr, "Kennlinie") if "mehr Öffnung hilft" in e["text"].replace("Mehr", "mehr")]
    # eine neue Kennlinie aus dem Betrieb darf das nicht wieder auf 50 % kürzen, "zurück auf Annahme" schon
    from custom_components.fbh_smart_balance.control import Curve
    mgr._activate_curve(7, Curve(0, 50, 0.5, "Betrieb", 0.01))
    assert mgr.vcurve(7).p1 == 70
    t = await run(mgr, hass, t, 240, freezer=freezer)
    assert mgr.pct(7) == 70, st["why"]                                   # am Soll: bleibt stehen
    freezer.move_to(t + timedelta(days=15))
    assert mgr.vcurve(7).p1 == 50                                        # läuft nach 14 Tagen ab
    mgr.set_curve(7, "reset")
    assert "p1_min" not in mgr.data["vcurve"]["7"]


async def test_0612_no_answer_goes_back_and_blames_the_curve(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Der Raum reagiert bis 100 % nicht: in 10er-Schritten zurück auf 50 %, ein Tag Ruhe, nichts gelernt."""
    mgr, t, st = await thea_like_2412(hass, hass_storage, freezer)
    top = 0
    for _ in range(24 * 4):
        old = mgr.pct(7)
        t = await run(mgr, hass, t, 15, freezer=freezer)
        assert old - mgr.pct(7) <= 10.5
        top = max(top, mgr.pct(7))
    assert top == 100 and mgr.pct(7) == 50, st["why"]
    assert "over" not in st and mgr.vcurve(7).p1 == 50
    assert [e for e in logs(mgr, "Kennlinie") if "nur über die Heizkurve" in e["text"]]
    assert "Heizkurve" in st["why"]
    t = await run(mgr, hass, t, 6 * 60, freezer=freezer)
    assert mgr.pct(7) == 50, st["why"]
    assert not logs(mgr, "Auffällig") or not [e for e in logs(mgr, "Auffällig") if "erzwungen" in e["text"]]


async def test_0612_sun_proves_nothing(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Steigt der Raum bei Sonne, lernt die App daraus keine Kennlinie."""
    mgr, t, st = await thea_like_2412(hass, hass_storage, freezer)
    t = await run(mgr, hass, t, 210, freezer=freezer)
    assert mgr.pct(7) == 60
    mgr.settings["pv_entity"] = "sensor.pv_test"
    hass.states.async_set("sensor.pv_test", "1500")
    t = await run(mgr, hass, t, 30, freezer=freezer)
    set_ist(hass, "thea", 20.1)
    t = await run(mgr, hass, t, 120, freezer=freezer)
    assert mgr.vcurve(7).p1 == 50 and "over" in st, st["why"]


async def test_0612_hand_ends_the_trial(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t, st = await thea_like_2412(hass, hass_storage, freezer)
    t = await run(mgr, hass, t, 210, freezer=freezer)
    assert mgr.pct(7) == 60 and "over" in st
    hass.states.async_set(KNX_DEFAULT[7], "80")
    mgr.data["knx_set"]["7"] = mgr.data["knx_last"]["7"] = 80.0
    set_ist(hass, "thea", 20.0)
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert "over" not in st and mgr.vcurve(7).p1 == 50


async def test_0612_two_hours_between_throttle_steps(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """23.12.: 50 → 40 → 30 → 22 % in einer Stunde. Jetzt liegen zwischen zwei Drosselschritten mindestens 2 h."""
    from custom_components.fbh_smart_balance import manager as mod
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    mgr.settings["tolerance"] = 0.1
    st = mgr.data["auto"]["eg_offen"]
    st.update({"last": (t - timedelta(hours=10)).isoformat(), "last_dir": 1})
    mgr._room_trend = lambda slug, minutes=120: 0.0
    zone_like_1812(hass, mgr)

    class FakeModel:
        ok, tau, r2 = True, 1, 0.5
    real, choose = mod.Model.from_dict, mod.choose
    mod.Model.from_dict = staticmethod(lambda d: FakeModel())
    mod.choose = lambda model, soll, ist, u_past, u_now, *a, **k: (max(0.0, u_now - 0.12), ist, ist)
    mgr.vl = lambda: 33.0
    mgr.outdoor = lambda: 7.0
    try:
        moved = []
        for _ in range(8 * 4):
            before = mgr.pct(16)
            set_ist(hass, "wohnzimmer", 22.8)
            set_ist(hass, "diele_wohnzimmer", 22.8)
            t = await run(mgr, hass, t, 15, freezer=freezer)
            if st.get("last") and st["last_dir"] == -1 and (not moved or moved[-1] != st["last"]):
                moved.append(st["last"])
            assert before - mgr.pct(16) <= 10.5
    finally:
        mod.Model.from_dict, mod.choose = real, choose
    times = [dt_util.parse_datetime(x) for x in moved]
    assert len(times) >= 3 and "Modell" == st["mode"], (times, st["why"])
    assert all(b - a >= timedelta(minutes=119) for a, b in zip(times, times[1:])), times


async def test_0612_restart_does_not_repeat_old_version_notes(hass: HomeAssistant, cfgdir, hass_storage):
    """22.12.: nach einem Neustart stand 'Version 0.6.10' im Protokoll, obwohl 0.6.11 lief."""
    storage_050(hass_storage)
    d = hass_storage[f"{DOMAIN}_v2"]["data"] if f"{DOMAIN}_v2" in hass_storage else next(iter(hass_storage.values()))["data"]
    d["version"], d["preset_060"] = "0.6.11", True
    _, mgr = await setup(hass, preset=True)
    assert not [e for e in logs(mgr, "System") if "0.6.10" in e["text"]]
    assert [e for e in logs(mgr, "System") if f"Version {VERSION}" in e["text"]]


async def test_0612_catch_waits_until_close_to_target(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """23.12. 21:04: Bad 0,3 K über Soll, nach dem Lüften fallend → früher 30 auf 60 %. Jetzt erst ab +0,1 K."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(17.0, 17.0, 25.0), u=0.3, base=0.77, ist=22.3)
    mgr.settings["tolerance"] = 0.1
    st = mgr.data["auto"][ELW]
    st.update({"steady": [0.77, t.isoformat()], "u": 0.3, "last": (t - timedelta(minutes=20)).isoformat(), "last_dir": -1,
               "ep": {"peak": 0.8, "t": (t - timedelta(hours=2)).isoformat(), "ext": True}})
    mgr._room_trend = lambda slug, minutes=120: -0.17 if slug == ELW else 0.0
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert not [e for e in logs(mgr, "Automatik") if e["text"].startswith("Abfang")], st["why"]
    set_ist(hass, ELW, 22.1)
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert len([e for e in logs(mgr, "Automatik") if e["text"].startswith("Abfang")]) == 1, st["why"]


# ---------------------------------------------------------------- 0.6.13: Plan gemeinsam prüfen, Tageszeile, Kontakte, Heizkurve

def put(hass, mgr, pcts):
    for v, p in pcts.items():
        hass.states.async_set(KNX_DEFAULT[v], str(p))
        mgr.data["knx_set"][str(v)] = mgr.data["knx_last"][str(v)] = float(p)


async def test_0613_throttles_of_one_step_share_the_reserve(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Jeder Kreis für sich durfte bis an die Grenze, zusammen lagen sie darunter. Jetzt teilen sie die Reserve."""
    import math
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(50.0, 50.0, 50.0), u=1.0, base=1.0, ist=22.0)
    start = {2: 50.0, 3: 50.0, 4: 50.0}
    limit = math.floor(mgr.total_share() * 100) - 1
    mgr.set_safety({"min_total": limit})
    plan = {2: 30.0, 3: 30.0, 4: 30.0}
    alone = {v: mgr._safe_plan({v: p}, "Test", dry=True)[0][v] for v, p in plan.items()}
    assert all(alone[v] < start[v] for v in plan)                        # einzeln geprüft darf jeder drosseln …
    put(hass, mgr, alone)
    assert mgr.total_share() * 100 < limit                               # … und zusammen wäre es zu wenig gewesen
    put(hass, mgr, start)
    allowed, why = mgr._safe_plan(plan, "Automatik")
    assert set(why) == {2, 3, 4} and all("Gesamtdurchfluss" in x for x in why.values())
    assert all(plan[v] < allowed[v] <= start[v] for v in plan)
    put(hass, mgr, allowed)
    assert mgr.total_share() * 100 >= limit - 1e-6
    assert len([e for e in logs(mgr, "Sicherheit") if "Automatik wollte" in e["text"]]) == 3
    # öffnen geht immer, und ohne Grenze bleibt der Plan, wie er ist
    assert mgr._safe_plan({2: 80.0, 3: 20.0}, "Test", dry=True)[0][2] == 80.0
    mgr.set_safety({"min_total": 0})
    assert mgr._safe_plan(plan, "Test", dry=True) == (plan, {})


async def test_0613_automatic_step_keeps_the_total_flow(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Derselbe Fall über die Automatik: drei Kreise der ELW drosseln in einem Schritt."""
    import math
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(50.0, 50.0, 50.0), u=1.0, base=1.0, ist=22.0)
    mgr.settings["tolerance"] = 0.1
    st = mgr.data["auto"][ELW]
    st.update({"last": (t - timedelta(hours=10)).isoformat(), "last_dir": 1})
    mgr._room_trend = lambda slug, minutes=120: 0.0
    limit = math.floor(mgr.total_share() * 100) - 1
    mgr.set_safety({"min_total": limit})
    for _ in range(6):
        set_ist(hass, ELW, 23.0)
        t = await run(mgr, hass, t, 45, freezer=freezer)
        assert mgr.total_share() * 100 >= limit - 1e-6, st["why"]
    assert [e for e in logs(mgr, "Sicherheit") if "Gesamtdurchfluss" in e["text"]]


async def test_0613_opening_counts_only_when_confirmed(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """V4 ist auf 100 % gesendet, der Aktor meldet noch 30 %: diese Öffnung ist noch keine Reserve."""
    import math
    from custom_components.fbh_smart_balance.safety import share
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(50.0, 50.0, 30.0), u=1.0, base=1.0, ist=22.0)
    mgr.data["knx_set"]["4"] = 100.0
    assert mgr.flow(4, planned=True) == 1.0 and mgr._safe_flow(4) == mgr.vcurve(4).u(30.0) < 1.0
    real = share([(mgr.weight(v), mgr._safe_flow(v)) for v in VALVES if v not in mgr.excluded()]) * 100
    assert mgr.total_share() * 100 > real
    mgr.set_safety({"min_total": math.ceil(real)})                       # bestätigt ist die Grenze schon erreicht
    allowed, why = mgr._safe_plan({2: 30.0}, "Test", dry=True)
    assert allowed[2] == 50.0 and "Grenze" in why[2]


async def test_0613_day_entry_without_counter_does_not_stop_the_automatic(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Ein Stellschritt legte die Tageszeile ohne 'vln' an: die nächste Messung im Heizbetrieb brach mit KeyError ab."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    mgr.data["day"][ELW] = {"dev": 0.0, "n": 0, "vl": 0.0, "steps": 1}   # so stand es nach einem Schritt im Speicher
    mgr.data["auto"][ELW]["chk"] = None
    t = await run(mgr, hass, t, 20, freezer=freezer)
    d = mgr.data["day"][ELW]
    assert d["vln"] >= 3 and d["steps"] >= 1 and mgr.data["auto"][ELW]["chk"] is not None
    # und ein Schritt legt sie jetzt vollständig an
    mgr.data["day"].pop(ELW)
    mgr._day_entry(ELW)["steps"] += 1
    assert mgr.data["day"][ELW]["vln"] == 0 and mgr.data["day"][ELW]["cm"] == 0


async def test_0613_daily_line_shows_time_below_the_band(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Ein Tagesmittel nahe 0 K verdeckt eine kalte Phase. Die Tageszeile nennt Zeit unter und über dem Band."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    mgr.settings["tolerance"] = 0.1
    t = (t + timedelta(days=1)).replace(hour=20, minute=0, second=0, microsecond=0)   # mitten am Tag, egal in welcher Zone
    t = await run(mgr, hass, t, 30, freezer=freezer)
    for temp, minutes in ((21.7, 90), (22.0, 60), (22.6, 30)):
        set_ist(hass, ELW, temp)
        t = await run(mgr, hass, t, minutes, freezer=freezer)
    d = dict(mgr.data["day"][ELW])
    # im Test läuft am Ende jedes Abschnitts zusätzlich der eigene Zeitgeber der Integration: eine Messung mehr
    assert d["cold"] in (18, 19) and d["cm"] == d["cold"] and d["warm"] in (6, 7) and d["cr"] == 0, d
    set_ist(hass, ELW, 22.0)
    t = await run(mgr, hass, t + timedelta(hours=24), 10, freezer=freezer)
    line = [e for e in logs(mgr, "Kennzahl") if e["raum"] == "Wohnzimmer ELW"][-1]["text"]
    assert (f"{d['cold'] * 5} min unter dem Regelband (längste Kältephase {d['cm'] * 5} min), "
            f"{d['warm'] * 5} min darüber") in line, line
    assert mgr.data["day"][ELW]["cold"] == 0


async def test_0613_contact_that_stops_reporting_is_said_once(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Ein nicht erreichbarer Kontakt sah aus wie ein geschlossenes Fenster. Jetzt steht es im Protokoll und im Panel."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    door, roof = WINDOWS[ELW]
    assert mgr.window_state(ELW) == "closed" and mgr.window_open(ELW) is False and mgr.window_state("thea") is None
    hass.states.async_set(roof, "unavailable")
    assert mgr.window_state(ELW) == "unknown" and mgr.window_open(ELW) is False
    t = await run(mgr, hass, t, 5, freezer=freezer)
    said = lambda: [e for e in logs(mgr, "Auffällig") if "Fensterkontakt" in e["text"] and e["raum"] == "Wohnzimmer ELW"]  # noqa: E731
    assert not said()                                                    # kurz weg (Neustart): kein Eintrag
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert len(said()) == 1 and roof in said()[0]["text"] and door not in said()[0]["text"]
    assert not mgr.airing(ELW)                                           # und die Automatik wartet nicht darauf
    head, data = rows(cfgdir)
    assert data[-1]["wohnzimmer_elw_fenster"] == "?" and data[-1]["thea_fenster"] == ""
    assert data[-1]["grenze_durchfluss"] == "0" and 0 < int(data[-1]["durchfluss_bestaetigt"]) <= 100
    assert data[-1]["verdichter"] == "" and data[-1]["heizkennlinie"] == "" and "kontakt_schlafbereich_elw" in head   # ohne Zähler leer
    snap = {r["slug"]: r for r in mgr.snapshot()["rooms"]}
    assert snap[ELW]["window_state"] == "unknown" and snap[ELW]["window"] is False
    hass.states.async_set(door, "on")                                    # ein bestätigt offenes Fenster hat Vorrang
    assert mgr.window_state(ELW) == "open"
    hass.states.async_set(door, "off")
    hass.states.async_set(roof, "off")
    t = await run(mgr, hass, t, 10, freezer=freezer)
    assert [e for e in logs(mgr, "Lüften") if "meldet wieder" in e["text"]] and len(said()) == 1


async def test_0613_open_contact_that_fails_does_not_hang(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Fenster offen, dann fällt der Kontakt aus: das Lüften endet nach 45 min, die Automatik regelt wieder."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(17.0, 17.0, 29.0), u=0.0, base=0.77, ist=22.0)
    mgr.data["auto"][ELW]["steady"] = [0.77, t.isoformat()]
    door, roof = WINDOWS[ELW]
    t = await run(mgr, hass, t, 30, freezer=freezer)
    hass.states.async_set(door, "on")
    set_ist(hass, ELW, 20.5)
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.airing(ELW)
    hass.states.async_set(door, "unavailable")
    t = await run(mgr, hass, t, 90, freezer=freezer)
    assert not mgr.airing(ELW)
    assert [e for e in logs(mgr, "Auffällig") if "zuletzt auf offen" in e["text"]]
    assert mgr.pct(4) > 29                                               # zu kalt: es wird wieder geöffnet


async def test_0613_contact_of_the_second_zone_room_counts(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Ein Kontakt, der nur an der Diele eingetragen ist, galt für die offene Zone nicht."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    assert mgr.window_state("wohnzimmer") is None
    mgr.set_settings({"windows": {"diele_wohnzimmer": "binary_sensor.fenster_diele"}})
    hass.states.async_set("binary_sensor.fenster_diele", "off")
    assert mgr.window_state("wohnzimmer") == "closed" and mgr.window_state("diele_wohnzimmer") == "closed"
    hass.states.async_set("binary_sensor.fenster_diele", "on")
    t = await run(mgr, hass, t, 15, freezer=freezer)
    assert mgr.airing("wohnzimmer") and mgr.airing("diele_wohnzimmer")
    assert "Lüften" in mgr.data["auto"]["eg_offen"]["why"]


def _eval_rows(soll_then, temp, changed_at=None, soll_after=None, temp_after=None):
    out = []
    for k in range(24):
        late = changed_at is not None and k >= changed_at
        out.append({"t": 3000 + k, "heat": 1.0, "vl": 31.0, "out": 5.0, "pv": 0.0,
                    "T": {"thea": temp_after if late else temp, "kueche": 20.0, "buero_fia": 20.0},
                    "u": {"thea": 1.0, "kueche": 0.6, "buero_fia": 0.5},
                    "S": {"thea": soll_after if late else soll_then, "kueche": 20.0, "buero_fia": 20.0}})
    return out


async def test_0613_heating_curve_uses_the_soll_of_that_hour(hass: HomeAssistant, cfgdir):
    """22.12.: ELW von 22 auf 21,5 °C gestellt, und der Raum war rückwirkend für den ganzen Tag '0,5 K zu warm'."""
    _, mgr = await setup(hass)
    mgr.settings["tolerance"] = 0.1
    for slug in ("thea", "kueche", "buero_fia"):
        mgr.set_soll(slug, 20.0)
    mgr.data["hist"] = _eval_rows(20.5, 20.5)                # Thea stand den ganzen Tag genau am damaligen Soll 20,5
    mgr._eval_curve(dt_util.utcnow())
    ev = mgr.snapshot()["curve_eval"]
    thea = next(u for u in ev["units"] if u["unit"] == "thea")
    assert thea["dev"] == 0.0 and ev["verdict"] == "passt", ev["text"]
    for h in mgr.data["hist"]:
        h.pop("S")                                           # Stunden von vor dem Update: wie bisher das heutige Soll
    mgr._eval_curve(dt_util.utcnow())
    assert mgr.snapshot()["curve_eval"]["verdict"] == "hoch"


async def test_0613_no_hasty_verdict_after_a_soll_change(hass: HomeAssistant, cfgdir):
    """Soll vor 6 h angehoben, der Raum ist noch auf dem Weg: daraus folgt kein 'Vorlauf anheben'."""
    _, mgr = await setup(hass)
    mgr.settings["tolerance"] = 0.1
    for slug in ("thea", "kueche", "buero_fia"):
        mgr.set_soll(slug, 20.0)
    mgr.set_soll("thea", 21.5)
    mgr.data["hist"] = _eval_rows(20.0, 20.0, changed_at=18, soll_after=21.5, temp_after=20.3)
    mgr._eval_curve(dt_util.utcnow())
    ev = mgr.snapshot()["curve_eval"]
    assert ev["verdict"] == "passt" and next(u for u in ev["units"] if u["unit"] == "thea")["dev"] == 0.0, ev["text"]
    mgr.data["hist"] = _eval_rows(20.0, 20.0, changed_at=6, soll_after=21.5, temp_after=20.3)
    mgr._eval_curve(dt_util.utcnow())                        # 18 h später immer noch 1,2 K zu kalt: das zählt
    assert mgr.snapshot()["curve_eval"]["verdict"] == "tief"


async def test_0613_hourly_row_keeps_the_soll(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    t = await run(mgr, hass, t, 130, freezer=freezer)
    assert mgr.data["hist"][-1]["S"][ELW] == 22.0 and mgr.data["hist"][-1]["S"]["buero_fia"] == 19.0


async def test_0613_five_circuits_and_a_flow_sensor_that_drops_out(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Die offene Zone mit fünf Kreisen, und ein Volumenstrom-Sensor, der zwischen zwei Schritten ausfällt."""
    import math
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    start = zone_like_1812(hass, mgr)
    limit = math.floor(mgr.total_share() * 100) - 2
    mgr.set_safety({"min_total": limit})
    plan = {v: p - 30.0 for v, p in start.items()}
    allowed, why = mgr._safe_plan(plan, "Automatik")
    assert set(why) == set(plan) and all(plan[v] < allowed[v] < start[v] for v in plan), (allowed, why)
    assert max(start[v] - allowed[v] for v in plan) - min(start[v] - allowed[v] for v in plan) <= 1   # alle fünf gleich weit
    put(hass, mgr, allowed)
    assert mgr.total_share() * 100 >= limit - 1e-6
    put(hass, mgr, start)
    mgr.set_safety({"min_total": 10, "flow_entity": "sensor.wp_volumenstrom", "flow_min": 600})
    hass.states.async_set("sensor.wp_volumenstrom", "900")
    assert mgr._safe_plan(plan, "Automatik") == (plan, {})               # Sensor da und über der Grenze: erlaubt
    hass.states.async_set("sensor.wp_volumenstrom", "unavailable")       # fällt vor dem nächsten Schritt aus
    allowed, why = mgr._safe_plan(plan, "Automatik")
    assert allowed == start and set(why) == set(plan)
    assert "Volumenstrom der Wärmepumpe unbekannt" in logs(mgr, "Sicherheit")[-1]["text"]
    assert mgr._safe_plan({v: p + 10.0 for v, p in start.items()}, "Automatik")[1] == {}   # öffnen geht trotzdem


# ---------------------------------------------------------------- 0.6.14: Verdichter, Werte der Wärmepumpe, Kennlinien-Schwelle

POWER = "sensor.heizung_gesamtleistung"


async def test_0614_compressor_starts_from_the_power_meter(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Die Weishaupt hat keinen Startzähler: Starts und Laufzeit kommen aus dem Stromzähler der Heizung."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    assert mgr.data.get("comp", {}).get("on") is None                    # kein Zähler: nichts bekannt
    t = (t + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    freezer.move_to(t)

    async def power(watts, minutes=0, seconds=0):
        nonlocal t
        end = t + timedelta(minutes=minutes, seconds=seconds)
        while end - t > timedelta(minutes=5):                            # dazwischen misst die App alle 5 min
            t += timedelta(minutes=5)
            freezer.move_to(t)
            mgr._comp_update(mgr._num(POWER), t)
        t = end
        freezer.move_to(t)
        hass.states.async_set(POWER, str(watts))
        await hass.async_block_till_done()

    await power(800)
    c = mgr.data["comp"]
    assert c["on"] is True and c["starts"] == 0                          # nach einem Neustart: läuft schon, kein Start
    await power(820, minutes=30)
    await power(40, minutes=10)
    await power(41, seconds=30)
    assert c["on"] is True                                               # 30 s unter der Schwelle: noch kein Stopp
    await power(820, seconds=20)
    assert c["on"] is True and c["starts"] == 0 and "low" not in c       # nach 50 s zurück: Messfehler
    await power(40, minutes=20)
    await power(42, minutes=5)
    assert c["on"] is False and abs(c["run_s"] - 3650) < 2 and c["short"] is None   # erster Lauf: Beginn unbekannt
    await power(250, minutes=10)
    assert c["on"] is False                                              # zwischen den Schwellen: bleibt, wie es war
    await power(700, minutes=25)
    assert c["on"] is True and c["starts"] == 1
    await power(40, minutes=42)
    await power(40.5, minutes=2)
    assert c["on"] is False and c["short"] == 42 * 60
    await power(900, minutes=10)
    await power(50, minutes=15)
    await power(900, minutes=3)                                          # 3 min aus, dazwischen keine Meldung
    assert c["on"] is True and c["starts"] == 3 and c["short"] == 15 * 60
    assert abs(c["run_s"] - (3650 + 42 * 60 + 15 * 60)) < 2
    hass.states.async_set(DEFAULT_HEATING, "heatpump_operationmode_defrost")
    t = await run(mgr, hass, t, 10, freezer=freezer)
    hass.states.async_set(DEFAULT_HEATING, HEAT)
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert c["defrost"] == 1
    head, data = rows(cfgdir)
    assert data[-1]["verdichter"] == "1" and data[-1]["verdichter_starts_heute"] == "3"
    assert int(data[-1]["verdichter_laufzeit_heute"]) == round(c["run_s"] / 60)
    assert mgr.snapshot()["comp"]["starts"] == 3 and mgr.snapshot()["comp"]["short_min"] == 15
    t = await run(mgr, hass, t + timedelta(hours=24), 5, freezer=freezer)
    line = [e for e in logs(mgr, "Kennzahl") if "Verdichter" in e["text"]][-1]["text"]
    assert "Verdichter 3 Starts" in line and "kürzester Lauf 15 min" in line and "1 Abtauungen" in line, line
    assert mgr.data["comp"]["starts"] == 0 and mgr.data["comp"]["on"] is True   # neuer Tag, er läuft weiter
    ran = mgr.data["comp"]["run_s"]
    mgr._comp_update(900.0, t + timedelta(minutes=20))                   # 20 min ohne jede Messung (Neustart)
    assert mgr.data["comp"]["run_s"] - ran == 900                        # davon zählen höchstens 15 min als Laufzeit


async def test_0614_heat_pump_values_are_written(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    hass.states.async_set("number.wh_heizkreis_evoblock_heizkennlinie", "0.7")
    hass.states.async_set("sensor.wh_heizkreis_evoblock_raumsolltemperatur", "22.5")
    hass.states.async_set("select.wh_system_evoblock_systembetriebsart", "sys_operationmode_heating")
    hass.states.async_set("binary_sensor.hmip_shutter_contact_tur_2", "on")
    hass.states.async_set("sensor.esphome_heizungskeller_vorlauf_fu_bodenheizung", "unavailable")
    before = (mgr.window_state(ELW), mgr.airing(ELW))
    t = await run(mgr, hass, t, 10, freezer=freezer)
    head, data = rows(cfgdir)
    row = data[-1]
    assert row["heizkennlinie"] == "0,70" and row["wp_raumsoll"] == "22,5" and row["esp_vorlauf_fbh"] == ""
    assert row["wp_systembetriebsart"] == "sys_operationmode_heating" and row["kontakt_schlafbereich_elw"] == "on"
    assert (mgr.window_state(ELW), mgr.airing(ELW)) == before            # nur mitgeschrieben, die Regelung beachtet ihn nicht


async def test_0614_statistics_never_stop_the_automatic(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)

    def broken(*args):
        raise KeyError("vln")
    mgr._day_tick = broken
    mgr._comp_tick = broken
    mgr.data["auto"][ELW]["chk"] = None
    t = await run(mgr, hass, t, 20, freezer=freezer)
    assert mgr.data["auto"][ELW]["chk"] is not None and "Fehler" not in mgr.data["auto"][ELW]["why"]


async def test_0614_room_curve_only_from_a_model_that_explains_the_room(hass: HomeAssistant, cfgdir, hass_storage,
                                                                         freezer, monkeypatch):
    """27.12. 11:02: 'voll ab 30 %' für die ELW bei Güte 0,16 statt 0,12. Das ist Rauschen, keine Kennlinie."""
    from custom_components.fbh_smart_balance import manager as mod
    from custom_components.fbh_smart_balance.control import Curve
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=22.0)
    before = {v: mgr.vcurve(v).as_dict() for v in (2, 3, 4)}
    result = {"r2": (0.16, 0.12)}

    def fake(hours, unit, *args):
        if unit != ELW:
            return None, 0.0, 0.0, "nicht geprüft"
        return Curve(20.0, 30.0, 0.5, "Raumreaktion"), result["r2"][0], result["r2"][1], ""
    monkeypatch.setattr(mod, "curve_from_room", fake)
    await mgr._curve_job()
    assert {v: mgr.vcurve(v).as_dict() for v in (2, 3, 4)} == before
    assert "zu ungenau" in mgr.data["vcurve"]["3"]["room_check"] and "0,16" in mgr.data["vcurve"]["3"]["room_check"]
    assert not [e for e in logs(mgr, "Kennlinie") if "Raumreaktion übernommen" in e["text"]]
    result["r2"] = (0.37, 0.32)                                          # 23.12.: auch das reichte nicht
    await mgr._curve_job()
    assert mgr.vcurve(3).src != "Raumreaktion"
    result["r2"] = (0.62, 0.40)                                          # das Modell erklärt den Raum: übernehmen
    await mgr._curve_job()
    assert mgr.vcurve(3).src == "Raumreaktion" and mgr.vcurve(3).p1 == 50   # übernommen, aber "voll offen" nie unter 50 %
    assert [e for e in logs(mgr, "Kennlinie") if "Raumreaktion übernommen" in e["text"]]


# ---------------------------------------------------------------- 0.6.14: "voll offen" nie unter 50 %

async def test_0614_stored_curves_are_raised_once(hass: HomeAssistant, cfgdir, hass_storage):
    """Was schon im Speicher steht (V2 'voll ab 5 %', V7 'voll ab 20 %'), gilt ab dem Start mit 50 %."""
    from custom_components.fbh_smart_balance.control import Curve
    storage_050(hass_storage)
    knx_backend(hass, {e: 50.0 for e in KNX_DEFAULT.values()})
    hass_storage[f"{DOMAIN}_v2"]["data"]["vcurve"] = {
        "2": {"active": Curve(0, 5, 0.3, "Betrieb", 0.06).as_dict()},
        "7": {"active": Curve(0, 20, 0.5, "Betrieb", 0.03).as_dict(), "cand": Curve(0, 25, 0.3, "Lernlauf", 0.05).as_dict()},
        "11": {"active": Curve(0, 65, 0.8, "Betrieb", 0.04).as_dict()},
    }
    auto = hass_storage[f"{DOMAIN}_v2"]["data"]["auto"]
    auto["thea"].update({"base": 0.75, "steady": [0.9, "2026-12-27T10:00:00+00:00"], "acc": [7.5, 10, 0],
                         "holds": {"3": {"out": 3.0, "weiche": 30.0, "u": 0.75, "n": 4, "t": "2026-12-27T10:00:00+00:00"}}})
    kueche = dict(auto["kueche"])
    _, mgr = await setup(hass, preset=True)
    # Gelerntes meint Stellwerte: Grundstellung 75 % hieß mit „voll ab 20 %“ 11 %, also Mindest-Stellwert 21 %.
    # Ohne Umrechnung hieße dieselbe Zahl mit „voll ab 50 %“ 28 %
    th = mgr.data["auto"]["thea"]
    assert mgr._plan([7], th["base"], {})[7] == 21 and 0.6 < th["base"] < 0.66, th["base"]
    assert mgr._plan([7], th["holds"]["3"]["u"], {})[7] == 21 and mgr._plan([7], th["acc"][0] / th["acc"][1], {})[7] == 21
    assert 15 <= mgr._plan([7], th["steady"][0], {})[7] <= 21 + 1     # 90 % hieß 16 % → Mindest-Stellwert
    assert mgr.data["auto"]["kueche"].get("base") == kueche.get("base")     # Küche (V13) ohne geänderte Kennlinie
    note = [e for e in logs(mgr, "Kennlinie") if "unter 50 %" in e["text"]]
    assert len(note) == 1 and "V2 (bisher 5 %)" in note[0]["text"] and "V7 (bisher 20 %)" in note[0]["text"]
    assert "V11" not in note[0]["text"] and mgr.data["full_floor"] is True
    assert mgr.data["vcurve"]["2"]["active"]["p1"] == 50 and mgr.vcurve(2).p1 == 50 and mgr.vcurve(2).g == 0.3
    assert mgr.vcurve(7).p1 == 50 and mgr.vcurve(11).p1 == 65
    assert mgr.vcurve(2).u(17) < 0.8                                     # bei 17 % nicht mehr "voll"
    # und was später noch so hereinkommt, wird beim Lesen genauso behandelt
    mgr.data["vcurve"]["3"] = {"active": Curve(20, 30, 0.5, "Raumreaktion").as_dict()}
    assert mgr.vcurve(3).p1 == 50 and mgr.vcurve(3).p0 == 20
    view = next(v for v in mgr.snapshot()["valves"] if v["id"] == 3)["vcurve"]
    assert "voll ab 50 %" in view["text"]


async def test_0614_valve_at_the_minimum_is_not_fully_open(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """24.12.: Thea 0,2 K zu kalt, V7 bei 21 %, Kennlinie 'voll ab 20 %'. Die App meldete 'voll offen' und wartete.
    Jetzt öffnet die normale Automatik, ohne den Umweg über den Versuch."""
    mgr, t, st = await thea_like_2412(hass, hass_storage, freezer, pct=21.0, full=20.0)
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.pct(7) > 21 and "voll offen" not in st["why"] and "over" not in st, st["why"]
    assert not [e for e in logs(mgr, "Automatik") if e["text"].startswith("Weiter öffnen")]
    for _ in range(16):                                                  # bis 50 % regelt sie selbst und zügig …
        if mgr.pct(7) >= 50:
            break
        t = await run(mgr, hass, t, 15, freezer=freezer)
    assert mgr.pct(7) == 50 and not [e for e in logs(mgr, "Automatik") if e["text"].startswith("Weiter öffnen")]
    t = await run(mgr, hass, t, 150, freezer=freezer)                    # … darüber entscheidet der Versuch am Raum
    assert mgr.pct(7) == 60 and [e for e in logs(mgr, "Automatik") if e["text"].startswith("Weiter öffnen")]


async def test_0614_fits_cannot_claim_full_below_50(hass: HomeAssistant, cfgdir):
    """V2 am 27.12.: Rücklauf 23,5 °C bei 15 % und 23,4 °C bei 50 %. Daraus wurde 'voll ab 5 %'."""
    from custom_components.fbh_smart_balance.control import Curve, FULL_MIN_PCT, curve_from_points
    v2 = [(15, 23.5, 11.3), (20, 22.9, 9.6), (25, 23.8, 10.6), (30, 23.9, 10.3), (35, 23.5, 8.7), (40, 23.6, 9.0),
          (45, 23.1, 9.2), (50, 23.4, 9.6)]
    curve, why, pts = curve_from_points([{"pct": p, "rl": rl, "sp": sp, "ist": 21.9} for p, rl, sp in v2], Curve())
    assert curve is None or curve.p1 >= FULL_MIN_PCT
    assert curve is not None or why                                      # und wenn nichts geht, steht der Grund da
    slope = [(20, 24.0, 10.0), (30, 25.0, 9.0), (40, 26.0, 8.0), (50, 27.0, 7.0), (60, 27.6, 6.4), (70, 27.6, 6.4)]
    curve, why, _ = curve_from_points([{"pct": p, "rl": rl, "sp": sp, "ist": 21.0} for p, rl, sp in slope], Curve())
    assert curve is not None and curve.p1 >= FULL_MIN_PCT, why           # eine echte Steigung wird weiter gelernt


# ---------------------------------------------------------------- 0.7.0: Bilanz, Lernkern, Heizkurven-Bewertung

from custom_components.fbh_smart_balance import learn as lk_core  # noqa: E402
from custom_components.fbh_smart_balance.bilanz import (  # noqa: E402
    BILANZ_COLS, BILANZ_IMPORT, BILANZ_LOAD, BILANZ_STROM, BILANZ_STROM_TAG, BILANZ_WAERME_TAG)
from custom_components.fbh_smart_balance.learn_ha import ENT_HEAT_W, ENT_WEICHE, LK_KEY  # noqa: E402
from custom_components.fbh_smart_balance.control import Curve as Curve07  # noqa: E402


def _energy(hass, strom=None, waerme=None, imp=None, load=None):
    for entity, val in ((BILANZ_STROM, strom), (BILANZ_WAERME_TAG, waerme), (BILANZ_IMPORT, imp), (BILANZ_LOAD, load)):
        if val is not None:
            hass.states.async_set(entity, str(val))


async def test_070_bilanz_collects_power_grid_share_and_heat(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    freezer.move_to("2026-12-29 09:02:00+00:00")
    _energy(hass, strom=863.0, waerme=40, imp=400, load=1000)
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    _energy(hass, strom=863.5, waerme=43)                      # 0,5 kWh Strom bei 40 % Netz, 3 kWh Wärme
    t = await run(mgr, hass, t, 5, freezer=freezer)
    _energy(hass, strom=864.0, waerme=45, imp=0, load=1200)    # 0,5 kWh ganz vom Dach (PV oder Akku)
    t = await run(mgr, hass, t, 5, freezer=freezer)
    day = mgr.snapshot()["bilanz"]["1d"]
    assert (day["power"], day["grid"], day["pv"], day["heat"], day["env"]) == (1.0, 0.2, 0.8, 5.0, 4.0), day
    assert day["az"] == 5.0 and day["pv_share"] == 80 and day["per"] == "je Stunde" and len(day["bars"]) == 24
    hour = dt_util.as_local(t).hour
    assert day["bars"][hour] == [0.2, 0.8] and sum(b[0] + b[1] for b in day["bars"]) == 1.0
    # Zählerfehler und Neustart des Zählers zählen nicht, der tägliche Wärmezähler beginnt neu
    _energy(hass, strom=1500.0, waerme=2)
    t = await run(mgr, hass, t, 5, freezer=freezer)
    day = mgr.bilanz_view()["1d"]
    assert day["power"] == 1.0 and day["heat"] == 7.0, day
    _energy(hass, strom=1500.4)
    hass.states.async_set(BILANZ_IMPORT, "unavailable")       # Netzanteil fehlt: kurz gilt der letzte (0 %) weiter …
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert mgr.bilanz_view()["1d"]["grid"] == 0.2
    t = await run(mgr, hass, t, 20, freezer=freezer)
    _energy(hass, strom=1500.8)                                # … nach 15 min ohne Wert zählt alles als Netz
    t = await run(mgr, hass, t, 5, freezer=freezer)
    day = mgr.bilanz_view()["1d"]
    assert day["power"] == 1.8 and day["grid"] == 0.6, day
    week, month = mgr.bilanz_view()["7d"], mgr.bilanz_view()["30d"]
    assert len(week["bars"]) == 7 and len(month["bars"]) == 30 and week["days"] == 1 and week["want"] == 7
    assert week["range"].startswith("seit ") and week["bars"][-1] == [0.6, 1.2] and week["power"] == 1.8
    assert week["x"][-1] == dt_util.as_local(t).strftime("%d.%m.")
    head, data = rows(cfgdir)
    assert all(c in head for c in BILANZ_COLS + ["netz_bezug", "haus_leistung", "strom_zaehler"])
    last = [r for r in data if r["typ"] == "Messung"][-1]
    assert last["bilanz_strom_heute"] == "1,80" and last["bilanz_netz_heute"] == "0,60" and last["netzanteil"] == "100"
    assert last["strom_zaehler"] == "1500,800" and last["haus_leistung"] == "1200"
    assert all(len(r) == len(head) for r in data)             # keine Zeile mit verschobenen Spalten


async def test_070_bilanz_keeps_35_days_and_survives_a_missing_counter(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    freezer.move_to("2026-12-29 09:02:00+00:00")
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    b = mgr._bilanz_state()
    for d in range(1, 60):
        day = (dt_util.as_local(t) - timedelta(days=d)).strftime("%Y-%m-%d")
        b["h"][f"{day}T12"] = [20.0, 15.0, 110.0]
    b["last"].pop("pruned", None)
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert len({k[:10] for k in b["h"]}) <= 36 and min(b["h"]) >= (dt_util.as_local(t) - timedelta(days=35)).strftime("%Y-%m-%d")
    month = mgr.bilanz_view()["30d"]
    assert month["days"] == 29 and month["power"] == 580.0 and month["az"] == 5.5 and month["pv_share"] == 25
    assert "–" in month["range"] and mgr.bilanz_view()["7d"]["days"] == 6
    # kein durchzählender Zähler: der Tageszähler springt ein, ohne dass die beiden voneinander abgezogen werden
    hass.states.async_set(BILANZ_STROM_TAG, "12.0")
    t = await run(mgr, hass, t, 5, freezer=freezer)
    hass.states.async_set(BILANZ_STROM_TAG, "12.3")
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert mgr.bilanz_view()["1d"]["power"] == 0.3
    hass.states.async_set(BILANZ_STROM, "900.0")
    t = await run(mgr, hass, t, 5, freezer=freezer)
    assert mgr.bilanz_view()["1d"]["power"] == 0.3            # Wechsel der Quelle: kein Sprung um 888 kWh


async def test_070_every_step_is_predicted_and_checked(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    """Ein Stellschritt in der ELW: drei Stunden später steht im Protokoll, was der Raum daraus gemacht hat."""
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(17.0, 17.0, 25.0), ist=21.5)
    mgr.set_soll(ELW, 21.5)
    mgr.data["auto"][ELW]["on"] = False                        # hier stellt der Test, nicht die Automatik
    t = await run(mgr, hass, t, 5, freezer=freezer)
    mgr.data[LK_KEY]["steps"][ELW] = []                        # was das Einrichten des Tests verstellt hat, zählt nicht
    mgr._lk_pend.clear()
    t = await run(mgr, hass, t, 200, freezer=freezer)          # gut drei Stunden ruhig: Trend 0

    def checked():
        return [r for r in rows(cfgdir)[1] if r["typ"] == "Prüfung"]

    assert not checked() and mgr.data[LK_KEY]["steps"].get(ELW) == []
    for v in (2, 3, 4):
        hass.states.async_set(KNX_DEFAULT[v], "50.0")
        mgr.data["knx_set"][str(v)] = mgr.data["knx_last"][str(v)] = 50.0
    t = await run(mgr, hass, t, 5, freezer=freezer)
    steps = mgr.data[LK_KEY]["steps"][ELW]
    assert len(steps) == 1 and 0.25 < steps[0][1] < 0.35, steps      # 17/17/25 → 50/50/50 nach Auslegungsmenge
    for k in range(36):
        set_ist(hass, ELW, round(21.5 + 0.3 * min(1.0, (k + 1) / 36), 2))
        t = await run(mgr, hass, t, 5, freezer=freezer)
        if k == 33:
            assert not checked()                               # noch keine vollen drei Stunden
    t = await run(mgr, hass, t, 10, freezer=freezer)
    checks = checked()
    assert not logs(mgr, "Prüfung")                            # steht in der Datei, füllt aber nicht das Protokoll der App
    assert len(checks) == 1 and checks[0]["raum"] == "Wohnzimmer ELW" and "liegt +0,2" in checks[0]["text"], checks   # 0,3 K, geglättet
    assert "lernt noch (1 von 8" in checks[0]["text"]
    rec = mgr.data[LK_KEY]["resp"][ELW]["rec"]
    assert len(rec) == 1 and 0.25 < rec[0][1] < 0.33 and abs(rec[0][3] - steps[0][1] * 0.5) < 0.01, rec   # 6 h: halb da
    # während Warmwasser gestellt: der Schritt sagt nichts über den Raum und wird nicht gelernt
    hass.states.async_set(DEFAULT_HEATING, "heatpump_operationmode_hotwater")
    for v in (2, 3, 4):
        hass.states.async_set(KNX_DEFAULT[v], "30.0")
        mgr.data["knx_set"][str(v)] = mgr.data["knx_last"][str(v)] = 30.0
    t = await run(mgr, hass, t, 30, freezer=freezer)
    hass.states.async_set(DEFAULT_HEATING, HEAT)
    t = await run(mgr, hass, t, 200, freezer=freezer)
    assert len(checked()) == 1 and len(mgr.data[LK_KEY]["resp"][ELW]["rec"]) == 1
    assert len(mgr.data[LK_KEY]["steps"][ELW]) == 2            # als Schritt bleibt er bekannt (für spätere Fenster)
    head, data = rows(cfgdir)
    last = [r for r in data if r["typ"] == "Messung"][-1]
    assert last[f"{ELW}_antwort_n"] == "0" and last[f"{ELW}_antwort_aktiv"] == "0" and last[f"{ELW}_oeffnung"] == "0,300"
    view = next(r for r in mgr.snapshot()["learn"]["rooms"] if r["unit"] == ELW)
    assert view["resp"]["records"] == 1 and not view["resp"]["active"] and view["name"] == "Wohnzimmer ELW"
    assert "schlafzimmer" not in [r["unit"] for r in mgr.snapshot()["learn"]["rooms"]]      # fremdbeheizt lernt nicht


def _proven(gain, lag=6):
    """State of a room response that has passed its test."""
    st = lk_core.resp_new()
    st["gain"] = {str(lag): gain}
    st["score"] = {str(lag): [[i * 6.0, 0.1, 0.3] for i in range(25)]}
    st["rec"] = [[i * 6.0, 0.1, 0.02, 0.03, 0.03, 0.03] for i in range(25)]
    assert lk_core.resp_decide(st) == "on"
    return st


async def test_070_proven_response_sets_step_size_and_wait(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    async def first_step(state):
        hass.data.pop(DOMAIN, None)
        mgr, t, st = await thea_like_2412(hass, hass_storage, freezer, pct=30.0, full=50.0)
        return mgr, t, st

    mgr, t, st = await first_step(None)
    assert mgr._lk_gain("thea", lambda u: mgr._plan([7], u, {}), 0.8) is None and mgr._lk_gap("thea", 0) == 0
    t = await run(mgr, hass, t, 60, freezer=freezer)
    plain = mgr.pct(7)
    auto = [e for e in logs(mgr, "Automatik") if e["text"].startswith("Trend")]
    assert plain > 30 and auto and "Raumantwort wird noch gelernt" in auto[-1]["text"], st["why"]
    # dieselbe Lage, aber der Raum hat gezeigt, dass er träge antwortet (2 K je volle Öffnung): größere Schritte
    for v in (7,):
        hass.states.async_set(KNX_DEFAULT[v], "30.0")
        mgr.data["knx_set"][str(v)] = mgr.data["knx_last"][str(v)] = 30.0
    mgr.data["log"].clear()
    mgr.data["auto"]["thea"].update({"u": None, "last": None, "chk": None})
    mgr.data[LK_KEY]["resp"]["thea"] = _proven(2.0, 12)
    factor, text = mgr._lk_gain("thea", lambda u: mgr._plan([7], u, {}), 0.8)
    assert mgr._lk_gain("thea", lambda u: mgr._plan([7], u, {}), 0.2) is None      # am Mindest-Stellwert: feste Schrittweite
    assert 1.0 < factor <= 2.0 and "0,20 K je 10 Punkte nach 12 h" in text
    assert mgr._lk_gap("thea", 0) == 180                       # zwölf Stunden Antwortzeit: drei Stunden zwischen Drosselschritten
    t = await run(mgr, hass, t, 60, freezer=freezer)
    learned = [e for e in logs(mgr, "Automatik") if e["text"].startswith("Gelernt")]
    assert learned and "gelernte Raumantwort" in learned[-1]["text"] and mgr.pct(7) > plain, (mgr.pct(7), plain, st["why"])
    # Grenzen: nie mehr als doppelt, nie weniger als halb so große Schritte wie mit der festen Zahl
    mgr.data[LK_KEY]["resp"]["thea"] = _proven(0.6)
    assert mgr._lk_gain("thea", lambda u: mgr._plan([7], u, {}), 0.8)[0] == 2.0
    mgr.data[LK_KEY]["resp"]["thea"] = _proven(9.5)
    assert mgr._lk_gain("thea", lambda u: mgr._plan([7], u, {}), 0.8)[0] == 0.5 and mgr._lk_gap("thea", 0) == 120
    mgr.data[LK_KEY]["resp"]["thea"]["active"] = False
    assert mgr._lk_gain("thea", lambda u: mgr._plan([7], u, {}), 0.8) is None


def _heat_hist(mgr, n=220, true=(0.0, 80.0, 1.0)):
    """Hourly rows in which the heat output follows the valves by a straight curve up to 80 %."""
    import random
    rnd = random.Random(7)
    valves = [v for v in VALVES if mgr.is_knx(v) and VALVES[v]["q"] is not None]
    hist = []
    for i in range(n):
        out = 6 + 4 * rnd.random()
        w = 35 - 0.7 * (out - 6)
        p = {v: float(rnd.choice([15, 21, 30, 40, 50, 60, 70])) for v in valves}
        temps = {r["slug"]: 21.0 + rnd.gauss(0, 0.2) for r in ROOMS}
        heat = sum(VALVES[v]["q"] * lk_core.shape(p[v], *true) * (w - temps[VALVES[v]["room"]]) for v in valves)
        hist.append({"t": 480000 + i, "heat": 0.5 if i % 12 == 7 else 1.0, "vl": w + 2, "out": out, "pv": 0.0,
                     "Q": round(8.0 * heat + 400 + rnd.gauss(0, 120)), "w": round(w, 2), "T": temps, "u": {}, "S": {},
                     "p": {str(v): p[v] for v in valves}, "f": {},
                     "uv": {str(v): round(mgr.vcurve(v).u(p[v]), 3) for v in valves}})
    return hist


async def test_070_heat_curve_takes_over_and_no_valve_moves(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(17.0, 21.0, 25.0), base=0.5, ist=21.5)
    mgr.set_soll(ELW, 21.5)
    before = {u: mgr._plan(mgr.unit_valves(u), float(st["base"]), {}) for u, st in mgr.data["auto"].items()
              if st.get("base") is not None and mgr.unit_knx(u)}
    assert before and mgr.vcurve(4).src == "Betrieb" and mgr._lk_heat_curve() is None
    mgr.data["hist"] = _heat_hist(mgr)
    await mgr._lk_heat_job()
    act = mgr.data[LK_KEY]["heat"]["active"]
    res = mgr.data[LK_KEY]["heat"]["res"]
    # gerade, ab 0 %, und innerhalb der Unschärfe so früh "voll offen" wie vertretbar (wahr sind hier 80 %)
    assert act and act["g"] == 1.0 and act["p0"] == 0.0 and 60.0 <= act["p1"] <= 80.0, mgr.data[LK_KEY]["heat"]
    assert res["r2"] >= res["top"] - lk_core.HEAT_TIE and res["r2"] > res["current"] + lk_core.HEAT_MARGIN
    assert all(mgr.vcurve(v).src == "Wärmemenge" and mgr.vcurve(v).p1 == act["p1"] for v in VALVES if mgr.is_knx(v))
    entry = [e for e in logs(mgr, "Kennlinie") if "aus der Wärmemenge gilt ab jetzt" in e["text"]]
    assert len(entry) == 1 and "kein Ventil" in entry[0]["text"] and "Gesamtdurchfluss liest sich jetzt" in entry[0]["text"]
    assert [e for e in logs(mgr, "Lernen") if "entscheidet ab jetzt" in e["text"]]
    # Gelerntes meint Stellwerte: jede Grundstellung fährt dieselben Prozente an wie vorher
    for unit, plan in before.items():
        now_plan = mgr._plan(mgr.unit_valves(unit), float(mgr.data["auto"][unit]["base"]), {})
        assert all(abs(now_plan[v] - plan[v]) <= 1.5 for v in plan), (unit, plan, now_plan)
    sent = dict(mgr.data["knx_set"])
    t = await run(mgr, hass, t, 30, freezer=freezer)
    assert mgr.data["knx_set"] == sent                         # Raum am Soll: der Wechsel allein stellt nichts
    # der Rücklauf ersetzt die Kennlinie nicht mehr, der Raumversuch darf "voll offen" weiter nach oben schieben
    mgr.data["vcurve"]["4"]["active"] = Curve07(0, 50, 0.3, "Betrieb").as_dict()
    assert mgr.vcurve(4).src == "Wärmemenge"
    mgr.data["vcurve"]["4"]["p1_min"] = {"p": 90.0, "t": t.isoformat()}
    assert mgr.vcurve(4).p1 == 90.0
    await mgr._lk_heat_job()                                   # nächste Prüfung: gilt schon, kein zweiter Eintrag
    assert len([e for e in logs(mgr, "Kennlinie") if "aus der Wärmemenge gilt ab jetzt" in e["text"]]) == 1
    heat = mgr.snapshot()["learn"]["heat"]
    assert heat["active"] and heat["curve"].startswith("gerade von 0 bis") and heat["r2"] > 0.5 and heat["n"] > 150
    head, data = rows(cfgdir)
    t = await run(mgr, hass, t, 5, freezer=freezer)
    head, data = rows(cfgdir)
    last = [r for r in data if r["typ"] == "Messung"][-1]
    assert last["wm_aktiv"] == "1" and last["wm_kennlinie"].startswith("0/") and last["V4_kennlinie"].startswith("0/90/")


async def test_070_heat_curve_runs_along_until_it_is_clearly_better(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    mgr.data["hist"] = _heat_hist(mgr, n=90)
    await mgr._lk_heat_job()
    heat = mgr.snapshot()["learn"]["heat"]
    assert not heat["active"] and heat["n"] < 150 and "Heizstunden" in heat["why"] and mgr.vcurve(4).src == "Betrieb"
    assert not logs(mgr, "Lernen")                             # unter 150 Stunden: kein Eintrag, nur der Stand
    # alte Stunden ohne Wärmeleistung (vor 0.7.0) zählen nicht und stören nicht
    mgr.data["hist"] = [{k: v for k, v in h.items() if k not in ("Q", "w", "uv")} for h in _heat_hist(mgr, n=300)]
    await mgr._lk_heat_job()
    assert mgr.snapshot()["learn"]["heat"]["n"] == 0 and mgr._lk_heat_curve() is None


async def test_070_hourly_row_keeps_heat_output_and_effect_per_valve(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    freezer.move_to("2026-12-29 09:02:00+00:00")
    hass.states.async_set(ENT_HEAT_W, "3100")
    hass.states.async_set(ENT_WEICHE, "31.5")
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    t = await run(mgr, hass, t, 125, freezer=freezer)
    row = mgr.data["hist"][-1]
    assert row["Q"] == 3100 and row["w"] == 31.5 and set(row["uv"]) >= {"2", "3", "4", "7"}
    assert 0.0 < row["uv"]["4"] <= 1.0 and row["uv"]["13"] == round(mgr.vcurve(13).u(mgr.pct(13)), 3)   # V13 stand still
    hours, q, units = mgr._lk_heat_hours()
    assert hours and hours[-1]["Q"] == 3100 and hours[-1]["p"][13] == mgr.pct(13) and 15 not in q and 4 in units[ELW]
    assert hours[-1]["T"][1] is not None and not hours[-1]["ww"]      # V1 rechnet mit der Diele, nicht mit der Zone


async def test_070_calm_block_becomes_a_holding_point(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer, pcts=(17.0, 21.0, 25.0), ist=21.5)
    mgr.set_soll(ELW, 21.5)
    mgr.data[LK_KEY]["heat"]["t"] = t.isoformat()             # die Wärmemengen-Prüfung ist hier nicht dran

    def block(start, temp_end=21.5, pct4=25.0):
        return [{"t": start + k, "heat": 1.0, "vl": 33.0, "w": 31.0, "out": 9.0, "pv": 800.0,
                 "T": {ELW: 21.5 + (temp_end - 21.5) * k / 5}, "S": {ELW: 21.5}, "u": {},
                 "p": {"2": 17.0, "3": 21.0, "4": pct4 if k < 3 else 25.0}, "f": {}} for k in range(6)]

    mgr.data["hist"] = block(600000)
    mgr._lk_hour(t)
    pts = mgr.data[LK_KEY]["hold"][ELW]["pts"]
    assert len(pts) == 1 and abs(pts[0][1] - mgr._lk_opening(ELW)) < 0.001 and abs(pts[0][2] - 12.5 / 9.5) < 0.01 and pts[0][3] == 0.8
    for bad in (block(600006, temp_end=22.0), block(600012, pct4=50.0), block(600018)[:5] + [dict(block(600018)[5], heat=0.4)],
                block(600025)):                                # Raum wandert, Ventil bewegt, Warmwasser, kein voller Block
        mgr.data["hist"] = bad
        mgr._lk_hour(t)
    assert len(mgr.data[LK_KEY]["hold"][ELW]["pts"]) == 1
    view = next(r for r in mgr.snapshot()["learn"]["rooms"] if r["unit"] == ELW)["hold"]
    assert view["points"] == 1 and not view["better"]


async def test_070_learners_never_stop_the_automatic(hass: HomeAssistant, cfgdir, hass_storage, freezer):
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=20.9)

    def boom(*a, **k):
        raise RuntimeError("Lerner kaputt")

    mgr._lk_tick = mgr._bilanz_tick = mgr._lk_hour = mgr._lk_gain = mgr._lk_cols = mgr.learn_view = boom
    t = await run(mgr, hass, t, 130, freezer=freezer)
    assert max(mgr.pct(v) for v in (2, 3, 4)) > 29, mgr.data["auto"][ELW]["why"]       # der kalte Raum wurde geöffnet
    snap = mgr.snapshot()
    assert snap["learn"] is None and snap["bilanz"] is not None and snap["rooms"]
    head, data = rows(cfgdir)
    assert all(len(r) == len(head) for r in data) and [r for r in data if r["typ"] == "Messung"][-1]["wm_stunden"] == ""


async def test_070_heating_verdict_from_the_learned_base(hass: HomeAssistant, cfgdir):
    """28.12.: nach einem Sonnentag 24 h gedrosselt, die App riet 'Vorlauf 3,0 K senken'. Gehalten hat das Wohnzimmer
    davor und danach nur voll offen."""
    _, mgr = await setup(hass)
    mgr.settings["tolerance"] = 0.1
    for slug in ("thea", "kueche", "buero_fia"):
        mgr.set_soll(slug, 20.0)
    hist = _eval_rows(20.0, 20.0)
    for h in hist:
        h["u"] = {"thea": 0.3, "kueche": 0.4, "buero_fia": 0.3}
    mgr.data["hist"] = hist
    mgr._eval_curve(dt_util.utcnow())
    ev = mgr.snapshot()["curve_eval"]
    assert ev["verdict"] == "hoch" and 0.5 <= ev["dvl"] <= 1.0 and "1,0 K senken" in ev["text"], ev["text"]   # nie mehr 3 K
    mgr.data["auto"]["thea"] = {"base": 1.0}                   # gelernt: Thea hält nur voll offen
    mgr._eval_curve(dt_util.utcnow())
    ev = mgr.snapshot()["curve_eval"]
    thea = next(u for u in ev["units"] if u["unit"] == "thea")
    assert ev["verdict"] == "passt" and ev["leit"] == "thea" and thea["need"] == 1.0 and thea["u"] == 0.3, ev["text"]
    # in den letzten Stunden bei offenen Ventilen zu kalt: im Tagesmittel wäre Luft, gesenkt wird trotzdem nicht
    mgr.data["auto"].pop("thea")
    for h in hist[-6:]:
        h["u"]["kueche"], h["T"]["kueche"] = 0.95, 19.6
    mgr._eval_curve(dt_util.utcnow())
    ev = mgr.snapshot()["curve_eval"]
    assert ev["verdict"] == "passt" and "nicht senken" in ev["text"] and "Küche" in ev["text"], ev["text"]
    # eine einzelne kalte Stunde (nach dem Lüften) sperrt nicht
    for h in hist[-6:-1]:
        h["T"]["kueche"] = 20.0
    mgr._eval_curve(dt_util.utcnow())
    assert mgr.snapshot()["curve_eval"]["verdict"] == "hoch"


async def test_070_two_days_of_operation_without_an_error(hass: HomeAssistant, cfgdir, hass_storage, freezer, caplog):
    """Alles zusammen über zwei Tage: Automatik, Bilanz, Lernkern, Stunden- und Tagesjobs. Kein Fehler im Log."""
    import logging
    freezer.move_to("2026-12-29 09:02:00+00:00")
    _energy(hass, strom=900.0, waerme=40, imp=600, load=900)
    hass.states.async_set(ENT_HEAT_W, "3000")
    hass.states.async_set(ENT_WEICHE, "31.0")
    mgr, t = await elw_setup(hass, hass_storage, freezer, ist=21.0)
    caplog.clear()
    strom, warm = 900.0, 40.0
    for k in range(2 * 24 * 12):
        strom += 0.07
        warm = warm + 0.4 if dt_util.as_local(t).hour or dt_util.as_local(t).minute > 5 else 0.0
        _energy(hass, strom=round(strom, 3), waerme=int(warm), imp=600 if k % 40 < 30 else 0)
        set_ist(hass, ELW, round(21.5 + 0.6 * ((k % 150) / 150 - 0.5), 2))        # der Raum pendelt um das Soll
        if k % 144 == 100:
            hass.states.async_set(DEFAULT_HEATING, "heatpump_operationmode_hotwater")
        elif k % 144 == 106:
            hass.states.async_set(DEFAULT_HEATING, HEAT)
        t = await run(mgr, hass, t, 5, freezer=freezer)
    bad = [r for r in caplog.records if r.levelno >= logging.ERROR and "fbh" in r.name]
    assert not bad, [r.getMessage() for r in bad][:3]
    snap = mgr.snapshot()
    assert snap["learn"] and snap["bilanz"]["7d"]["days"] == 3 and snap["bilanz"]["7d"]["power"] > 35
    assert len(mgr.data["hist"]) >= 46 and all("Q" in h and "w" in h for h in mgr.data["hist"][-40:])
    assert mgr.data[LK_KEY]["steps"][ELW] and mgr.data[LK_KEY]["heat"].get("res", {}).get("n", 0) >= 15
    head, data = rows(cfgdir)
    assert all(len(r) == len(head) for r in data)
    assert len([r for r in data if r["typ"] == "Prüfung"]) >= 1 and not logs(mgr, "Prüfung")


# ---------------------------------------------------------------- 0.7.1: Bilanz aus der Langzeitstatistik

from custom_components.fbh_smart_balance.bilanz import BILANZ_HIST_RETRY_MIN, BILANZ_HIST_TRIES  # noqa: E402


async def _stat_import(hass, now, days, strom_h=0.5, waerme_h=2.0, imp=300.0, load=1000.0, skip_share_h=0):
    """Fill Home Assistant's own long-term statistics, as its recorder does for these sensors."""
    from homeassistant.components.recorder.models import StatisticMeanType
    from homeassistant.components.recorder.statistics import async_import_statistics
    from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

    first = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=days * 24)
    starts = [first + timedelta(hours=i) for i in range(days * 24)]         # bis zur letzten vollen Stunde
    for entity, per_h, start_sum in ((BILANZ_STROM, strom_h, 400.0), (BILANZ_WAERME_TAG, waerme_h, 1500.0)):
        meta = {"has_mean": False, "mean_type": StatisticMeanType.NONE, "has_sum": True, "name": None,
                "source": "recorder", "statistic_id": entity, "unit_class": "energy", "unit_of_measurement": "kWh"}
        async_import_statistics(hass, meta, [{"start": s, "state": start_sum + (i + 1) * per_h,
                                              "sum": start_sum + (i + 1) * per_h} for i, s in enumerate(starts)])
    for entity, val in ((BILANZ_IMPORT, imp), (BILANZ_LOAD, load)):
        meta = {"has_mean": True, "mean_type": StatisticMeanType.ARITHMETIC, "has_sum": False, "name": None,
                "source": "recorder", "statistic_id": entity, "unit_class": "power", "unit_of_measurement": "W"}
        async_import_statistics(hass, meta, [{"start": s, "mean": val, "min": val, "max": val}
                                             for s in starts[: len(starts) - skip_share_h]])
    await async_wait_recording_done(hass)


async def test_071_bilanz_takes_older_hours_from_the_statistics(recorder_mock, hass: HomeAssistant, cfgdir,
                                                               hass_storage, freezer):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-12-29 09:02:00+00:00")                # 10:02 Uhr Ortszeit
    now = dt_util.utcnow()
    await _stat_import(hass, now, days=40, skip_share_h=2)      # 40 Tage Statistik, die letzten 2 h ohne Netzanteil
    _energy(hass, strom=863.0, waerme=40, imp=0, load=1000)
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    _energy(hass, strom=863.4, waerme=41)                       # die App zählt selbst: 0,4 kWh ganz vom Dach
    t = await run(mgr, hass, t, 10, freezer=freezer)
    await hass.async_block_till_done()
    note = [e for e in logs(mgr, "System") if "Statistik von Home Assistant" in e["text"]]
    assert len(note) == 1 and "übernommen" in note[0]["text"], logs(mgr, "System")
    hours = mgr._bilanz_state()["h"]
    today = dt_util.as_local(t).strftime("%Y-%m-%d")
    own = f"{today}T{dt_util.as_local(t).hour:02d}"
    assert hours[own] == [0.4, 0.0, 1.0]                        # der eigene Wert bleibt
    first_day = (dt_util.as_local(t) - timedelta(days=30)).strftime("%Y-%m-%d")
    assert min(hours) == f"{first_day}T00"                      # 30 Tage zurück ab Mitternacht, nicht alle 40
    local_h = dt_util.as_local(t).hour                          # volle Stunden heute vor der eigenen: 0 … 9 Uhr
    n = 30 * 24 + local_h
    st = mgr.data["bilanz"]["hist"]
    assert st["done"] == "ok" and st["n"] == n and st["strom"] == round(n * 0.5, 1) and st["waerme"] == n * 2.0, st
    assert st["unknown"] == 1.0                                 # 2 h × 0,5 kWh ohne Netzanteil
    assert f"{n} Stunden" in note[0]["text"] and "fehlt der Netzanteil" in note[0]["text"]
    assert hours[f"{today}T03"] == [0.5, 0.15, 2.0]             # 30 % Netz im Stundenmittel
    assert hours[f"{today}T{local_h - 1:02d}"] == [0.5, 0.5, 2.0]   # ohne Netzanteil: zählt als Netz
    view = mgr.bilanz_view()
    assert view["30d"]["days"] == 30 and view["7d"]["days"] == 7 and "–" in view["30d"]["range"], view["30d"]
    assert view["7d"]["power"] == round(6 * 12.0 + local_h * 0.5 + 0.4, 1), view["7d"]
    assert view["30d"]["bars"][0] == [3.6, 8.4] and view["1d"]["bars"][3] == [0.15, 0.35], view["30d"]["bars"][0]
    assert view["30d"]["az"] == 4.0
    # einmalig: weder im weiteren Betrieb noch nach einem Neustart ein zweites Mal
    before = {k: list(v) for k, v in hours.items() if k < own}
    t = await run(mgr, hass, t, 120, freezer=freezer)
    assert {k: v for k, v in mgr._bilanz_state()["h"].items() if k < own} == before
    assert len([e for e in logs(mgr, "System") if "Statistik von Home Assistant" in e["text"]]) == 1
    head, data = rows(cfgdir)
    assert any(r["typ"] == "System" and "Stunden aus der Statistik" in r["text"] for r in data)
    assert all(len(r) == len(head) for r in data)
    # Neustart von Home Assistant: der Stand ist gespeichert, es wird nichts noch einmal geholt
    await mgr.async_save_now()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    mgr2 = hass.data[DOMAIN]["manager"]
    assert mgr2 is not mgr and mgr2.data["bilanz"]["hist"]["done"] == "ok"
    t = await run(mgr2, hass, t, 60, freezer=freezer)
    assert len([e for e in logs(mgr2, "System") if "Statistik von Home Assistant" in e["text"]]) == 1
    assert {k: v for k, v in mgr2._bilanz_state()["h"].items() if k < own} == before


async def test_071_first_own_hour_is_completed_and_later_hours_stay(recorder_mock, hass: HomeAssistant, cfgdir,
                                                                   hass_storage, freezer):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-12-29 09:02:00+00:00")
    now = dt_util.utcnow()
    await _stat_import(hass, now, days=3)
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    local = dt_util.as_local(t)
    day = local.strftime("%Y-%m-%d")
    yesterday = (local - timedelta(days=1)).strftime("%Y-%m-%d")
    b = mgr._bilanz_state()                                     # 0.7.0 läuft seit gestern 18:40 Uhr
    b["h"] = {f"{yesterday}T18": [0.1, 0.1, 0.0], f"{yesterday}T19": [0.7, 0.0, 3.0], f"{day}T05": [0.6, 0.6, 2.0]}
    b.pop("hist")                                               # Stand beim Update: noch nichts übernommen
    t = await run(mgr, hass, t, 10, freezer=freezer)
    await hass.async_block_till_done()
    hours = mgr._bilanz_state()["h"]
    assert hours[f"{yesterday}T18"] == [0.5, 0.15, 2.0]         # die angebrochene Stunde zeigt jetzt die ganze
    assert hours[f"{yesterday}T19"] == [0.7, 0.0, 3.0] and hours[f"{day}T05"] == [0.6, 0.6, 2.0]
    assert f"{day}T03" not in hours                             # nach dem eigenen Beginn kommt nichts aus der Statistik
    assert hours[f"{yesterday}T17"] == [0.5, 0.15, 2.0] and mgr.data["bilanz"]["hist"]["first"] < f"{yesterday}T00"


async def test_071_unreadable_statistics_never_stop_the_app(hass: HomeAssistant, cfgdir, hass_storage, freezer, caplog):
    freezer.move_to("2026-12-29 09:02:00+00:00")
    _energy(hass, strom=863.0, waerme=40, imp=400, load=1000)
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    calls = []

    async def broken(now):
        calls.append(now)
        raise RuntimeError("database is locked")

    mgr._bilanz_hist_read = broken
    mgr._bilanz_state().pop("hist")                             # der Versuch beim Einrichten zählt hier nicht mit
    _energy(hass, strom=863.5, waerme=42)
    t = await run(mgr, hass, t, 5 * BILANZ_HIST_RETRY_MIN * (BILANZ_HIST_TRIES + 3), freezer=freezer)
    assert len(calls) == BILANZ_HIST_TRIES                      # im Abstand, nicht bei jeder Messung, und dann Schluss
    assert all(b - a >= timedelta(minutes=BILANZ_HIST_RETRY_MIN) for a, b in zip(calls, calls[1:]))
    note = [e for e in logs(mgr, "System") if "Statistik von Home Assistant" in e["text"]]
    assert len(note) == 1 and "nicht lesbar" in note[0]["text"] and mgr.data["bilanz"]["hist"]["done"] == "fehler"
    assert mgr.bilanz_view()["1d"]["power"] == 0.5 and mgr.snapshot()["rooms"]      # die App zählt und regelt weiter
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


async def test_071_without_a_recorder_the_bilanz_counts_from_the_installation(hass: HomeAssistant, cfgdir,
                                                                             hass_storage, freezer):
    freezer.move_to("2026-12-29 09:02:00+00:00")
    _energy(hass, strom=863.0, waerme=40, imp=400, load=1000)
    mgr, t = await elw_setup(hass, hass_storage, freezer)
    t = await run(mgr, hass, t, 30, freezer=freezer)
    assert not [e for e in logs(mgr, "System") if "Statistik" in e["text"]]         # erst einmal später noch versuchen
    t = await run(mgr, hass, t, BILANZ_HIST_RETRY_MIN * (BILANZ_HIST_TRIES + 2), freezer=freezer)
    note = [e for e in logs(mgr, "System") if "Statistik" in e["text"]]
    assert len(note) == 1 and "keine Statistik" in note[0]["text"] and mgr.data["bilanz"]["hist"]["done"] == "ohne"
