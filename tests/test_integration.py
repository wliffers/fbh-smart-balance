from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
import pytest

from custom_components.fbh_smart_balance.const import (
    DEFAULT_HEATING, DEFAULT_OUTDOOR, DEFAULT_VL, DOMAIN, ROOM_BY_SLUG, ROOMS, VALVES,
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


async def setup(hass):
    set_base(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={"vl_entity": DEFAULT_VL, "outdoor_entity": DEFAULT_OUTDOOR,
                                                 "heating_entity": DEFAULT_HEATING})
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
    assert len(mess) == 2 and mess[0]["V1_ruecklauf"] == "25,0" and mess[0]["V8_ruecklauf"] == "20,0"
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
    await run(mgr, hass, t, 70, freezer=freezer)
    assert mgr.close_at(7) == 382.5 and mgr.target(7) == 382.5
    assert "lässt bei 1 U + 0° noch durch" in logs(mgr, "Schließpunkt")[0]["text"]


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
    # bleibt kalt (Kippfenster): nach 2 h wird wieder gemessen
    set_ist(hass, "thea", 20.0)
    t = await run(mgr, hass, t, 125, freezer=freezer)
    assert len(logs(mgr, "Lüften")) == 4 and "trotzdem wieder gemessen" in logs(mgr, "Lüften")[3]["text"]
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
    assert mgr.data["version"] == "0.3.1" and "Version 0.3.1" in logs(mgr, "System")[0]["text"]
    assert all(mgr.at_targets(r["slug"]) for r in ROOMS)             # keine neue Drehaufforderung
    snap = mgr.snapshot()
    assert {r["slug"]: r["status"] for r in snap["rooms"]}["diele_wohnzimmer"] == "limit"
    assert all(v["move"] == 0 for v in snap["valves"])
