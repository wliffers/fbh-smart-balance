"""FBH Smart Balance: manual hydraulic/thermal balancing of an underfloor heating system."""
from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path
from typing import Any

from aiohttp import web
import voluptuous as vol

from homeassistant.components import panel_custom, websocket_api
from homeassistant.components.frontend import async_remove_panel
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval

from .const import (
    DOMAIN,
    PANEL_ELEMENT,
    PANEL_ICON,
    PANEL_TITLE,
    PANEL_URL_PATH,
    SAMPLE_MINUTES,
    VERSION,
)
from .manager import Manager

_LOGGER = logging.getLogger(__name__)

STATIC_URL = f"/{DOMAIN}_static"
PANEL_JS = "fbh-balance-panel.js"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up from a config entry."""
    domain_data = hass.data.setdefault(DOMAIN, {})

    manager = Manager(hass, {**entry.data, **entry.options})
    await manager.async_load()
    domain_data["manager"] = manager
    entry.async_on_unload(manager.async_start())

    async def _sample(now) -> None:
        await manager.async_sample()

    entry.async_on_unload(async_track_time_interval(hass, _sample, timedelta(minutes=SAMPLE_MINUTES)))

    if not domain_data.get("static"):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), False)]
        )
        hass.http.register_view(ExportView())
        for handler in (ws_state, ws_set_valve, ws_apply_room, ws_evaluate_room, ws_set_soll, ws_set_excluded,
                        ws_set_foreign, ws_set_pause, ws_end_air, ws_set_settings, ws_note, ws_reset_learning,
                        ws_set_knx, ws_set_pct, ws_learn, ws_set_auto, ws_set_min, ws_reject, ws_set_curve,
                        ws_set_safety, ws_set_leitraum):
            websocket_api.async_register_command(hass, handler)
        domain_data["static"] = True

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_ELEMENT,
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        module_url=f"{STATIC_URL}/{PANEL_JS}?v={VERSION}",
        embed_iframe=False,
        require_admin=False,
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the config entry."""
    async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
    manager: Manager | None = hass.data.get(DOMAIN, {}).pop("manager", None)
    if manager:
        await manager.async_save_now()
    return True


def _manager(hass: HomeAssistant) -> Manager | None:
    return hass.data.get(DOMAIN, {}).get("manager")


class ExportView(HomeAssistantView):
    """CSV download of the protocol: one file with events and measurements (requires login)."""

    url = "/api/fbh_smart_balance/export"
    name = "api:fbh_smart_balance:export"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        manager = _manager(hass)
        if manager is None:
            return web.Response(status=404)
        try:
            days = int(request.query.get("tage", "0")) or None
        except ValueError:
            days = None
        body = await manager.async_export(days)
        suffix = f"_{days}tage" if days else ""
        return web.Response(
            body=body,
            content_type="text/csv",
            charset="utf-8",
            headers={"Content-Disposition": f'attachment; filename="fbh_protokoll{suffix}.csv"'},
        )


def _run(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any], func) -> None:
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "FBH Smart Balance ist nicht geladen")
        return
    try:
        func(manager)
    except (ValueError, TypeError, KeyError) as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], manager.snapshot())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/state"})
@callback
def ws_state(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: None)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/set_valve", vol.Required("valve"): int, vol.Required("deg"): vol.Coerce(float)}
)
@callback
def ws_set_valve(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_valve(msg["valve"], msg["deg"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/apply_room", vol.Required("room"): str})
@callback
def ws_apply_room(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.apply_room(msg["room"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/evaluate_room", vol.Required("room"): str})
@callback
def ws_evaluate_room(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.evaluate_room(msg["room"]))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/set_soll", vol.Required("room"): str,
     vol.Required("value"): vol.Any(None, vol.Coerce(float))}
)
@callback
def ws_set_soll(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_soll(msg["room"], msg["value"]))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/set_excluded", vol.Required("valve"): int, vol.Required("excluded"): bool}
)
@callback
def ws_set_excluded(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_excluded(msg["valve"], msg["excluded"]))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/set_foreign", vol.Required("room"): str, vol.Required("foreign"): bool}
)
@callback
def ws_set_foreign(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_foreign(msg["room"], msg["foreign"]))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/set_pause", vol.Required("room"): str, vol.Required("paused"): bool,
     vol.Optional("why", default=""): str}
)
@callback
def ws_set_pause(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_pause(msg["room"], msg["paused"], msg["why"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/end_air", vol.Required("room"): str})
@callback
def ws_end_air(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.end_airing(msg["room"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/set_settings", vol.Required("settings"): dict})
@callback
def ws_set_settings(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_settings(msg["settings"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/note", vol.Required("text"): str})
@callback
def ws_note(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.add_note(msg["text"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/reset_learning"})
@websocket_api.require_admin
@callback
def ws_reset_learning(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.reset_learning())


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/set_knx", vol.Required("valve"): int, vol.Optional("entity", default=""): str}
)
@callback
def ws_set_knx(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_knx(msg["valve"], msg["entity"]))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/set_pct", vol.Required("valve"): int, vol.Required("pct"): vol.Coerce(float)}
)
@callback
def ws_set_pct(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_pct(msg["valve"], msg["pct"]))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/learn", vol.Required("valve"): int, vol.Required("run"): bool}
)
@callback
def ws_learn(hass, connection, msg) -> None:
    _run(hass, connection, msg,
         lambda m: m.start_learning(msg["valve"]) if msg["run"] else m.stop_learning(msg["valve"]))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/set_auto", vol.Required("room"): str, vol.Required("on"): bool}
)
@callback
def ws_set_auto(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_auto(msg["room"], msg["on"]))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/set_min", vol.Required("valve"): int,
     vol.Required("pct"): vol.Any(None, vol.Coerce(float))}
)
@callback
def ws_set_min(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_min_pct(msg["valve"], msg["pct"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/reject", vol.Required("room"): str})
@callback
def ws_reject(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.reject(msg["room"]))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/set_curve", vol.Required("valve"): int,
     vol.Required("action"): vol.In(["accept", "reset"])}
)
@callback
def ws_set_curve(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_curve(msg["valve"], msg["action"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/set_safety", vol.Required("safety"): dict})
@callback
def ws_set_safety(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_safety(msg["safety"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/set_leitraum", vol.Optional("unit", default=""): str})
@callback
def ws_set_leitraum(hass, connection, msg) -> None:
    _run(hass, connection, msg, lambda m: m.set_leitraum(msg["unit"]))
