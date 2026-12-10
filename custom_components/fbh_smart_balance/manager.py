"""State, sampling, step logic and logging for FBH Smart Balance."""
from __future__ import annotations

import asyncio
from collections import deque
import csv
from datetime import datetime, timedelta
import io
import logging
import math
import os
import re
from statistics import mean, median
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    AIR_DROP_K,
    AIR_MAX_HOURS,
    AIR_RECOVER_K,
    AIR_WINDOW_MIN,
    AMB_DEFAULT,
    CLOSE_SEED,
    CONF_HEATING,
    CONF_OUTDOOR,
    CONF_VL,
    CURVE_HINT_ROOMS,
    DATA_LOG_MINUTES,
    DEFAULT_CLOSE,
    DEFAULT_SETTINGS,
    DEFROST_DROP_K,
    DOMAIN,
    EVAL_HOURS,
    EVAL_MEAN_MIN,
    EVENT_HEADER,
    EXTRA_SENSORS,
    FILE_DIR,
    FILE_LOG,
    FINE_DEG,
    LEARN_STEADY_K,
    LEARN_WINDOW_MIN,
    LOG_KEEP,
    OPEN_MAX,
    ROOM_BY_SLUG,
    ROOMS,
    SAMPLE_MINUTES,
    SPREAD_OFFSET_SEED,
    STEADY_K,
    STEP_DEG,
    TREND_MAX_WAITS,
    TREND_MIN,
    TREND_WAIT_HOURS,
    VALVES,
    VERSION,
)
from .model import (
    closure_fraction,
    common_bias,
    fmt_u,
    open_top,
    pick_valve,
    round_fine,
    round_step,
    start_position,
    step_closer,
    step_closer_keep_flow,
    step_open,
)

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
CHECK_BEFORE_MIN = 45      # Mittelwert vor einer Änderung (nur Werte aus dem Heizbetrieb)
CHECK_AFTER_FROM = 20      # Auswertefenster nach der Änderung (Minuten)
CHECK_AFTER_TO = 40
CHECK_AFTER_MAX = 90       # so lange wird auf genug Heizbetrieb gewartet (Abtauung, Warmwasser)
OWN_MIN_K = 0.3            # so wenig reagiert der eigene Rücklauf
OTHER_MIN_K = 1.5          # so stark muss ein fremder Rücklauf reagieren, um aufzufallen
SETTLE_MIN = 40            # so lange nach dem Drehen wird der Zustand nicht bewertet
LEARN_MIN = 60             # so lange muss ein Ventil stehen, bevor ein Schließpunkt gelernt wird
CURVE_SETTLE_HOURS = 12    # so lange muss ein Raum mit offenen Ventilen Zeit gehabt haben, bevor er für die Heizkurve zählt
PV_ENTITY = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
KNX_ENTITY = re.compile(r"^(number|input_number)\.[a-z0-9_]+$")
PCT_TOL = 1.5              # so weit darf der gemeldete Stellwert vom gesetzten abweichen (1 Byte = 0,4 %)
CLOSED_F = 0.7             # ab diesem Anteil gilt ein Kreis als zu
OPEN_F = 0.35              # darunter fließt sicher noch Wasser


def _de(value: Any, digits: int = 1) -> str:
    """Number with German decimal comma for CSV; empty if missing."""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return ""
        return f"{value:.{digits}f}".replace(".", ",")
    return str(value)


def _deg(value: Any) -> str:
    """Angle for the CSV: one decimal as before, two only for half notches (303,75)."""
    if value is None:
        return ""
    return _de(value, 1 if abs(value * 10 - round(value * 10)) < 1e-6 else 2)


class Manager:
    """Holds the persistent state and implements the logic."""

    def __init__(self, hass: HomeAssistant, cfg: dict[str, Any]) -> None:
        self.hass = hass
        self.cfg = cfg
        self._store: Store = Store(hass, STORE_VERSION, f"{DOMAIN}_v2")
        self.data: dict[str, Any] = {}
        self._buffer: deque[dict[str, Any]] = deque(maxlen=int(180 / SAMPLE_MINUTES))
        self._samples = 0
        self._csv_pending: list[tuple[str, list[str], list[str]]] = []
        self._csv_busy = False
        self._soll_pending: dict[str, float | None] = {}
        self._last_heating: bool | None = None
        self._curve_run = 0

    # ------------------------------------------------------------------ setup

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        first = stored is None
        data: dict[str, Any] = stored or {}
        settings = data.setdefault("settings", {})
        for key, val in DEFAULT_SETTINGS.items():
            settings.setdefault(key, list(val) if isinstance(val, list) else dict(val) if isinstance(val, dict) else val)
        for old in ("k_exp", "k_range", "ref_outdoor"):
            settings.pop(old, None)
        for old in ("kennlinie", "room_factor", "bias_hint"):
            data.pop(old, None)
        close = data.setdefault("close_at", {})
        for v in VALVES:
            close.setdefault(str(v), CLOSE_SEED.get(v))
        valves = data.setdefault("valves", {})
        for v in VALVES:
            default = settings["travel_deg"] if v in DEFAULT_SETTINGS["excluded"] else 0.0
            valves.setdefault(str(v), default)
        if "target" not in data:
            if first:
                # Neuinstallation: Startstellung aus dem Abgleich
                data["target"] = {
                    str(v): (valves[str(v)] if v in settings["excluded"] else
                             start_position(c["q"], settings["q_open"], close[str(v)] or DEFAULT_CLOSE))
                    for v, c in VALVES.items()
                }
            else:
                # Update von 0.2: was eingestellt ist, bleibt
                data["target"] = {str(v): float(valves[str(v)]) for v in VALVES}
        offs = data.setdefault("offs", {})
        for v in VALVES:
            offs.setdefault(str(v), SPREAD_OFFSET_SEED.get(v, 0.0))
        data.setdefault("amb", AMB_DEFAULT)
        data.setdefault("changed", {})
        data.setdefault("chk", {})
        data.setdefault("fstate", {})
        data.setdefault("soll", {})
        for r in ROOMS:
            data["soll"].setdefault(r["slug"], None)
        data.setdefault("phases", {})
        data.setdefault("checks", [])
        data.setdefault("log", [])
        data.setdefault("room_status", {})
        data.setdefault("room_note", {})
        data.setdefault("air", {})
        data.setdefault("paused", {})
        data.setdefault("dir", {})
        data.setdefault("curve_hint", 0)
        data.setdefault("learn", {})
        data.setdefault("curve", {})
        data.setdefault("knx_last", {})
        old_version = data.get("version")
        if old_version in ("0.3.0", "0.3.1") and close.get("7") == 337.5:
            # 07.12.2026 23:47 nach 40 min falsch gelernt: der Rücklauf von V7 stieg noch
            close["7"] = None
        updated = data.get("version") not in (None, VERSION)
        data["version"] = VERSION
        self.data = data
        if first:
            self.log("System", None, "Eingerichtet. Startstellungen aus dem Abgleich, V8 und V12 bewusst zu.")
        elif updated or "target_init" not in data:
            self.log(
                "System", None,
                f"Version {VERSION}: Ventile mit KNX-Stellantrieb. Unter Ventile je Ventil den Regler aus Home "
                f"Assistant eintragen, dann stellt die App den Stellwert in Prozent und kann einen Lernlauf fahren "
                f"(Stellwert stufenweise, gemessen wird der Rücklauf). Handventile bleiben wie bisher. "
                f"Stellungen, Wunschtemperaturen und Gelerntes bleiben erhalten.",
            )
        data["target_init"] = True

    def _save(self) -> None:
        self._store.async_delay_save(lambda: self.data, 5)

    async def async_save_now(self) -> None:
        self._flush_soll()
        await self._store.async_save(self.data)

    # ---------------------------------------------------------------- readers

    def _num(self, entity_id: str | None) -> float | None:
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unknown", "unavailable", ""):
            return None
        try:
            value = float(state.state)
        except ValueError:
            return None
        return value if math.isfinite(value) else None

    def _text(self, entity_id: str | None) -> str:
        state = self.hass.states.get(entity_id) if entity_id else None
        return state.state if state else ""

    def _heating(self) -> bool:
        entity_id = self.cfg.get(CONF_HEATING)
        if not entity_id:
            return True
        text = self._text(entity_id).lower()
        return "heating" in text or "heiz" in text

    def _defrost(self, vl: float | None, now: datetime) -> bool:
        """Vorlauf clearly below what it was in the last 90 min of heating = defrost, whatever the mode says."""
        if vl is None:
            return False
        since = now - timedelta(minutes=90)
        ref = [s["vl"] for s in self._buffer if s["mode"] and s["vl"] is not None and s["t"] >= since]
        return len(ref) >= 3 and vl < median(ref) - DEFROST_DROP_K

    def vl(self) -> float | None:
        return self._num(self.cfg.get(CONF_VL))

    def outdoor(self) -> float | None:
        return self._num(self.cfg.get(CONF_OUTDOOR))

    def rl(self, v: int) -> float | None:
        return self._num(VALVES[v]["rl"])

    def spread(self, v: int) -> float | None:
        vl, rl = self.vl(), self.rl(v)
        return round(vl - rl, 2) if vl is not None and rl is not None else None

    def ist(self, slug: str) -> float | None:
        return self._num(ROOM_BY_SLUG[slug]["temp"])

    def pos(self, v: int) -> float:
        return float(self.data["valves"][str(v)])

    def close_at(self, v: int) -> float:
        return float(self.data["close_at"].get(str(v)) or DEFAULT_CLOSE)

    @property
    def settings(self) -> dict[str, Any]:
        return self.data["settings"]

    def excluded(self) -> set[int]:
        return {int(v) for v in self.settings["excluded"]}

    def foreign(self, slug: str) -> bool:
        return slug in self.settings.get("foreign", [])

    def airing(self, slug: str) -> bool:
        return slug in self.data["air"]

    def paused(self, slug: str) -> bool:
        return slug in self.data["paused"]

    def humidity(self, slug: str) -> float | None:
        temp = ROOM_BY_SLUG[slug]["temp"]
        if not temp.endswith("_temperature"):
            return None
        return self._num(temp[: -len("temperature")] + "humidity")

    def knx_entity(self, v: int) -> str | None:
        return (self.settings.get("knx") or {}).get(str(v)) or None

    def is_knx(self, v: int) -> bool:
        return self.knx_entity(v) is not None

    def pct(self, v: int) -> float | None:
        """Stellwert in percent as the actuator reports it, None for hand valves."""
        return self._num(self.knx_entity(v))

    def room_knx(self, slug: str) -> bool:
        """All valves of the room that count are driven by actuators: no hand recommendations."""
        own = [v for v in ROOM_BY_SLUG[slug]["valves"] if v not in self.excluded()]
        return bool(own) and all(self.is_knx(v) for v in own)

    def target(self, v: int) -> float | None:
        if v in self.excluded() or self.is_knx(v):
            return None
        return float(self.data["target"][str(v)])

    def targets(self, slug: str) -> dict[int, float | None]:
        return {v: self.target(v) for v in ROOM_BY_SLUG[slug]["valves"]}

    def has_calc(self, slug: str) -> bool:
        return any(t is not None for t in self.targets(slug).values())

    def at_targets(self, slug: str) -> bool:
        for v, t in self.targets(slug).items():
            if t is not None and abs(self.pos(v) - t) > FINE_DEG / 2:
                return False
        return True

    def _pos_label(self, v: int, deg: float) -> str:
        return f"{fmt_u(deg)} (zu)" if deg >= self.close_at(v) else fmt_u(deg)

    def _reco(self, slug: str) -> str:
        return " / ".join(
            f"V{v} {self._pos_label(v, t) if t is not None else '–'}" for v, t in self.targets(slug).items()
        )

    # ------------------------------------------------------------------- log

    def _header(self) -> list[str]:
        head = list(EVENT_HEADER) + ["aussen", "vorlauf", "betrieb"]
        for r in ROOMS:
            head += [f"{r['slug']}_ist", f"{r['slug']}_soll"]
        for v in VALVES:
            head += [f"V{v}_ruecklauf", f"V{v}_spreizung", f"V{v}_grad", f"V{v}_ziel"]
        # ab 0.3.2, immer hinten angehängt: ältere Zeilen bleiben so in ihren Spalten
        head += [name for name, _, _ in EXTRA_SENSORS]
        head += ["pv", "app_heizbetrieb", "app_heizkurve_abweichung", "app_verteiler", "app_raeume_offen_zu_kalt"]
        for r in ROOMS:
            head += [f"{r['slug']}_{x}" for x in ("feuchte", "status", "pause", "lueften", "mittel")]
        for v in VALVES:
            head += [f"V{v}_zustand", f"V{v}_schliesspunkt", f"V{v}_richtung"]
        # ab 0.4.0
        for v in VALVES:
            head += [f"V{v}_modus", f"V{v}_stellwert", f"V{v}_lernstufe"]
        return head

    def _snapshot_cols(self) -> list[str]:
        row = [_de(self.outdoor()), _de(self.vl()), self._text(self.cfg.get(CONF_HEATING))]
        for r in ROOMS:
            row += [_de(self.ist(r["slug"])), _de(self.data["soll"].get(r["slug"]))]
        for v in VALVES:
            row += [_de(self.rl(v)), _de(self.spread(v)), _deg(self.pos(v)), _deg(self.target(v))]
        row += [_de(self._num(entity), digits) for _, entity, digits in EXTRA_SENSORS]
        heat = self._last_heating
        row += [
            _de(self._num(self.settings.get("pv_entity") or None), 0),
            "" if heat is None else ("1" if heat else "0"),
            _de(self._bias(), 2), _de(self.data["amb"]), str(len(self._curve_rooms())),
        ]
        for r in ROOMS:
            slug = r["slug"]
            ph = self.data["phases"].get(slug)
            recent = self._phase_ist(ph)[0] if ph else None
            row += [
                _de(self.humidity(slug), 0), self.data["room_status"].get(slug) or "",
                (self.data["paused"][slug].get("why") or "ja") if self.paused(slug) else "",
                "1" if self.airing(slug) else "", _de(recent, 2),
            ]
        for v in VALVES:
            key = str(v)
            row += [_de(self.data["fstate"].get(key), 2), _deg(self.data["close_at"].get(key)),
                    self.data["dir"].get(key, "")]
        for v in VALVES:
            st = self.data["learn"].get(str(v))
            row += ["knx" if self.is_knx(v) else "hand", _de(self.pct(v), 0),
                    str(st["steps"][st["i"]]) if st else ""]
        return row

    def log(self, typ: str, slug: str | None, text: str, valve: int | None = None,
            before: str = "", after: str = "", reco: str = "") -> None:
        """One line in the protocol (memory for the panel + CSV with a full snapshot)."""
        if typ != "Soll":
            self._flush_soll()
        now = dt_util.utcnow()
        text = " ".join(str(text).split())
        room_name = ROOM_BY_SLUG[slug]["name"] if slug else ""
        if typ != "Messung":
            entry = {"t": now.isoformat(), "typ": typ, "raum": room_name, "text": text}
            log = self.data.setdefault("log", [])
            log.append(entry)
            if len(log) > LOG_KEEP:
                del log[: len(log) - LOG_KEEP]
            self.hass.bus.async_fire(f"{DOMAIN}_event", entry)
        safe = ("'" + text if text and text[0] in "=+-@" else text).replace(";", ",")
        row = [
            dt_util.as_local(now).strftime("%Y-%m-%d %H:%M:%S"), typ, room_name,
            f"V{valve}" if valve else "", safe, before, after, reco.replace(";", ","),
        ] + self._snapshot_cols()
        self._csv_pending.append((self.hass.config.path(FILE_DIR, FILE_LOG), self._header(), row))
        if not self._csv_busy:
            self._csv_busy = True
            self.hass.async_create_task(self._csv_flush(), name=f"{DOMAIN}_csv")

    async def _csv_flush(self) -> None:
        try:
            while self._csv_pending:
                batch, self._csv_pending = self._csv_pending, []
                await self.hass.async_add_executor_job(_append_rows, batch)
        finally:
            self._csv_busy = False

    async def async_export(self, days: int | None) -> bytes:
        """The one protocol file, optionally limited to the last n days."""
        self._flush_soll()
        while self._csv_busy:
            await asyncio.sleep(0.05)
        since = None
        if days:
            since = (dt_util.as_local(dt_util.utcnow()) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        return await self.hass.async_add_executor_job(
            _read_filtered, self.hass.config.path(FILE_DIR, FILE_LOG), since
        )

    def _flush_soll(self) -> None:
        """Write one line per room for a finished series of +/- taps."""
        pending, self._soll_pending = self._soll_pending, {}
        for slug, old in pending.items():
            new = self.data["soll"].get(slug)
            if new == old:
                continue
            self.log(
                "Soll", slug,
                f"Wunschtemperatur {_de(old) or '–'} → {_de(new) or '–'} °C",
                before=f"{_de(old)} °C" if old is not None else "",
                after=f"{_de(new)} °C" if new is not None else "",
                reco=self._reco(slug),
            )

    # ---------------------------------------------------------------- actions

    def set_valve(self, v: int, deg: float, quiet: bool = False) -> None:
        """The user reports the position of a valve. A manual position becomes the new target."""
        if v not in VALVES:
            raise ValueError(f"Unbekanntes Ventil {v}")
        deg = min(max(round_fine(deg), 0.0), float(self.settings["travel_deg"]))
        old = self.pos(v)
        if deg == old:
            return
        slug = VALVES[v]["room"]
        target = self.target(v)
        self.data["valves"][str(v)] = deg
        self.data["dir"][str(v)] = "zu" if deg > old else "auf"   # Ventile haben Spiel: Richtung gehört zur Stellung
        now = dt_util.utcnow()
        self._start_check(v, old, deg, now)
        self.data["changed"][str(v)] = now.isoformat()
        self.data["fstate"].pop(str(v), None)
        self._reset_phase(slug)
        self.data["room_note"].pop(slug, None)
        if self.is_knx(v):
            note = "Ventil mit Stellantrieb, Handstellung nur notiert"
        elif target is None:
            note = "bewusst zu, ohne Empfehlung"
        elif target == deg:
            note = "wie empfohlen"
        else:
            note = f"empfohlen war {self._pos_label(v, target)}, eigene Stellung übernommen"
            self.data["target"][str(v)] = deg
        self.log(
            "Ventil", slug, f"V{v}: {fmt_u(old)} → {self._pos_label(v, deg)} ({note})", valve=v,
            before=_deg(old), after=_deg(deg), reco=_deg(target),
        )
        if not quiet:
            self._save()

    def apply_room(self, slug: str) -> None:
        """All valves of the room were set as recommended."""
        if slug not in ROOM_BY_SLUG:
            raise ValueError(f"Unbekannter Raum {slug}")
        for v, t in self.targets(slug).items():
            if t is not None:
                self.set_valve(v, t, quiet=True)
        self._save()

    def set_soll(self, slug: str, value: float | None) -> None:
        if slug not in ROOM_BY_SLUG:
            raise ValueError(f"Unbekannter Raum {slug}")
        if value is not None:
            value = min(max(round(float(value) * 2) / 2, 14.0), 26.0)
        old = self.data["soll"].get(slug)
        if old == value:
            return
        self._soll_pending.setdefault(slug, old)
        self.data["soll"][slug] = value
        self._reset_phase(slug)
        self.data["room_note"].pop(slug, None)
        if self.data["room_status"].get(slug) in ("limit", "foreign"):
            self.data["room_status"][slug] = "measuring"
        self._save()

    def evaluate_room(self, slug: str) -> None:
        """'Jetzt bewerten': one step from the current room temperature, without waiting for a phase."""
        if slug not in ROOM_BY_SLUG:
            raise ValueError(f"Unbekannter Raum {slug}")
        soll, ist = self.data["soll"].get(slug), self.ist(slug)
        if soll is None or ist is None:
            raise ValueError("Wunschtemperatur oder Raumtemperatur fehlt")
        if not self.at_targets(slug):
            raise ValueError("Erst die angezeigten Ventile einstellen")
        if self.paused(slug):
            raise ValueError("Raum ist pausiert: erst fortsetzen")
        if self.airing(slug):
            raise ValueError("Lüften erkannt: erst bewerten, wenn der Raum wieder warm ist")
        since = dt_util.utcnow() - timedelta(minutes=EVAL_MEAN_MIN)
        recent = [s["ist"].get(slug) for s in self._buffer if s["t"] >= since and slug not in s["air"]]
        recent = [x for x in recent if x is not None]
        source = "Jetzt bewertet"
        if len(recent) >= 3:
            ist = round(mean(recent + [ist]), 2)
            source = f"Jetzt bewertet (Mittel {EVAL_MEAN_MIN} min)"
        self._flush_soll()
        self._reset_phase(slug)
        self._decide(slug, soll, ist, self._bias(), source)
        self._save()

    def set_foreign(self, slug: str, flag: bool) -> None:
        """Room gets heat that the own valves do not control (transit pipes, appliances)."""
        if slug not in ROOM_BY_SLUG:
            raise ValueError(f"Unbekannter Raum {slug}")
        cur = set(self.settings.get("foreign", []))
        if (slug in cur) == flag:
            return
        cur = cur | {slug} if flag else cur - {slug}
        self.settings["foreign"] = sorted(cur)
        status = self.data["room_status"]
        if flag and status.get(slug) == "limit":
            status[slug] = "foreign"
        elif not flag and status.get(slug) == "foreign":
            status[slug] = "measuring"
            self.data["room_note"].pop(slug, None)
        self.log("Einstellung", slug,
                 "Als fremdbeheizt markiert: zu warm bei geschlossenen Ventilen gilt nicht mehr als Fehler."
                 if flag else "Nicht mehr als fremdbeheizt markiert.")
        self._save()

    def set_pause(self, slug: str, flag: bool, why: str = "") -> None:
        """Do not evaluate a room for now (window tilted, guests). Nothing else detects that reliably."""
        if slug not in ROOM_BY_SLUG:
            raise ValueError(f"Unbekannter Raum {slug}")
        cur = self.data["paused"].get(slug)
        why = " ".join(str(why).split())[:60]
        if bool(cur) == flag:
            return
        now = dt_util.utcnow()
        if flag:
            self.data["paused"][slug] = {"t": now.isoformat(), "why": why}
            self.data["air"].pop(slug, None)
            self._reset_phase(slug)
            self.log("Pause", slug, f"Raum pausiert{': ' + why if why else ''}. Die Werte zählen nicht, bis er fortgesetzt wird.")
        else:
            start = dt_util.parse_datetime(cur.get("t") or "") or now
            hours = (now - start).total_seconds() / 3600
            del self.data["paused"][slug]
            self._reset_phase(slug)
            if self.data["room_status"].get(slug) == "paused":
                self.data["room_status"][slug] = "measuring"
            self.log("Pause", slug, f"Pause beendet nach {_de(hours)} h. Die Messung beginnt neu.")
        self._save()

    def set_excluded(self, v: int, flag: bool) -> None:
        if v not in VALVES:
            raise ValueError(f"Unbekanntes Ventil {v}")
        ex = self.excluded()
        if (v in ex) == flag:
            return
        ex = ex | {v} if flag else ex - {v}
        self.settings["excluded"] = sorted(ex)
        self.data["target"][str(v)] = self.pos(v)
        slug = VALVES[v]["room"]
        self._reset_phase(slug)
        self.log("Einstellung", slug, f"V{v} {'bewusst zu' if flag else 'wieder in der Berechnung'}", valve=v)
        self._save()

    def set_settings(self, values: dict[str, Any]) -> None:
        allowed = {"travel_deg": (180.0, 1440.0), "tolerance": (0.1, 1.5), "phase_hours": (6.0, 168.0),
                   "learn_min": (20, 240), "learn_max": (20, 480)}
        changes = []
        for key, val in values.items():
            if key == "keep_flow":
                val = bool(val)
            elif key == "pv_entity":
                val = str(val or "").strip().lower()
                if val and not PV_ENTITY.match(val):
                    raise ValueError("Sensor bitte als entity_id angeben, z. B. sensor.pv_leistung")
            elif key == "learn_steps":
                if isinstance(val, str):
                    val = [x for x in re.split(r"[\s,;/]+", val.replace("%", " ")) if x]
                try:
                    val = [int(round(float(x))) for x in val]
                except (TypeError, ValueError) as err:
                    raise ValueError("Stufen bitte als Zahlen angeben, z. B. 100, 70, 50, 30") from err
                if not 2 <= len(val) <= 8 or any(not 0 <= x <= 100 for x in val) or len(set(val)) != len(val):
                    raise ValueError("2 bis 8 verschiedene Stufen zwischen 0 und 100 %")
            elif key in allowed:
                lo, hi = allowed[key]
                val = min(max(float(val), lo), hi)
                if key == "travel_deg":
                    val = round_step(val)
                elif key in ("learn_min", "learn_max"):
                    val = int(round(val / 10) * 10)
            else:
                raise ValueError(f"Unbekannte Einstellung {key}")
            if self.settings.get(key) != val:
                changes.append(f"{key}: {self.settings.get(key)} → {val}")
                self.settings[key] = val
        if self.settings["learn_max"] < self.settings["learn_min"]:
            self.settings["learn_max"] = self.settings["learn_min"]
        if changes:
            self.log("Einstellung", None, ", ".join(changes))
            self._save()

    # ------------------------------------------------------------ KNX valves

    def set_knx(self, v: int, entity: str | None) -> None:
        """Hand valve <-> valve with actuator. The entity is the number in Home Assistant that sets the percent."""
        if v not in VALVES:
            raise ValueError(f"Unbekanntes Ventil {v}")
        entity = str(entity or "").strip().lower()
        if entity and not KNX_ENTITY.match(entity):
            raise ValueError("Regler bitte als entity_id angeben, z. B. number.v7_thea_stellgrosse")
        knx = dict(self.settings.get("knx") or {})
        key = str(v)
        if (knx.get(key) or "") == entity:
            return
        if entity and entity in knx.values():
            raise ValueError("Dieser Regler ist schon einem anderen Ventil zugeordnet")
        if key in self.data["learn"]:
            self.stop_learning(v, "Regler geändert")
        slug = VALVES[v]["room"]
        if entity:
            knx[key] = entity
            text = f"V{v} hat jetzt einen Stellantrieb ({entity}). Gestellt wird in Prozent, keine Hand-Empfehlung mehr."
        else:
            knx.pop(key, None)
            self.data["target"][key] = self.pos(v)
            text = f"V{v} ist wieder ein Handventil."
        self.settings["knx"] = knx
        self.data["knx_last"].pop(key, None)
        self.data["fstate"].pop(key, None)
        self.data["chk"].pop(key, None)
        self._reset_phase(slug)
        self.data["room_note"].pop(slug, None)
        self.data["room_status"].pop(slug, None)
        self.log("Einstellung", slug, text, valve=v)
        self._save()

    def _send_pct(self, v: int, pct: float) -> None:
        entity = self.knx_entity(v)
        if entity is None:
            return
        self.data["knx_last"][str(v)] = float(pct)

        async def _do() -> None:
            try:
                await self.hass.services.async_call(
                    entity.split(".")[0], "set_value", {"entity_id": entity, "value": float(pct)}, blocking=True
                )
            except Exception as err:  # noqa: BLE001 - whatever the number integration raises ends up in the protocol
                self.log("Auffällig", VALVES[v]["room"],
                         f"V{v}: Stellwert {pct:.0f} % ließ sich nicht setzen ({entity}): {err}", valve=v)

        self.hass.async_create_task(_do(), name=f"{DOMAIN}_pct_{v}")

    def set_pct(self, v: int, pct: float) -> None:
        """Set the actuator of a valve to a percent value by hand."""
        if v not in VALVES or not self.is_knx(v):
            raise ValueError(f"V{v} hat keinen Stellantrieb")
        if str(v) in self.data["learn"]:
            raise ValueError("Lernlauf läuft: erst stoppen")
        pct = float(min(max(round(float(pct)), 0), 100))
        old = self.pct(v)
        if old is not None and abs(old - pct) < 0.5:
            return
        self._send_pct(v, pct)
        self.data["changed"][str(v)] = dt_util.utcnow().isoformat()
        self.log("Stellwert", VALVES[v]["room"], f"V{v}: {_de(old, 0) or '–'} → {pct:.0f} %", valve=v,
                 before=_de(old, 0), after=f"{pct:.0f}")
        self._save()

    def start_learning(self, v: int) -> None:
        """Step the actuator through the configured values and record what the return does at each."""
        if v not in VALVES or not self.is_knx(v):
            raise ValueError(f"V{v} hat keinen Stellantrieb")
        key = str(v)
        if key in self.data["learn"]:
            return
        prev = self.pct(v)
        if prev is None:
            raise ValueError(f"Der Regler {self.knx_entity(v)} liefert keinen Wert")
        steps = [int(x) for x in self.settings["learn_steps"]]
        now = dt_util.utcnow()
        slug = VALVES[v]["room"]
        self.data["learn"][key] = {
            "start": now.isoformat(), "prev": prev, "steps": steps, "i": 0, "t": now.isoformat(), "calm": 0,
            "ist0": self.ist(slug), "res": [],
        }
        self.data["curve"].pop(key, None)
        self._send_pct(v, steps[0])
        self.data["changed"][key] = now.isoformat()
        self.log("Lernlauf", slug,
                 f"V{v}: Lernlauf gestartet. Stufen {' → '.join(str(x) for x in steps)} %, je Stufe "
                 f"{self.settings['learn_min']} bis {self.settings['learn_max']} min Heizbetrieb, weiter sobald der "
                 f"Rücklauf ruhig ist. Danach zurück auf {prev:.0f} %.", valve=v, before=_de(prev, 0))
        self._save()

    def stop_learning(self, v: int, why: str = "gestoppt") -> None:
        key = str(v)
        st = self.data["learn"].pop(key, None)
        if st is None:
            return
        self.data["curve"][key] = {"t": dt_util.utcnow().isoformat(), "done": False, "steps": st["res"]}
        self._send_pct(v, st["prev"])
        self.data["changed"][key] = dt_util.utcnow().isoformat()
        self.log("Lernlauf", VALVES[v]["room"],
                 f"V{v}: Lernlauf {why} bei {st['steps'][st['i']]} % (Stufe {st['i'] + 1} von {len(st['steps'])}). "
                 f"Zurück auf {st['prev']:.0f} %.", valve=v, after=_de(st["prev"], 0))
        self._save()

    def _learn_tick(self, now: datetime) -> None:
        """One sample of every running learning run."""
        lo, hi = int(self.settings["learn_min"]), int(self.settings["learn_max"])
        sample = self._buffer[-1] if self._buffer else None
        for key in list(self.data["learn"]):
            st = self.data["learn"][key]
            v = int(key)
            slug = VALVES[v]["room"]
            if not self.is_knx(v):
                del self.data["learn"][key]
                continue
            pct = st["steps"][st["i"]]
            cur = self.pct(v)
            if cur is None or abs(cur - pct) > PCT_TOL:
                self._send_pct(v, pct)      # Neustart oder von außen verstellt: Stufe wieder herstellen
                continue
            tick = dt_util.parse_datetime(st.get("tick") or "")
            if tick is not None and (now - tick).total_seconds() < 60:
                continue                    # dieselbe Messung zählt nur einmal
            st["tick"] = now.isoformat()
            if sample and sample["calm"]:
                st["calm"] += 1
            t0 = dt_util.parse_datetime(st["t"]) or now
            calm_min = st["calm"] * SAMPLE_MINUTES
            wall_min = (now - t0).total_seconds() / 60
            if calm_min < lo and wall_min < 3 * hi:
                continue
            win = timedelta(minutes=LEARN_WINDOW_MIN)
            calm = [s for s in self._buffer if s["calm"] and s["t"] > t0]
            last = [s for s in calm if s["t"] > now - win]
            prev = [s for s in calm if now - 2 * win < s["t"] <= now - win]
            rl_last = self._mean([s["rl"][v] for s in last])
            rl_prev = self._mean([s["rl"][v] for s in prev])
            steady = (len(last) >= 2 and len(prev) >= 2 and rl_last is not None and rl_prev is not None
                      and abs(rl_last - rl_prev) < LEARN_STEADY_K)
            if not steady and calm_min < hi and wall_min < 3 * hi:
                continue
            rl = rl_last if rl_last is not None else self.rl(v)
            vl = self._mean([s["vl"] for s in last]) if last else self.vl()
            ist = self.ist(slug)
            trend = None
            if ist is not None and st.get("ist0") is not None and wall_min >= 30:
                trend = round((ist - st["ist0"]) / (wall_min / 60), 2)
            res = {
                "pct": pct, "rl": None if rl is None else round(rl, 2),
                "sp": None if rl is None or vl is None else round(vl - rl, 2),
                "ist": ist, "trend": trend, "min": int(round(wall_min)), "steady": steady,
            }
            st["res"].append(res)
            self.log("Lernlauf", slug,
                     f"V{v} bei {pct} %: Rücklauf {_de(res['rl'])} °C, Spreizung {_de(res['sp'])} K, Raum {_de(ist)} °C"
                     f"{'' if trend is None else f' ({trend:+.2f} K/h)'.replace('.', ',')}. "
                     f"{'Ruhig' if steady else 'Noch nicht ruhig'} nach {res['min']} min.", valve=v, after=str(pct))
            if st["i"] + 1 < len(st["steps"]):
                st["i"] += 1
                st["t"], st["calm"], st["ist0"] = now.isoformat(), 0, ist
                self._send_pct(v, st["steps"][st["i"]])
                self.data["changed"][key] = now.isoformat()
                continue
            del self.data["learn"][key]
            self.data["curve"][key] = {"t": now.isoformat(), "done": True, "steps": st["res"]}
            self._send_pct(v, st["prev"])
            self.data["changed"][key] = now.isoformat()
            table = " · ".join(f"{r['pct']} % → {_de(r['rl'])} °C" for r in st["res"])
            self.log("Lernlauf", slug, f"V{v}: Lernlauf fertig. Rücklauf je Stellwert: {table}. "
                                       f"Zurück auf {st['prev']:.0f} %.", valve=v, after=_de(st["prev"], 0))

    def _watch_knx(self) -> None:
        """A percent value changed outside the app (slider in Home Assistant) belongs into the protocol too."""
        last = self.data["knx_last"]
        for v in VALVES:
            key = str(v)
            if not self.is_knx(v):
                last.pop(key, None)
                continue
            cur = self.pct(v)
            if cur is None:
                continue
            old = last.get(key)
            last[key] = cur
            if old is not None and abs(cur - old) > PCT_TOL and key not in self.data["learn"]:
                self.data["changed"][key] = dt_util.utcnow().isoformat()
                self.log("Stellwert", VALVES[v]["room"],
                         f"V{v}: {old:.0f} → {cur:.0f} % (außerhalb der App gestellt)", valve=v,
                         before=f"{old:.0f}", after=f"{cur:.0f}")

    def reset_learning(self) -> None:
        self.data["close_at"] = {str(v): CLOSE_SEED.get(v) for v in VALVES}
        self.data["offs"] = {str(v): SPREAD_OFFSET_SEED.get(v, 0.0) for v in VALVES}
        self.data["amb"] = AMB_DEFAULT
        self.data["chk"] = {}
        self.data["fstate"] = {}
        self.log("System", None, "Gelerntes zurückgesetzt (Schließpunkte und Vergleichswerte).")
        self._save()

    def add_note(self, text: str) -> None:
        text = text.strip()[:300]
        if text:
            self.log("Notiz", None, text)
            self._save()

    # ------------------------------------------------------------- room logic

    def _reset_phase(self, slug: str) -> None:
        self.data["phases"].pop(slug, None)

    def _bias(self) -> float:
        """Deviation shared by all rooms (heating curve), 0 if none."""
        devs = []
        for r in ROOMS:
            soll = self.data["soll"].get(r["slug"])
            if soll is None or not self.has_calc(r["slug"]):
                continue
            if self.data["room_status"].get(r["slug"]) == "foreign" or self.paused(r["slug"]):
                continue
            ph = self.data["phases"].get(r["slug"])
            ist = self._phase_ist(ph)[0] if ph and ph["n"] else self.ist(r["slug"])
            if ist is not None:
                devs.append(ist - soll)
        return common_bias(devs, self.settings["tolerance"])

    @staticmethod
    def _phase_ist(ph: dict[str, Any]) -> tuple[float | None, float | None]:
        """Room temperature of the last EVAL_HOURS of a phase and its trend in K/h.

        A room that is still on its way (slab cooling down after a step) is judged by where it
        is now, not by the mean of the whole day.
        """
        if not ph or not ph.get("n"):
            return None, None
        hours = sorted((int(k), v) for k, v in (ph.get("h") or {}).items() if v[1])[-EVAL_HOURS:]
        if not hours:
            return ph["ist"] / ph["n"], None
        recent = sum(v[0] for _, v in hours) / sum(v[1] for _, v in hours)
        if len(hours) < 4:
            return recent, None
        half = len(hours) // 2
        old, new = hours[:half], hours[-half:]
        dt = mean(k for k, _ in new) - mean(k for k, _ in old)
        if dt <= 0:
            return recent, None
        trend = (mean(v[0] / v[1] for _, v in new) - mean(v[0] / v[1] for _, v in old)) / dt
        return recent, trend

    def _next_closer(self, v: int) -> float | None:
        """Where a throttling step would put the valve, None if there is no such step."""
        pos, close = self.pos(v), self.close_at(v)
        if self.settings.get("keep_flow"):
            return step_closer_keep_flow(pos, close)
        return step_closer(pos, close) if pos < close else None

    def _curve_rooms(self) -> list[tuple[str, float]]:
        """Rooms that are too cold although all their valves are open: that is the heating curve."""
        out = []
        tol = self.settings["tolerance"]
        since = dt_util.utcnow() - timedelta(minutes=EVAL_MEAN_MIN)
        for r in ROOMS:
            slug = r["slug"]
            soll = self.data["soll"].get(slug)
            if soll is None or self.paused(slug) or self.airing(slug):
                continue
            own = [v for v in r["valves"] if v not in self.excluded() and not self.is_knx(v)]
            if not own or any(self.pos(v) > open_top(self.close_at(v)) for v in own):
                continue
            if not all(self._stable(v, dt_util.utcnow(), CURVE_SETTLE_HOURS * 60) for v in own):
                continue   # gerade erst geöffnet: der Raum holt noch auf
            recent = [x["ist"].get(slug) for x in self._buffer if x["t"] >= since and slug not in x["air"]]
            recent = [x for x in recent if x is not None]
            ist = mean(recent) if len(recent) >= 3 else self.ist(slug)
            if ist is not None and ist < soll - tol - 1e-6:
                out.append((slug, ist - soll))
        return out

    def _decide(self, slug: str, soll: float, ist: float, bias: float, source: str) -> None:
        """One step for the room: throttle one valve, open one valve, or leave it."""
        status = self.data["room_status"]
        notes = self.data["room_note"]
        tol = self.settings["tolerance"]
        diff = ist - soll - bias
        extra = f", gemeinsame Abweichung {_de(bias)} K (Heizkurve) herausgerechnet" if bias else ""
        if abs(diff) <= tol + 1e-6:     # 20,3 − 20,0 ist als Gleitkommazahl etwas mehr als 0,3
            if status.get(slug) != "ok" or source != "Messphase":
                self.log("Messphase", slug, f"{source}: passt. {_de(ist)} °C bei Soll {_de(soll)} °C{extra}.")
            status[slug] = "ok"
            notes.pop(slug, None)
            return
        direction = 1 if diff > 0 else -1
        cand = {
            v: (self.pos(v), self.close_at(v), VALVES[v]["q"] or 0.0)
            for v, t in self.targets(slug).items() if t is not None
        }
        kept = False
        if direction > 0:
            usable = {v: c for v, c in cand.items() if self._next_closer(v) is not None}
            kept = bool(self.settings.get("keep_flow")) and any(c[0] < c[1] for v, c in cand.items() if v not in usable)
            cand = usable
        v = pick_valve(cand, direction)
        word = "warm" if direction > 0 else "kalt"
        if v is None:
            if direction > 0 and self.foreign(slug):
                note = (f"{_de(ist)} °C bei Soll {_de(soll)} °C, {_de(abs(diff))} K zu warm bei geschlossenen "
                        f"Ventilen. Fremdwärme, mit den Ventilen dieses Raums nicht zu ändern.")
                if status.get(slug) != "foreign" or source != "Messphase":
                    self.log("Fremdwärme", slug, f"{source}: {note}{extra}")
                status[slug] = "foreign"
                notes[slug] = note
                return
            end = "alle Ventile sind schon zu" if direction > 0 else "alle Ventile sind schon offen"
            hint = (" Wärme kommt von woanders (Durchleitungen, Nachbarräume, Geräte)." if direction > 0
                    else " Dann hilft nur mehr Vorlauf (Heizkurve).")
            if kept:
                end = "der nächste Schritt würde einen Kreis ganz schließen"
                hint = " Einstellung „Kreise nie ganz schließen“ ist an. Sonst von Hand zudrehen und eintragen."
            self.log("Grenze", slug,
                     f"{source}: {_de(abs(diff))} K zu {word}, aber {end}.{hint}{extra}")
            status[slug] = "limit"
            notes[slug] = f"{_de(ist)} °C bei Soll {_de(soll)} °C, {_de(abs(diff))} K zu {word}, aber {end}.{hint}"
            return
        old = self.pos(v)
        new = self._next_closer(v) if direction > 0 else step_open(old, self.close_at(v))
        self.data["target"][str(v)] = new
        self.log(
            "Empfehlung", slug,
            f"{source}: {_de(ist)} °C statt {_de(soll)} °C, {_de(abs(diff))} K zu {word}{extra}. "
            f"V{v}: {fmt_u(old)} → {self._pos_label(v, new)}",
            valve=v, before=_deg(old), reco=_deg(new),
        )
        status[slug] = "adjust"
        notes[slug] = f"{_de(ist)} °C bei Soll {_de(soll)} °C, {_de(abs(diff))} K zu {word}{extra}."

    def _sample_room(self, slug: str, now: datetime, heating: bool, out: float | None) -> None:
        soll = self.data["soll"].get(slug)
        status = self.data["room_status"]
        if soll is None:
            status[slug] = "setup"
            self._reset_phase(slug)
            return
        if self.room_knx(slug):
            status[slug] = "knx"
            self._reset_phase(slug)
            return
        if not self.has_calc(slug):
            status[slug] = "nocalc"
            self._reset_phase(slug)
            return
        if self.paused(slug):
            status[slug] = "paused"
            self._reset_phase(slug)
            return
        if not self.at_targets(slug):
            status[slug] = "adjust"
            self._reset_phase(slug)
            return
        ist = self.ist(slug)
        ph = self.data["phases"].setdefault(slug, {"start": now.isoformat(), "n": 0, "ist": 0.0})
        if heating and ist is not None and not self.airing(slug):
            ph["n"] += 1
            ph["ist"] += ist
            hours_ = ph.setdefault("h", {})
            key = str(int(now.timestamp() // 3600))
            cell = hours_.setdefault(key, [0.0, 0])
            cell[0] += ist
            cell[1] += 1
            for old in sorted(hours_, key=int)[:-2 * EVAL_HOURS]:
                del hours_[old]
        if status.get(slug) not in ("ok", "measuring", "limit", "foreign"):
            status[slug] = "measuring"
        start = dt_util.parse_datetime(ph["start"]) or now
        hours = (now - start).total_seconds() / 3600
        heat_hours = ph["n"] * SAMPLE_MINUTES / 60
        if hours < self.settings["phase_hours"] or heat_hours < self.settings["phase_heating_hours"]:
            return
        if self.airing(slug):
            return
        hold = dt_util.parse_datetime(ph.get("hold") or "")
        if hold is not None and now < hold:
            return
        recent, trend = self._phase_ist(ph)
        bias = self._bias()
        diff = recent - soll - bias
        waits = int(ph.get("waits", 0))
        if (abs(diff) > self.settings["tolerance"] + 1e-6 and trend is not None and waits < TREND_MAX_WAITS
                and (trend < -TREND_MIN if diff > 0 else trend > TREND_MIN)):
            # der Raum ist noch unterwegs in die richtige Richtung: nicht hinterherdrehen
            ph["waits"] = waits + 1
            ph["hold"] = (now + timedelta(hours=TREND_WAIT_HOURS)).isoformat()
            if waits == 0:
                self.log("Messphase", slug,
                         f"Bewertung verschoben: {_de(recent)} °C bei Soll {_de(soll)} °C, der Raum bewegt sich aber "
                         f"noch auf das Soll zu ({'+' if trend > 0 else ''}{_de(trend, 2)} K/h).")
            return
        self._reset_phase(slug)
        self._decide(slug, soll, recent, bias, "Messphase")

    def _watch_air(self, slug: str, now: datetime) -> None:
        """A fast drop of the room temperature is airing, not the heating. Such samples do not count."""
        ist = self.ist(slug)
        air = self.data["air"]
        cur = air.get(slug)
        if self.data["soll"].get(slug) is None or self.paused(slug):
            air.pop(slug, None)
            return
        if cur:
            start = dt_util.parse_datetime(cur["t"]) or now
            minutes = (now - start).total_seconds() / 60
            back = ist is not None and ist >= cur["ref"] - AIR_RECOVER_K
            if back or minutes >= AIR_MAX_HOURS * 60:
                del air[slug]
                why = (f"wieder {_de(ist)} °C" if back else
                       f"nach {_de(AIR_MAX_HOURS, 0)} h noch {_de(ist)} °C, es wird trotzdem wieder gemessen")
                self.log("Lüften", slug, f"Lüften vorbei nach {minutes:.0f} min: {why}.")
            return
        if ist is None:
            return
        since = now - timedelta(minutes=AIR_WINDOW_MIN)
        before = [s["ist"].get(slug) for s in self._buffer if since <= s["t"] < now]
        before = [x for x in before if x is not None]
        if not before or max(before) - ist < AIR_DROP_K:
            return
        ref = max(before)
        air[slug] = {"t": now.isoformat(), "ref": ref}
        self.log("Lüften", slug,
                 f"Lüften erkannt: {_de(ref)} → {_de(ist)} °C in höchstens {AIR_WINDOW_MIN} min. "
                 f"Bis der Raum wieder warm ist (höchstens {_de(AIR_MAX_HOURS, 0)} h), zählen die Werte nicht.")

    # ------------------------------------------------------- valve monitoring

    def _window(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return [s for s in self._buffer if start <= s["t"] <= end]

    @staticmethod
    def _mean(values: list[float | None]) -> float | None:
        vals = [x for x in values if x is not None]
        return mean(vals) if vals else None

    def _stable(self, v: int, now: datetime, minutes: int) -> bool:
        t = dt_util.parse_datetime(self.data["changed"].get(str(v)) or "")
        return t is None or now - t >= timedelta(minutes=minutes)

    def _measure_states(self, now: datetime) -> None:
        """Is each valve open, throttled or closed? Learns the closing point per valve."""
        win = self._window(now - timedelta(minutes=20), now)
        if len(win) < 3 or not all(s["heating"] for s in win):
            return
        vl = self._mean([s["vl"] for s in win])
        if vl is None:
            return
        rl = {v: self._mean([s["rl"][v] for s in win]) for v in VALVES}
        earlier = [s for s in self._window(now - timedelta(minutes=50), now - timedelta(minutes=30)) if s["heating"]]
        rl_before = {v: self._mean([s["rl"][v] for s in earlier]) for v in VALVES} if len(earlier) >= 2 else {}
        sp = {v: vl - r for v, r in rl.items() if r is not None}
        offs = self.data["offs"]
        sp = {v: x for v, x in sp.items() if not self.is_knx(v)}   # getaktete Kreise sagen nichts über Handstellungen
        ref = [v for v in sp if self.pos(v) <= OPEN_MAX and self._stable(v, now, SETTLE_MIN)]
        if len(ref) < 3:
            # kaum noch offene Kreise: die drei wärmsten ruhigen Rückläufe sind der Vergleich
            calm = sorted((v for v in sp if self._stable(v, now, SETTLE_MIN)), key=lambda v: sp[v] - offs[str(v)])
            ref = calm[:3]
        if len(ref) < 3:
            return
        med = median(sp[v] - offs[str(v)] for v in ref)
        amb = float(self.data["amb"])
        for v in sp:
            if not self._stable(v, now, SETTLE_MIN):
                continue
            key = str(v)
            pos = self.pos(v)
            if pos >= 450 and self._stable(v, now, 90) and sp[v] - (med + offs[key]) >= 3.0:
                amb += 0.1 * (rl[v] - amb)
                self.data["amb"] = round(amb, 2)
            f = closure_fraction(sp[v], med + offs[key], vl - amb)
            if f is None:
                continue
            self.data["fstate"][key] = round(f, 2)
            if pos <= OPEN_MAX and f < 0.5 and self._stable(v, now, 180):
                offs[key] = round(offs[key] + 0.05 * (sp[v] - med - offs[key]), 3)
            mark = self.data["changed"].get(key) or "start"
            if self.data["chk"].get(key) == mark:
                continue
            slug = VALVES[v]["room"]
            believed_closed = pos >= self.close_at(v)
            if f >= CLOSED_F:
                # Erst urteilen, wenn der Rücklauf steht. Ein langsamer Kreis sieht nach 40 min noch zu aus,
                # obwohl er gerade erst warm wird (V7 am 07.12.2026).
                before = rl_before.get(v)
                steady = before is not None and abs(rl[v] - before) < STEADY_K
                if not steady or not self._stable(v, now, LEARN_MIN):
                    continue
                self.data["chk"][key] = mark
                if pos <= OPEN_MAX:
                    self.log("Auffällig", slug,
                             f"V{v} steht auf {fmt_u(pos)}, der Rücklauf ist aber kalt ({_de(rl[v])} °C). "
                             f"Kein Durchfluss? Stellung prüfen.", valve=v)
                elif not believed_closed:
                    self.data["close_at"][key] = pos
                    self.log("Schließpunkt", slug,
                             f"V{v} ist bei {fmt_u(pos)} schon zu (Rücklauf {_de(rl[v])} °C, seit 30 min ruhig). "
                             f"Gemerkt. Die Stellung bleibt, der Kreis gilt jetzt als zu.", valve=v, before=_deg(pos))
            elif f < OPEN_F and believed_closed:
                if not self._stable(v, now, 90):
                    continue
                new_close = min(pos + STEP_DEG, float(self.settings["travel_deg"]))
                self.data["close_at"][key] = new_close
                self.data["chk"][key] = mark
                self.log("Schließpunkt", slug,
                         f"V{v} lässt bei {fmt_u(pos)} noch durch (Rücklauf {_de(rl[v])} °C), ist also nicht zu. "
                         f"Schließpunkt korrigiert auf {fmt_u(new_close)} (Annahme). Die Stellung bleibt.",
                         valve=v, before=_deg(pos))
            elif self._stable(v, now, LEARN_MIN):
                self.data["chk"][key] = mark

    def _start_check(self, v: int, old: float, new: float, now: datetime) -> None:
        for chk in self.data["checks"]:
            if int(chk["v"]) == v:
                chk["b"], chk["t"] = new, now.isoformat()
                if chk["a"] == new:
                    self.data["checks"].remove(chk)
                return
        # nur Werte aus dem Heizbetrieb: eine Abtauung kurz vor dem Drehen verdirbt den Vergleich nicht
        before = [s for s in self._window(now - timedelta(minutes=CHECK_BEFORE_MIN), now) if s["calm"]]
        if not before:
            return
        self.data["checks"].append(
            {
                "v": v, "t": now.isoformat(), "a": old, "b": new,
                "rl": {str(x): self._mean([s["rl"][x] for s in before]) for x in VALVES},
                "n": len(before),
            }
        )

    def _process_checks(self, now: datetime) -> None:
        keep = []
        for chk in self.data["checks"]:
            t0 = dt_util.parse_datetime(chk["t"]) or now
            if now < t0 + timedelta(minutes=CHECK_AFTER_TO):
                keep.append(chk)
                continue
            if now > t0 + timedelta(minutes=CHECK_AFTER_MAX + 60):
                continue   # Lücke (Neustart): nichts mehr zu holen
            end = min(now, t0 + timedelta(minutes=CHECK_AFTER_MAX))
            after = [s for s in self._window(t0 + timedelta(minutes=CHECK_AFTER_FROM), end) if s["calm"]]
            if len(after) < 3 and now < t0 + timedelta(minutes=CHECK_AFTER_MAX):
                keep.append(chk)   # Abtauung oder Warmwasser im Fenster: auf mehr Heizbetrieb warten
                continue
            self._check_effect(chk, t0, after)
        self.data["checks"] = keep

    def _check_effect(self, chk: dict[str, Any], t0: datetime, after: list[dict[str, Any]]) -> None:
        """What did the step do to the own return? And did another return react instead (wrong sensor)?"""
        v = int(chk["v"])
        slug = VALVES[v]["room"]
        step = f"V{v}: {fmt_u(chk['a'])} → {fmt_u(chk['b'])}"
        if max(chk["a"], chk["b"]) <= OPEN_MAX:
            return  # beides im offenen Bereich, da reagiert nichts
        n_before = chk.get("n", 3 if chk.get("heat", 0) > 0.7 else 0)   # "heat": Prüfungen aus 0.3.0
        if n_before < 3 or len(after) < 3:
            self.log("Wirkung", slug, f"{step}. Nicht auswertbar: zu wenig Heizbetrieb davor oder in den "
                                      f"{CHECK_AFTER_MAX} min danach (Abtauung oder Warmwasser).", valve=v)
            return
        upto = max(CHECK_AFTER_TO, int(round((after[-1]["t"] - t0).total_seconds() / 60)))
        delta = {}
        mean_after = {}
        for x in VALVES:
            b, a = chk["rl"].get(str(x)), self._mean([s["rl"][x] for s in after])
            if a is not None and b is not None:
                delta[x] = a - b
                mean_after[x] = a
        if v not in delta:
            return
        dip = (" Nach dem Öffnen kommt oft erst kälteres Wasser aus dem Kreis, das ist kein Drosseln."
               if chk["b"] < chk["a"] and delta[v] <= -OWN_MIN_K else "")
        self.log("Wirkung", slug,
                 f"{step}. Rücklauf {_de(chk['rl'][str(v)])} → {_de(mean_after[v])} °C "
                 f"({'+' if delta[v] > 0 else ''}{_de(delta[v])} K) nach {CHECK_AFTER_FROM}–{upto} min.{dip}",
                 valve=v, before=_deg(chk["a"]), after=_deg(chk["b"]))
        lo, hi = t0 - timedelta(minutes=CHECK_BEFORE_MIN + upto), t0 + timedelta(minutes=upto)
        touched = set()
        for x in VALVES:
            tc = dt_util.parse_datetime(self.data["changed"].get(str(x)) or "")
            if x != v and tc is not None and lo <= tc <= hi:
                touched.add(x)
        others = {x: abs(d) for x, d in delta.items() if x != v and x not in touched}
        if not others:
            return
        top = max(others, key=others.get)
        if abs(delta[v]) < OWN_MIN_K and others[top] >= OTHER_MIN_K:
            # mit zweifelhaftem Fühler keinen Schließpunkt aus diesem Schritt lernen
            self.data["chk"][str(v)] = self.data["changed"].get(str(v)) or "start"
            self.log("Auffällig", slug,
                     f"Nach Änderung an V{v} reagierte S{top:02d} ({_de(delta[top])} K), "
                     f"S{v:02d} kaum ({_de(delta[v])} K). Zuordnung prüfen.", valve=v)

    # -------------------------------------------------------------- sampling

    async def async_sample(self, now: datetime | None = None) -> None:
        now = now or dt_util.utcnow()
        self._flush_soll()
        mode = self._heating()
        vl = self.vl()
        heating = mode and not self._defrost(vl, now)
        self._last_heating = heating
        for room in ROOMS:
            self._watch_air(room["slug"], now)
        recent = list(self._buffer)[-3:]
        self._buffer.append({
            "t": now, "mode": mode, "heating": heating, "vl": vl,
            # ruhig = Heizbetrieb und die 15 min davor auch: nach Abtauung und Warmwasser schwingen die Rückläufe nach
            "calm": heating and all(x["heating"] for x in recent),
            "rl": {v: self.rl(v) for v in VALVES},
            "ist": {r["slug"]: self.ist(r["slug"]) for r in ROOMS},
            "air": set(self.data["air"]),
        })
        self._watch_knx()
        self._learn_tick(now)
        self._process_checks(now)
        self._measure_states(now)
        out = self.outdoor()
        for room in ROOMS:
            self._sample_room(room["slug"], now, heating, out)
        cold = self._curve_rooms()
        n_cold = len(cold) if len(cold) >= CURVE_HINT_ROOMS else 0
        # erst melden, wenn es 30 min so ist, erst zurücknehmen, wenn es 2 h nicht mehr so ist
        if bool(n_cold) == bool(self.data["curve_hint"]):
            self._curve_run = 0
        else:
            self._curve_run += 1
        need = 6 if n_cold else 24
        if bool(n_cold) != bool(self.data["curve_hint"]) and self._curve_run >= need:
            self._curve_run = 0
            if n_cold:
                names = ", ".join(f"{ROOM_BY_SLUG[slug]['name']} {_de(d)} K" for slug, d in cold)
                self.log("Heizkurve", None,
                         f"{n_cold} Räume sind zu kalt, obwohl ihre Ventile offen sind: {names}. "
                         f"Das ist Sache der Heizkurve, nicht der Ventile.")
            else:
                self.log("Heizkurve", None, "Hinweis erledigt: es sind nicht mehr mehrere Räume bei offenen Ventilen zu kalt.")
            self.data["curve_hint"] = n_cold
        self._samples += 1
        if self._samples % max(1, DATA_LOG_MINUTES // SAMPLE_MINUTES) == 0:
            self.log("Messung", None, "")
        self._save()

    # -------------------------------------------------------------- snapshot

    def _learn_view(self, v: int, now: datetime) -> dict[str, Any] | None:
        st = self.data["learn"].get(str(v))
        if st is None:
            return None
        t0 = dt_util.parse_datetime(st["t"]) or now
        return {
            "i": st["i"], "n": len(st["steps"]), "pct": st["steps"][st["i"]], "steps": st["steps"],
            "min": int((now - t0).total_seconds() / 60), "calm": st["calm"] * SAMPLE_MINUTES,
            "lo": self.settings["learn_min"], "hi": self.settings["learn_max"], "res": st["res"],
            "prev": st["prev"],
        }

    def snapshot(self) -> dict[str, Any]:
        now = dt_util.utcnow()
        ex = self.excluded()
        valves = []
        for v, c in VALVES.items():
            t = self.target(v)
            p = self.pos(v)
            close = self.close_at(v)
            diff = None if t is None else t - p
            f = self.data["fstate"].get(str(v))
            state = None if f is None else ("zu" if f >= CLOSED_F else ("offen" if f < 0.08 else "gedrosselt"))
            valves.append(
                {
                    "id": v, "schild": c["schild"], "room": c["room"], "q": c["q"],
                    "pos": p, "pos_txt": fmt_u(p), "pos_closed": p >= close,
                    "target": t, "target_txt": fmt_u(t) if t is not None else None,
                    "target_closed": t is not None and t >= close,
                    "move_txt": None if diff is None else ("bleibt" if abs(diff) < 1 else
                                                             f"{fmt_u(abs(diff))} {'zudrehen' if diff > 0 else 'aufdrehen'}"),
                    "move": None if diff is None else (0 if abs(diff) < 1 else (1 if diff > 0 else -1)),
                    "excluded": v in ex, "rl": self.rl(v), "spread": self.spread(v),
                    "state": state, "throttle": f,
                    "close_at": close, "close_txt": fmt_u(close),
                    "close_learned": self.data["close_at"].get(str(v)) is not None,
                    "dir": self.data["dir"].get(str(v)),
                    "knx": self.knx_entity(v), "pct": self.pct(v),
                    "learn": self._learn_view(v, now), "curve": self.data["curve"].get(str(v)),
                }
            )
        rooms = []
        for r in ROOMS:
            slug = r["slug"]
            ph = self.data["phases"].get(slug)
            hours = 0.0
            if ph:
                start = dt_util.parse_datetime(ph["start"]) or now
                hours = max(0.0, round((now - start).total_seconds() / 3600, 1))
            st = self.data["room_status"].get(slug)
            if self.room_knx(slug):
                st = "knx"
            elif self.data["soll"].get(slug) is None:
                st = "setup"
            elif not self.has_calc(slug):
                st = "nocalc"
            elif self.paused(slug):
                st = "paused"
            elif not self.at_targets(slug):
                st = "adjust"
            elif st not in ("ok", "measuring", "limit", "foreign"):
                st = "measuring"
            sp = [x for x in (self.spread(v) for v in r["valves"]) if x is not None]
            rooms.append(
                {
                    "slug": slug, "name": r["name"], "valves": r["valves"],
                    "ist": self.ist(slug), "soll": self.data["soll"].get(slug),
                    "status": st, "phase_hours": hours,
                    "note": self.data["room_note"].get(slug) if st in ("limit", "foreign", "adjust") else None,
                    "foreign": self.foreign(slug), "airing": self.airing(slug),
                    "paused": self.data["paused"].get(slug),
                    "spread_min": min(sp) if sp else None, "spread_max": max(sp) if sp else None,
                }
            )
        return {
            "version": VERSION,
            "now": now.isoformat(),
            "vl": self.vl(), "outdoor": self.outdoor(), "heating": self._heating(),
            "amb": self.data["amb"],
            "curve_hint": [
                {"slug": slug, "name": ROOM_BY_SLUG[slug]["name"], "diff": round(d, 1)}
                for slug, d in (self._curve_rooms() if self.data["curve_hint"] else [])
            ],
            "settings": self.settings,
            "rooms": rooms,
            "valves": valves,
            "log": list(reversed(self.data["log"][-150:])),
        }


def _append_rows(batch: list[tuple[str, list[str], list[str]]]) -> None:
    for path, header, row in batch:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new = not os.path.exists(path) or os.path.getsize(path) == 0
        if not new:
            _upgrade_header(path, header)
        with open(path, "a", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, delimiter=";")
            if new:
                writer.writerow(header)
            writer.writerow(row)


_HEADER_OK: set[tuple[str, int]] = set()


def _upgrade_header(path: str, header: list[str]) -> None:
    """A new version adds columns at the end: rewrite the first line once, old rows stay as they are."""
    mark = (path, len(header))
    if mark in _HEADER_OK:
        return
    with open(path, encoding="utf-8", newline="") as handle:
        first = handle.readline()
        if first.rstrip("\r\n").split(";") == header:
            _HEADER_OK.add(mark)
            return
        rest = handle.read()
    line = io.StringIO()
    csv.writer(line, delimiter=";").writerow(header)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as handle:
        handle.write(line.getvalue())
        handle.write(rest)
    os.replace(tmp, path)
    _HEADER_OK.add(mark)


def _read_filtered(path: str, since: str | None) -> bytes:
    if not os.path.exists(path):
        return "﻿".encode("utf-8")
    out = io.StringIO()
    with open(path, encoding="utf-8") as handle:
        for i, line in enumerate(handle):
            if i == 0 or since is None or line[:19] >= since:
                out.write(line)
    return ("﻿" + out.getvalue()).encode("utf-8")
