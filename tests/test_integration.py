from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
import pytest

from custom_components.fbh_smart_balance.const import (
    DEFAULT_HEATING, DEFAULT_OUTDOOR, DEFAULT_VL, DOMAIN, ROOMS, SETTINGS_HEADER, VALVES,
)

HEAT = "heatpump_operationmode_heating"


def set_base(hass, ist=21.0, rl=26.0, vl=33.0):
    hass.states.async_set(DEFAULT_VL, str(vl))
    hass.states.async_set(DEFAULT_OUTDOOR, "8.0")
    hass.states.async_set(DEFAULT_HEATING, HEAT)
    for r in ROOMS:
        hass.states.async_set(r["temp"], str(ist))
    for c in VALVES.values():
        hass.states.async_set(c["rl"], str(rl))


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


async def run(mgr, hass, start, minutes, step=5):
    t = start
    for _ in range(int(minutes / step)):
        t += timedelta(minutes=step)
        await mgr.async_sample(t)
    await hass.async_block_till_done()
    return t


def rows(path):
    lines = path.read_text(encoding="utf-8").strip().splitlines()
    return [ln.split(";") for ln in lines]


async def test_config_flow_prefilled(hass: HomeAssistant, cfgdir):
    res = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert res["type"] is FlowResultType.FORM
    res = await hass.config_entries.flow.async_configure(
        res["flow_id"], {"vl_entity": DEFAULT_VL, "outdoor_entity": DEFAULT_OUTDOOR, "heating_entity": DEFAULT_HEATING}
    )
    assert res["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert "fbh-balance" in hass.data["frontend_panels"]


async def test_defaults_and_ws(hass: HomeAssistant, cfgdir, hass_ws_client):
    await setup(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/state"})
    snap = (await ws.receive_json())["result"]
    v = {x["id"]: x for x in snap["valves"]}
    assert v[8]["excluded"] and v[12]["excluded"] and v[12]["pos"] == 630
    assert v[1]["pos"] == 0 and snap["settings"]["travel_deg"] == 630
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/set_soll", "room": "wohnzimmer", "value": 20})
    snap = (await ws.receive_json())["result"]
    v = {x["id"]: x for x in snap["valves"]}
    assert v[14]["target_txt"] == "0 U + 67,5°" and v[14]["move_txt"] == "0 U + 67,5° zudrehen"
    assert v[16]["target_txt"] == "0 U + 247,5°"
    room = next(r for r in snap["rooms"] if r["slug"] == "wohnzimmer")
    assert room["status"] == "adjust"
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/apply_room", "room": "wohnzimmer"})
    snap = (await ws.receive_json())["result"]
    v = {x["id"]: x for x in snap["valves"]}
    assert v[14]["pos"] == 67.5 and v[14]["move"] == 0 and v[12]["pos"] == 630


async def test_settings_csv_and_export(hass: HomeAssistant, cfgdir, hass_client):
    _, mgr = await setup(hass)
    mgr.set_soll("kueche", 21.0)
    mgr.set_valve(13, 45.0)
    await hass.async_block_till_done()
    data = rows(cfgdir / "fbh_smart_balance" / "einstellungen.csv")
    assert data[0] == SETTINGS_HEADER
    ventil = [r for r in data if r[1] == "Ventil"][-1]
    rec = dict(zip(SETTINGS_HEADER, ventil))
    assert rec["ventil"] == "V13" and rec["nachher"] == "0 U + 45°" and rec["vorher_grad"] == "0,0"
    assert rec["soll"] == "21,0" and rec["vorlauf"] == "33,0" and rec["spreizung"] == "7,0"
    assert rec["wie_empfohlen"] in ("ja", "nein") and rec["empfohlen"].endswith("°")
    client = await hass_client()
    res = await client.get("/api/fbh_smart_balance/export/einstellungen?tage=7")
    assert res.status == 200
    body = (await res.read()).decode("utf-8")
    assert body.startswith("﻿zeit;typ") and "V13" in body
    assert "attachment" in res.headers["Content-Disposition"]


async def test_measurement_csv(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    await run(mgr, hass, dt_util.utcnow(), 20)
    data = rows(cfgdir / "fbh_smart_balance" / "messwerte.csv")
    assert data[0][:4] == ["zeit", "aussen", "vorlauf", "betrieb"]
    assert len(data) == 3 and "V16_grad" in data[0]


async def test_room_learning(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.set_soll("thea", 20.0)
    mgr.apply_room("thea")
    hass.states.async_set(ROOMS[6]["temp"], "22.0")
    before = mgr.target(7)
    t = await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    assert mgr.data["room_factor"]["thea"] < 1.0
    assert mgr.target(7) > before
    assert mgr.snapshot()["rooms"][6]["status"] == "adjust"
    assert any(e["typ"] == "Gelernt" for e in mgr.data["log"])


async def test_room_ok(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.set_soll("kueche", 21.0)
    mgr.apply_room("kueche")
    await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    assert mgr.data["room_factor"]["kueche"] == 1.0
    assert next(r for r in mgr.snapshot()["rooms"] if r["slug"] == "kueche")["status"] == "ok"


async def test_kennlinie_point_and_assignment(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    t = await run(mgr, hass, t0, 30)
    freezer.move_to(t)
    mgr.set_valve(6, 180.0)
    # V6 reagiert: Rücklauf fällt -> Spreizung größer -> weniger Durchfluss
    hass.states.async_set(VALVES[6]["rl"], "24.0")
    t = await run(mgr, hass, t, 45)
    pts = mgr.data["kennlinie"]["points"]
    assert len(pts) == 1 and pts[0]["v"] == 6 and round(pts[0]["ratio"], 3) == round(7 / 9, 3)
    assert not any(e["typ"] == "Auffällig" for e in mgr.data["log"])
    # Falsche Zuordnung: Änderung an V7, aber S09 reagiert
    freezer.move_to(t)
    mgr.set_valve(7, 180.0)
    hass.states.async_set(VALVES[9]["rl"], "24.5")
    t = await run(mgr, hass, t, 45)
    assert any(e["typ"] == "Auffällig" and "S09" in e["text"] for e in mgr.data["log"])


async def test_targets_independent_of_weather(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.set_soll("wohnzimmer", 21.0)
    a = mgr.targets("wohnzimmer")
    hass.states.async_set(DEFAULT_OUTDOOR, "-6.0")
    assert mgr.targets("wohnzimmer") == a
    hass.states.async_set(DEFAULT_OUTDOOR, "14.0")
    assert mgr.targets("wohnzimmer") == a


async def test_nocalc_room(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.set_soll("diele_og", 20.0)
    hass.states.async_set(ROOMS[7]["temp"], "23.0")
    await run(mgr, hass, dt_util.utcnow(), 25 * 60)
    assert next(r for r in mgr.snapshot()["rooms"] if r["slug"] == "diele_og")["status"] == "nocalc"
    assert mgr.data["room_factor"]["diele_og"] == 1.0
    assert not any(e["typ"] == "Gelernt" for e in mgr.data["log"])


async def test_common_bias_is_heating_curve(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    slugs = ["kueche", "badezimmer", "buero_fia", "thea", "bad_elw"]
    for s in slugs:
        mgr.set_soll(s, 20.0)
        mgr.apply_room(s)
    # alle 1,5 K zu warm, Thea 3 K zu warm
    for r in ROOMS:
        hass.states.async_set(r["temp"], "23.0" if r["slug"] == "thea" else "21.5")
    await run(mgr, hass, dt_util.utcnow(), 24 * 60 + 10)
    f = mgr.data["room_factor"]
    assert f["kueche"] == 1.0 and f["badezimmer"] == 1.0
    assert f["thea"] < 1.0
    assert sum(1 for e in mgr.data["log"] if e["typ"] == "Hinweis") == 1


async def test_check_merge_and_touched(hass: HomeAssistant, cfgdir, freezer):
    _, mgr = await setup(hass)
    t0 = dt_util.utcnow()
    freezer.move_to(t0)
    t = await run(mgr, hass, t0, 30)
    freezer.move_to(t)
    mgr.set_valve(6, 90.0)
    mgr.set_valve(7, 180.0)
    t = await run(mgr, hass, t, 10)
    freezer.move_to(t)
    mgr.set_valve(6, 180.0)       # zweite Änderung am selben Ventil: ein Check, a=0, b=180
    assert [(c["v"], c["a"], c["b"]) for c in mgr.data["checks"]] == [(6, 0.0, 180.0), (7, 0.0, 180.0)]
    mgr.set_valve(6, 0.0)         # zurück auf Ausgang: Check entfällt
    assert [c["v"] for c in mgr.data["checks"]] == [7]
    # nur S06 reagiert, S07 nicht -> kein "Auffällig", weil V6 selbst gedreht wurde
    hass.states.async_set(VALVES[6]["rl"], "24.0")
    await run(mgr, hass, t, 60)
    assert not any(e["typ"] == "Auffällig" for e in mgr.data["log"])


async def test_refit_every_fifth_point(hass: HomeAssistant, cfgdir):
    from custom_components.fbh_smart_balance.model import flow_fraction
    _, mgr = await setup(hass)
    kl = mgr.data["kennlinie"]
    pairs = [(0, 90), (90, 180), (180, 270), (45, 135), (0, 225)]
    for i, (a, b) in enumerate(pairs):
        kl["points"].append({"v": 6, "a": a, "b": b, "ratio": flow_fraction(b, 2.0, 405) / flow_fraction(a, 2.0, 405)})
        mgr._refit()
        assert kl["fitted"] is (i == 4)
    assert mgr.settings["k_range"] == 405 and abs(mgr.settings["k_exp"] - 2.0) < 0.11


async def test_note_sanitized(hass: HomeAssistant, cfgdir):
    _, mgr = await setup(hass)
    mgr.add_note("=SUMME(A1)\nzweite; Zeile")
    await hass.async_block_till_done()
    data = rows(cfgdir / "fbh_smart_balance" / "einstellungen.csv")
    assert data[-1][-1] == "'=SUMME(A1) zweite, Zeile" and len(data[-1]) == len(SETTINGS_HEADER)
