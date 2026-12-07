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
    DATA_LOG_MINUTES,
    DEFAULT_CLOSE,
    DEFAULT_SETTINGS,
    DEFROST_DROP_K,
    DOMAIN,
    EVAL_MEAN_MIN,
    EVENT_HEADER,
    FILE_DIR,
    FILE_LOG,
    LOG_KEEP,
    OPEN_MAX,
    ROOM_BY_SLUG,
    ROOMS,
    SAMPLE_MINUTES,
    SPREAD_OFFSET_SEED,
    STEP_DEG,
    VALVES,
    VERSION,
)
from .model import (
    closure_fraction,
    common_bias,
    fmt_u,
    pick_valve,
    round_step,
    start_position,
    step_closer,
    step_open,
)

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
CHECK_BEFORE_MIN = 30      # Mittelwert vor einer Änderung
CHECK_AFTER_FROM = 20      # Auswertefenster nach der Änderung (Minuten)
CHECK_AFTER_TO = 40
OWN_MIN_K = 0.3            # so wenig reagiert der eigene Rücklauf
OTHER_MIN_K = 1.5          # so stark muss ein fremder Rücklauf reagieren, um aufzufallen
SETTLE_MIN = 40            # so lange nach dem Drehen wird der Zustand nicht bewertet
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

    # ------------------------------------------------------------------ setup

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        first = stored is None
        data: dict[str, Any] = stored or {}
        settings = data.setdefault("settings", {})
        for key, val in DEFAULT_SETTINGS.items():
            settings.setdefault(key, list(val) if isinstance(val, list) else val)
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
        updated = data.get("version") not in (None, VERSION)
        data["version"] = VERSION
        self.data = data
        if first:
            self.log("System", None, "Eingerichtet. Startstellungen aus dem Abgleich, V8 und V12 bewusst zu.")
        elif updated or "target_init" not in data:
            self.log(
                "System", None,
                f"Version {VERSION}: Bis 0 U + 292,5° gilt ein Ventil als offen. Fühlerzuordnung wird auch bei "
                f"kleinen Schritten geprüft, Wirkung jedes Schritts steht im Protokoll. Lüften und Abtauung werden "
                f"erkannt und nicht bewertet. Räume können als fremdbeheizt markiert werden. "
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

    def target(self, v: int) -> float | None:
        if v in self.excluded():
            return None
        return float(self.data["target"][str(v)])

    def targets(self, slug: str) -> dict[int, float | None]:
        return {v: self.target(v) for v in ROOM_BY_SLUG[slug]["valves"]}

    def has_calc(self, slug: str) -> bool:
        return any(t is not None for t in self.targets(slug).values())

    def at_targets(self, slug: str) -> bool:
        for v, t in self.targets(slug).items():
            if t is not None and abs(self.pos(v) - t) > STEP_DEG / 2:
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
        return head

    def _snapshot_cols(self) -> list[str]:
        row = [_de(self.outdoor()), _de(self.vl()), self._text(self.cfg.get(CONF_HEATING))]
        for r in ROOMS:
            row += [_de(self.ist(r["slug"])), _de(self.data["soll"].get(r["slug"]))]
        for v in VALVES:
            row += [_de(self.rl(v)), _de(self.spread(v)), _de(self.pos(v)), _de(self.target(v))]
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
        deg = min(max(round_step(deg), 0.0), float(self.settings["travel_deg"]))
        old = self.pos(v)
        if deg == old:
            return
        slug = VALVES[v]["room"]
        target = self.target(v)
        self.data["valves"][str(v)] = deg
        now = dt_util.utcnow()
        self._start_check(v, old, deg, now)
        self.data["changed"][str(v)] = now.isoformat()
        self.data["fstate"].pop(str(v), None)
        self._reset_phase(slug)
        self.data["room_note"].pop(slug, None)
        if target is None:
            note = "bewusst zu, ohne Empfehlung"
        elif target == deg:
            note = "wie empfohlen"
        else:
            note = f"empfohlen war {self._pos_label(v, target)}, eigene Stellung übernommen"
            self.data["target"][str(v)] = deg
        self.log(
            "Ventil", slug, f"V{v}: {fmt_u(old)} → {self._pos_label(v, deg)} ({note})", valve=v,
            before=_de(old), after=_de(deg), reco=_de(target),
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
        allowed = {"travel_deg": (180.0, 1440.0), "tolerance": (0.1, 1.5), "phase_hours": (6.0, 168.0)}
        changes = []
        for key, val in values.items():
            if key not in allowed:
                raise ValueError(f"Unbekannte Einstellung {key}")
            lo, hi = allowed[key]
            val = min(max(float(val), lo), hi)
            if key == "travel_deg":
                val = round_step(val)
            if self.settings.get(key) != val:
                changes.append(f"{key}: {self.settings.get(key)} → {val}")
                self.settings[key] = val
        if changes:
            self.log("Einstellung", None, ", ".join(changes))
            self._save()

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
            if self.data["room_status"].get(r["slug"]) == "foreign":
                continue
            ph = self.data["phases"].get(r["slug"])
            ist = ph["ist"] / ph["n"] if ph and ph["n"] else self.ist(r["slug"])
            if ist is not None:
                devs.append(ist - soll)
        return common_bias(devs, self.settings["tolerance"])

    def _decide(self, slug: str, soll: float, ist: float, bias: float, source: str) -> None:
        """One step for the room: throttle one valve, open one valve, or leave it."""
        status = self.data["room_status"]
        notes = self.data["room_note"]
        tol = self.settings["tolerance"]
        diff = ist - soll - bias
        extra = f", gemeinsame Abweichung {_de(bias)} K (Heizkurve) herausgerechnet" if bias else ""
        if abs(diff) <= tol:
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
            self.log("Grenze", slug,
                     f"{source}: {_de(abs(diff))} K zu {word}, aber {end}.{hint}{extra}")
            status[slug] = "limit"
            notes[slug] = f"{_de(ist)} °C bei Soll {_de(soll)} °C, {_de(abs(diff))} K zu {word}, aber {end}.{hint}"
            return
        old = self.pos(v)
        new = step_closer(old, self.close_at(v)) if direction > 0 else step_open(old, self.close_at(v))
        self.data["target"][str(v)] = new
        self.log(
            "Empfehlung", slug,
            f"{source}: {_de(ist)} °C statt {_de(soll)} °C, {_de(abs(diff))} K zu {word}{extra}. "
            f"V{v}: {fmt_u(old)} → {self._pos_label(v, new)}",
            valve=v, before=_de(old), reco=_de(new),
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
        if not self.has_calc(slug):
            status[slug] = "nocalc"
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
        if status.get(slug) not in ("ok", "measuring", "limit", "foreign"):
            status[slug] = "measuring"
        start = dt_util.parse_datetime(ph["start"]) or now
        hours = (now - start).total_seconds() / 3600
        heat_hours = ph["n"] * SAMPLE_MINUTES / 60
        if hours < self.settings["phase_hours"] or heat_hours < self.settings["phase_heating_hours"]:
            return
        if self.airing(slug):
            return
        mean_ist = ph["ist"] / ph["n"]
        bias = self._bias()
        self._reset_phase(slug)
        self._decide(slug, soll, mean_ist, bias, "Messphase")

    def _watch_air(self, slug: str, now: datetime) -> None:
        """A fast drop of the room temperature is airing, not the heating. Such samples do not count."""
        ist = self.ist(slug)
        air = self.data["air"]
        cur = air.get(slug)
        if self.data["soll"].get(slug) is None:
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
        sp = {v: vl - r for v, r in rl.items() if r is not None}
        offs = self.data["offs"]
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
            if f >= CLOSED_F and pos <= OPEN_MAX:
                self.data["chk"][key] = mark
                self.log("Auffällig", slug,
                         f"V{v} steht auf {fmt_u(pos)}, der Rücklauf ist aber kalt ({_de(rl[v])} °C). "
                         f"Kein Durchfluss? Stellung prüfen.", valve=v)
            elif f >= CLOSED_F and not believed_closed:
                self.data["close_at"][key] = pos
                self.data["chk"][key] = mark
                self.log("Schließpunkt", slug,
                         f"V{v} ist bei {fmt_u(pos)} schon zu (Rücklauf {_de(rl[v])} °C). Gemerkt. "
                         f"Die Stellung bleibt, der Kreis gilt jetzt als zu.", valve=v, before=_de(pos))
            elif f < OPEN_F and believed_closed and self._stable(v, now, 60):
                new_close = min(pos + STEP_DEG, float(self.settings["travel_deg"]))
                self.data["close_at"][key] = new_close
                self.data["chk"][key] = mark
                if v not in self.excluded() and abs(self.data["target"][key] - pos) < STEP_DEG / 2:
                    self.data["target"][key] = new_close
                    self._reset_phase(slug)
                    self.log("Schließpunkt", slug,
                             f"V{v} lässt bei {fmt_u(pos)} noch durch (Rücklauf {_de(rl[v])} °C). "
                             f"Zum Schließen weiter auf {fmt_u(new_close)}.",
                             valve=v, before=_de(pos), reco=_de(new_close))
                else:
                    self.log("Schließpunkt", slug,
                             f"V{v} lässt bei {fmt_u(pos)} noch durch (Rücklauf {_de(rl[v])} °C).", valve=v)
            elif self._stable(v, now, 60):
                self.data["chk"][key] = mark

    def _start_check(self, v: int, old: float, new: float, now: datetime) -> None:
        for chk in self.data["checks"]:
            if int(chk["v"]) == v:
                chk["b"], chk["t"] = new, now.isoformat()
                if chk["a"] == new:
                    self.data["checks"].remove(chk)
                return
        # nur Werte aus dem Heizbetrieb: eine Abtauung kurz vor dem Drehen verdirbt den Vergleich nicht
        before = [s for s in self._window(now - timedelta(minutes=CHECK_BEFORE_MIN), now) if s["heating"]]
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
            if now > t0 + timedelta(minutes=CHECK_AFTER_TO + 60):
                continue
            after = self._window(t0 + timedelta(minutes=CHECK_AFTER_FROM), t0 + timedelta(minutes=CHECK_AFTER_TO))
            if after:
                self._check_effect(chk, t0, [s for s in after if s["heating"]])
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
            self.log("Wirkung", slug, f"{step}. Nicht auswertbar: zu wenig Heizbetrieb davor oder danach "
                                      f"(Abtauung oder Warmwasser).", valve=v)
            return
        delta = {}
        mean_after = {}
        for x in VALVES:
            b, a = chk["rl"].get(str(x)), self._mean([s["rl"][x] for s in after])
            if a is not None and b is not None:
                delta[x] = a - b
                mean_after[x] = a
        if v not in delta:
            return
        self.log("Wirkung", slug,
                 f"{step}. Rücklauf {_de(chk['rl'][str(v)])} → {_de(mean_after[v])} °C "
                 f"({'+' if delta[v] > 0 else ''}{_de(delta[v])} K) nach {CHECK_AFTER_FROM}–{CHECK_AFTER_TO} min.",
                 valve=v, before=_de(chk["a"]), after=_de(chk["b"]))
        lo, hi = t0 - timedelta(minutes=CHECK_BEFORE_MIN + CHECK_AFTER_TO), t0 + timedelta(minutes=CHECK_AFTER_TO)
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
        for room in ROOMS:
            self._watch_air(room["slug"], now)
        self._buffer.append({
            "t": now, "mode": mode, "heating": heating, "vl": vl,
            "rl": {v: self.rl(v) for v in VALVES},
            "ist": {r["slug"]: self.ist(r["slug"]) for r in ROOMS},
            "air": set(self.data["air"]),
        })
        self._process_checks(now)
        self._measure_states(now)
        out = self.outdoor()
        for room in ROOMS:
            self._sample_room(room["slug"], now, heating, out)
        self._samples += 1
        if self._samples % max(1, DATA_LOG_MINUTES // SAMPLE_MINUTES) == 0:
            self.log("Messung", None, "")
        self._save()

    # -------------------------------------------------------------- snapshot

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
            if self.data["soll"].get(slug) is None:
                st = "setup"
            elif not self.has_calc(slug):
                st = "nocalc"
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
                    "spread_min": min(sp) if sp else None, "spread_max": max(sp) if sp else None,
                }
            )
        return {
            "version": VERSION,
            "now": now.isoformat(),
            "vl": self.vl(), "outdoor": self.outdoor(), "heating": self._heating(),
            "amb": self.data["amb"],
            "settings": self.settings,
            "rooms": rooms,
            "valves": valves,
            "log": list(reversed(self.data["log"][-150:])),
        }


def _append_rows(batch: list[tuple[str, list[str], list[str]]]) -> None:
    for path, header, row in batch:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new = not os.path.exists(path) or os.path.getsize(path) == 0
        with open(path, "a", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, delimiter=";")
            if new:
                writer.writerow(header)
            writer.writerow(row)


def _read_filtered(path: str, since: str | None) -> bytes:
    if not os.path.exists(path):
        return "﻿".encode("utf-8")
    out = io.StringIO()
    with open(path, encoding="utf-8") as handle:
        for i, line in enumerate(handle):
            if i == 0 or since is None or line[:19] >= since:
                out.write(line)
    return ("﻿" + out.getvalue()).encode("utf-8")
