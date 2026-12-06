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
    assert v[1]["target_txt"] == "0 U + 270°" and v[1]["move_txt"] == "0 U + 270° zudrehen"   # 0,43 l/min
    assert v[13]["target"] == 0 and v[13]["move"] == 0                                          # 2,44 l/min
    assert v[6]["close_at"] == 315 and v[6]["close_learned"] and not v[7]["close_learned"]
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/set_soll", "room": "diele_wohnzimmer", "value": 21})
    snap = (await ws.receive_json())["result"]
    assert next(r for r in snap["rooms"] if r["slug"] == "diele_wohnzimmer")["status"] == "adjust"
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/apply_room", "room": "diele_wohnzimmer"})
    snap = (await ws.receive_json())["result"]
    v = {x["id"]: x for x in snap["valves"]}
    assert v[1]["pos"] == 270 and v[1]["move"] == 0 and v[8]["pos"] == 630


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
    mgr.apply_room("wohnzimmer")                # V16 auf 270 (Start aus Abgleich), V12/V14 offen
    set_ist(hass, "wohnzimmer", 22.0)
    t = await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    assert (mgr.target(12), mgr.target(14), mgr.target(16)) == (0, 270, 270)   # V14 vor V12 (weniger Bedarf)
    assert mgr.snapshot()["rooms"][0]["status"] == "adjust" and len(logs(mgr, "Empfehlung")) == 1
    mgr.apply_room("wohnzimmer")
    t = await run(mgr, hass, t, 24 * 60 + 10)
    assert (mgr.target(12), mgr.target(14), mgr.target(16)) == (270, 270, 270)
    mgr.apply_room("wohnzimmer")
    t = await run(mgr, hass, t, 24 * 60 + 10)
    assert (mgr.target(12), mgr.target(14), mgr.target(16)) == (270, 270, 292.5)
    # jetzt zu kalt: am stärksten gedrosseltes wieder auf
    mgr.apply_room("wohnzimmer")
    set_ist(hass, "wohnzimmer", 19.0)
    await run(mgr, hass, t, 24 * 60 + 10)
    assert (mgr.target(12), mgr.target(14), mgr.target(16)) == (270, 270, 270)


async def test_room_ok_and_limit(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.set_soll("kueche", 21.0)
    mgr.set_soll("thea", 23.0)                  # zu kalt, Ventil schon offen
    await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    st = {r["slug"]: r["status"] for r in mgr.snapshot()["rooms"]}
    assert st["kueche"] == "ok" and st["thea"] == "limit"
    assert mgr.target(13) == 0 and "Heizkurve" in logs(mgr, "Grenze")[0]["text"]


async def test_all_rooms_warm_is_heating_curve(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    for slug in ("kueche", "badezimmer", "buero_fia", "thea"):
        mgr.set_soll(slug, 20.0)
    for r in ROOMS:
        set_ist(hass, r["slug"], 23.0 if r["slug"] == "thea" else 21.5)
    await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    assert mgr.target(13) == 0 and mgr.target(11) == 0          # 1,5 K gemeinsam: Heizkurve, nicht Ventil
    assert mgr.target(7) == 270                                  # Thea zusätzlich 1,5 K wärmer: drosseln
    assert "Heizkurve" in logs(mgr, "Empfehlung")[0]["text"]


async def test_no_common_bias_if_one_room_fits(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    for slug in ("kueche", "badezimmer", "buero_fia", "thea"):
        mgr.set_soll(slug, 20.0)
    for r in ROOMS:
        set_ist(hass, r["slug"], 20.0 if r["slug"] == "badezimmer" else 21.5)
    await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    assert mgr.target(11) == 0 and mgr.target(13) == 270 and mgr.target(7) == 270


async def test_evaluate_now(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.set_soll("thea", 20.0)
    set_ist(hass, "thea", 22.0)
    mgr.evaluate_room("thea")
    assert mgr.target(7) == 270 and "Jetzt bewertet" in logs(mgr, "Empfehlung")[0]["text"]
    with pytest.raises(ValueError):
        mgr.evaluate_room("thea")               # erst einstellen


async def test_closing_point_learned(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    t = await run(mgr, hass, t0, 30, freezer=freezer)
    mgr.set_soll("thea", 20.0)
    mgr.set_valve(7, 292.5)                     # soll drosseln
    hass.states.async_set(VALVES[7]["rl"], "20.0")   # Rücklauf fällt auf Verteilertemperatur: zu
    t = await run(mgr, hass, t, 60, freezer=freezer)
    assert mgr.close_at(7) == 292.5 and mgr.target(7) == 270
    assert "schon zu" in logs(mgr, "Schließpunkt")[0]["text"]
    snap = {x["id"]: x for x in mgr.snapshot()["valves"]}
    assert snap[7]["state"] == "zu" and snap[7]["move_txt"] == "0 U + 22,5° aufdrehen"
    assert snap[13]["state"] == "offen"
    # zurückgedreht, Wasser kommt wieder: kein neuer Eintrag
    mgr.set_valve(7, 270.0)
    hass.states.async_set(VALVES[7]["rl"], "24.0")
    await run(mgr, hass, t, 70, freezer=freezer)
    assert len(logs(mgr, "Schließpunkt")) == 1 and mgr.close_at(7) == 292.5
    assert {x["id"]: x for x in mgr.snapshot()["valves"]}[7]["state"] == "gedrosselt"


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


async def test_open_but_cold_is_flagged_not_learned(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    t = await run(mgr, hass, t0, 30, freezer=freezer)
    mgr.set_excluded(12, False)
    mgr.set_valve(12, 0.0)                      # in der App offen, Rücklauf bleibt kalt
    await run(mgr, hass, t, 70, freezer=freezer)
    assert mgr.close_at(12) == 360 and "Kein Durchfluss" in logs(mgr, "Auffällig")[0]["text"]
