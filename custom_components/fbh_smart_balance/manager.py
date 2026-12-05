"""State, sampling, learning and logging for FBH Smart Balance."""
from __future__ import annotations

from collections import deque
import csv
from datetime import datetime, timedelta
import io
import logging
import math
import os
from statistics import mean, median
from typing import Any, Callable

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_HEATING,
    CONF_OUTDOOR,
    CONF_VL,
    DATA_LOG_MINUTES,
    DEFAULT_SETTINGS,
    DOMAIN,
    FILE_DATA,
    FILE_DIR,
    FILE_SETTINGS,
    LOG_KEEP,
    ROOM_BY_SLUG,
    ROOMS,
    SAMPLE_MINUTES,
    SETTINGS_HEADER,
    STEP_DEG,
    VALVES,
    VERSION,
)
from .model import (
    FIT_EVERY,
    MIN_POINTS,
    fit_characteristic,
    flow_fraction,
    fmt_u,
    learn_room_factor,
    room_targets,
    round_step,
)

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
CHECK_BEFORE_MIN = 30      # Mittelwert vor der Änderung
CHECK_AFTER_FROM = 20      # Auswertefenster nach der Änderung (Minuten)
CHECK_AFTER_TO = 40
OWN_MIN_K = 0.3            # so stark muss der geänderte Kreis reagieren
OTHER_MIN_K = 0.5          # so stark muss ein fremder Kreis reagieren, um aufzufallen
VL_MAX_DRIFT = 1.5         # K, sonst kein Kennlinien-Punkt
BIAS_MIN_ROOMS = 4         # ab so vielen Räumen mit Soll wird eine gemeinsame Abweichung erkannt
BIAS_SHARE = 0.6           # Anteil Räume mit gleicher Richtung -> Heizkurve statt Ventile


def _de(value: Any, digits: int = 1) -> str:
    """Number with German decimal comma for CSV; empty if missing."""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return ""
        return f"{value:.{digits}f}".replace(".", ",")
    return str(value)


def _deg_txt(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".").replace(".", ",") + "°"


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
        self._last_change: dict[int, datetime] = {}
        self.on_change: Callable[[], None] | None = None

    # ------------------------------------------------------------------ setup

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        first = stored is None
        data: dict[str, Any] = stored or {}
        settings = data.setdefault("settings", {})
        for key, val in DEFAULT_SETTINGS.items():
            settings.setdefault(key, list(val) if isinstance(val, list) else val)
        valves = data.setdefault("valves", {})
        for v in VALVES:
            default = settings["travel_deg"] if v in DEFAULT_SETTINGS["excluded"] else 0.0
            valves.setdefault(str(v), default)
        data.setdefault("soll", {r["slug"]: None for r in ROOMS})
        data.setdefault("room_factor", {r["slug"]: 1.0 for r in ROOMS})
        for r in ROOMS:
            data["soll"].setdefault(r["slug"], None)
            data["room_factor"].setdefault(r["slug"], 1.0)
        data.setdefault("phases", {})
        data.setdefault("kennlinie", {"points": [], "fitted": False, "rms": None})
        data.setdefault("checks", [])
        data.setdefault("log", [])
        data.setdefault("room_status", {})
        data.setdefault("bias_hint", None)
        self.data = data
        if first:
            self.log(
                "System", None,
                "Eingerichtet. Startwerte aus dem Abgleich, Stellweg 1 U + 270°, V8 und V12 bewusst zu.",
            )

    def _save(self) -> None:
        self._store.async_delay_save(lambda: self.data, 5)

    async def async_save_now(self) -> None:
        await self._store.async_save(self.data)

    def _changed(self) -> None:
        self._save()
        if self.on_change:
            self.on_change()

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

    @property
    def settings(self) -> dict[str, Any]:
        return self.data["settings"]

    def excluded(self) -> set[int]:
        return {int(v) for v in self.settings["excluded"]}

    def targets(self, slug: str) -> dict[int, float | None]:
        room = ROOM_BY_SLUG[slug]
        return room_targets(
            room["valves"],
            {v: VALVES[v]["q"] for v in VALVES},
            self.excluded(),
            self.data["soll"].get(slug),
            float(self.settings["ref_outdoor"]),
            float(self.data["room_factor"].get(slug, 1.0)),
            self.settings,
        )

    def target(self, v: int) -> float | None:
        return self.targets(VALVES[v]["room"])[v]

    def has_calc(self, slug: str) -> bool:
        """Room has at least one valve with a recommendation."""
        return any(t is not None for t in self.targets(slug).values())

    def at_targets(self, slug: str) -> bool:
        for v, t in self.targets(slug).items():
            if t is not None and abs(self.pos(v) - t) > STEP_DEG / 2:
                return False
        return True

    # ------------------------------------------------------------------- log

    def log(self, typ: str, slug: str | None, text: str, csv_fields: dict[str, Any] | None = None) -> None:
        """Log to memory (for the panel) and to the settings CSV."""
        now = dt_util.utcnow()
        text = " ".join(str(text).split())
        room_name = ROOM_BY_SLUG[slug]["name"] if slug else ""
        entry = {"t": now.isoformat(), "typ": typ, "raum": room_name, "text": text}
        log = self.data.setdefault("log", [])
        log.append(entry)
        if len(log) > LOG_KEEP:
            del log[: len(log) - LOG_KEEP]
        self.hass.bus.async_fire(f"{DOMAIN}_event", entry)
        fields = {k: "" for k in SETTINGS_HEADER}
        fields.update(
            zeit=dt_util.as_local(now).strftime("%Y-%m-%d %H:%M:%S"),
            typ=typ,
            raum=room_name,
            aussen=_de(self.outdoor()),
            vorlauf=_de(self.vl()),
            betrieb=self._text(self.cfg.get(CONF_HEATING)),
            text=("'" + text if text[:1] in "=+-@" else text).replace(";", ","),
        )
        if slug:
            fields["soll"] = _de(self.data["soll"].get(slug))
            fields["ist"] = _de(self.ist(slug))
        if csv_fields:
            fields.update({k: v for k, v in csv_fields.items() if k in fields})
        self._csv(FILE_SETTINGS, SETTINGS_HEADER, [fields[k] for k in SETTINGS_HEADER])

    def _path(self, name: str) -> str:
        return self.hass.config.path(FILE_DIR, name)

    def _csv(self, name: str, header: list[str], row: list[str]) -> None:
        self._csv_pending.append((self._path(name), header, row))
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

    async def async_export(self, which: str, days: int | None) -> bytes:
        """CSV content for download, optionally limited to the last n days."""
        name = FILE_SETTINGS if which == "einstellungen" else FILE_DATA
        since = None
        if days:
            since = (dt_util.as_local(dt_util.utcnow()) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        return await self.hass.async_add_executor_job(_read_filtered, self._path(name), since)

    # ---------------------------------------------------------------- actions

    def set_valve(self, v: int, deg: float, quiet: bool = False) -> None:
        if v not in VALVES:
            raise ValueError(f"Unbekanntes Ventil {v}")
        deg = min(max(round_step(deg), 0.0), float(self.settings["travel_deg"]))
        old = self.pos(v)
        if deg == old:
            return
        slug = VALVES[v]["room"]
        target = self.target(v)
        self.data["valves"][str(v)] = deg
        self._start_check(v, old, deg)
        self._last_change[v] = dt_util.utcnow()
        self._reset_phase(slug)
        if target is None:
            note = "bewusst zu" if v in self.excluded() else "ohne Empfehlung"
        elif target == deg:
            note = "wie empfohlen"
        else:
            note = f"empfohlen {fmt_u(target)}"
        self.log(
            "Ventil", slug,
            f"V{v}: {fmt_u(old)} → {fmt_u(deg)} ({note})",
            {
                "ventil": f"V{v}", "schild": VALVES[v]["schild"],
                "vorher_grad": _de(old), "nachher_grad": _de(deg),
                "vorher": fmt_u(old), "nachher": fmt_u(deg),
                "empfohlen_grad": _de(target), "empfohlen": fmt_u(target) if target is not None else "",
                "wie_empfohlen": "" if target is None else ("ja" if target == deg else "nein"),
                "ruecklauf": _de(self.rl(v)), "spreizung": _de(self.spread(v)),
            },
        )
        if not quiet:
            self._changed()

    def apply_room(self, slug: str) -> None:
        """User set all valves of the room as recommended."""
        if slug not in ROOM_BY_SLUG:
            raise ValueError(f"Unbekannter Raum {slug}")
        for v, t in self.targets(slug).items():
            if t is not None:
                self.set_valve(v, t, quiet=True)
        self._changed()

    def set_soll(self, slug: str, value: float | None) -> None:
        if slug not in ROOM_BY_SLUG:
            raise ValueError(f"Unbekannter Raum {slug}")
        if value is not None:
            value = min(max(round(float(value) * 2) / 2, 14.0), 26.0)
        old = self.data["soll"].get(slug)
        if old == value:
            return
        self.data["soll"][slug] = value
        self._reset_phase(slug)
        tg = self.targets(slug)
        reco = " / ".join(f"V{v} {fmt_u(t) if t is not None else '–'}" for v, t in tg.items())
        self.log(
            "Soll", slug,
            f"Wunschtemperatur {_de(old) or '–'} → {_de(value) or '–'} °C. Empfehlung: {reco}",
            {"vorher": f"{_de(old)} °C" if old is not None else "", "nachher": f"{_de(value)} °C" if value is not None else "",
             "empfohlen": reco},
        )
        self._changed()

    def set_excluded(self, v: int, flag: bool) -> None:
        if v not in VALVES:
            raise ValueError(f"Unbekanntes Ventil {v}")
        ex = self.excluded()
        if (v in ex) == flag:
            return
        ex = ex | {v} if flag else ex - {v}
        self.settings["excluded"] = sorted(ex)
        slug = VALVES[v]["room"]
        self._reset_phase(slug)
        self.log("Einstellung", slug, f"V{v} {'bewusst zu' if flag else 'wieder in der Berechnung'}",
                 {"ventil": f"V{v}", "schild": VALVES[v]["schild"]})
        self._changed()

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
            self.log("Einstellung", None, "; ".join(changes))
            self._changed()

    def reset_learning(self) -> None:
        self.data["room_factor"] = {r["slug"]: 1.0 for r in ROOMS}
        self.data["kennlinie"] = {"points": [], "fitted": False, "rms": None}
        self.settings["k_exp"] = DEFAULT_SETTINGS["k_exp"]
        self.settings["k_range"] = DEFAULT_SETTINGS["k_range"]
        for r in ROOMS:
            self._reset_phase(r["slug"])
        self.log("System", None, "Gelerntes zurückgesetzt (Raumfaktoren und Kennlinie).")
        self._changed()

    def add_note(self, text: str) -> None:
        text = text.strip()[:300]
        if text:
            self.log("Notiz", None, text)
            self._changed()

    # -------------------------------------------------------------- sampling

    async def async_sample(self, now: datetime | None = None) -> None:
        now = now or dt_util.utcnow()
        heating = self._heating()
        self._buffer.append({"t": now, "heating": heating, "vl": self.vl(), "rl": {v: self.rl(v) for v in VALVES}})
        self._process_checks(now)
        out = self.outdoor()
        for room in ROOMS:
            self._sample_room(room["slug"], now, heating, out)
        self._samples += 1
        if self._samples % max(1, DATA_LOG_MINUTES // SAMPLE_MINUTES) == 0:
            self._write_data(now)
        self._changed()

    def _reset_phase(self, slug: str) -> None:
        self.data["phases"].pop(slug, None)

    def _bias(self) -> float:
        """Common deviation of all rooms (heating curve too high/low), 0 if none detected."""
        tol = self.settings["tolerance"]
        devs = []
        for r in ROOMS:
            soll = self.data["soll"].get(r["slug"])
            if soll is None or not self.has_calc(r["slug"]):
                continue
            ph = self.data["phases"].get(r["slug"])
            ist = ph["ist"] / ph["n"] if ph and ph["n"] else self.ist(r["slug"])
            if ist is not None:
                devs.append(ist - soll)
        if len(devs) < BIAS_MIN_ROOMS:
            return 0.0
        warm = sum(1 for d in devs if d > tol)
        cold = sum(1 for d in devs if d < -tol)
        if max(warm, cold) / len(devs) < BIAS_SHARE:
            return 0.0
        return median(devs)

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
        ph = self.data["phases"].setdefault(
            slug, {"start": now.isoformat(), "n": 0, "ist": 0.0, "out": 0.0}
        )
        if heating and ist is not None and out is not None:
            ph["n"] += 1
            ph["ist"] += ist
            ph["out"] += out
        if status.get(slug) not in ("ok", "measuring"):
            status[slug] = "measuring"
        start = dt_util.parse_datetime(ph["start"]) or now
        hours = (now - start).total_seconds() / 3600
        heat_hours = ph["n"] * SAMPLE_MINUTES / 60
        if hours < self.settings["phase_hours"] or heat_hours < self.settings["phase_heating_hours"]:
            return
        mean_ist = ph["ist"] / ph["n"]
        mean_out = ph["out"] / ph["n"]
        bias = self._bias()
        self._reset_phase(slug)
        if bias:
            last = dt_util.parse_datetime(self.data.get("bias_hint") or "")
            if last is None or now - last > timedelta(hours=24):
                self.data["bias_hint"] = now.isoformat()
                self.log(
                    "Hinweis", None,
                    f"Die meisten Räume sind im Mittel {_de(abs(bias))} K zu {'warm' if bias > 0 else 'kalt'}. "
                    f"Das ist Sache der Heizkurve, nicht der Ventile. Die Ventil-Empfehlungen gleichen nur "
                    f"die Unterschiede zwischen den Räumen aus.",
                )
        diff = mean_ist - soll - bias
        if abs(diff) <= self.settings["tolerance"]:
            if status.get(slug) != "ok":
                extra = f", gemeinsame Abweichung {_de(bias)} K herausgerechnet" if bias else ""
                self.log("Messphase", slug,
                         f"Passt: im Mittel {_de(mean_ist)} °C bei Soll {_de(soll)} °C (Außen {_de(mean_out)} °C{extra}).")
            status[slug] = "ok"
            return
        old = float(self.data["room_factor"].get(slug, 1.0))
        new = learn_room_factor(old, soll, mean_ist - bias, mean_out)
        if new is None:
            self.log("Messphase", slug,
                     f"Abweichung {_de(diff)} K, aber zu warm draußen zum Lernen (Außen {_de(mean_out)} °C).")
            status[slug] = "measuring"
            return
        self.data["room_factor"][slug] = round(new, 3)
        tg = self.targets(slug)
        reco = " / ".join(f"V{v} {fmt_u(t) if t is not None else '–'}" for v, t in tg.items())
        extra = f" (gemeinsame Abweichung {_de(bias)} K herausgerechnet)" if bias else ""
        self.log(
            "Gelernt", slug,
            f"Im Mittel {_de(mean_ist)} °C statt {_de(soll)} °C{extra}. "
            f"Raumfaktor {old:.2f} → {new:.2f}. Neu: {reco}",
            {"empfohlen": reco},
        )
        status[slug] = "adjust" if not self.at_targets(slug) else "measuring"

    def _window(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return [s for s in self._buffer if start <= s["t"] <= end]

    @staticmethod
    def _mean(values: list[float | None]) -> float | None:
        vals = [x for x in values if x is not None]
        return mean(vals) if vals else None

    def _start_check(self, v: int, old: float, new: float) -> None:
        now = dt_util.utcnow()
        for chk in self.data["checks"]:
            if int(chk["v"]) == v:
                # noch nicht ausgewertet: Ausgangszustand behalten, neues Ziel und neue Wartezeit
                chk["b"], chk["t"] = new, now.isoformat()
                if chk["a"] == new:
                    self.data["checks"].remove(chk)
                return
        before = self._window(now - timedelta(minutes=CHECK_BEFORE_MIN), now)
        if not before:
            return
        self.data["checks"].append(
            {
                "v": v, "t": now.isoformat(), "a": old, "b": new,
                "rl": {str(x): self._mean([s["rl"][x] for s in before]) for x in VALVES},
                "vl": self._mean([s["vl"] for s in before]),
                "heat": sum(1 for s in before if s["heating"]) / len(before),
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
                continue  # zu alt (z. B. nach Neustart)
            after = self._window(t0 + timedelta(minutes=CHECK_AFTER_FROM), t0 + timedelta(minutes=CHECK_AFTER_TO))
            if after:
                self._evaluate_check(chk, after)
        self.data["checks"] = keep

    def _evaluate_check(self, chk: dict[str, Any], after: list[dict[str, Any]]) -> None:
        v = int(chk["v"])
        slug = VALVES[v]["room"]
        rl_after = {x: self._mean([s["rl"][x] for s in after]) for x in VALVES}
        vl_after = self._mean([s["vl"] for s in after])
        heat_after = sum(1 for s in after if s["heating"]) / len(after)
        delta = {}
        for x in VALVES:
            b, a = chk["rl"].get(str(x)), rl_after[x]
            if a is not None and b is not None:
                delta[x] = a - b
        # Zuordnung prüfen
        if abs(chk["b"] - chk["a"]) >= 45 and v in delta and chk["heat"] > 0.7 and heat_after > 0.7:
            own = abs(delta[v])
            t0 = dt_util.parse_datetime(chk["t"])
            lo, hi = t0 - timedelta(minutes=CHECK_BEFORE_MIN + CHECK_AFTER_TO), t0 + timedelta(minutes=CHECK_AFTER_TO)
            touched = {x for x, tc in self._last_change.items() if x != v and lo <= tc <= hi}
            others = {x: abs(d) for x, d in delta.items() if x != v and x not in touched}
            if others:
                top = max(others, key=others.get)
                if own < OWN_MIN_K and others[top] >= OTHER_MIN_K:
                    self.log(
                        "Auffällig", slug,
                        f"Nach Änderung an V{v} reagierte S{top:02d} ({_de(delta[top])} K), "
                        f"S{v:02d} kaum ({_de(delta[v])} K). Zuordnung prüfen.",
                        {"ventil": f"V{v}"},
                    )
        # Kennlinien-Punkt
        vl_b = chk.get("vl")
        if (
            v in delta and vl_b is not None and vl_after is not None
            and abs(vl_after - vl_b) <= VL_MAX_DRIFT
            and chk["heat"] > 0.7 and heat_after > 0.7
            and chk["b"] < self.settings["travel_deg"] and chk["a"] < self.settings["travel_deg"]
        ):
            rl_b = chk["rl"].get(str(v))
            rl_a = rl_after[v]
            sp_b = vl_b - rl_b if rl_b is not None else None
            sp_a = vl_after - rl_a if rl_a is not None else None
            if sp_b and sp_a and sp_b > 0.5 and sp_a > 0.5:
                ratio = min(20.0, max(0.05, sp_b / sp_a))
                kl = self.data["kennlinie"]
                kl["points"].append({"v": v, "a": chk["a"], "b": chk["b"], "ratio": round(ratio, 4), "t": chk["t"]})
                kl["points"] = kl["points"][-200:]
                self.log(
                    "Kennlinie", slug,
                    f"Punkt {len(kl['points'])}: V{v} {fmt_u(chk['a'])} → {fmt_u(chk['b'])}, "
                    f"Spreizung {_de(sp_b)} → {_de(sp_a)} K",
                    {"ventil": f"V{v}", "vorher_grad": _de(chk["a"]), "nachher_grad": _de(chk["b"]),
                     "spreizung": _de(sp_a)},
                )
                self._refit()

    def _refit(self) -> None:
        kl = self.data["kennlinie"]
        if len(kl["points"]) < MIN_POINTS or len(kl["points"]) % FIT_EVERY:
            return
        res = fit_characteristic(kl["points"], self.settings["k_exp"], self.settings["k_range"], self.settings["travel_deg"])
        if res is None:
            return
        k_exp, k_range, rms = res
        changed = (k_exp, k_range) != (self.settings["k_exp"], self.settings["k_range"])
        self.settings["k_exp"], self.settings["k_range"] = k_exp, k_range
        kl["fitted"], kl["rms"] = True, round(rms, 3)
        if changed:
            self.log("Kennlinie", None,
                     f"Neu berechnet aus {len(kl['points'])} Punkten: Exponent {_de(k_exp, 2)}, "
                     f"kein Durchfluss ab {fmt_u(k_range)}. Empfehlungen können sich dadurch ändern.")

    def _write_data(self, now: datetime) -> None:
        header = ["zeit", "aussen", "vorlauf", "betrieb"]
        row = [dt_util.as_local(now).strftime("%Y-%m-%d %H:%M:%S"), _de(self.outdoor()), _de(self.vl()),
               self._text(self.cfg.get(CONF_HEATING))]
        for r in ROOMS:
            header += [f"{r['slug']}_ist", f"{r['slug']}_soll"]
            row += [_de(self.ist(r["slug"])), _de(self.data["soll"].get(r["slug"]))]
        for v in VALVES:
            header += [f"V{v}_ruecklauf", f"V{v}_spreizung", f"V{v}_grad"]
            row += [_de(self.rl(v)), _de(self.spread(v)), _de(self.pos(v))]
        self._csv(FILE_DATA, header, row)

    # -------------------------------------------------------------- snapshot

    def snapshot(self) -> dict[str, Any]:
        now = dt_util.utcnow()
        ex = self.excluded()
        valves = []
        for v, c in VALVES.items():
            t = self.target(v)
            p = self.pos(v)
            diff = None if t is None else t - p
            valves.append(
                {
                    "id": v, "schild": c["schild"], "room": c["room"], "q": c["q"],
                    "pos": p, "pos_txt": fmt_u(p),
                    "target": t, "target_txt": fmt_u(t) if t is not None else None,
                    "move_txt": None if diff is None else ("bleibt" if abs(diff) < 1 else
                                                             f"{fmt_u(abs(diff))} {'zudrehen' if diff > 0 else 'aufdrehen'}"),
                    "move": None if diff is None else (0 if abs(diff) < 1 else (1 if diff > 0 else -1)),
                    "excluded": v in ex, "rl": self.rl(v), "spread": self.spread(v),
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
            elif st not in ("ok", "measuring"):
                st = "measuring"
            sp = [x for x in (self.spread(v) for v in r["valves"]) if x is not None]
            rooms.append(
                {
                    "slug": slug, "name": r["name"], "valves": r["valves"],
                    "ist": self.ist(slug), "soll": self.data["soll"].get(slug),
                    "status": st, "phase_hours": hours,
                    "factor": self.data["room_factor"].get(slug, 1.0),
                    "spread_min": min(sp) if sp else None, "spread_max": max(sp) if sp else None,
                }
            )
        kl = self.data["kennlinie"]
        curve = [[d, round(flow_fraction(d, self.settings["k_exp"], self.settings["k_range"]), 3)]
                 for d in [i * 22.5 for i in range(int(self.settings["travel_deg"] / 22.5) + 1)]]
        return {
            "version": VERSION,
            "now": now.isoformat(),
            "vl": self.vl(), "outdoor": self.outdoor(), "heating": self._heating(),
            "settings": self.settings,
            "kennlinie": {"points": len(kl["points"]), "fitted": kl["fitted"], "rms": kl["rms"],
                          "k_exp": self.settings["k_exp"], "k_range": self.settings["k_range"],
                          "k_range_txt": fmt_u(self.settings["k_range"]), "curve": curve,
                          "min_points": MIN_POINTS, "fit_every": FIT_EVERY},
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
