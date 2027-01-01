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

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    AIR_DROP_K,
    AIR_MAX_MIN,
    AIR_RECOVER_K,
    AIR_SHORT_K,
    AIR_WINDOW_MIN,
    AMB_DEFAULT,
    AUTO_CHECK_MIN,
    WARM_EXTRA_K,
    MAX_DOWN_PCT,
    THROTTLE_GAP_MIN,
    CATCH_DEV_K,
    OVER_AFTER_MIN,
    OVER_BLOCK_H,
    OVER_JUDGE_H,
    OVER_KEEP_DAYS,
    OVER_PV_KW,
    OVER_RISE_K,
    OVER_STEP_MIN,
    OVER_STEP_PCT,
    OVER_SETTLE_MIN,
    OVER_SETTLE_LOW,
    OVER_SETTLE_HIGH,
    OVER_FLAT_K,
    OVER_PROOF_MIN,
    WARM_LOW_H,
    WARM_LOW_MIN_H,
    WARM_FREE_K,
    WARM_SHARE,
    WARM_SHARE_PROVEN,
    WARM_GAIN_DEFAULT,
    WARM_GAIN_MIN,
    WARM_GAIN_MAX,
    WARM_REFILL_U,
    WARM_REFILL_GAP_MIN,
    WARM_PUSH_MAX_K,
    HALT_RETURN_O,
    HALT_REFILL_O,
    HALT_STEP_OVER_U,
    HALT_RETURN_DEV_K,
    HALT_RETURN_TREND,
    OVER_SUN_H,
    SHALLOW_THROTTLE_K,
    SHALLOW_DEV_K,
    SHALLOW_MAX_H,
    BASE_SKIP_HOT_H,
    CATCH_PEAK_K,
    COLD_STEP_MIN,
    MISMATCH_MIN,
    NAG_HOURS,
    NO_HEAT_HOURS,
    PROBE_MAX_H,
    CATCH_OWN_MIN,
    STEADY_HOLD_MIN,
    STEADY_MAX_AGE_H,
    STEADY_TREND_K,
    STUCK_HOURS,
    AUTO_HOLD_HOURS,
    BASE_DAY_MAX,
    CLIMATE,
    BASE_DAY_MAX_FAR,
    BASE_FAR,
    BASE_INTERVAL_FAST_H,
    BASE_INTERVAL_H,
    BASE_SAT_FRAC,
    BASE_MIN_CHECKS,
    CLOSE_SEED,
    CONF_HEATING,
    CONF_OUTDOOR,
    CONF_VL,
    CURVE_CHECK_H,
    CURVE_HINT_ROOMS,
    DATA_LOG_MINUTES,
    DEFAULT_CLOSE,
    DEFAULT_PV,
    DEFAULT_SETTINGS,
    DEFROST_DROP_K,
    DOMAIN,
    EVAL_DAY_HOURS,
    EVAL_DAY_MIN_HOURS,
    EVAL_RECENT_COLD,
    EVAL_RECENT_H,
    EVAL_SOLL_JUMP_K,
    EVAL_SOLL_SETTLE_H,
    WINDOW_UNKNOWN_MIN,
    EVAL_HOURS,
    EVAL_MEAN_MIN,
    EVENT_HEADER,
    EXTRA_SENSORS,
    EXTRA_SENSORS_2,
    EXTRA_SENSORS_3,
    EXTRA_SENSORS_4,
    EXTRA_STATES,
    EXTRA_SENSORS_5,
    EXTRA_STATES_2,
    COMP_POWER,
    COMP_ON_W,
    COMP_OFF_W,
    COMP_DEBOUNCE_S,
    COMP_GAP_MAX_S,
    CURVE_ROOM_MIN_R2,
    FILE_DIR,
    FILE_LOG,
    FINE_DEG,
    HIST_KEEP_HOURS,
    FAST_DEV_K,
    FAST_STEP_FACTOR,
    FAST_STEP_MIN,
    FOREIGN_MIN_PCT,
    MIN_STEP_PCT,
    OVERSHOOT_LOOK_H,
    FORECAST_HOURS,
    HUMIDITY,
    KNX_DEFAULT,
    LEARN_STEADY_K,
    LEARN_WINDOW_MIN,
    LOG_KEEP,
    OPEN_MAX,
    PASSIVE_CHECK_H,
    PASSIVE_LEVELS,
    PASSIVE_MIN_N,
    PASSIVE_SETTLE_MIN,
    PROBE_ABORT_K,
    PROBE_EVERY_H,
    PROBE_IDLE_H,
    PROBE_MAX_DEV_K,
    PROBE_PARALLEL,
    PROBE_STEP_MIN,
    PROBE_STEP_PCT,
    PV_FORECAST,
    RESEND_MIN,
    ROOM_BY_SLUG,
    ROOM_DESIGN,
    ROOMS,
    SAMPLE_MINUTES,
    SPREAD_OFFSET_SEED,
    STEADY_K,
    STEP_DEG,
    TREND_MAX_WAITS,
    TREND_MIN,
    TREND_OTHER_DIR_MIN,
    TREND_SAME_DIR_MIN,
    TREND_TURN_K,
    TREND_WAIT_HOURS,
    VALVES,
    SAFETY_MIN_TOTAL,
    VERSION,
    WEATHER_ENTITY,
    WINDOW_DEBOUNCE_MIN,
    WINDOWS,
    ZONE_OF,
    ZONES,
)
from .bilanz import BILANZ_COLS, BILANZ_EXPORT, BILANZ_IMPORT, BILANZ_LOAD, BILANZ_STROM, NET_COLS, BilanzMixin
from .control import (
    DEFAULT_CURVE,
    LIMITS,
    Curve,
    Model,
    UnitDay,
    choose,
    compare_curves,
    curve_from_return,
    SHARE_FLOOR,
    curve_from_points,
    curve_from_room,
    CURVE_MAX_RMSE,
    FULL_MIN_PCT,
    with_floor,
    design_share,
    design_u,
    FALLBACK_MIN_K,
    fallback,
    fit,
    hand_flow,
    heating_verdict,
    min_pct,
    plan_pcts,
    reserve_class,
    rows_for,
    start_pct,
    unit_u,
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
from .learn import halt_want
from .learn import shape as curve_shape
from .learn_ha import ENT_HEAT_W, ENT_WEICHE, LearnMixin
from .safety import flow_block, share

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
WINDOW_ENTITY = re.compile(r"^binary_sensor\.[a-z0-9_]+$")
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


# Tageszeile je Raum: n/dev/vl/vln aus dem Heizbetrieb, steps = Stellschritte, cn/cold/warm = Messungen gesamt, unter
# und über dem Regelband, cr/cm = laufende und längste Kältephase (in Messungen)
_DAY_ZERO = {"dev": 0.0, "n": 0, "vl": 0.0, "vln": 0, "steps": 0, "cn": 0, "cold": 0, "warm": 0, "cr": 0, "cm": 0}


def _deg(value: Any) -> str:
    """Angle for the CSV: one decimal as before, two only for half notches (303,75)."""
    if value is None:
        return ""
    return _de(value, 1 if abs(value * 10 - round(value * 10)) < 1e-6 else 2)


class Manager(BilanzMixin, LearnMixin):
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
        self._soll_src: dict[str, str] = {}
        self._climate_echo: dict[str, float] = {}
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
        data.setdefault("knx_set", {})
        data.setdefault("auto", {})
        data.setdefault("hist", [])
        data.setdefault("hist_cur", None)
        data.setdefault("models", {})
        data.setdefault("vcurve", {})
        data.setdefault("curve_eval", {})
        data.setdefault("safety_note", {})
        data.setdefault("win", {})
        data.setdefault("passive", {})
        data.setdefault("boot", [])
        for key in ("probe", "probe_t", "step", "forecast"):
            data.setdefault(key, {})
        safety = settings.get("safety")
        if not isinstance(safety, dict):
            safety = {}
        for key, val in DEFAULT_SETTINGS["safety"].items():
            safety.setdefault(key, val)
        settings["safety"] = safety
        old_version = data.get("version")
        if old_version in ("0.3.0", "0.3.1") and close.get("7") == 337.5:
            # 07.12.2026 23:47 nach 40 min falsch gelernt: der Rücklauf von V7 stieg noch
            close["7"] = None
        if old_version in ("0.3.0", "0.3.1", "0.3.2", "0.4.0"):
            if settings.get("learn_min") == 40:
                settings["learn_min"] = 60      # 40 min reichten nicht: die Stufen galten zu früh als ruhig
            if not settings.get("pv_entity"):
                settings["pv_entity"] = DEFAULT_PV
        updated = data.get("version") not in (None, VERSION)
        data["version"] = VERSION
        self.data = data
        preset = bool(self.cfg.get("preset", True)) and not data.get("preset_060")
        if preset:
            self._preset(first)
        elif first:
            self.log("System", None, "Eingerichtet. Startstellungen aus dem Abgleich, V8 und V12 bewusst zu.")
        elif updated or "target_init" not in data:
            self.log("System", None, f"Version {VERSION}. Stellungen, Wunschtemperaturen und Gelerntes bleiben erhalten.")
        if old_version == "0.6.0" and data.get("preset_060"):
            self._update_061()
        if old_version in ("0.6.0", "0.6.1") and data.get("preset_060"):
            safety = self.settings.setdefault("safety", {})
            if (safety.get("min_total") or 0) == 50:
                safety["min_total"] = SAFETY_MIN_TOTAL
            self.log("System", None, f"Version {VERSION}: Mindest-Durchfluss {safety.get('min_total')} % (die Wärmepumpe "
                                     f"hat hinter der Weiche ihren eigenen Durchfluss), Wettervorhersage im Protokoll.")
        if old_version in ("0.6.0", "0.6.1", "0.6.2", "0.6.3", "0.6.4") and data.get("preset_060"):
            self.log("System", None, "Version 0.6.5: Fertig gelernte Ventile werden nicht mehr angetastet "
                                     "(das Tasten war die Hauptquelle vom Pendeln). Soll- oder Fensteränderung "
                                     "wirkt sofort ohne Wartezeit. Tasten nur noch bei Raum nah am Soll (±0,3 K).")
        if old_version in ("0.6.0", "0.6.1", "0.6.2", "0.6.3", "0.6.4", "0.6.5") and data.get("preset_060"):
            self.log("System", None, "Version 0.6.6: Die Automatik bleibt nicht mehr hängen (zu kleine Schritte verfallen "
                                     "nicht, ein Wächter erzwingt notfalls einen Schritt). Nach einem Hoch durch Sonne "
                                     "geht es früh zurück, bevor der Raum unter Soll fällt. Lüften ohne offenen "
                                     "Fensterkontakt sperrt höchstens 45 min. Im Wohnzimmer führt der Fühler Wohnzimmer.")
        if old_version in ("0.6.0", "0.6.1", "0.6.2", "0.6.3", "0.6.4", "0.6.5", "0.6.6") and data.get("preset_060"):
            self.log("System", None, "Version 0.6.7: Ein zu kalter Raum öffnet auch während Warmwasser und Abtauen. "
                                     "Danach werden alle Räume sofort geprüft.")
        self._full_floor_update()
        for st in data.get("auto", {}).values():
            # Zeitmarken von Hindernissen gelten nur für einen Lauf: nach einem Neustart fehlen kurz Messwerte,
            # das ist kein Fühler, der seit einer Stunde schweigt
            st.pop("stall", None)
            st.pop("stuck", None)
        if (old_version in ("0.6.0", "0.6.1", "0.6.2", "0.6.3", "0.6.4", "0.6.5", "0.6.6", "0.6.7", "0.6.8")
                and data.get("preset_060")):
            self.log("System", None, "Version 0.6.9: Über Soll wird erst ab +0,3 K gedrosselt (leichtes Überschwingen "
                                     "durch Sonne bleibt, der Boden kühlt nicht aus), unter Soll bleibt die Regelung "
                                     "eng. Das Protokoll enthält jetzt alle Werte der Wärmepumpe, auch die "
                                     "Weichentemperatur.")
        if (old_version in ("0.6.0", "0.6.1", "0.6.2", "0.6.3", "0.6.4", "0.6.5", "0.6.6", "0.6.7", "0.6.8", "0.6.9")
                and data.get("preset_060")):
            self.log("System", None, "Version 0.6.10: Ein winziger Trend löst kein Drosseln mehr aus, und leichtes "
                                     "Überschwingen wird nur flach gedrosselt (der Boden bleibt geladen, der Raum "
                                     "sackt abends nicht ab). Die App sammelt ab jetzt je Raum Haltepunkte "
                                     "(Außentemperatur und Weiche → Ventilstellung) für die spätere Heizkurve je Raum.")
        data["target_init"] = True
        if updated:
            # Lernläufe aus 0.4.x: Vorschlag für die Kennlinie gleich aus den vorhandenen Stufen
            now = dt_util.utcnow()
            for key, run in list(data["curve"].items()):
                if self.is_knx(int(key)) and run.get("steps") and key not in data["vcurve"]:
                    self._curve_from_run(int(key), run["steps"], now)
        if not data["hist"]:
            self.hass.async_create_task(self._bootstrap_hist(), name=f"{DOMAIN}_hist")

    def _preset(self, first: bool) -> None:
        """0.6.0: every circuit has an actuator. Regler, Automatik and Grundstellung are set up without any input.

        What was learned stays: room models, hourly values, curves, running automatics and their Grundstellung.
        The hand positions are used once, for the start: a circuit throttled by hand starts at half of its
        hydraulic share, one closed by hand at its minimum.
        """
        data, settings = self.data, self.settings
        had = {v for v in VALVES if self.is_knx(v)}
        was_ex = self.excluded()
        hand = {}
        for v in VALVES:
            if v in had:
                hand[v] = 1.0
            elif v in was_ex:
                hand[v] = 0.0
            else:
                f = hand_flow(self.pos(v), None, OPEN_MAX, self.close_at(v))
                hand[v] = 1.0 if f >= 0.999 else (0.5 if f > 0.1 else 0.0)
        settings["knx"] = {str(v): e for v, e in KNX_DEFAULT.items()}
        settings["excluded"] = []
        data["hand_start"] = {str(v): hand[v] for v in VALVES}
        for v in VALVES:
            if v not in had:
                for key in ("fstate", "chk", "knx_last"):
                    data[key].pop(str(v), None)
        data["phases"], data["room_note"], data["checks"] = {}, {}, []
        for unit in self.units():
            self._auto_start(unit, hand)
        data["preset_060"] = True
        data["resend_t"] = None
        started = [self.unit_name(u) for u in self.units() if (data["auto"].get(u) or {}).get("on")]
        self.log("System", None,
                 f"Version {VERSION}: alle 16 Kreise mit Stellantrieb, Regler fest hinterlegt. Grundstellung aus dem "
                 f"hydraulischen Abgleich (Verteilung bleibt erhalten), Start aus den Handstellungen. Automatik an: "
                 f"{', '.join(started) or 'noch kein Raum (Wunschtemperatur fehlt)'}. Gelerntes bleibt erhalten.")

    def _update_061(self) -> None:
        """0.6.0 took the current percent as Grundstellung when the automatic was switched off and on again."""
        hand = {int(k): float(x) for k, x in (self.data.get("hand_start") or {}).items()}
        fixed = []
        for unit in self.units():
            st = self.data["auto"].get(unit) or {}
            if not st.get("on") or self.settings.get("leitraum") == unit or float(st.get("base") or 0) < 0.999:
                continue
            valves = self.unit_valves(unit)
            base = round(design_u({v: self.share(v) for v in valves}, {v: self.weight(v) for v in valves},
                                  {v: hand.get(v, 1.0) for v in valves}), 3)
            if base < 0.999:
                st.update({"base": base, "base_t": dt_util.utcnow().isoformat(), "acc": [0.0, 0]})
                fixed.append(f"{self.unit_name(unit)} {self._base_txt(unit, base)}")
        for run in list(self.data["learn"]):
            self.data["learn"].pop(run, None)
        self.settings["auto_learn"] = True
        self.log("System", None,
                 f"Version {VERSION}: Lernen läuft im Betrieb (Tastschritte), keine Lernläufe von selbst mehr."
                 f"{' Grundstellung zurückgesetzt: ' + '; '.join(fixed) + '.' if fixed else ''}")

    def _auto_start(self, unit: str, hand: dict[int, float] | None = None, keep: bool = False) -> bool:
        """Switch the automatic of a unit on. False if a Wunschtemperatur is missing.

        Start is the hydraulic Grundstellung (scaled by the former hand setting). keep: start from where the
        actuators are now, nothing is sent.
        """
        st = self.data["auto"].get(unit) or {}
        if st.get("on"):
            return True
        if any(self.data["soll"].get(r) is None for r in self.unit_rooms(unit)) or not self.unit_knx(unit):
            return False
        valves = self.unit_valves(unit)
        if hand is None:
            hand = {int(k): float(x) for k, x in (self.data.get("hand_start") or {}).items()}
        shares = {v: self.share(v) for v in valves}
        u_start = None
        if keep:
            u_start = round(self._unit_u_now(unit), 3)
            base = st.get("base") if st.get("base") is not None else u_start
        else:
            base = design_u(shares, {v: self.weight(v) for v in valves}, {v: hand.get(v, 1.0) for v in valves})
        if self.settings.get("leitraum") == unit:
            base = 1.0
        base = round(max(base, 0.02), 3)
        now = dt_util.utcnow().isoformat()
        self.data["auto"][unit] = {"on": True, "since": now, "base": base, "base_t": now, "acc": [0.0, 0],
                                   "u": base if u_start is None else u_start}
        if not keep:
            for v, p in self._plan(valves, base, {}).items():
                self.data["knx_set"][str(v)] = p
                if str(v) not in self.data["boot"]:
                    self.data["boot"].append(str(v))
        self.log("Automatik", unit, f"Automatik an. Grundstellung {self._base_txt(unit, base)}.")
        return True

    def _boot_send(self) -> None:
        """Start values are sent once the actuators report: at the end of a sample, so nothing reads half a change."""
        for key in list(self.data["boot"]):
            v = int(key)
            want = self.data["knx_set"].get(key)
            if want is None or not self.is_knx(v):
                self.data["boot"].remove(key)
            elif self.pct(v) is not None:
                self._send_pct(v, want)
                self.data["changed"][key] = dt_util.utcnow().isoformat()
                self.data["boot"].remove(key)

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

    def _state(self, entity_id: str | None) -> str:
        """Raw state as text (for status sensors like Störung or Heizstab)."""
        if not entity_id:
            return ""
        st = self.hass.states.get(entity_id)
        if st is None or st.state in ("unknown", "unavailable", ""):
            return ""
        return str(st.state).replace(";", ",")[:40]

    def weiche(self) -> float | None:
        """Temperature at the hydraulic separator: what actually flows into the floor loops."""
        return self._num("sensor.wh_warmepumpe_evoblock_weichentemperatur")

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
        if slug in HUMIDITY:
            return self._num(HUMIDITY[slug])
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

    # rooms, zones and units: a unit is a zone (rooms without a wall between them) or a single room

    @staticmethod
    def unit_of(slug: str) -> str:
        return ZONE_OF.get(slug, slug)

    @staticmethod
    def unit_rooms(unit: str) -> list[str]:
        return list(ZONES[unit]["rooms"]) if unit in ZONES else [unit]

    @staticmethod
    def unit_name(unit: str) -> str:
        return ZONES[unit]["name"] if unit in ZONES else ROOM_BY_SLUG[unit]["name"]

    @staticmethod
    def units() -> list[str]:
        out = []
        for r in ROOMS:
            u = ZONE_OF.get(r["slug"], r["slug"])
            if u not in out:
                out.append(u)
        return out

    def unit_valves(self, unit: str) -> list[int]:
        return [v for slug in self.unit_rooms(unit) for v in ROOM_BY_SLUG[slug]["valves"] if v not in self.excluded()]

    def unit_knx(self, unit: str) -> bool:
        own = self.unit_valves(unit)
        return bool(own) and all(self.is_knx(v) for v in own)

    @staticmethod
    def reserve(unit: str) -> float | None:
        """Floor heating output / heat load from the Heizlast (None = unknown or heated by neighbours)."""
        if unit in ZONES:
            return ZONES[unit].get("reserve")
        return (ROOM_DESIGN.get(unit) or {}).get("reserve")

    def limits(self, unit: str) -> dict[str, float]:
        return LIMITS[reserve_class(self.reserve(unit))]

    @staticmethod
    def weight(v: int) -> float:
        """Design flow of a circuit (Abgleich), for weighting circuits within a room and in the total."""
        q = VALVES[v]["q"]
        if q is not None:
            return float(q)
        known = [c["q"] for c in VALVES.values() if c["q"] is not None]
        return sum(known) / len(known)

    def share(self, v: int) -> float:
        """Hydraulic share of a circuit: design flow / flow of an open valve (Abgleich)."""
        room = VALVES[v]["room"]
        trim = ((self.data["auto"].get(self.unit_of(room)) or {}).get("trim") or {}).get(room, 1.0)
        base = design_share(VALVES[v]["q"], float(self.settings.get("q_open") or 2.3))
        return max(SHARE_FLOOR, min(1.0, base * trim))

    def _plan(self, valves: list[int], u: float, current: dict[int, float | None]) -> dict[int, float]:
        """Percent per valve for an effect of the unit, distributed as the hydraulic calculation says."""
        return plan_pcts(u, {v: self.vcurve(v) for v in valves}, {v: self.min_pct(v) for v in valves}, current,
                         {v: self.share(v) for v in valves}, {v: self.weight(v) for v in valves})

    def windows(self, slug: str) -> list[str]:
        own = (self.settings.get("windows") or {}).get(slug)
        return list(own) if own is not None else list(WINDOWS.get(slug, []))

    def window_state(self, slug: str) -> str | None:
        """Contacts of the room, or of its whole zone (0.6.13): None = none configured, "open" = at least one reports
        open (wins over everything), "unknown" = none open but at least one does not report, else "closed".

        A contact that is unavailable used to look exactly like a closed window, and a contact entered at the second
        room of a zone was never looked at.
        """
        ents: list[str] = []
        for r in self._air_group(slug):
            ents += [e for e in self.windows(r) if e not in ents]
        if not ents:
            return None
        states = [self._text(e) for e in ents]
        if "on" in states:
            return "open"
        return "closed" if all(s == "off" for s in states) else "unknown"

    def window_open(self, slug: str) -> bool | None:
        """None = no contact, else whether a contact reports open. An unknown contact does not count as open: airing is
        then recognised by the temperature drop, and the automatic never waits for a contact that is gone."""
        state = self.window_state(slug)
        return None if state is None else state == "open"

    def _watch_contact(self, slug: str, now: datetime) -> None:
        """Say it once when a contact stops reporting, and when all are back. Not on every restart."""
        seen = self.data.setdefault("win_state", {})
        ents: list[str] = []
        for r in self._air_group(slug):
            ents += [e for e in self.windows(r) if e not in ents]
        if not ents:
            seen.pop(slug, None)
            return
        state = self.window_state(slug)
        lost = [e for e in ents if self._text(e) not in ("on", "off")]
        cur = seen.get(slug) or {}
        if not lost:
            if cur.get("said"):
                self.log("Lüften", slug, "Fensterkontakt meldet wieder.")
            cur = {}
        elif not cur.get("lost_t"):
            cur = {"lost_t": now.isoformat(), "was": cur.get("s"), "said": False}
        elif not cur.get("said") and now - (dt_util.parse_datetime(cur["lost_t"]) or now) >= timedelta(
                minutes=WINDOW_UNKNOWN_MIN):
            cur["said"] = True
            self.log("Auffällig", slug,
                     f"Fensterkontakt meldet seit {WINDOW_UNKNOWN_MIN} min keinen Zustand ({', '.join(lost)}). "
                     + (f"Er stand zuletzt auf offen: das Lüften endet spätestens {AIR_MAX_MIN} min danach, dann regelt "
                        "die Automatik wieder. " if cur.get("was") == "open" and state != "open" else "")
                     + "Bis er wieder da ist, erkennt die App Lüften nur am Temperaturabfall.")
        cur["s"] = state
        seen[slug] = cur

    def vcurve(self, v: int) -> Curve:
        """Active curve. A proven "not yet full at x %" (0.6.12) holds against every newly fitted curve for a while."""
        entry = self.data["vcurve"].get(str(v)) or {}
        c = with_floor(Curve.from_dict(entry.get("active")))    # 0.6.14: auch was schon im Speicher steht
        common = self._lk_heat_curve() if self.is_knx(v) else None
        if common is not None:
            c = common      # 0.7.0: an der Wärmemenge bewährt, gilt für alle Ventile mit Stellantrieb
        low = entry.get("p1_min")
        if low and float(low["p"]) > c.p1:
            t = dt_util.parse_datetime(low.get("t") or "")
            if t is not None and dt_util.utcnow() - t < timedelta(days=OVER_KEEP_DAYS):
                c.p1 = float(low["p"])
        return c

    def _full_floor_update(self) -> None:
        """0.6.14, once: no stored curve calls a valve fully open below FULL_MIN_PCT; what was learned keeps its valve
        positions."""
        data = self.data
        if data.get("full_floor"):
            return
        data["full_floor"] = True
        before: dict[int, Curve] = {}       # was ein Stellwert bisher bedeutet hat
        for v in VALVES:
            entry = (data.get("vcurve") or {}).get(str(v)) or {}
            cur = Curve.from_dict(entry.get("active"))
            low = entry.get("p1_min")
            if low and float(low["p"]) > cur.p1:
                cur.p1 = float(low["p"])
            before[v] = cur
        raised = []
        for key, entry in sorted((data.get("vcurve") or {}).items(), key=lambda kv: int(kv[0])):
            for kind in ("active", "cand"):
                cur = (entry or {}).get(kind)
                if cur and float(cur.get("p1", FULL_MIN_PCT)) < FULL_MIN_PCT:
                    if kind == "active":
                        raised.append(f"V{key} (bisher {before[int(key)].p1:.0f} %)")
                    cur["p1"] = FULL_MIN_PCT
        if raised:
            self.log("Kennlinie", None,
                     f"„Voll offen“ gilt bei keiner gelernten Kennlinie mehr unter {FULL_MIN_PCT:.0f} %: "
                     f"{', '.join(raised)}. Der Rücklauf zeigt das Drosseln kaum, Räume und Wärmepumpe schon. "
                     f"Nach oben lernt weiter der Raumversuch („Weiter öffnen“).")
            for unit, st in data.get("auto", {}).items():
                st["u"] = None      # die Wirkung wird neu aus den Stellwerten gelesen
                self._floor_convert(unit, st, before)

    def _floor_convert(self, unit: str, st: dict[str, Any], before: dict[int, Curve], force: bool = False) -> None:
        """Gelerntes (Grundstellung, Haltepunkte) meint Stellwerte. Die Zahl dazu wird auf die neue Kennlinie umgerechnet.

        Ohne das hätte Theas Grundstellung von 75 % nach dem Update 28 % statt 21 % bedeutet, in einem Raum, der schon
        am Mindest-Stellwert zu warm ist.
        """
        try:
            valves = [v for v in self.unit_valves(unit) if self.is_knx(v)]
            if not valves or (not force and all(before[v].p1 >= FULL_MIN_PCT for v in valves)):
                return
            old = {v: before[v] for v in valves}
            new = {v: self.vcurve(v) for v in valves}
            mins = {v: self.min_pct(v) for v in valves}
            shares = {v: self.share(v) for v in valves}
            weights = {v: self.weight(v) for v in valves}

            def conv(u: Any) -> float:
                was = plan_pcts(max(0.0, min(1.0, float(u))), old, mins, {}, shares, weights)
                return self._u_for(was, new, mins, shares, weights)

            if st.get("base") is not None:
                st["base"] = conv(st["base"])
            steady = st.get("steady")
            if steady and steady[0] is not None:
                steady[0] = conv(steady[0])
            for h in (st.get("holds") or {}).values():
                if h.get("u") is not None:
                    h["u"] = conv(h["u"])
            acc = st.get("acc")
            if acc and len(acc) > 1 and acc[1]:
                acc[0] = round(conv(acc[0] / acc[1]) * acc[1], 4)
        except Exception:  # noqa: BLE001 - eine Umrechnung darf den Start nie verhindern
            _LOGGER.exception("FBH Smart Balance: Umrechnung auf die neue Kennlinie für %s", unit)

    def curve_done(self, v: int) -> bool:
        """Kennlinie gilt als fertig gelernt: aus Betrieb/Lernlauf, gut angepasst, genug Stützstellen.

        Solche Ventile werden nicht mehr angetastet (0.6.5): das Tasten war die Hauptquelle vom Pendeln.
        """
        c = self.vcurve(v)
        if c.src not in ("Betrieb", "Lernlauf"):
            return False
        if c.rmse is not None and c.rmse > CURVE_MAX_RMSE:
            return False
        return len(self.passive_steps(v)) >= PASSIVE_LEVELS

    def _bump_unit(self, unit: str) -> None:
        """Echte Änderung (Soll, Fenster): Wartezeit zwischen Schritten überspringen, sofort neu entscheiden.

        Laufenden Tastschritt dieser Einheit abbrechen, damit er nicht gegen die neue Lage arbeitet.
        """
        st = self.data["auto"].get(unit)
        if st is not None:
            st["last"] = None
            st["last_dir"] = None
            st["chk"] = None
            st.pop("over", None)
            st.pop("full_t", None)
        if unit in self.data["probe"]:
            self._probe_end(unit, "Soll/Fenster geändert")

    def min_pct(self, v: int) -> float:
        own = (self.settings.get("min_pct") or {}).get(str(v))
        if own is not None:
            return float(own)
        if self.data.get("preset_060") and self.foreign(VALVES[v]["room"]):
            return FOREIGN_MIN_PCT          # wird mitgeheizt: darf fast ganz schließen
        q_max = max((c["q"] or 0.0) for c in VALVES.values())
        return min_pct(VALVES[v]["q"], q_max, self.reserve(self.unit_of(VALVES[v]["room"])))

    def flow(self, v: int, planned: bool = False) -> float | None:
        """Share of full flow (effect), for the room model. planned: the value the app has sent, if any."""
        if self.is_knx(v):
            p = self.data["knx_set"].get(str(v)) if planned else None
            p = self.pct(v) if p is None else p
            return None if p is None else self.vcurve(v).u(p)
        return hand_flow(self.pos(v), self.data["fstate"].get(str(v)), OPEN_MAX, self.close_at(v))

    def _flow_parts(self, valves: list[int], planned: bool = False) -> list[tuple[float, float]]:
        parts = []
        for v in valves:
            f = self.flow(v, planned)
            if f is not None:
                parts.append((self.weight(v), f))
        return parts

    def room_flow(self, slug: str) -> float | None:
        return unit_u(self._flow_parts([v for v in ROOM_BY_SLUG[slug]["valves"] if v not in self.excluded()]))

    def unit_flow(self, unit: str) -> float | None:
        return unit_u(self._flow_parts(self.unit_valves(unit)))

    def total_share(self) -> float:
        return share(self._flow_parts([v for v in VALVES if v not in self.excluded()], planned=True))

    def auto_on(self, slug: str) -> bool:
        return bool((self.data["auto"].get(self.unit_of(slug)) or {}).get("on"))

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
        # ab 0.4.1
        head += [name for name, _, _ in EXTRA_SENSORS_2]
        for r in ROOMS:
            head += [f"{r['slug']}_{x}" for x in ("automatik", "prognose", "durchfluss", "modell_r2", "modell_totzeit")]
        for v in VALVES:
            head += [f"V{v}_mindest"]
        # ab 0.5.0
        head += ["app_leitraum", "app_heizkurve", "app_vorlauf_senken", "app_gesamtdurchfluss"]
        for z in ZONES:
            head += [f"{z}_ist", f"{z}_automatik"]
        for r in ROOMS:
            head += [f"{r['slug']}_grundstellung", f"{r['slug']}_korrektur"]
        for v in VALVES:
            head += [f"V{v}_kennlinie", f"V{v}_wirkung", f"V{v}_grundstellung"]
        # ab 0.6.0
        for r in ROOMS:
            head += [f"{r['slug']}_fenster"]
        for v in VALVES:
            head += [f"V{v}_anteil", f"V{v}_lernpunkte"]
        # ab 0.6.1: die Lernkurve je Ventil
        for v in VALVES:
            head += [f"V{v}_kennpunkte", f"V{v}_messpunkte"]
        # ab 0.6.2: Vorhersage (nur mitgeschrieben) und der letzte Schritt der Automatik je Ventil
        head += [f"prognose_aussen_{h}h" for h in FORECAST_HOURS] + ["prognose_aussen_min24h", "prognose_aussen_max24h"]
        head += [name for name, _ in PV_FORECAST]
        for v in VALVES:
            head += [f"V{v}_schritt"]
        head += [name for name, _, _ in EXTRA_SENSORS_3]
        # ab 0.6.6: warum die Automatik stellt oder wartet
        head += [f"{r['slug']}_grund" for r in ROOMS]
        head += [name for name, _, _ in EXTRA_SENSORS_4]
        head += [name for name, _ in EXTRA_STATES]
        # ab 0.6.13: Grenze der App für den Gesamtdurchfluss und der Durchfluss, mit dem die Prüfung rechnet
        head += ["grenze_durchfluss", "durchfluss_bestaetigt"]
        # ab 0.6.14: restliche Werte der Wärmepumpe, nicht zugeordnete Kontakte, Verdichter
        head += [name for name, _, _ in EXTRA_SENSORS_5]
        head += [name for name, _ in EXTRA_STATES_2]
        head += ["verdichter", "verdichter_starts_heute", "verdichter_laufzeit_heute"]
        # ab 0.7.0: Netz und Haus, Bilanz, Stand der Lerner
        head += ["netz_bezug", "haus_leistung", "netz_einspeisung", "strom_zaehler"] + BILANZ_COLS + self._lk_head()
        head += self._lk_head2()            # ab 0.7.2
        head += NET_COLS                    # ab 0.7.2: Hausnetz im Reiter Bilanz, heute bis jetzt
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
        row += [_de(self._num(entity), digits) for _, entity, digits in EXTRA_SENSORS_2]
        for r in ROOMS:
            slug = r["slug"]
            au = self.data["auto"].get(slug) or {}
            m = self.data["models"].get(slug) or {}
            row += ["1" if au.get("on") else "", _de(au.get("pred"), 2) if au.get("on") else "",
                    _de(self.room_flow(slug), 2), _de(m.get("r2"), 2), str(m.get("tau", ""))]
        for v in VALVES:
            row += [_de(self.min_pct(v), 0) if self.is_knx(v) else ""]
        ev = self.data.get("curve_eval") or {}
        row += [ev.get("leit") or "", ev.get("verdict") or "", _de(ev.get("dvl")), _de(self.total_share() * 100, 0)]
        for z, cfg in ZONES.items():
            vals = [self.ist(r) for r in cfg["rooms"]]
            row += [_de(mean(vals), 2) if all(x is not None for x in vals) else "",
                    "1" if (self.data["auto"].get(z) or {}).get("on") else ""]
        base_pct: dict[int, float] = {}
        for r in ROOMS:
            st = self.data["auto"].get(self.unit_of(r["slug"])) or {}
            on = st.get("on") and st.get("base") is not None
            row += [_de(float(st["base"]) * 100, 0) if on else "",
                    _de((float(st["u"]) - float(st["base"])) * 100, 0) if on and st.get("u") is not None else ""]
            if on:
                vs = self.unit_valves(self.unit_of(r["slug"]))
                base_pct.update(self._plan(vs, float(st["base"]), {}))
        for v in VALVES:
            f = self.flow(v)
            row += [self.vcurve(v).label() if self.is_knx(v) else "", _de(f, 2), _de(base_pct.get(v), 0)]
        for r in ROOMS:
            w = self.window_state(r["slug"])       # leer = kein Kontakt, ? = Kontakt meldet nichts
            row += [{"open": "1", "closed": "0", "unknown": "?"}.get(w, "")]
        for v in VALVES:
            row += [_de(self.share(v), 2), str(len(self.passive_steps(v)))]
        for v in VALVES:
            pts = (self.data["vcurve"].get(str(v)) or {}).get("pts") or []
            row += [" ".join(f"{p:.0f}:{_de(q, 2)}" for p, q in pts),
                    " ".join(f"{x['pct']}:{_de(x['rl'])}:{_de(x['sp'])}:{x['n']}" for x in self.passive_steps(v))]
        fc = self.data.get("forecast") or {}
        row += [_de(fc.get(str(h))) for h in FORECAST_HOURS] + [_de(fc.get("min24")), _de(fc.get("max24"))]
        row += [_de(self._num(entity), 1) for _, entity in PV_FORECAST]
        for v in VALVES:
            step = self.data["step"].get(str(v)) or {}
            row += ["" if not step else f"{step['d']:+d}"]
        row += [_de(self._num(entity), digits) for _, entity, digits in EXTRA_SENSORS_3]
        for r in ROOMS:
            why = str((self.data["auto"].get(self.unit_of(r["slug"])) or {}).get("why") or "")
            row += [why.replace(";", ",").replace("\n", " ")[:240]]
        row += [_de(self._num(entity), digits) for _, entity, digits in EXTRA_SENSORS_4]
        row += [self._state(entity) for _, entity in EXTRA_STATES]
        sure = share([(self.weight(v), f) for v in VALVES if v not in self.excluded()
                      and (f := self._safe_flow(v)) is not None])
        row += [_de(float((self.settings.get("safety") or {}).get("min_total") or 0.0), 0), _de(sure * 100, 0)]
        row += [_de(self._num(entity), digits) for _, entity, digits in EXTRA_SENSORS_5]
        row += [self._state(entity) for _, entity in EXTRA_STATES_2]
        comp = self.data.get("comp") or {}
        row += ["" if comp.get("on") is None else ("1" if comp["on"] else "0"),
                "" if comp.get("on") is None else str(int(comp.get("starts") or 0)),
                "" if comp.get("on") is None else f"{(comp.get('run_s') or 0.0) / 60:.0f}"]
        row += [_de(self._num(BILANZ_IMPORT), 0), _de(self._num(BILANZ_LOAD), 0), _de(self._num(BILANZ_EXPORT), 0),
                _de(self._num(BILANZ_STROM), 3)]
        try:
            row += self._bilanz_cols() + self._lk_cols() + self._lk_cols2() + self._net_cols()
        except Exception:  # noqa: BLE001 - das Protokoll schreibt weiter, auch wenn ein Lerner klemmt
            _LOGGER.exception("Protokollspalten Bilanz/Lernkern")
            row += [""] * (len(BILANZ_COLS) + len(self._lk_head()) + len(self._lk_head2()) + len(NET_COLS))
        return row

    def log(self, typ: str, slug: str | None, text: str, valve: int | None = None,
            before: str = "", after: str = "", reco: str = "") -> None:
        """One line in the protocol (memory for the panel + CSV with a full snapshot)."""
        if typ != "Soll":
            self._flush_soll()
        now = dt_util.utcnow()
        text = " ".join(str(text).split())
        room_name = self.unit_name(slug) if slug else ""
        if typ not in ("Messung", "Prüfung"):       # 0.7.0: jede geprüfte Vorhersage steht in der Datei, nicht in der App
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
                f"Wunschtemperatur {_de(old) or '–'} → {_de(new) or '–'} °C"
                f"{' (' + self._soll_src.pop(slug) + ')' if self.data.get('preset_060') and slug in self._soll_src else ''}",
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
        if self.data["room_status"].get(slug) in ("limit", "ok"):
            self.data["room_status"][slug] = "measuring"   # nach dem Drehen gilt die alte Bewertung nicht mehr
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

    # ------------------------------------------------- Homematic-Raumregler

    def async_start(self):
        """Listen to the Homematic room controllers. Returns the function that stops listening."""
        by_entity = {e: slug for slug, e in CLIMATE.items()}

        @callback
        def _changed(event) -> None:
            new, old = event.data.get("new_state"), event.data.get("old_state")
            if not self.data.get("preset_060") or new is None or old is None:
                return
            temp, before = new.attributes.get("temperature"), old.attributes.get("temperature")
            entity = new.entity_id
            if temp is not None and before is None:
                # der Regler taucht nach einem Neustart wieder auf: kein Dreh, er bekommt den Wert der App zurück
                soll = self.data["soll"].get(by_entity[entity])
                if soll is not None and self.data.get("climate_init"):
                    self._push_climate(by_entity[entity], float(soll))
                return
            if temp is None or temp == before:
                return
            value = min(max(round(float(temp) * 2) / 2, 14.0), 26.0)
            if self._climate_echo.get(entity) == value:
                self._climate_echo.pop(entity, None)
                return                      # das war unser eigener Wert
            self.set_soll(by_entity[entity], value, source="am Thermostat")

        @callback
        def _power(event) -> None:
            new = event.data.get("new_state")
            try:
                watts = float(new.state)
            except (AttributeError, TypeError, ValueError):
                return
            if math.isfinite(watts):
                try:
                    self._comp_update(watts, dt_util.utcnow())
                except Exception:  # noqa: BLE001 - eine Statistik darf nie etwas anderes anhalten
                    _LOGGER.exception("Verdichter-Statistik")

        stops = [async_track_state_change_event(self.hass, list(CLIMATE.values()), _changed),
                 async_track_state_change_event(self.hass, [COMP_POWER], _power)]

        def _stop() -> None:
            for stop in stops:
                stop()

        return _stop

    # ------------------------------------------------------------ Verdichter (0.6.14)

    @staticmethod
    def _comp_stop(c: dict[str, Any], at: datetime) -> None:
        began = dt_util.parse_datetime(c.get("since") or "")
        if began is not None and not c.pop("partial", False):
            run = (at - began).total_seconds()
            if run > 0 and (c.get("short") is None or run < c["short"]):
                c["short"] = round(run)
        if c.get("low_run") is not None:
            c["run_s"] = c["low_run"]           # die Zeit unter der Schwelle war keine Laufzeit
        c.pop("low", None)
        c.pop("low_run", None)
        c.pop("partial", None)
        c["on"], c["since"] = False, at.isoformat()

    @staticmethod
    def _comp_begin(c: dict[str, Any], at: datetime) -> None:
        c.pop("partial", None)
        c["on"], c["since"] = True, at.isoformat()
        c["starts"] = int(c.get("starts") or 0) + 1

    def _comp_update(self, watts: float | None, now: datetime) -> None:
        """Does the compressor run? From the electrical power of the heating, as it comes in.

        Counts starts and running time per day. A dip below the threshold that is shorter than COMP_DEBOUNCE_S is
        a glitch of the meter. After a restart the first state is taken as it is, without counting a start.
        """
        c = self.data.setdefault("comp", {})
        today = dt_util.as_local(now).strftime("%Y-%m-%d")
        if c.get("date") != today:
            if c.get("date") is not None:
                self._comp_flush(c)
            keep = {k: c[k] for k in ("on", "since", "tick", "low", "partial", "df") if k in c}
            c.clear()
            c.update(keep)
            c.update({"date": today, "starts": 0, "run_s": 0.0, "short": None, "defrost": 0})
            if c.get("low"):
                c["low_run"] = 0.0
        last = dt_util.parse_datetime(c.get("tick") or "")
        if c.get("on") and last is not None:
            c["run_s"] = float(c.get("run_s") or 0.0) + min(max((now - last).total_seconds(), 0.0), COMP_GAP_MAX_S)
        c["tick"] = now.isoformat()
        if watts is None:
            return
        on = c.get("on")
        if on is None:
            if watts >= COMP_ON_W or watts <= COMP_OFF_W:
                c.update({"on": watts >= COMP_ON_W, "since": now.isoformat(), "partial": True})
            return
        low = dt_util.parse_datetime(c.get("low") or "")
        if on:
            if watts <= COMP_OFF_W:
                if low is None:
                    c["low"], c["low_run"] = now.isoformat(), c["run_s"]
                elif (now - low).total_seconds() >= COMP_DEBOUNCE_S:
                    self._comp_stop(c, low)
            elif low is not None:
                if (now - low).total_seconds() >= COMP_DEBOUNCE_S:
                    self._comp_stop(c, low)     # stand lange genug: das war ein Stopp
                    if watts >= COMP_ON_W:
                        self._comp_begin(c, now)
                else:
                    c.pop("low", None)
                    c.pop("low_run", None)
        elif watts >= COMP_ON_W:
            self._comp_begin(c, now)

    def _comp_tick(self, now: datetime) -> None:
        """Every sample: keeps the running time going between two reports of the meter, and counts defrosts."""
        self._comp_update(self._num(COMP_POWER), now)
        c = self.data["comp"]
        mode = self._text(self.cfg.get(CONF_HEATING)).lower()
        defrost = "defrost" in mode or "abtau" in mode
        if defrost and not c.get("df"):
            c["defrost"] = int(c.get("defrost") or 0) + 1
        c["df"] = defrost

    def _comp_flush(self, c: dict[str, Any]) -> None:
        if c.get("on") is None and not c.get("starts") and not c.get("run_s"):
            return                              # kein Stromzähler: keine Zeile
        try:
            self._net_day_comp(c)               # 0.7.2: der Tag bleibt fürs Hausnetz im Reiter Bilanz stehen
        except Exception:  # noqa: BLE001 - die Tageszeile kommt auch ohne
            _LOGGER.exception("Hausnetz: Tageswerte des Verdichters")
        short = c.get("short")
        # ein Lauf, der heute endete, kann vor Tagen begonnen haben: dann in Stunden
        short_txt = "" if not short else (f", kürzester Lauf {short / 60:.0f} min" if short < 7200
                                          else f", kürzester Lauf {_de(short / 3600)} h")
        self.log("Kennzahl", None,
                 f"Tag {c.get('date')}: Verdichter {int(c.get('starts') or 0)} Starts, Laufzeit "
                 f"{_de(min(c.get('run_s') or 0.0, 86400.0) / 3600)} h{short_txt}, "
                 f"{int(c.get('defrost') or 0)} Abtauungen.")

    def _comp_view(self) -> dict[str, Any]:
        c = self.data.get("comp") or {}
        return {"on": c.get("on"), "since": c.get("since"), "starts": c.get("starts"),
                "run_min": None if c.get("on") is None else round((c.get("run_s") or 0.0) / 60),
                "short_min": None if not c.get("short") else round(c["short"] / 60), "defrost": c.get("defrost")}

    def _push_climate(self, slug: str, value: float) -> None:
        entity = CLIMATE.get(slug)
        if entity is None or not self.data.get("preset_060"):
            return
        state = self.hass.states.get(entity)
        if state is None or state.attributes.get("temperature") == value:
            return
        self._climate_echo[entity] = value

        async def _do() -> None:
            try:
                await self.hass.services.async_call(
                    "climate", "set_temperature", {"entity_id": entity, "temperature": value}, blocking=True)
            except Exception as err:  # noqa: BLE001 - whatever the climate integration raises ends up in the protocol
                self._climate_echo.pop(entity, None)
                self.log("Auffällig", slug, f"Wunschtemperatur {_de(value)} °C ließ sich nicht an den Raumregler "
                                            f"senden ({entity}): {err}")

        self.hass.async_create_task(_do(), name=f"{DOMAIN}_climate_{slug}")

    def _climate_init(self) -> None:
        """Once after the update: the Wunschtemperatur of the app goes to the room controllers."""
        if self.data.get("climate_init") or not self.data.get("preset_060"):
            return
        states = [self.hass.states.get(e) for e in CLIMATE.values()]
        if any(st is None or st.state in ("unknown", "unavailable") for st in states):
            return
        for slug in CLIMATE:
            if self.data["soll"].get(slug) is not None:
                self._push_climate(slug, float(self.data["soll"][slug]))
        self.data["climate_init"] = True

    def set_soll(self, slug: str, value: float | None, source: str = "in der App") -> None:
        if slug not in ROOM_BY_SLUG:
            raise ValueError(f"Unbekannter Raum {slug}")
        if value is not None:
            value = min(max(round(float(value) * 2) / 2, 14.0), 26.0)
        if self.data.get("preset_060") and slug in ZONE_OF:
            # ein Raum mit zwei Fühlern: die Wunschtemperatur gilt für beide
            for other in ZONES[ZONE_OF[slug]]["rooms"]:
                self._set_soll_room(other, value, source, push=not (other == slug and source == "am Thermostat"))
        else:
            self._set_soll_room(slug, value, source, push=source != "am Thermostat")
        self._save()

    def _set_soll_room(self, slug: str, value: float | None, source: str, push: bool) -> None:
        if push and value is not None:
            self._push_climate(slug, value)
        old = self.data["soll"].get(slug)
        if old == value:
            return
        self._soll_src[slug] = source
        self._soll_pending.setdefault(slug, old)
        self.data["soll"][slug] = value
        self._reset_phase(slug)
        self.data["room_note"].pop(slug, None)
        if self.data["room_status"].get(slug) in ("limit", "foreign"):
            self.data["room_status"][slug] = "measuring"
        if value is not None and self.data.get("preset_060") and self.unit_of(slug) not in self.data["auto"]:
            self._auto_start(self.unit_of(slug))
        # Sollsprung: Wartezeit überspringen, Ventile reagieren sofort (0.6.5)
        self._bump_unit(self.unit_of(slug))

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
        zone = ZONE_OF.get(slug)
        if zone:
            members = [m for m in ZONES[zone]["rooms"]
                       if self.data["soll"].get(m) is not None and self.has_calc(m) and not self.room_knx(m)
                       and not self.paused(m)]
            if any(not self.at_targets(m) for m in members):
                raise ValueError("Erst die angezeigten Ventile der Zone einstellen")
            diffs, solls = [], []
            for m in members:
                vals = [s["ist"].get(m) for s in self._buffer if s["t"] >= since and m not in s["air"]]
                vals = [x for x in vals if x is not None] + ([self.ist(m)] if self.ist(m) is not None else [])
                if vals and not self.airing(m):
                    diffs.append(mean(vals) - float(self.data["soll"][m]))
                    solls.append(float(self.data["soll"][m]))
            for m in members:
                self._reset_phase(m)
            soll_z = mean(solls)
            self._decide(slug, soll_z, round(soll_z + mean(diffs), 2), self._bias(),
                         f"Jetzt bewertet (Zone {ZONES[zone]['name']})", members=members)
            self._save()
            return
        self._reset_phase(slug)
        self._decide(slug, soll, ist, self._bias(), source)
        self._save()

    def reject(self, slug: str) -> None:
        """'Empfehlung ablehnen': the open recommendation is dropped, the valves stay where they are."""
        if slug not in ROOM_BY_SLUG:
            raise ValueError(f"Unbekannter Raum {slug}")
        dropped = []
        for v, t in self.targets(slug).items():
            if t is not None and abs(self.pos(v) - t) > FINE_DEG / 2:
                dropped.append(f"V{v} {fmt_u(t)}")
                self.data["target"][str(v)] = self.pos(v)
        if not dropped:
            return
        self._reset_phase(slug)
        self.data["room_note"].pop(slug, None)
        self.data["room_status"][slug] = "measuring"
        self.log("Empfehlung", slug, f"Abgelehnt: {', '.join(dropped)}. Stellung bleibt, die Messung beginnt neu.")
        self._save()

    def set_auto(self, slug: str, flag: bool) -> None:
        if slug not in ROOM_BY_SLUG:
            raise ValueError(f"Unbekannter Raum {slug}")
        unit = self.unit_of(slug)
        if flag and not self.unit_knx(unit):
            where = f"der Zone {self.unit_name(unit)}" if unit in ZONES else "des Raums"
            raise ValueError(f"Automatik geht nur, wenn alle Ventile {where} einen Stellantrieb haben")
        if flag and any(self.data["soll"].get(r) is None for r in self.unit_rooms(unit)):
            raise ValueError("Erst eine Wunschtemperatur festlegen")
        if self.auto_on(slug) == flag:
            return
        if flag:
            self._auto_start(unit, keep=True)
        else:
            self._probe_end(unit, "Automatik aus")
            self.data["auto"][unit] = {"on": False, "base": (self.data["auto"].get(unit) or {}).get("base")}
            self.log("Automatik", unit, "Automatik aus. Der Stellwert bleibt, wie er ist.")
        self._save()

    def _unit_u_now(self, unit: str) -> float:
        """Effect of the unit from what was last sent to (or is reported by) the actuators."""
        return unit_u(self._flow_parts(self.unit_valves(unit), planned=True)) or 1.0

    def _base_txt(self, unit: str, base: float) -> str:
        valves = self.unit_valves(unit)
        pcts = self._plan(valves, base, {})
        return " · ".join(f"V{v} {p:.0f} %" for v, p in pcts.items()) + f" ({base * 100:.0f} % Wirkung)"

    def set_leitraum(self, unit: str) -> None:
        """Room or zone whose base position always stays fully open ('' = none)."""
        unit = str(unit or "")
        if unit and unit not in self.units():
            raise ValueError(f"Unbekannter Raum {unit}")
        if self.settings.get("leitraum", "") == unit:
            return
        self.settings["leitraum"] = unit
        st = self.data["auto"].get(unit) if unit else None
        if st and st.get("on"):
            st["base"] = 1.0
        self.log("Einstellung", unit or None,
                 f"Leitraum {self.unit_name(unit)}: seine Grundstellung bleibt ganz offen, korrigiert wird nur kurz."
                 if unit else "Kein fester Leitraum mehr. Die App zeigt den erkannten Leitraum nur an.")
        self._save()

    def set_safety(self, values: dict[str, Any]) -> None:
        cur = dict(self.settings.get("safety") or {})
        changes = []
        for key, val in values.items():
            if key == "min_total":
                val = float(min(max(round(float(val)), 0), 95))
            elif key == "flow_entity":
                val = str(val or "").strip().lower()
                if val and not PV_ENTITY.match(val):
                    raise ValueError("Sensor bitte als entity_id angeben, z. B. sensor.wp_volumenstrom")
            elif key == "flow_min":
                val = None if val in (None, "") else float(val)
                if val is not None and val < 0:
                    raise ValueError("Grenze darf nicht negativ sein")
            else:
                raise ValueError(f"Unbekannte Einstellung {key}")
            if cur.get(key) != val:
                changes.append(f"{key}: {cur.get(key)} → {val}")
                cur[key] = val
        self.settings["safety"] = cur
        if changes:
            self.log("Einstellung", None, "Sicherheit: " + ", ".join(changes))
            self._save()

    def set_curve(self, v: int, action: str) -> None:
        """Take over the proposed curve of a valve, or go back to the assumption."""
        if v not in VALVES or not self.is_knx(v):
            raise ValueError(f"V{v} hat keinen Stellantrieb")
        entry = self.data["vcurve"].setdefault(str(v), {})
        slug = VALVES[v]["room"]
        if action == "accept":
            cand = entry.get("cand")
            if not cand:
                raise ValueError("Kein Vorschlag vorhanden")
            cand = dict(cand, t=dt_util.utcnow().isoformat(), p1=max(float(cand.get("p1", FULL_MIN_PCT)), FULL_MIN_PCT))
            entry["active"], entry["cand"] = cand, None
            c = Curve.from_dict(cand)
            self.log("Kennlinie", slug, f"V{v}: Vorschlag übernommen ({self._curve_txt(c)}).", valve=v)
        elif action == "reset":
            entry["active"], entry["cand"] = None, None
            entry.pop("p1_min", None)
            self.log("Kennlinie", slug, f"V{v}: zurück auf die Annahme ({self._curve_txt(DEFAULT_CURVE)}).", valve=v)
        else:
            raise ValueError("Aktion accept oder reset")
        self._fit_models()
        self._save()

    @staticmethod
    def _curve_txt(c: Curve) -> str:
        return (f"Wirkung ab {c.p0:.0f} %, voll ab {c.p1:.0f} %, Form {_de(c.g, 2)}"
                f"{'' if c.rmse is None else ', Abweichung ' + _de(c.rmse, 2)}, Quelle {c.src}"
                f"{'; ' + c.note if c.note else ''}")

    def set_min_pct(self, v: int, value: float | None) -> None:
        if v not in VALVES:
            raise ValueError(f"Unbekanntes Ventil {v}")
        own = dict(self.settings.get("min_pct") or {})
        if value is None:
            own.pop(str(v), None)
        else:
            own[str(v)] = float(min(max(round(float(value)), 5), 60))
        self.settings["min_pct"] = own
        self.log("Einstellung", VALVES[v]["room"], f"V{v}: Mindest-Stellwert {self.min_pct(v):.0f} %"
                 f"{'' if value is not None else ' (aus dem Abgleich)'}.", valve=v)
        if self.is_knx(v):
            cur = self.data["knx_set"].get(str(v), self.pct(v))
            if cur is not None and cur < self.min_pct(v) and str(v) not in self.data["learn"]:
                self._send_pct(v, self.min_pct(v))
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
            if key in ("keep_flow", "auto_learn"):
                val = bool(val)
            elif key == "windows":
                if not isinstance(val, dict) or any(k not in ROOM_BY_SLUG for k in val):
                    raise ValueError("Fensterkontakte bitte je Raum angeben")
                clean = {}
                for slug, ents in val.items():
                    if isinstance(ents, str):
                        ents = [x for x in re.split(r"[\s,;]+", ents.strip().lower()) if x]
                    ents = [str(x).strip().lower() for x in ents]
                    if any(not WINDOW_ENTITY.match(x) for x in ents) or len(ents) > 6:
                        raise ValueError("Kontakt bitte als entity_id angeben, z. B. binary_sensor.fenster_kueche")
                    clean[slug] = ents
                val = {**(self.settings.get("windows") or {}), **clean}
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
        start = None
        if entity:
            new = key not in knx
            knx[key] = entity
            text = f"V{v} hat jetzt einen Stellantrieb ({entity}). Gestellt wird in Prozent, keine Hand-Empfehlung mehr."
            if new:
                f = self.data["fstate"].get(key)
                state = None if f is None else ("zu" if f >= CLOSED_F else ("offen" if f < 0.08 else "gedrosselt"))
                q_max = max((c["q"] or 0.0) for c in VALVES.values())
                res = self.reserve(self.unit_of(slug))
                lo = float((self.settings.get("min_pct") or {}).get(key) or min_pct(VALVES[v]["q"], q_max, res))
                start = start_pct(state, lo, res)
                text += (f" Startwert {start:.0f} % (von Hand war es {state or 'ohne Messung'}, Reserve laut Heizlast "
                         f"{reserve_class(res)}).")
        else:
            knx.pop(key, None)
            self.data["target"][key] = self.pos(v)
            self.data["knx_set"].pop(key, None)
            text = f"V{v} ist wieder ein Handventil."
            if self.auto_on(slug):
                self.data["auto"][self.unit_of(slug)] = {"on": False}
                text += " Automatik aus."
        self.settings["knx"] = knx
        self.data["knx_last"].pop(key, None)
        self.data["fstate"].pop(key, None)
        self.data["chk"].pop(key, None)
        self._reset_phase(slug)
        self.data["room_note"].pop(slug, None)
        self.data["room_status"].pop(slug, None)
        self.log("Einstellung", slug, text, valve=v)
        if start is not None:
            self._send_pct(v, start)
        self._save()

    def _send_pct(self, v: int, pct: float) -> None:
        entity = self.knx_entity(v)
        if entity is None:
            return
        self.data["knx_last"][str(v)] = float(pct)
        self.data["knx_set"][str(v)] = float(pct)

        async def _do() -> None:
            try:
                await self.hass.services.async_call(
                    entity.split(".")[0], "set_value", {"entity_id": entity, "value": float(pct)}, blocking=True
                )
            except Exception as err:  # noqa: BLE001 - whatever the number integration raises ends up in the protocol
                self.log("Auffällig", VALVES[v]["room"],
                         f"V{v}: Stellwert {pct:.0f} % ließ sich nicht setzen ({entity}): {err}", valve=v)

        self.hass.async_create_task(_do(), name=f"{DOMAIN}_pct_{v}")

    def _safe_flow(self, v: int) -> float | None:
        """Flow share the safety check may count on: a throttle counts as soon as it is sent, an opening only once
        the actuator reports it (0.6.13)."""
        if not self.is_knx(v):
            return self.flow(v)
        vals = [x for x in (self.data["knx_set"].get(str(v)), self.pct(v)) if x is not None]
        return self.vcurve(v).u(min(vals)) if vals else None

    def _safe_plan(self, target: dict[int, float], source: str, dry: bool = False) -> tuple[dict[int, float], dict[int, str]]:
        """Central check for percent commands that are sent together (0.6.13). Opening is always allowed.

        Checked one by one, every valve of a room counted on the same reserve; two circuits could each take a step
        that was fine alone and together fell below the limit. Here all throttles of the plan share the reserve: they
        are taken back by the same fraction until the estimated total flow stays at or above the limit.
        Returns (allowed percent per valve, reason per limited valve). dry: only ask, nothing is logged.
        """
        cur = {v: self.data["knx_set"].get(str(v), self.pct(v)) for v in target}
        allowed = {v: float(p) for v, p in target.items()}
        down = [v for v, p in target.items() if cur[v] is not None and p < cur[v] - 1e-9]
        why: dict[int, str] = {}
        if down:
            sf = self.settings.get("safety") or {}
            flow_e = sf.get("flow_entity") or ""
            block = flow_block(bool(flow_e), self._num(flow_e) if flow_e else None, sf.get("flow_min"))
            limit = float(sf.get("min_total") or 0.0)
            if block:
                for v in down:
                    allowed[v], why[v] = float(cur[v]), block
            elif limit > 0:
                goal = limit / 100.0 - 1e-9
                fixed = []
                for x in VALVES:
                    if x in down or x in self.excluded():
                        continue
                    f = self._safe_flow(x)      # auch Ventile dieses Plans, die öffnen: zählen erst, wenn bestätigt
                    if f is not None:
                        fixed.append((self.weight(x), f))
                curves = {v: self.vcurve(v) for v in down}

                def total(at: dict[int, float]) -> float:
                    return share(fixed + [(self.weight(v), curves[v].u(at[v])) for v in down])

                def part(lam: float) -> dict[int, float]:
                    return {v: float(min(cur[v], math.ceil(cur[v] - lam * (cur[v] - target[v]) - 1e-9))) for v in down}

                if total(part(1.0)) < goal:
                    if total({v: float(cur[v]) for v in down}) < goal:
                        res, text = {v: float(cur[v]) for v in down}, f"Gesamtdurchfluss schon an der Grenze von {limit:.0f} %"
                    else:
                        lo, hi = 0.0, 1.0
                        for _ in range(24):
                            mid = (lo + hi) / 2
                            if total(part(mid)) >= goal:
                                lo = mid
                            else:
                                hi = mid
                        res, text = part(lo), f"Gesamtdurchfluss würde unter {limit:.0f} % fallen"
                    for v in down:
                        if res[v] > target[v] + 1e-9:
                            allowed[v], why[v] = res[v], text
        if not dry:
            notes = self.data["safety_note"]
            for v in target:
                key = str(v)
                if v not in why:
                    notes.pop(key, None)
                elif notes.get(key) != why[v]:
                    notes[key] = why[v]
                    self.log("Sicherheit", VALVES[v]["room"],
                             f"V{v}: {source} wollte {target[v]:.0f} %, gesetzt {allowed[v]:.0f} %: {why[v]}.", valve=v,
                             before=_de(cur[v], 0), after=f"{allowed[v]:.0f}")
        return allowed, why

    def _safe(self, v: int, pct: float, source: str) -> tuple[float, str]:
        """Check for a single percent command (app, learning run). Returns (allowed percent, reason if limited)."""
        allowed, why = self._safe_plan({v: pct}, source)
        return allowed[v], why.get(v, "")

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
        allowed, why = self._safe(v, pct, "App")
        if why and old is not None and abs(allowed - old) < 0.5:
            raise ValueError(f"Nicht gesetzt: {why}")
        pct = allowed
        self._send_pct(v, pct)
        self.data["changed"][str(v)] = dt_util.utcnow().isoformat()
        self.log("Stellwert", VALVES[v]["room"], f"V{v}: {_de(old, 0) or '–'} → {pct:.0f} %{self._hold(v)}",
                 valve=v, before=_de(old, 0), after=f"{pct:.0f}")
        self._save()

    def _hold(self, v: int) -> str:
        """A hand change pauses the automatic of the room for a while. Returns the note for the protocol."""
        slug = VALVES[v]["room"]
        if not self.auto_on(slug):
            return ""
        until = dt_util.utcnow() + timedelta(hours=AUTO_HOLD_HOURS)
        st = self.data["auto"][self.unit_of(slug)]
        st["hold"] = until.isoformat()
        st["u"] = None          # nach dem Handeingriff zählt, was der Antrieb meldet
        return f". Automatik pausiert bis {dt_util.as_local(until).strftime('%H:%M')}"

    def start_learning(self, v: int, steps: list[int] | None = None, auto: bool = False) -> None:
        """Step the actuator through the configured values and record what the return does at each."""
        if v not in VALVES or not self.is_knx(v):
            raise ValueError(f"V{v} hat keinen Stellantrieb")
        key = str(v)
        if key in self.data["learn"]:
            return
        prev = self.pct(v)
        if prev is None:
            raise ValueError(f"Der Regler {self.knx_entity(v)} liefert keinen Wert")
        steps = [int(x) for x in (steps or self.settings["learn_steps"])]
        allowed, why = self._safe(v, steps[0], "Lernlauf")
        if why and allowed > steps[0] + 0.5:
            raise ValueError(f"Lernlauf nicht gestartet: {why}")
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
                 f"V{v}: Lernlauf {'von selbst ' if auto else ''}gestartet. Stufen {' → '.join(str(x) for x in steps)} %, je Stufe "
                 f"{self.settings['learn_min']} bis {self.settings['learn_max']} min Heizbetrieb, weiter sobald der "
                 f"Rücklauf ruhig ist. Danach zurück auf {prev:.0f} %.", valve=v, before=_de(prev, 0))
        self._save()

    def _learn_back(self, v: int, st: dict[str, Any]) -> float:
        """Where a valve goes after a learning run: to what the automatic wants, else to where it was before."""
        unit = self.unit_of(VALVES[v]["room"])
        auto = self.data["auto"].get(unit) or {}
        if not self.data.get("preset_060") or not auto.get("on"):
            return float(st["prev"])
        u = auto.get("u") if auto.get("u") is not None else auto.get("base")
        if u is None:
            return float(st["prev"])
        return self._plan(self.unit_valves(unit), float(u), {})[v]

    def stop_learning(self, v: int, why: str = "gestoppt") -> None:
        key = str(v)
        st = self.data["learn"].pop(key, None)
        if st is None:
            return
        self.data["curve"][key] = {"t": dt_util.utcnow().isoformat(), "done": False, "steps": st["res"]}
        st["prev"] = self._safe(v, self._learn_back(v, st), "Lernlauf")[0]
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
            if self.airing(slug):
                continue                    # beim Lüften sagt die Stufe nichts: die Zeit zählt nicht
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
            # Spreizung statt Rücklauf: steigt nachts der Vorlauf, steigt der Rücklauf mit, ohne dass sich am Ventil etwas tut
            sp_last = self._mean([s["vl"] - s["rl"][v] for s in last if s["vl"] is not None and s["rl"][v] is not None])
            sp_prev = self._mean([s["vl"] - s["rl"][v] for s in prev if s["vl"] is not None and s["rl"][v] is not None])
            steady = (len(last) >= 2 and len(prev) >= 2 and sp_last is not None and sp_prev is not None
                      and abs(sp_last - sp_prev) < LEARN_STEADY_K)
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
                nxt = st["steps"][st["i"] + 1]
                allowed, why = self._safe(v, nxt, "Lernlauf")
                if why and allowed > nxt + 0.5:
                    self.stop_learning(v, f"abgebrochen ({why})")
                    continue
                st["i"] += 1
                st["t"], st["calm"], st["ist0"] = now.isoformat(), 0, ist
                self._send_pct(v, nxt)
                self.data["changed"][key] = now.isoformat()
                continue
            del self.data["learn"][key]
            self.data["curve"][key] = {"t": now.isoformat(), "done": True, "steps": st["res"]}
            st["prev"] = self._safe(v, self._learn_back(v, st), "Lernlauf")[0]
            self._send_pct(v, st["prev"])
            self.data["changed"][key] = now.isoformat()
            table = " · ".join(f"{r['pct']} % → {_de(r['rl'])} °C" for r in st["res"])
            self.log("Lernlauf", slug, f"V{v}: Lernlauf fertig. Rücklauf je Stellwert: {table}. "
                                       f"Zurück auf {st['prev']:.0f} %.", valve=v, after=_de(st["prev"], 0))
            self._curve_from_run(v, st["res"], now)

    def _curve_from_run(self, v: int, res: list[dict[str, Any]], now: datetime) -> None:
        """After a learning run: a proposed curve from the return, checked against the room before it is used."""
        slug = VALVES[v]["room"]
        entry = self.data["vcurve"].setdefault(str(v), {})
        curve, why, pts = curve_from_return(res)
        entry["pts"] = [[p, round(q, 3)] for p, q in pts]
        entry["why"] = why
        if curve is None:
            entry["cand"] = None
            self.log("Kennlinie", slug, f"V{v}: keine Kennlinie aus dem Lernlauf: {why}", valve=v)
            return
        curve.t = now.isoformat()
        est = " · ".join(f"{p:.0f} % → {q * 100:.0f} %" for p, q in pts)
        if self.data.get("preset_060") and self.vcurve(v).src in ("Annahme", "Betrieb"):
            self._activate_curve(v, curve)
            self.log("Kennlinie", slug, f"V{v}: Kennlinie aus dem Lernlauf übernommen: {self._curve_txt(curve)}. "
                                        f"Geschätzte Wirkung je Stufe: {est}.", valve=v)
            return
        entry["cand"] = curve.as_dict()
        self.log("Kennlinie", slug,
                 f"V{v}: Vorschlag aus dem Lernlauf: {self._curve_txt(curve)}. Geschätzte Wirkung je Stufe: {est}. "
                 f"Schätzung aus Rücklauf und Spreizung, kein gemessener Durchfluss. Wird übernommen, sobald die "
                 f"Raumreaktion ihn bestätigt (oder von Hand).", valve=v)

    def _activate_curve(self, v: int, curve: Curve) -> None:
        """A new curve changes what a percent value means: the effect of the unit is read again from the actuators."""
        entry = self.data["vcurve"].setdefault(str(v), {})
        entry["active"], entry["cand"] = curve.as_dict(), None
        st = self.data["auto"].get(self.unit_of(VALVES[v]["room"]))
        if st and st.get("on"):
            st["u"] = None
        self._fit_models()

    async def _forecast_job(self, now: datetime) -> None:
        """Outdoor temperature of the next hours from the weather entity. Only written down, nothing acts on it yet."""
        entity = self.settings.get("weather_entity") or WEATHER_ENTITY
        try:
            res = await self.hass.services.async_call(
                "weather", "get_forecasts", {"entity_id": entity, "type": "hourly"}, blocking=True, return_response=True)
            rows = ((res or {}).get(entity) or {}).get("forecast") or []
        except Exception:  # noqa: BLE001 - no weather integration, no forecast: the control does not depend on it
            return
        temps = []
        for r in rows:
            t = dt_util.parse_datetime(str(r.get("datetime") or ""))
            if t is not None and r.get("temperature") is not None:
                temps.append(((t - now).total_seconds() / 3600, float(r["temperature"])))
        if not temps:
            return
        out: dict[str, Any] = {"t": now.isoformat()}
        for h in FORECAST_HOURS:
            near = min(temps, key=lambda x: abs(x[0] - h))
            out[str(h)] = near[1] if abs(near[0] - h) <= 1.5 else None
        day = [x for h, x in temps if 0 <= h <= 24]
        out["min24"], out["max24"] = (min(day), max(day)) if day else (None, None)
        self.data["forecast"] = out

    def _passive_tick(self, now: datetime) -> None:
        """Learning in normal operation, from the first minute: return, spread and room per percent value.

        Counts only in calm heating, with the valve standing still long enough and the room not being aired.
        """
        sample = self._buffer[-1] if self._buffer else None
        if sample and sample["calm"] and sample["vl"] is not None:
            for v in VALVES:
                key = str(v)
                slug = VALVES[v]["room"]
                if not self.is_knx(v) or key in self.data["learn"] or key in self.data["boot"]:
                    continue
                if self.airing(slug) or self.paused(slug) or not self._stable(v, now, PASSIVE_SETTLE_MIN):
                    continue
                p, want = self.pct(v), self.data["knx_set"].get(key)
                rl, ist = sample["rl"].get(v), sample["ist"].get(slug)
                if p is None or rl is None or ist is None or (want is not None and abs(p - want) > PCT_TOL):
                    continue
                b = self.data["passive"].setdefault(key, {}).setdefault(str(int(round(p / 5.0) * 5)), [0, 0.0, 0.0, 0.0])
                if b[0] >= 288:                 # ein Tag je Stufe reicht: Älteres verliert Gewicht
                    b[:] = [b[0] / 2, b[1] / 2, b[2] / 2, b[3] / 2]
                b[0] += 1
                b[1] += rl
                b[2] += sample["vl"] - rl
                b[3] += ist
        last = dt_util.parse_datetime(self.data.get("passive_t") or "")
        if last is None:
            self.data["passive_t"] = now.isoformat()
        elif now - last >= timedelta(hours=PASSIVE_CHECK_H):
            self.data["passive_t"] = now.isoformat()
            self._passive_fit(now)

    def passive_steps(self, v: int) -> list[dict[str, Any]]:
        out = []
        for pct, b in sorted((self.data["passive"].get(str(v)) or {}).items(), key=lambda x: int(x[0])):
            if b[0] >= PASSIVE_MIN_N:
                out.append({"pct": int(pct), "rl": round(b[1] / b[0], 2), "sp": round(b[2] / b[0], 2),
                            "ist": round(b[3] / b[0], 2), "n": int(b[0])})
        return out

    def _passive_fit(self, now: datetime) -> None:
        """Curve per valve from the points collected in operation. Gets better with every new percent value."""
        if not self.data.get("preset_060"):
            return
        for v in VALVES:
            old = self.vcurve(v)
            if not self.is_knx(v) or old.src in ("Raum", "Wärmemenge"):
                continue        # 0.7.0: gilt die Kennlinie aus der Wärmemenge, ersetzt sie der Rücklauf nicht mehr
            steps = self.passive_steps(v)
            if len(steps) < PASSIVE_LEVELS:
                continue                    # eine Kennlinie aus dem Lernlauf bleibt, bis der Betrieb selbst genug weiß
            have = {x["pct"] for x in steps}
            for x in (self.data["curve"].get(str(v)) or {}).get("steps") or []:
                if x.get("pct") is not None and int(round(x["pct"] / 5.0) * 5) not in have:
                    steps.append(x)         # Stufen aus einem Lernlauf füllen, was im Betrieb noch nicht vorkam
            curve, why, pts = curve_from_points(steps, Curve())
            entry = self.data["vcurve"].setdefault(str(v), {})
            entry["passive_why"] = why
            if curve is None:
                continue
            entry["pts"] = [[p, round(q, 3)] for p, q in pts]
            curve.t = now.isoformat()
            raw = Curve.from_dict(entry.get("active"))      # ohne die Untergrenze, sonst gilt sie jedes Mal als neu
            if (raw.src, raw.p0, raw.p1, raw.g) == ("Betrieb", curve.p0, curve.p1, curve.g):
                continue
            self._activate_curve(v, curve)
            self.log("Kennlinie", VALVES[v]["room"],
                     f"V{v}: Kennlinie aus dem laufenden Betrieb: {self._curve_txt(curve)} ({len(steps)} Stufen).", valve=v)

    # ------------------------------------------------------------ Tastschritte

    def _probe_end(self, unit: str, why: str = "") -> None:
        """Back to where the valves were. why set = aborted."""
        st = self.data["probe"].pop(unit, None)
        if st is None:
            return
        now = dt_util.utcnow().isoformat()
        back, _ = self._safe_plan({int(k): float(p) for k, p in st["home"].items() if self.is_knx(int(k))}, "Tastschritt")
        for v, home in back.items():
            self._send_pct(v, home)
            self.data["changed"][str(v)] = now
        self.data["probe_t"][unit] = now
        if why:
            self.log("Kennlinie", unit, f"Tastschritt abgebrochen ({why}). Zurück auf die Stellwerte von vorher.")

    def _unit_dev(self, unit: str) -> float | None:
        devs = []
        for r in self.unit_rooms(unit):
            ist, soll = self.ist(r), self.data["soll"].get(r)
            if ist is None or soll is None:
                return None
            devs.append(ist - float(soll))
        return mean(devs) if devs else None

    def _probe_tick(self, now: datetime) -> None:
        """Learning without learning runs: a valve that stands still is moved 5 % up and then 5 % down for a while.

        On average the flow stays the same, the room does not notice, and the valve gets neighbouring stages with
        return and spread. Only when the room is close to its Soll; aborted when it moves away.
        """
        probes = self.data["probe"]
        # 0.7.2: Tastschritte liefern Stufen für die Kennlinie je Ventil aus dem Rücklauf. Gilt die gemeinsame Kennlinie
        # aus der Wärmemenge, lernt daraus niemand mehr: dann wird kein Ventil mehr dafür bewegt.
        common = self._lk_heat_curve() is not None
        for unit in list(probes):
            st = probes[unit]
            auto = self.data["auto"].get(unit) or {}
            rooms = self.unit_rooms(unit)
            dev = self._unit_dev(unit)
            hold = dt_util.parse_datetime(auto.get("hold") or "")
            if common:
                self._probe_end(unit, "die Kennlinie aus der Wärmemenge gilt, dafür braucht es keine Tastschritte")
            elif not auto.get("on") or (hold is not None and now < hold):
                self._probe_end(unit, "Automatik pausiert")
            elif any(self.airing(r) or self.paused(r) for r in rooms):
                self._probe_end(unit, "Lüften")
            elif any(k in self.data["learn"] for k in st["home"]):
                self._probe_end(unit, "Lernlauf")
            elif dev is not None and abs(dev) > PROBE_ABORT_K:
                self._probe_end(unit, f"Raum {dev:+.1f} K vom Soll".replace(".", ","))
            elif now - (dt_util.parse_datetime(st["t"]) or now) >= timedelta(minutes=PROBE_STEP_MIN):
                if st["phase"] == 1:
                    # 0.6.13: seit dem Start können andere Räume gedrosselt haben: zweite Stufe neu prüfen
                    if self._safe_plan({int(k): float(s[1]) for k, s in st["seq"].items()}, "Tastschritt")[1]:
                        self._probe_end(unit, "Durchflussgrenze")
                        continue
                    st.update({"phase": 2, "t": now.isoformat()})
                    for key, seq in st["seq"].items():
                        self._send_pct(int(key), seq[1])
                        self.data["changed"][key] = now.isoformat()
                else:
                    self._probe_end(unit)
        if not self.data.get("preset_060") or not self.settings.get("auto_learn", True):
            return
        if not self._last_heating or self.data["boot"]:
            return
        if common or not (self._lk().get("boot") or {}).get("done"):
            return      # 0.7.2: auch nicht, solange die Vorgeschichte noch nicht übernommen ist (sie kann die Kennlinie bringen)
        for unit in self.units():
            if len(probes) >= PROBE_PARALLEL:
                return
            auto = self.data["auto"].get(unit) or {}
            valves = self.unit_valves(unit)
            if unit in probes or not auto.get("on") or not valves or auto.get("over"):
                continue
            hold = dt_util.parse_datetime(auto.get("hold") or "")
            last = dt_util.parse_datetime(self.data["probe_t"].get(unit) or "")
            if (hold is not None and now < hold) or (last is not None and now - last < timedelta(hours=PROBE_EVERY_H)):
                continue
            if any(self.airing(r) or self.paused(r) for r in self.unit_rooms(unit)):
                continue
            if any(str(v) in self.data["learn"] or str(v) in self.data["boot"] for v in valves):
                continue
            dev = self._unit_dev(unit)
            if dev is None or abs(dev) > PROBE_MAX_DEV_K:
                continue
            if not all(self._stable(v, now, PROBE_IDLE_H * 60) for v in valves):
                continue
            seq: dict[str, list[float]] = {}
            home: dict[str, float] = {}
            for v in valves:
                if self.curve_done(v):
                    continue                # fertig gelernte Kennlinie: nicht mehr antasten (0.6.5, kein Pendeln)
                cur, want = self.pct(v), self.data["knx_set"].get(str(v))
                if cur is None or (want is not None and abs(cur - want) > PCT_TOL):
                    seq = {}
                    break
                near = [x for x in self.passive_steps(v) if abs(x["pct"] - cur) <= 2 * PROBE_STEP_PCT]
                if len(near) >= PASSIVE_LEVELS:
                    continue                # um diesen Stellwert herum ist schon genug bekannt
                up, down = cur + PROBE_STEP_PCT, cur - PROBE_STEP_PCT
                top = max(self.vcurve(v).p1, 50.0)
                can_up, can_down = up <= top, down >= self.min_pct(v)
                if dev < -FALLBACK_MIN_K:                       # Raum eher kalt: nie nach unten tasten
                    if not can_up:
                        continue
                    plan = [up, up + PROBE_STEP_PCT]
                elif dev > FALLBACK_MIN_K:                      # Raum eher warm: nie nach oben tasten
                    if not can_down:
                        continue
                    plan = [down, down - PROBE_STEP_PCT]
                elif not can_down:
                    plan = [up, up + PROBE_STEP_PCT]            # am Mindestwert: zwei Stufen nach oben
                elif not can_up:
                    plan = [down, down - PROBE_STEP_PCT]        # im voll offenen Bereich: zwei Stufen nach unten
                else:
                    plan = [up, down]
                plan = [min(100.0, max(self.min_pct(v), float(x))) for x in plan]
                if any(x < cur and self._safe_plan({v: x}, "Tastschritt", dry=True)[1] for x in plan):
                    continue                # würde den Gesamtdurchfluss zu weit drücken
                seq[str(v)], home[str(v)] = plan, float(cur)
            if not seq:
                continue
            if self._safe_plan({int(k): float(min(p)) for k, p in seq.items()}, "Tastschritt", dry=True)[1]:
                continue                    # 0.6.13: alle Ventile des Raums zusammen wären zu viel
            probes[unit] = {"t": now.isoformat(), "phase": 1, "seq": seq, "home": home}
            for key, plan in seq.items():
                self._send_pct(int(key), plan[0])
                self.data["changed"][key] = now.isoformat()
            self.log("Kennlinie", unit,
                     "Tastschritt: " + " · ".join(f"V{k} {home[k]:.0f} → {p[0]:.0f} → {p[1]:.0f} → {home[k]:.0f} %"
                                                  for k, p in seq.items())
                     + f", je Stufe {PROBE_STEP_MIN} min. Die App lernt daraus die Kennlinie.")

    def _watch_knx(self) -> None:
        """A percent value changed outside the app (slider in Home Assistant) belongs into the protocol too."""
        last = self.data["knx_last"]
        for v in VALVES:
            key = str(v)
            if not self.is_knx(v):
                last.pop(key, None)
                continue
            cur = self.pct(v)
            if cur is None or key in self.data["boot"]:
                continue
            old = last.get(key)
            last[key] = cur
            if old is not None and abs(cur - old) > PCT_TOL and key not in self.data["learn"]:
                self.data["changed"][key] = dt_util.utcnow().isoformat()
                self.data["knx_set"][key] = cur
                self.log("Stellwert", VALVES[v]["room"],
                         f"V{v}: {old:.0f} → {cur:.0f} % (außerhalb der App gestellt){self._hold(v)}", valve=v,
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

    def _decide(self, slug: str, soll: float, ist: float, bias: float, source: str,
                members: list[str] | None = None) -> None:
        """One step for the room (or the zone): throttle one valve, open one valve, or leave it."""
        status = self.data["room_status"]
        notes = self.data["room_note"]
        rooms = members or [slug]
        where = self.unit_of(slug) if members else slug
        tol = self.settings["tolerance"]
        diff = ist - soll - bias
        extra = f", gemeinsame Abweichung {_de(bias)} K (Heizkurve) herausgerechnet" if bias else ""
        label = f"{_de(ist)} °C bei Soll {_de(soll)} °C" + (" (Mittel der Zone)" if members else "")

        def mark(st: str, note: str | None, owner: str | None = None) -> None:
            for r in rooms:
                status[r] = st if owner is None or r == owner else "measuring"
                if note is None or (owner is not None and r != owner):
                    notes.pop(r, None)
                else:
                    notes[r] = note

        if abs(diff) <= tol + 1e-6:     # 20,3 − 20,0 ist als Gleitkommazahl etwas mehr als 0,3
            if status.get(slug) != "ok" or not source.startswith("Messphase"):
                self.log("Messphase", where, f"{source}: passt. {label}{extra}.")
            mark("ok", None)
            return
        direction = 1 if diff > 0 else -1
        cand = {
            v: (self.pos(v), self.close_at(v), VALVES[v]["q"] or 0.0)
            for r in rooms for v, t in self.targets(r).items() if t is not None
        }
        kept = False
        if direction > 0:
            usable = {v: c for v, c in cand.items() if self._next_closer(v) is not None}
            kept = bool(self.settings.get("keep_flow")) and any(c[0] < c[1] for v, c in cand.items() if v not in usable)
            cand = usable
        v = pick_valve(cand, direction)
        word = "warm" if direction > 0 else "kalt"
        if v is None:
            if direction > 0 and any(self.foreign(r) for r in rooms):
                note = (f"{label}, {_de(abs(diff))} K zu warm bei geschlossenen "
                        f"Ventilen. Fremdwärme, mit den Ventilen dieses Raums nicht zu ändern.")
                if status.get(slug) != "foreign" or not source.startswith("Messphase"):
                    self.log("Fremdwärme", where, f"{source}: {note}{extra}")
                mark("foreign", note)
                return
            end = "alle Ventile sind schon zu" if direction > 0 else "alle Ventile sind schon offen"
            hint = (" Wärme kommt von woanders (Durchleitungen, Nachbarräume, Geräte)." if direction > 0
                    else " Dann hilft nur mehr Vorlauf (Heizkurve).")
            if kept:
                end = "der nächste Schritt würde einen Kreis ganz schließen"
                hint = " Einstellung „Kreise nie ganz schließen“ ist an. Sonst von Hand zudrehen und eintragen."
            self.log("Grenze", where,
                     f"{source}: {_de(abs(diff))} K zu {word}, aber {end}.{hint}{extra}")
            mark("limit", f"{label}, {_de(abs(diff))} K zu {word}, aber {end}.{hint}")
            return
        old = self.pos(v)
        new = self._next_closer(v) if direction > 0 else step_open(old, self.close_at(v))
        self.data["target"][str(v)] = new
        self.log(
            "Empfehlung", where,
            f"{source}: {_de(ist)} °C statt {_de(soll)} °C{' (Mittel der Zone)' if members else ''}, "
            f"{_de(abs(diff))} K zu {word}{extra}. V{v}: {fmt_u(old)} → {self._pos_label(v, new)}",
            valve=v, before=_deg(old), reco=_deg(new),
        )
        mark("adjust", f"{label}, {_de(abs(diff))} K zu {word}{extra}.", owner=VALVES[v]["room"])

    def _zone_decide(self, zone: str, slug: str, now: datetime, bias: float) -> None:
        """A phase of a room in a zone is over: decide once for the whole zone, by its mean deviation.

        Rooms without a wall between them share the air; judged one by one, one would throttle while the
        other opens to make up for it.
        """
        members = [m for m in ZONES[zone]["rooms"]
                   if self.data["soll"].get(m) is not None and self.has_calc(m) and not self.room_knx(m)
                   and not self.paused(m)]
        ph = self.data["phases"].get(slug) or {}
        if any(not self.at_targets(m) for m in members):
            ph["hold"] = (now + timedelta(hours=TREND_WAIT_HOURS)).isoformat()
            return
        diffs, solls = [], []
        for m in members:
            phm = self.data["phases"].get(m)
            recent = self._phase_ist(phm)[0] if phm and phm.get("n") else None
            if recent is None:
                recent = self.ist(m)
            if recent is None or self.airing(m):
                continue
            soll_m = float(self.data["soll"][m])
            diffs.append(recent - soll_m)
            solls.append(soll_m)
        if not diffs:
            return
        soll_z = mean(solls)
        for m in members:
            self._reset_phase(m)
        self._decide(slug, soll_z, soll_z + mean(diffs), bias, f"Messphase Zone {ZONES[zone]['name']}",
                     members=members)

    def _sample_room(self, slug: str, now: datetime, heating: bool, out: float | None) -> None:
        soll = self.data["soll"].get(slug)
        status = self.data["room_status"]
        if soll is None:
            status[slug] = "setup"
            self._reset_phase(slug)
            return
        if self.room_knx(slug):
            status[slug] = "auto" if self.auto_on(slug) else "knx"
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
        zone = ZONE_OF.get(slug)
        if zone:
            self._zone_decide(zone, slug, now, bias)
            return
        self._reset_phase(slug)
        self._decide(slug, soll, recent, bias, "Messphase")

    def _air_group(self, slug: str) -> list[str]:
        """A room with two sensors (zone) is watched as one: airing on its leading sensor."""
        if self.data.get("preset_060") and slug in ZONE_OF:
            return list(ZONES[ZONE_OF[slug]]["rooms"])
        return [slug]

    def _air_ist(self, slug: str, sample: dict[str, Any] | None = None) -> float | None:
        """Temperature that counts for airing: the leading sensor of the room, now and in an older sample.

        Always the same sensor is compared with itself. A mean would jump when one of two sensors drops out,
        and that jump looked like airing.
        """
        lead = next((r for r in self._air_group(slug) if self.ist(r) is not None), None)
        if lead is None:
            return None
        return sample["ist"].get(lead) if sample is not None else self.ist(lead)

    def end_airing(self, slug: str) -> None:
        """End an airing pause by hand (the room's values count again right away)."""
        group = self._air_group(slug)
        if not any(r in self.data["air"] for r in group):
            return
        for r in group:
            self.data["air"].pop(r, None)
            self.data["win"].pop(r, None)
        self.log("Lüften", group[0], "Lüften von Hand beendet. Die Automatik regelt wieder.")
        for unit in {self.unit_of(r) for r in group}:
            self._bump_unit(unit)       # Fenster zu: sofort nachregeln, keine Wartezeit (0.6.5)
        self._save()

    def _watch_air(self, slug: str, now: datetime) -> None:
        """Airing: a window contact that is open, or a fast drop of the room temperature. Such samples do not count.

        It is over when the room is back within AIR_RECOVER_K of the temperature before, at the latest
        AIR_MAX_MIN after the window was closed (or after the drop, for rooms without a contact).
        """
        group = self._air_group(slug)
        if slug != group[0]:
            lead = group[0]                 # Zone: nur am ersten Raum rechnen, die anderen spiegeln den Zustand
            if lead in self.data["air"]:
                self.data["air"][slug] = self.data["air"][lead]
            else:
                self.data["air"].pop(slug, None)
            return
        self._watch_contact(slug, now)
        ist = self._air_ist(slug)
        air = self.data["air"]
        win = self.data["win"]
        cur = air.get(slug)
        if self.data["soll"].get(slug) is None or self.paused(slug):
            air.pop(slug, None)
            win.pop(slug, None)
            return
        opened = bool(self.window_open(slug))
        if opened:
            win.setdefault(slug, now.isoformat())
        else:
            win.pop(slug, None)
        first = dt_util.parse_datetime(win.get(slug) or "") if opened else None
        long_open = first is not None and now - first >= timedelta(minutes=WINDOW_DEBOUNCE_MIN)
        if cur:
            begin = dt_util.parse_datetime(cur["t"]) or now
            if ist is not None:
                cur["low"] = min(cur.get("low", cur["ref"]), ist)
            if opened:
                if long_open:
                    cur["win"] = True
                cur.pop("closed", None)
                if cur.get("win"):
                    return
            start = begin
            if cur.get("win"):
                cur.setdefault("closed", now.isoformat())
                start = dt_util.parse_datetime(cur["closed"]) or now
            minutes = (now - start).total_seconds() / 60
            back = ist is not None and ist >= cur["ref"] - AIR_RECOVER_K
            short = bool(cur.get("win")) and cur["ref"] - cur.get("low", cur["ref"]) < AIR_SHORT_K
            if back or short or minutes >= AIR_MAX_MIN:
                del air[slug]
                self.data.setdefault("air_end", {})[slug] = now.isoformat()     # 0.7.2: danach erholt sich der Raum erst
                total = (now - begin).total_seconds() / 60
                why = (f"wieder {_de(ist)} °C" if back else
                       f"kurz gelüftet, der Raum ist nur {_de(cur['ref'] - cur.get('low', cur['ref']))} K gefallen" if short else
                       f"nach {AIR_MAX_MIN} min noch {_de(ist)} °C, die Automatik regelt wieder")
                self.log("Lüften", slug, f"Lüften vorbei nach {total:.0f} min: {why}.")
            return
        since = now - timedelta(minutes=AIR_WINDOW_MIN)
        before = [self._air_ist(slug, s) for s in self._buffer if since <= s["t"] < now]
        before = [x for x in before if x is not None]
        if long_open:
            vals = before + ([ist] if ist is not None else [])
            if not vals:
                return
            ref = max(vals)
            air[slug] = {"t": now.isoformat(), "ref": ref, "win": True}
            self.log("Lüften", slug, f"Fenster offen bei {_de(ref)} °C. Die Werte zählen nicht, bis der Raum wieder warm ist.")
            return
        if ist is None:
            return
        if not before or max(before) - ist < AIR_DROP_K:
            return
        ref = max(before)
        air[slug] = {"t": now.isoformat(), "ref": ref}
        self.log("Lüften", slug,
                 f"Lüften erkannt: {_de(ref)} → {_de(ist)} °C in höchstens {AIR_WINDOW_MIN} min. "
                 f"Bis der Raum wieder warm ist (höchstens {AIR_MAX_MIN} min), zählen die Werte nicht.")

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
        if heating and self._last_heating is False:
            # Warmwasser oder Abtauen ist vorbei: alle Räume gleich prüfen, nicht bis zu 15 min warten (0.6.7)
            for st in self.data["auto"].values():
                if st.get("on"):
                    st["chk"] = None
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
        self._passive_tick(now)
        self._probe_tick(now)
        self._hist_add(now, heating, vl)
        for name, job in (("Tageszeile", lambda: self._day_tick(now, heating, vl)),
                          ("Verdichter-Statistik", lambda: self._comp_tick(now)),
                          ("Bilanz", lambda: self._bilanz_tick(now)),
                          ("Lernkern", lambda: self._lk_tick(now, heating))):
            try:
                job()
            except Exception:  # noqa: BLE001 - Kennzahlen dürfen die Automatik nie anhalten (0.6.13: KeyError 'vln')
                _LOGGER.exception(name)
        self._auto_tick(now)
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
        self._boot_send()
        self._climate_init()
        if self._samples % max(1, 60 // SAMPLE_MINUTES) == 0:
            self.hass.async_create_task(self._forecast_job(now), name=f"{DOMAIN}_forecast")
        self._samples += 1
        if self._samples % max(1, DATA_LOG_MINUTES // SAMPLE_MINUTES) == 0:
            self.log("Messung", None, "")
        self._save()

    # -------------------------------------------------------------- snapshot

    # ------------------------------------------------------ room model + automatic

    def _hist_add(self, now: datetime, heating: bool, vl: float | None) -> None:
        """Hourly means for the room model: room temperature, flow share, Vorlauf, outdoor, PV, raw valve values."""
        hour = int(now.timestamp() // 3600)
        cur = self.data.get("hist_cur")
        if cur and cur["t"] != hour:
            self._hist_close(cur, now)
            cur = None
        if cur is None:
            cur = {"t": hour, "n": 0, "nh": 0, "vl": 0.0, "out": [0.0, 0], "pv": [0.0, 0], "T": {}, "u": {},
                   "p": {}, "f": {}, "S": {}}
            self.data["hist_cur"] = cur
        cur.setdefault("p", {})
        cur.setdefault("f", {})
        cur.setdefault("S", {})
        # 0.7.0: Wärmeleistung, Weiche und die Wirkung je Ventil nach der gerade geltenden Kennlinie. Daran prüft der
        # Lernkern, welche Kennlinie die Wärme der Wärmepumpe auf neuen Stunden am besten erklärt.
        for key, val in (("Q", self._num(ENT_HEAT_W)), ("w", self._num(ENT_WEICHE))):
            if val is not None:
                c = cur.setdefault(key, [0.0, 0])
                c[0] += val
                c[1] += 1
        uv = cur.setdefault("uv", {})
        for v in VALVES:
            if v in self.excluded() or not self.is_knx(v) or self.pct(v) is None:
                continue
            c = uv.setdefault(str(v), [0.0, 0])
            c[0] += self.vcurve(v).u(self.pct(v))
            c[1] += 1
        for slug, soll in self.data["soll"].items():
            if soll is not None:            # 0.6.13: Wunschtemperatur der Stunde, für den Rückblick der Heizkurve
                c = cur["S"].setdefault(slug, [0.0, 0])
                c[0] += float(soll)
                c[1] += 1
        cur["n"] += 1
        if heating and vl is not None:
            cur["nh"] += 1
            cur["vl"] += vl
        for key, val in (("out", self.outdoor()), ("pv", self._num(self.settings.get("pv_entity") or None))):
            if val is not None:
                cur[key][0] += val
                cur[key][1] += 1
        for r in ROOMS:
            slug = r["slug"]
            ist = self.ist(slug)
            if ist is not None and not self.airing(slug) and not self.paused(slug):
                c = cur["T"].setdefault(slug, [0.0, 0])
                c[0] += ist
                c[1] += 1
            if self.airing(slug):           # 0.7.2: Stunden mit Lüften zählen nicht für das Tagestief
                air = cur.setdefault("air", {})
                air[slug] = air.get(slug, 0) + 1
            u = self.room_flow(slug)
            if u is not None:
                c = cur["u"].setdefault(slug, [0.0, 0])
                c[0] += u
                c[1] += 1
        # Rohwerte je Ventil: nach einer neuen Kennlinie lässt sich die Wirkung nachträglich neu berechnen
        for v in VALVES:
            if v in self.excluded():
                continue
            if self.is_knx(v):
                val, bucket = self.pct(v), cur["p"]
            else:
                val, bucket = self.flow(v), cur["f"]
            if val is not None:
                c = bucket.setdefault(str(v), [0.0, 0])
                c[0] += val
                c[1] += 1

    def _hist_close(self, cur: dict[str, Any], now: datetime | None = None) -> None:
        if cur["n"] < 6:
            return
        avg = lambda c: (c[0] / c[1]) if c and c[1] else None  # noqa: E731
        row = {
            "t": cur["t"], "heat": round(cur["nh"] / cur["n"], 2),
            "vl": round(cur["vl"] / cur["nh"], 2) if cur["nh"] else None,
            "out": avg(cur["out"]), "pv": avg(cur["pv"]),
            "T": {k: round(v[0] / v[1], 3) for k, v in cur["T"].items() if v[1] >= 6},
            "u": {k: round(v[0] / v[1], 3) for k, v in cur["u"].items() if v[1]},
            "p": {k: round(v[0] / v[1], 1) for k, v in (cur.get("p") or {}).items() if v[1] >= 6},
            "f": {k: round(v[0] / v[1], 3) for k, v in (cur.get("f") or {}).items() if v[1] >= 6},
            "S": {k: round(v[0] / v[1], 2) for k, v in (cur.get("S") or {}).items() if v[1]},
        }
        for key, digits in (("Q", 0), ("w", 2)):
            c = cur.get(key)
            if c and c[1] >= 6:
                row[key] = round(c[0] / c[1], digits)
        if cur.get("uv"):
            row["uv"] = {k: round(v[0] / v[1], 3) for k, v in cur["uv"].items() if v[1] >= 6}
        if cur.get("air"):
            row["air"] = dict(cur["air"])
        hist = self.data["hist"]
        hist.append(row)
        del hist[: max(0, len(hist) - HIST_KEEP_HOURS)]
        self._fit_models()
        now = now or dt_util.utcnow()
        self._eval_curve(now)
        try:
            self._lk_hour(now)
        except Exception:  # noqa: BLE001 - ein Lerner darf die Automatik nie anhalten
            _LOGGER.exception("Lernkern (Stunde)")
        last = dt_util.parse_datetime(self.data.get("curve_check_t") or "")
        if last is None or now - last >= timedelta(hours=CURVE_CHECK_H):
            self.data["curve_check_t"] = now.isoformat()
            self.hass.async_create_task(self._curve_job(), name=f"{DOMAIN}_curves")

    def _hours(self) -> list[dict[str, Any]]:
        """Hourly rows with the zone temperature added (mean of its rooms, only if all of them have a value)."""
        out = []
        for h in self.data["hist"]:
            temps = dict(h.get("T") or {})
            for z, cfg in ZONES.items():
                vals = [temps.get(r) for r in cfg["rooms"]]
                if z not in temps and all(x is not None for x in vals):
                    temps[z] = round(mean(vals), 3)
            out.append({**h, "T": temps})
        return out

    def _unit_rows(self, unit: str, hours: list[dict[str, Any]] | None = None,
                   curves: dict[int, Curve] | None = None) -> list[dict[str, Any]]:
        valves = self.unit_valves(unit)
        return rows_for(self._hours() if hours is None else hours, unit, valves,
                        {v: self.weight(v) for v in valves},
                        curves if curves is not None else {v: self.vcurve(v) for v in valves},
                        None if unit in ZONES else unit)

    def _fit_models(self) -> None:
        hours = self._hours()
        for unit in [r["slug"] for r in ROOMS] + list(ZONES):
            if not self.unit_valves(unit):
                continue
            m = fit(self._unit_rows(unit, hours), unit)
            if m is not None:
                self.data["models"][unit] = m.as_dict()

    def _eval_curve(self, now: datetime) -> None:
        """Heating curve judged by the Leitraum: mean of the last day per room or zone (heating hours only)."""
        hours = self._hours()[-EVAL_DAY_HOURS:]
        heat = [h for h in hours if (h.get("heat") or 0) >= 0.6]
        vls = [h["vl"] for h in heat if h.get("vl") is not None]
        outs = [h["out"] for h in heat if h.get("out") is not None]
        by_t = {h["t"]: h for h in hours}
        days = []
        recent: list[str] = []
        for unit in self.units():
            rooms = self.unit_rooms(unit)
            solls = [self.data["soll"].get(r) for r in rooms]
            if (self.reserve(unit) is None or any(self.foreign(r) for r in rooms) or any(s is None for s in solls)
                    or not self.unit_valves(unit)):
                continue    # fremdbeheizt oder ohne Soll: sagt nichts über die Heizkurve
            # 0.6.13: jede Stunde mit der Wunschtemperatur, die damals galt. Vorher zählte für den ganzen Rückblick das
            # heutige Soll: nach 22 → 21,5 °C war der Raum rückwirkend "0,5 K zu warm". Die Stunden direkt nach einer
            # Änderung zählen nicht, der Raum ist dann noch auf dem Weg.
            soll_now = mean(solls)
            pts, last_s, skip = [], None, 0
            for r in self._unit_rows(unit, hours):
                s_h = (by_t.get(r["t"]) or {}).get("S") or {}
                s = mean(s_h[x] for x in rooms) if all(x in s_h for x in rooms) else None
                if s is not None:
                    if last_s is not None and abs(s - last_s) >= EVAL_SOLL_JUMP_K:
                        skip = EVAL_SOLL_SETTLE_H
                    last_s = s
                if skip > 0:
                    skip -= 1
                    continue
                if (r.get("heat") or 0) >= 0.6 and unit in r["T"] and unit in r["u"]:
                    pts.append((r["T"][unit], r["u"][unit], soll_now if s is None else s))
            if len(pts) < EVAL_DAY_MIN_HOURS:
                continue
            t = mean(p[0] for p in pts)
            # 0.6.12: steht der Raum überwiegend am Mindest-Stellwert, sagt seine Wirkung nichts über den Bedarf
            valves = self.unit_valves(unit)
            pcts = [h.get("p") or {} for h in heat]
            pcts = [p for p in pcts if all(str(v) in p for v in valves)]
            low = [p for p in pcts if all(p[str(v)] <= self.min_pct(v) + 0.5 for v in valves)]
            at_min = bool(pcts) and len(low) >= 0.5 * len(pcts)
            base = (self.data["auto"].get(unit) or {}).get("base")
            days.append(UnitDay(unit, self.unit_name(unit), mean(p[0] - p[2] for p in pts), mean(p[1] for p in pts),
                                t, len(pts), at_min, None if base is None else float(base)))
            # 0.7.0: war der Raum in den letzten Stunden bei offenen Ventilen zu kalt, wird nie "senken" geraten
            # "Zu kalt" heißt hier: in den meisten der letzten Stunden, nicht eine Stunde nach dem Lüften (28.12.: Thea).
            # "Offen" heißt: die Ventile haben in dieser Zeit (fast) voll aufgemacht (28.12.: Bad ELW bis 94 %).
            late = pts[-EVAL_RECENT_H:]
            n_cold = sum(1 for p in late if p[0] - p[2] < -float(self.settings["tolerance"]))
            if len(late) >= EVAL_RECENT_H and n_cold >= EVAL_RECENT_COLD and max(p[1] for p in late) >= 0.9:
                recent.append(self.unit_name(unit))
        res = heating_verdict(days, mean(vls) if vls else None, mean(outs) if outs else None,
                              float(self.settings["tolerance"]), recent)
        old = self.data.get("curve_eval") or {}
        self.data["curve_eval"] = {"t": now.isoformat(), "verdict": res.verdict, "leit": res.leit, "dvl": res.dvl,
                                   "text": res.text, "units": res.units}
        if res.verdict and res.verdict != old.get("verdict"):
            self.log("Heizkurve", None, f"Bewertung am Leitraum: {res.text}")

    async def _curve_job(self) -> None:
        """Once a day: check proposed curves against the room, and look for a curve that explains the room better."""
        hours = self._hours()
        jobs = []
        for unit in self.units():
            valves = self.unit_valves(unit)
            knx = [v for v in valves if self.is_knx(v)]
            if not knx:
                continue
            cands = {v: Curve.from_dict(e["cand"]) for v in knx
                     if (e := self.data["vcurve"].get(str(v)) or {}).get("cand")}
            jobs.append((unit, valves, {v: self.weight(v) for v in valves}, {v: self.vcurve(v) for v in valves},
                         knx, (self.data["models"].get(unit) or {}).get("tau"), cands))
        if not jobs:
            return
        results = await self.hass.async_add_executor_job(_curve_jobs, hours, jobs)
        now = dt_util.utcnow().isoformat()
        changed = False
        for unit, knx, checks, best in results:
            for v, (r2_new, r2_old, why) in checks.items():
                entry = self.data["vcurve"].setdefault(str(v), {})
                if why:
                    entry["check"] = why
                    continue
                cand = Curve.from_dict(entry.get("cand"))
                if r2_new >= r2_old - 0.01:
                    entry["active"], entry["cand"], entry["check"] = dict(cand.as_dict(), t=now), None, ""
                    changed = True
                    self.log("Kennlinie", VALVES[v]["room"],
                             f"V{v}: Vorschlag aus dem Lernlauf bestätigt und übernommen ({self._curve_txt(cand)}). "
                             f"Raummodell Güte {_de(r2_new, 2)} statt {_de(r2_old, 2)}.", valve=v)
                else:
                    entry["cand"], entry["check"] = None, ""
                    self.log("Kennlinie", VALVES[v]["room"],
                             f"V{v}: Vorschlag aus dem Lernlauf verworfen: der Raum folgt der bisherigen Kennlinie "
                             f"besser (Güte {_de(r2_old, 2)} gegen {_de(r2_new, 2)}).", valve=v)
            curve, r2_best, r2_now, why = best
            # 0.6.14: ein Modell, das den Raum kaum erklärt, sagt auch nichts über die Kennlinie
            weak = curve is not None and r2_best < CURVE_ROOM_MIN_R2
            if curve is None or weak or r2_best <= r2_now + 0.03 or any(
                    (self.data["vcurve"].get(str(v)) or {}).get("cand") for v in knx):
                for v in knx:
                    self.data["vcurve"].setdefault(str(v), {})["room_check"] = why or (
                        f"Raummodell zu ungenau für eine Kennlinie (Güte {_de(r2_best, 2)}, nötig "
                        f"{_de(CURVE_ROOM_MIN_R2, 2)})" if weak else
                        f"bisherige Kennlinie passt (Güte {_de(r2_now, 2)})" if curve is not None else "")
                continue
            curve.t, curve.rmse = now, None
            for v in knx:
                entry = self.data["vcurve"].setdefault(str(v), {})
                entry["active"], entry["room_check"] = curve.as_dict(), ""
            changed = True
            self.log("Kennlinie", unit,
                     f"{', '.join(f'V{v}' for v in knx)}: Kennlinie aus der Raumreaktion übernommen "
                     f"({self._curve_txt(curve)}). Raummodell Güte {_de(r2_best, 2)} statt {_de(r2_now, 2)}.")
        if changed:
            self._fit_models()
        self._save()

    def _protocol_path(self) -> tuple[str, Any]:
        tz = dt_util.get_time_zone(self.hass.config.time_zone) or dt_util.DEFAULT_TIME_ZONE
        return self.hass.config.path(FILE_DIR, FILE_LOG), tz

    async def _protocol_hours(self) -> list[dict[str, Any]]:
        """Hourly rows from the whole protocol file (read in a worker thread)."""
        path, tz = self._protocol_path()
        layout = {r["slug"]: [v for v in r["valves"] if v not in self.excluded()] for r in ROOMS}
        close = {v: self.close_at(v) for v in VALVES}
        weights = {v: self.weight(v) for v in VALVES}
        return await self.hass.async_add_executor_job(_hist_from_csv, path, tz, layout, close, weights)

    async def _bootstrap_hist(self) -> None:
        """First start: hourly values from the protocol of the last days, so the model starts with data."""
        try:
            rows = await self._protocol_hours()
        except (OSError, ValueError, KeyError) as err:
            _LOGGER.warning("Stundenwerte aus dem Protokoll nicht lesbar: %s", err)
            return
        if not rows or self.data["hist"]:
            return
        self.data["hist"] = rows[-HIST_KEEP_HOURS:]
        self._fit_models()
        good = [self.unit_name(k) for k, m in self.data["models"].items() if m.get("ok")]
        self.log("System", None, f"Raummodell: {len(self.data['hist'])} Stundenwerte aus dem Protokoll übernommen. "
                                 f"Brauchbar für: {', '.join(good) if good else 'noch keinen Raum'}.")
        self._save()

    def _room_trend(self, slug: str, minutes: int = 120) -> float | None:
        """K/h over the last two hours, airing left out."""
        since = dt_util.utcnow() - timedelta(minutes=minutes)
        pts = [(s["t"].timestamp() / 3600, s["ist"].get(slug)) for s in self._buffer
               if s["t"] >= since and slug not in s["air"] and s["ist"].get(slug) is not None]
        if len(pts) < 12:
            return None
        mx = mean(p[0] for p in pts)
        my = mean(p[1] for p in pts)
        den = sum((p[0] - mx) ** 2 for p in pts)
        return round(sum((p[0] - mx) * (p[1] - my) for p in pts) / den, 3) if den else None

    def _unit_trend(self, unit: str) -> float | None:
        vals = [self._room_trend(r) for r in self.unit_rooms(unit)]
        if any(x is None for x in vals):
            return None
        return round(mean(vals), 3)

    def _auto_tick(self, now: datetime) -> None:
        last = dt_util.parse_datetime(self.data.get("resend_t") or "")
        if last is None or now - last >= timedelta(minutes=RESEND_MIN):
            self.data["resend_t"] = now.isoformat()
            for key, p in list(self.data["knx_set"].items()):
                if self.is_knx(int(key)) and key not in self.data["learn"] and key not in self.data["boot"]:
                    self._send_pct(int(key), p)
        units = self.units()
        for unit in list(self.data["auto"]):
            if unit in units and (self.data["auto"].get(unit) or {}).get("on"):
                try:
                    self._auto_unit(unit, now)
                except Exception as err:  # noqa: BLE001 - ein Fehler in einem Raum darf die anderen nicht anhalten
                    st = self.data["auto"].get(unit) or {}
                    st["why"] = f"Fehler in der Automatik: {err!r}"
                    self._nag(unit, st, "err", now, f"Fehler in der Automatik dieses Raums: {err!r}. Die anderen "
                                                    f"Räume laufen weiter, dieser wird beim nächsten Mal neu geprüft.")
                    _LOGGER.exception("Automatik %s", unit)

    def _day_entry(self, unit: str) -> dict[str, Any]:
        """Daily counters of a unit, always complete (0.6.13).

        A step used to create the entry without "vln"; the next heating sample then raised KeyError and the whole
        automatic of that run was skipped. Missing counters in stored data are filled in here as well.
        """
        d = self.data.setdefault("day", {}).setdefault(unit, {})
        for key, zero in _DAY_ZERO.items():
            d.setdefault(key, zero)
        return d

    def _day_tick(self, now: datetime, heating: bool, vl: float | None) -> None:
        """One daily line per unit: mean deviation, number of steps, mean flow temperature. Makes two days comparable."""
        day = self.data.setdefault("day", {})
        today = dt_util.as_local(now).strftime("%Y-%m-%d")
        if day.get("date") not in (None, today):
            self._day_flush(day.get("date"))
            for k in list(day):
                if k != "date":
                    # eine Kältephase läuft über Mitternacht weiter
                    day[k] = dict(_DAY_ZERO, cr=int((day[k] or {}).get("cr") or 0))
        day["date"] = today
        # 0.6.13: Komfort zählt immer, nicht nur im Heizbetrieb. Ein Tagesmittel von 0 K kann eine kalte Nacht und einen
        # warmen Nachmittag verdecken: Zeit unter und über dem Regelband und die längste Kältephase zeigen es.
        tol = float(self.settings["tolerance"])
        for unit in self.units():
            if not (self.data["auto"].get(unit) or {}).get("on"):
                continue
            rooms = self.unit_rooms(unit)
            if any(self.airing(r) or self.paused(r) for r in rooms):
                continue
            lead = next((r for r in rooms if self.ist(r) is not None and self.data["soll"].get(r) is not None), None)
            if lead is None:
                continue
            dev = self.ist(lead) - float(self.data["soll"][lead])
            d = self._day_entry(unit)
            d["cn"] += 1
            if dev < -tol - 1e-9:
                d["cold"] += 1
                d["cr"] += 1
                d["cm"] = max(d["cm"], d["cr"])
            else:
                d["cr"] = 0
            if dev > tol + WARM_EXTRA_K + 1e-9:
                d["warm"] += 1
        if not heating:
            return
        for unit in self.units():
            st = self.data["auto"].get(unit) or {}
            if not st.get("on"):
                continue
            devs = []
            for r in self.unit_rooms(unit):
                ist, soll = self.ist(r), self.data["soll"].get(r)
                if ist is not None and soll is not None and not self.airing(r) and not self.paused(r):
                    devs.append(ist - float(soll))
            if not devs:
                continue
            d = self._day_entry(unit)
            d["dev"] += mean(devs)
            d["n"] += 1
            if vl is not None:
                d["vl"] += vl
                d["vln"] += 1

    def _day_flush(self, date: str | None) -> None:
        try:
            self._net_day_units(date)       # 0.7.2: der Tag bleibt fürs Hausnetz im Reiter Bilanz stehen
        except Exception:  # noqa: BLE001 - die Tageszeile kommt auch ohne
            _LOGGER.exception("Hausnetz: Tageswerte der Räume")
        day = self.data.get("day") or {}
        for unit in self.units():
            d = day.get(unit)
            if not d or d.get("n", 0) < 10:
                continue
            vlm = d["vl"] / d["vln"] if d.get("vln") else None
            comfort = ""
            if d.get("cn"):
                comfort = (f", {d.get('cold', 0) * SAMPLE_MINUTES} min unter dem Regelband"
                           + (f" (längste Kältephase {d.get('cm', 0) * SAMPLE_MINUTES} min)" if d.get("cold") else "")
                           + f", {d.get('warm', 0) * SAMPLE_MINUTES} min darüber")
            self.log("Kennzahl", unit,
                     f"Tag {date}: im Mittel {d['dev'] / d['n']:+.2f} K vom Soll".replace(".", ",")
                     + f", {d.get('steps', 0)} Schritte"
                     + (f", Vorlauf im Mittel {_de(vlm)} °C" if vlm is not None else "") + comfort + ".")

    def _adapt_base(self, unit: str, st: dict[str, Any], now: datetime) -> None:
        """Base position: at most once a day, a small step towards the mean of what the automatic really needed."""
        t = dt_util.parse_datetime(st.get("base_t") or "") or now
        acc = st.get("acc") or [0.0, 0]
        if acc[1] < 1:
            return
        sat = acc[2] / acc[1] if len(acc) > 2 and acc[1] else 0.0
        pinned = self.data.get("preset_060") and sat >= BASE_SAT_FRAC and acc[1] >= BASE_MIN_CHECKS // 2
        interval = BASE_INTERVAL_FAST_H if pinned else BASE_INTERVAL_H
        if now - t < timedelta(hours=interval) - timedelta(minutes=1):
            return
        if acc[1] < BASE_MIN_CHECKS and not pinned:
            return
        avg = acc[0] / acc[1]
        old = float(st["base"])
        limit = BASE_DAY_MAX_FAR if self.data.get("preset_060") and abs(avg - old) > BASE_FAR else BASE_DAY_MAX
        delta = max(-limit, min(limit, avg - old))
        hours = acc[1] * AUTO_CHECK_MIN / 60
        st["base_t"], st["acc"] = now.isoformat(), [0.0, 0, 0]
        if abs(delta) < 0.01:
            self.log("Automatik", unit, f"Grundstellung bleibt {self._base_txt(unit, old)}: im Mittel der letzten "
                                        f"{hours:.0f} h Heizbetrieb lag die Wirkung bei {avg * 100:.0f} %.")
            return
        new = round(old + delta, 3)
        st["base"] = new
        cap = f", Schritt auf {limit * 100:.0f} % begrenzt" if abs(avg - old) > limit else ""
        self.log("Automatik", unit,
                 f"Grundstellung angepasst: {self._base_txt(unit, old)} → {self._base_txt(unit, new)}. "
                 f"Mittel der letzten {hours:.0f} h Heizbetrieb: {avg * 100:.0f} % Wirkung{cap}.")

    # ---- 0.6.6: Hilfen, damit die Automatik nicht hängen bleibt

    @staticmethod
    def _stalled(st: dict[str, Any], key: str, now: datetime, minutes: float) -> bool:
        """True once the same obstacle has lasted that long. The first sighting is remembered per obstacle."""
        seen = st.setdefault("stall", {})
        first = dt_util.parse_datetime(seen.get(key) or "")
        if first is None:
            seen[key] = now.isoformat()
            return False
        return now - first >= timedelta(minutes=minutes)

    @staticmethod
    def _unstall(st: dict[str, Any], key: str) -> None:
        (st.get("stall") or {}).pop(key, None)

    def _nag(self, unit: str, st: dict[str, Any], key: str, now: datetime, text: str) -> None:
        """The same remark at most every NAG_HOURS."""
        nags = st.setdefault("nag", {})
        last = dt_util.parse_datetime(nags.get(key) or "")
        if last is None or now - last >= timedelta(hours=NAG_HOURS):
            nags[key] = now.isoformat()
            self.log("Auffällig", unit, text)

    @staticmethod
    def _u_for(target: dict[int, float], curves: dict[int, Curve], mins: dict[int, float],
               shares: dict[int, float], weights: dict[int, float]) -> float:
        """Requested effect whose plan matches these percentages best (largest effect that does not exceed them)."""
        total = sum(target.values())
        lo, hi = 0.0, 1.0
        for _ in range(24):
            mid = (lo + hi) / 2
            if sum(plan_pcts(mid, curves, mins, target, shares, weights).values()) <= total + 0.5:
                lo = mid
            else:
                hi = mid
        return math.floor(lo * 1000) / 1000     # abrunden: der Plan darf die Ventile nie überschreiten

    def _lead(self, unit: str, since: datetime) -> tuple[str, float] | None:
        """Room whose sensor leads the unit and its mean of the last 30 min.

        A zone (one room with several sensors) follows its first sensor; the others only step in when it is
        missing. Samples during airing do not count.
        """
        for r in self.unit_rooms(unit):
            recent = [s["ist"].get(r) for s in self._buffer if s["t"] > since and r not in s["air"]]
            recent = [x for x in recent if x is not None]
            if len(recent) >= 3:
                return r, mean(recent)
        return None

    def _record_hold(self, unit: str, st: dict[str, Any], out: float | None, u_now: float,
                     now_txt: str, now: datetime) -> None:
        """Remember, per 1 °C outside bucket, the effect that holds the room at Soll — with the weiche temp.

        This is the raw material for a per-room heating curve (holding valve position as a function of weather).
        We only collect it here; jumping straight to the point comes once there are points across temperatures.
        """
        if out is None:
            return
        holds = st.setdefault("holds", {})
        key = str(int(round(out)))
        w = self.weiche()
        h = holds.get(key)
        if h is None:
            holds[key] = {"out": round(out, 1), "weiche": round(w, 1) if w is not None else None,
                          "u": round(u_now, 3), "n": 1, "t": now.isoformat()}
            self.log("Haltepunkt", unit, f"Haltepunkt gelernt: außen {_de(out)} °C, Weiche "
                                         f"{_de(w) if w is not None else '–'} °C → Wirkung {u_now * 100:.0f} % "
                                         f"({now_txt}).")
        else:
            n = int(h["n"]) + 1
            h["u"] = round((float(h["u"]) * h["n"] + u_now) / n, 3)
            if w is not None:
                base_w = h["weiche"] if h.get("weiche") is not None else w
                h["weiche"] = round((float(base_w) * h["n"] + w) / n, 1)
            h["n"], h["t"] = n, now.isoformat()

    @staticmethod
    def _steady_u(st: dict[str, Any], now: datetime) -> float | None:
        """Effect that last held the room at Soll for a while (None: not known or too old)."""
        steady = st.get("steady")
        if steady:
            t = dt_util.parse_datetime(steady[1] or "")
            if t is not None and now - t <= timedelta(hours=STEADY_MAX_AGE_H):
                return float(steady[0])
        return None

    def _over_move(self, unit: str, st: dict[str, Any], now: datetime, current: dict[int, float],
                   target: dict[int, float], text: str) -> str:
        """Send the positions of the opening trial and write them down. Returns the text for the panel."""
        target, _ = self._safe_plan(target, "Automatik")
        st["over"].update({"set": {str(v): p for v, p in target.items()}, "t": now.isoformat()})
        if all(abs(p - current[v]) < 0.5 for v, p in target.items()):
            return f"{text} Durchflussgrenze: die Ventile bleiben stehen."
        for v, p in target.items():
            if abs(p - current[v]) >= 0.5:
                self._send_pct(v, p)
                self.data["changed"][str(v)] = now.isoformat()
                self.data["step"][str(v)] = {"d": round(p - current[v]), "t": now.isoformat()}
        self._day_entry(unit)["steps"] += 1
        up = sum(target.values()) > sum(current.values())
        st.update({"last": now.isoformat(), "last_dir": 1 if up else -1})
        text = (f"{text} Stellwert {' · '.join(f'V{v} {p:.0f} %' for v, p in current.items())} → "
                f"{' · '.join(f'V{v} {p:.0f} %' for v, p in target.items())}.")
        self.log("Automatik", unit, f"Weiter öffnen: {text}",
                 before=" ".join(f"{p:.0f}" for p in current.values()),
                 after=" ".join(f"{p:.0f}" for p in target.values()))
        return text

    def _over_settle_min(self, unit: str) -> int:
        """Minutes after the last step until the room has answered it: the learned response time once it is proven."""
        try:
            proven = self._lk_resp_gain(unit)
        except Exception:  # noqa: BLE001
            proven = None
        if proven is None:
            return OVER_SETTLE_MIN
        return int(max(OVER_SETTLE_LOW, min(OVER_SETTLE_HIGH, proven[1] * 60)))

    def _over_open(self, unit: str, st: dict[str, Any], now: datetime, current: dict[int, float],
                   curves: dict[int, Curve], ist: float, dev: float, tol: float, warm: float, pause: bool, pv: float,
                   head: str, trend: float | None = None, mins_since: int | None = None) -> str | None:
        """0.6.12: too cold although the curve calls the valves full: open further and see whether the room answers.

        Rises: the curve was too short, "full from" moves up. No answer up to 100 %: back, it is the heating curve.
        Returns the reason if this check is done here, None if the normal control goes on.
        """
        if pv > OVER_PV_KW:
            st["sun_t"] = now.isoformat()
        sun_t = dt_util.parse_datetime(st.get("sun_t") or "")
        sun = sun_t is not None and now - sun_t < timedelta(hours=OVER_SUN_H)
        over = st.get("over")
        if over and {int(k) for k in over["set"]} == set(current) and all(
                abs(current[int(k)] - p) <= PCT_TOL for k, p in over["set"].items()):
            began = {int(k): float(p) for k, p in over["from"].items()}
            if over.get("back"):                    # ohne Wirkung: in Schritten zurück
                down = {v: max(began[v], current[v] - MAX_DOWN_PCT) for v in current}
                down, _ = self._safe_plan(down, "Automatik", dry=True)
                if all(abs(down[v] - current[v]) < 0.5 for v in current):
                    st.pop("over")
                    return None
                return self._over_move(unit, st, now, current, down, f"{head}. Mehr Öffnung hat nichts gebracht, zurück.")
            if over.pop("air", None):               # gelüftet: neuer Vergleichswert, neue Wartezeit
                over.update({"ist0": round(ist, 2), "t": now.isoformat(), "t0": now.isoformat(), "trend0": 0.0})
            if dev > warm:
                st.pop("over")                      # warm genug: ab hier regelt wieder die normale Automatik
                return None
            if pause:
                return f"{head}. Versuch über die Kennlinie hinaus läuft, wartet auf den Heizbetrieb."
            since = now - (dt_util.parse_datetime(over["t"]) or now)
            # 0.7.2: was der Raum vor dem Versuch schon an Anstieg hatte, ist nicht die Wirkung des Versuchs
            began_t = dt_util.parse_datetime(over.get("t0") or over["t"]) or now
            drift = float(over.get("trend0") or 0.0) * max(0.0, (now - began_t).total_seconds() / 3600.0)
            if (ist - float(over["ist0"]) - drift >= OVER_RISE_K - 1e-6 and not sun
                    and since >= timedelta(minutes=OVER_PROOF_MIN) - timedelta(seconds=30)):
                for v, p in current.items():
                    if p > curves[v].p1 + 0.5:
                        self.data["vcurve"].setdefault(str(v), {})["p1_min"] = {"p": p, "t": now.isoformat()}
                was, rose = " · ".join(f"V{v} {p:.0f} %" for v, p in began.items()), ist - float(over["ist0"])
                st.pop("over")
                st.pop("full_t", None)
                st["u"] = None
                self._fit_models()
                text = (f"mehr Öffnung hilft, der Raum ist um {_de(rose)} K gestiegen. Bei {was} war noch nicht voll "
                        f"offen: „voll ab“ jetzt {' · '.join(f'V{v} {self.vcurve(v).p1:.0f} %' for v in current)}")
                self.log("Kennlinie", unit, text[0].upper() + text[1:] + ".")
                return f"{head}: {text}."
            top = all(p >= 99.5 for p in current.values())
            if since >= timedelta(hours=OVER_JUDGE_H) and not sun:
                if dev >= -tol:                     # hält, ohne klar gestiegen zu sein: Stellung bleibt, nichts gelernt
                    st.pop("over")
                    return None
                if top:
                    st["over_block"] = (now + timedelta(hours=OVER_BLOCK_H)).isoformat()
                    st.pop("full_t", None)
                    over["back"] = True
                    self.log("Kennlinie", unit, f"Ganz geöffnet und der Raum ist trotzdem nicht wärmer geworden "
                                                f"({_de(ist)} °C). Die Kennlinie stimmt, mehr geht nur über die Heizkurve.")
                    down = {v: max(began[v], current[v] - MAX_DOWN_PCT) for v in current}
                    return self._over_move(unit, st, now, current, down,
                                           f"{head}. Mehr Öffnung hat nichts gebracht, zurück.")
            if dev >= -tol or top or since < timedelta(minutes=OVER_STEP_MIN) - timedelta(seconds=30):
                delta = round(ist - float(over["ist0"]), 1) + 0.0
                return (f"{head}. Weiter geöffnet als laut Kennlinie nötig, die App beobachtet, ob der Raum darauf "
                        f"reagiert (bisher {f'{delta:+.1f}'.replace('.', ',')} K).")
        else:
            st.pop("over", None)                    # von Hand oder anders gestellt: der Versuch ist vorbei
            block = dt_util.parse_datetime(st.get("over_block") or "")
            if dev >= -tol or not all(curves[v].u(p) >= 0.999 for v, p in current.items()):
                st.pop("full_t", None)
                return None
            if pause or all(p >= 99.5 for p in current.values()) or (block is not None and now < block):
                return None
            first = dt_util.parse_datetime(st.get("full_t") or "")
            if first is None:
                st["full_t"] = now.isoformat()
                return None
            if now - first < timedelta(minutes=OVER_AFTER_MIN) - timedelta(seconds=30):
                return None
            # 0.7.2: erst, wenn der letzte Schritt ganz im Raum angekommen ist und der Raum nicht mehr steigt. Sonst
            # hält der Versuch den verspäteten Anstieg für seine eigene Wirkung und schiebt "voll offen" nach oben.
            settle = self._over_settle_min(unit)
            if mins_since is not None and mins_since < settle - 1:
                return None
            if trend is not None and trend >= OVER_FLAT_K:
                return None
            # nach dem Lüften erholt sich der Raum von selbst: auch das wäre nicht die Wirkung des Versuchs
            aired = [dt_util.parse_datetime((self.data.get("air_end") or {}).get(r) or "") for r in self.unit_rooms(unit)]
            if any(x is not None and now - x < timedelta(minutes=settle) for x in aired):
                return None
            st.pop("full_t", None)                  # ein späterer Versuch wartet wieder von vorn
            st["over"] = {"from": {str(v): p for v, p in current.items()}, "ist0": round(ist, 2),
                          "t0": now.isoformat(), "trend0": round(max(0.0, trend or 0.0), 3)}
        up = {v: min(100.0, p + OVER_STEP_PCT) for v, p in current.items()}
        return self._over_move(unit, st, now, current, up,
                               f"{head}. Zu kalt, obwohl die Ventile laut Kennlinie voll offen sind.")

    def _auto_unit(self, unit: str, now: datetime) -> None:
        st = self.data["auto"][unit]
        chk = dt_util.parse_datetime(st.get("chk") or "")
        if chk is not None and now - chk < timedelta(minutes=AUTO_CHECK_MIN) - timedelta(seconds=30):
            return
        st["chk"] = now.isoformat()
        valves = self.unit_valves(unit)
        rooms = self.unit_rooms(unit)
        outside = False
        cold_danger = False             # nur die kalte Seite ist gefährlich (Estrich kühlt aus) → nur sie weckt den Wächter
        maxed = False                   # 0.6.11: Ventile schon voll offen → mehr geht nicht, der Wächter schweigt

        def wait(why: str, legit: bool = False) -> None:
            """Nothing is sent. legit: nothing to do or nothing possible; otherwise the watchdog counts the time."""
            st["why"] = why
            if legit or not cold_danger or maxed:
                st.pop("stuck", None)
                return
            first = dt_util.parse_datetime(st.get("stuck") or "")
            if first is None:
                st["stuck"] = now.isoformat()
            elif now - first >= timedelta(hours=STUCK_HOURS):
                st["stuck"] = now.isoformat()
                st["force"] = True
                self.log("Auffällig", unit, f"Automatik seit {STUCK_HOURS} h ohne Schritt, obwohl der Raum außerhalb "
                                            f"der Toleranz liegt. Der nächste Schritt wird erzwungen. Zuletzt: {why}")

        if not self.unit_knx(unit) or not valves:
            return wait("Nicht alle Ventile haben einen Stellantrieb.", True)
        solls = {r: self.data["soll"].get(r) for r in rooms}
        if any(x is None for x in solls.values()):
            return wait("Keine Wunschtemperatur.", True)
        if any(str(v) in self.data["boot"] for v in valves):
            return wait("Startwert wird gesendet.", True)
        if any(str(v) in self.data["learn"] for v in valves):
            return wait("Lernlauf läuft.", True)
        probe = self.data["probe"].get(unit)
        if probe:
            began = dt_util.parse_datetime(probe.get("t0") or probe.get("t") or "")
            probe.setdefault("t0", (began or now).isoformat())
            began = dt_util.parse_datetime(probe["t0"]) or now
            if now - began < timedelta(hours=PROBE_MAX_H):
                return wait("Tastschritt läuft: die App lernt die Kennlinie.", True)
            self._probe_end(unit, f"läuft seit über {PROBE_MAX_H} h")
        hold = dt_util.parse_datetime(st.get("hold") or "")
        if hold is not None and now < hold:
            st.pop("over", None)
            st.pop("full_t", None)
            return wait(f"Von Hand gestellt, Automatik pausiert bis {dt_util.as_local(hold).strftime('%H:%M')}.", True)
        current: dict[int, float] = {}
        for v in valves:
            cur = self.pct(v)
            if cur is None:
                if self._stalled(st, f"none{v}", now, MISMATCH_MIN):
                    self._nag(unit, st, f"none{v}", now, f"V{v}: der Stellantrieb meldet seit über {MISMATCH_MIN} min "
                                                         f"keinen Wert. Die Automatik kann diesen Raum nicht stellen.")
                return wait(f"V{v}: Stellantrieb meldet keinen Wert. Keine Entscheidung, der Aktor bleibt, wo er ist.", True)
            self._unstall(st, f"none{v}")
            want = self.data["knx_set"].get(str(v))
            if want is not None and abs(cur - want) > PCT_TOL:
                if not self._stalled(st, f"mis{v}", now, MISMATCH_MIN):
                    return wait(f"V{v}: {want:.0f} % gesendet, der Aktor meldet {cur:.0f} %. Wartet auf die Bestätigung.",
                                True)
                # der Aktor bleibt dabei: mit dem gemeldeten Wert weiterrechnen statt ewig zu warten
                self.data["knx_set"][str(v)] = cur
                self._nag(unit, st, f"mis{v}", now, f"V{v}: {want:.0f} % gesendet, der Aktor meldet seit über "
                                                    f"{MISMATCH_MIN} min {cur:.0f} %. Die Automatik rechnet mit "
                                                    f"{cur:.0f} % weiter. Status-Gruppenadresse und Aktor prüfen.")
            self._unstall(st, f"mis{v}")
            current[v] = cur
        curves = {v: self.vcurve(v) for v in valves}
        mins = {v: self.min_pct(v) for v in valves}
        weights = {v: self.weight(v) for v in valves}
        if len(rooms) > 1 and self.data.get("preset_060"):
            st["trim"] = {}             # 0.6.6: ein Fühler führt, die Verteilung in der Zone bleibt wie im Abgleich
        shares = {v: self.share(v) for v in valves}

        def plan(u: float) -> dict[int, float]:
            return plan_pcts(u, curves, mins, current, shares, weights)

        def eff(u: float) -> float:
            pcts = plan(u)
            return unit_u([(weights[v], curves[v].u(pcts[v])) for v in valves]) or 0.0

        # Wirkung, die zu den Ventilen passt: nach einer neuen Kennlinie, einem Neustart oder einer Begrenzung
        # steht sonst eine Zahl im Speicher, zu der die Ventile gar nicht stehen
        u_now = st.get("u")
        if u_now is None or any(abs(plan(u_now)[v] - current[v]) >= MIN_STEP_PCT for v in valves):
            u_now = self._u_for(current, curves, mins, shares, weights)
            st["u"] = u_now
        u_floor = self._u_for(plan(0.0), curves, mins, shares, weights)     # darunter bewegt sich kein Ventil mehr
        maxed = u_now >= 0.99 or all(curves[v].u(current[v]) >= 0.999 for v in valves)
        if st.get("base") is None:
            st.update({"base": round(u_now, 3), "base_t": now.isoformat(), "acc": [0.0, 0]})
        base = float(st["base"])
        if any(self.paused(r) or self.airing(r) for r in rooms):
            # Lüften ohne offenen Kontakt: nicht stundenlang gedrosselt stehen bleiben, wenn es schon zu kalt ist
            raw_room = next((r for r in rooms if self.ist(r) is not None), None)
            raw = None if raw_room is None else self.ist(raw_room)
            steady = self._steady_u(st, now)
            back = base if steady is None else steady
            hold_u = None if raw_room is None else self._hold_u(unit, float(solls[raw_room]), plan, now)
            if hold_u is not None:
                back = max(u_floor, hold_u)
            if (not any(self.paused(r) for r in rooms) and not any(self.window_open(r) for r in rooms)
                    and raw is not None and raw < float(solls[raw_room]) and u_now < back - 0.01):
                pcts = plan(back)
                if any(abs(pcts[v] - current[v]) >= 0.5 for v in valves):
                    for v in valves:
                        if abs(pcts[v] - current[v]) >= 0.5:
                            self._send_pct(v, pcts[v])
                            self.data["changed"][str(v)] = now.isoformat()
                            self.data["step"][str(v)] = {"d": round(pcts[v] - current[v]), "t": now.isoformat()}
                    self.log("Automatik", unit,
                             f"Lüften erkannt, kein Fenster offen, Raum {_de(raw)} °C unter Soll: zurück auf "
                             f"{' · '.join(f'V{v} {pcts[v]:.0f} %' for v in valves)} (Wirkung {u_now * 100:.0f} → "
                             f"{back * 100:.0f} %), damit der Raum nicht auskühlt.",
                             before=" ".join(f"{current[v]:.0f}" for v in valves),
                             after=" ".join(f"{pcts[v]:.0f}" for v in valves))
                st.update({"u": round(back, 3), "last": now.isoformat(), "last_dir": 1})
            self._unstall(st, "ist")
            st.pop("full_t", None)
            if st.get("over"):
                st["over"]["air"] = True        # danach neu messen: der Vergleichswert gilt nicht mehr
            return wait("Raum pausiert oder Lüften erkannt.", True)
        # Pause der Heizung (Warmwasser, Abtauen): die Raumtemperatur gilt weiter. Ein zu kalter Raum darf schon
        # öffnen, dann kommt die Wärme sofort an, wenn die Heizung wieder läuft. Alles andere wartet (0.6.7).
        pause = False
        if not self._last_heating:
            if not self._stalled(st, "heat", now, NO_HEAT_HOURS * 60):
                pause = True
            else:
                self._nag(unit, st, "heat", now, f"Seit über {NO_HEAT_HOURS} h kein Heizbetrieb gemeldet. Die "
                                                 f"Automatik stellt trotzdem weiter.")
        else:
            self._unstall(st, "heat")
        since = now - timedelta(minutes=30)
        lead = self._lead(unit, since)
        if lead is None:
            if self._stalled(st, "ist", now, 60):
                self._nag(unit, st, "ist", now, "Seit über 60 min kein Wert vom Raumfühler. Die Automatik kann diesen "
                                                "Raum nicht regeln, die Ventile bleiben stehen.")
            return wait("Zu wenig Messwerte vom Raumfühler.", True)
        self._unstall(st, "ist")
        lead_room, ist = lead
        soll = float(solls[lead_room])
        tol = float(self.settings["tolerance"])
        dev = ist - soll
        if pause and dev >= -tol:
            return wait("Kein Heizbetrieb (Abtauung, Warmwasser): keine Entscheidung.", True)
        # asymmetrisch: unter Soll eng (früh gegensteuern, bevor der Boden auskühlt), über Soll weit (Überschwingen
        # durch Sonne hinnehmen, Boden geladen lassen). Auskühlen ist schlimmer als Überwärmen.
        warm = tol + WARM_EXTRA_K
        outside = dev > warm or dev < -tol
        cold_danger = dev < -tol
        force = bool(st.pop("force", False))
        if self.settings.get("leitraum") == unit:
            st["base"] = 1.0
        else:
            self._adapt_base(unit, st, now)
        base = float(st["base"])
        lim = self.limits(unit)
        acc = st.setdefault("acc", [0.0, 0])
        if len(acc) < 3:
            acc.append(0)
        # Grundstellung lernt nur aus Heizbetrieb und nicht aus einem Hoch, in dem Sonne oder Gäste den Raum heizen.
        # Liegt ein Raum länger als BASE_SKIP_HOT_H über Soll, ist es kein Hoch mehr: dann ist die Grundstellung zu hoch.
        ep0 = st.get("ep")
        ep_t = dt_util.parse_datetime((ep0 or {}).get("t") or "")
        hot = (ep0 is not None or dev > tol) and (ep_t is None or now - ep_t < timedelta(hours=BASE_SKIP_HOT_H))
        if self._last_heating and not hot:
            acc[0] += u_now
            acc[1] += 1
            if lim["corr"] > 0 and abs(u_now - base) >= 0.95 * lim["corr"]:
                acc[2] += 1             # Korrektur hängt am Anschlag: Grundstellung darf früher nachziehen
        # in der Pause kein Raummodell: der Vorlauf (Warmwasser 47 °C, Abtauen kalt) sagt nichts über die Heizung
        model = None if pause else Model.from_dict(self.data["models"].get(unit))
        vl, out = self.vl(), self.outdoor()
        pv = (self._num(self.settings.get("pv_entity") or None) or 0.0) / 1000.0
        trend = self._room_trend(lead_room)
        where = f" (Fühler {ROOM_BY_SLUG[lead_room]['name']})" if unit in ZONES else ""
        now_txt = " · ".join(f"V{v} {current[v]:.0f} %" for v in valves)
        last = dt_util.parse_datetime(st.get("last") or "")
        mins_since = None if last is None else int((now - last).total_seconds() // 60)
        # Stellung merken, mit der der Raum wirklich gehalten wurde: seit STEADY_HOLD_MIN nichts gestellt, am Soll,
        # ruhig. Nur dorthin springt die Automatik zurück. Ein Wert im Vorbeigehen zählt nicht (sonst pendelt es).
        if (abs(dev) <= tol and (trend is None or abs(trend) < STEADY_TREND_K) and st.get("ep") is None
                and not pause and mins_since is not None and mins_since >= STEADY_HOLD_MIN):
            # nicht während eines Hochs: da halten Sonne oder Gäste den Raum, nicht die Ventile
            st["steady"] = [round(u_now, 3), now.isoformat()]
            self._record_hold(unit, st, out, u_now, now_txt, now)
        steady = self._steady_u(st, now)
        ep = st.get("ep")
        if dev > tol:
            if ep is None:
                # Fremdwärme (Sonne, Gäste) oder selbst gemacht? Kurz nach einem Öffnungsschritt ist es die Heizung.
                own = st.get("last_dir") == 1 and mins_since is not None and mins_since < CATCH_OWN_MIN
                ep = st["ep"] = {"peak": round(dev, 2), "t": now.isoformat(), "ext": not own}
            else:
                ep["peak"] = round(max(float(ep["peak"]), dev), 2)
        back = base if steady is None else steady
        # 0.7.2: gibt es die berechnete Haltestellung, ist sie "die Stellung, die den Raum hält". Die zuletzt ruhige
        # Stellung stammt oft aus dem Aufheizen (Ventile ganz offen, Raum zwei Stunden lang am Soll vorbei): dorthin
        # sprang der Abfang zurück (30.12. 02:50 Wohnzimmer 100 %, 31.12. ELW 90 %), und der Raum pendelte.
        hold_u = self._hold_u(unit, soll, plan, now)
        if hold_u is not None:
            back = max(u_floor, hold_u)
        proj = ist + (trend or 0.0) * OVERSHOOT_LOOK_H
        catch = None
        if u_now < back - 0.01:
            if dev < -tol and (steady is not None or hold_u is not None):
                catch = "zu kalt und gedrosselt"
            elif (ep is not None and ep.get("ext") and float(ep["peak"]) >= CATCH_PEAK_K
                    and dev <= CATCH_DEV_K + 1e-6):
                # 0.6.12: nicht mehr auf Vorhersage. Nach dem Lüften täuscht der Trend (23.12.: Bad +0,3 K → 30 auf 60 %)
                catch = f"nach dem Hoch (+{_de(float(ep['peak']))} K) fällt der Raum, in {OVERSHOOT_LOOK_H:.0f} h etwa {_de(proj)} °C"
        if ep is not None and dev <= CATCH_DEV_K + 1e-6:
            st.pop("ep", None)
        if not catch:
            over = self._over_open(unit, st, now, current, curves, ist, dev, tol, warm, pause, pv,
                                   f"Raum {_de(ist, 2)} °C{where}, Soll {_de(soll)} °C", trend, mins_since)
            if over:
                return wait(over, True)
        far = False
        # 0.7.2: das Raummodell entscheidet nur, wenn es einen klar daneben liegenden Raum auch Richtung Soll stellt.
        # In der Nachrechnung hielt es einen Raum zwei Tage 4 K zu warm fest ("Bleibt bei 46 %"), weil es nur in
        # engen Grenzen um die Grundstellung stellen darf. Dann entscheidet der Trend.
        use_model, m_u, m_pred, m_keep = False, u_now, soll, proj
        if not catch and model is not None and model.ok and vl is not None and out is not None:
            hour = int(now.timestamp() // 3600)
            by_t = {int(h["t"]): h for h in self._unit_rows(unit)[-(model.tau + 2):]}
            u_past = [((by_t.get(hour - k) or {}).get("u") or {}).get(unit, u_now) for k in range(model.tau, 0, -1)]
            m_u, m_pred, m_keep = choose(model, soll, ist, u_past, u_now, base, eff, vl, out, pv,
                                         lim["max_du"], lim["corr"], act_band=tol)
            use_model = not ((dev > warm and m_u >= u_now - 1e-9) or (dev < -tol and m_u <= u_now + 1e-9))
        if catch:
            # Abfang: nicht warten, bis der Raum unter Soll liegt, und nicht in kleinen Schritten zurück
            new_u, pred, keep = round(back, 3), soll, proj
            mode, gap, force = "Abfang", 0, True
            st.pop("ep", None)
            reason = (f"Raum {_de(ist, 2)} °C{where}, Soll {_de(soll)} °C: {catch}. Zurück auf die "
                      f"{'berechnete Haltestellung' if hold_u is not None else 'Stellung, die den Raum zuletzt gehalten hat'}")
        elif use_model and model is not None:
            new_u, pred, keep = m_u, m_pred, m_keep
            mode, gap = "Modell", max(30, model.tau * 30)
            reason = (f"Raum {_de(ist, 2)} °C{where}, Soll {_de(soll)} °C. Prognose in {model.tau + 3} h: "
                      f"{_de(keep, 2)} °C bei {now_txt}")
        else:
            towards = trend is not None and (soll - ist) * trend > 0 and abs(trend) >= TREND_TURN_K
            far = bool(self.data.get("preset_060")) and abs(dev) > FAST_DEV_K and not towards
            gain = FAST_STEP_FACTOR if far else 1.0
            # 0.7.0: hat sich die gelernte Raumantwort an neuen Schritten bewährt, bestimmt sie die Schrittgröße
            learned = None
            try:
                learned = self._lk_gain(unit, plan, u_now)
            except Exception:  # noqa: BLE001 - dann gilt die feste Schrittweite
                _LOGGER.exception("Lernkern (Schrittgröße)")
            if learned is not None:
                gain *= learned[0]
            # deutlich daneben: auch weiter von der Grundstellung weg, sonst bleibt ein kalter Raum halb offen hängen.
            # Zu kalt gibt es keine Grenze nach oben: Unterschwingen ist schlimmer als Überschwingen.
            corr = 1.0 if dev < -tol else (min(1.0, lim["corr"] * 2) if far else lim["corr"])
            new_u, e = fallback(soll, ist, trend, u_now, base, lim["max_du"] * gain, corr, gain,
                                act_band=FALLBACK_MIN_K if far else tol, look_h=OVERSHOOT_LOOK_H)
            pred = keep = soll + e
            mode, gap = ("Gelernt" if learned else "Trend"), TREND_OTHER_DIR_MIN
            reason = (f"Raum {_de(ist, 2)} °C{where}, Soll {_de(soll)} °C, Trend "
                      f"{'–' if trend is None else f'{trend:+.2f}'.replace('.', ',')} K/h "
                      f"({learned[1] if learned else 'Raumantwort wird noch gelernt'})")
        if force and not catch and abs(new_u - u_now) < 1e-9 and abs(dev) > tol:
            # Wächter: der Regler will nichts ändern, der Raum liegt aber seit Stunden daneben
            new_u = min(1.0, max(0.0, u_now + (lim["max_du"] if dev < 0 else -lim["max_du"])))
        ep_now = st.get("ep")
        ep_age = dt_util.parse_datetime((ep_now or {}).get("t") or "")
        transient_high = (ep_now is not None and ep_now.get("ext") and ep_age is not None
                          and now - ep_age < timedelta(hours=SHALLOW_MAX_H))
        if new_u < base and not catch and transient_high and dev <= warm + SHALLOW_DEV_K:
            # frisches Sonnen-/Fremdwärme-Hoch: flach drosseln, Boden geladen lassen (sonst sackt der Raum abends ab).
            # Dauerwärme (Hoch älter als SHALLOW_MAX_H) oder stark fremdbeheizt: voll drosseln bis zum Minimum.
            new_u = max(new_u, base - SHALLOW_THROTTLE_K)
        # 0.7.2: Drosseln nach dem Tagestief. Gedrosselt wird nur, was auch am kühlsten Punkt der letzten 24 h zu warm
        # war (plus der Teil eines Hochs über WARM_FREE_K). Was darunter schon zu ist, öffnet wieder: so lädt der Boden
        # nach, bevor der Raum unter Soll fällt. Der Abfang und alles unter Soll bleiben, wie sie sind.
        low_lim, refill, back_down, wf = u_floor, False, False, None
        if not pause and not catch:
            try:
                wf = self._warm_floor(unit, lead_room, dev, back, plan, now, soll)
            except Exception:  # noqa: BLE001 - dann gilt die Regelung wie bisher
                _LOGGER.exception("Drosselgrenze nach dem Tagestief")
        if wf is None:
            st.pop("wf", None)
        else:
            st["wf"] = {k: wf[k] for k in ("low", "allow", "u", "mean", "o", "hold", "n", "src", "run", "ret", "sure")}
            low_lim = max(u_floor, wf["u"])
            points = abs(wf["allow"]) * 100
            low_k = "" if wf["low"] is None else f"{round(wf['low'], 1) + 0.0:+.1f}".replace(".", ",")   # nie "-0,0"
            low_txt = "" if wf["low"] is None else (
                f"am kühlsten Punkt der letzten {WARM_LOW_H} h lag der Raum {low_k} K zum Soll")
            if wf["hold"] is not None:
                # Ziel in beide Richtungen: die berechnete Haltestellung, korrigiert um das, was die letzten 24 h sagen
                pct = lambda x: f"{max(0.0, min(1.0, x)) * 100:.0f} %"  # noqa: E731
                src_txt = "nach Vorlauf und Außentemperatur" if wf["src"] == "Wetter" else f"aus {wf['n']} Tagen"
                basis = f"berechnete Haltestellung {pct(wf['hold'])} ({src_txt})"
                if wf["run"] is not None:
                    basis += f", die letzten {WARM_LOW_H} h verlangen {pct(wf['run'])} (Tief {low_k} K zum Soll)"
                if dev > WARM_FREE_K:
                    basis += f", der Raum liegt {_de(dev)} K über Soll"
                ret_lim = max(u_floor, wf["u_ret"])
                # verglichen wird die Öffnung (in ihr ist die Haltestellung gerechnet), nicht die Wirkung: stehen die
                # Ventile anders verteilt als der Stellplan, passt die Wirkung nicht zur Öffnung
                cur_o = self._lk_opening(unit, current, cap=True)
                over = (cur_o is not None and wf["sure"] and cur_o > wf["ret"] + HALT_RETURN_O
                        and u_now > ret_lim + 1e-6)
                under = cur_o is not None and cur_o < wf["o"] - HALT_REFILL_O
                if (over and dev >= -HALT_RETURN_DEV_K and new_u <= u_now + 1e-9
                        and (trend is None or trend > -HALT_RETURN_TREND)):
                    # nach Aufheizen oder Lüften: der Raum ist wieder am Soll, die Ventile stehen noch darüber. Zurück,
                    # bevor der Raum davonläuft (29./30.12.: ELW 80 bis 90 %, 16 Stunden später 1 K zu warm, dann
                    # bis 17 % gedrosselt und in der Nacht darauf wieder zu kalt).
                    new_u, back_down, mode = round(ret_lim, 3), True, "Haltestellung"
                    pred = keep = soll
                    reason = (f"Raum {_de(ist, 2)} °C{where}, Soll {_de(soll)} °C: der Raum "
                              f"{'ist am Soll' if dev < 0.15 else 'liegt über Soll'}, die Ventile stehen höher als "
                              f"nötig. Zurück auf {pct(wf['ret'])} Öffnung: {basis}")
                elif under and dev >= -tol and new_u <= u_now + 1e-9:
                    new_u, refill, mode = round(low_lim, 3), True, "Haltestellung"
                    pred = keep = soll
                    reason = (f"Raum {_de(ist, 2)} °C{where}, Soll {_de(soll)} °C: die Ventile stehen tiefer als nötig. "
                              f"Wieder auf {pct(wf['o'])} Öffnung, der Boden lädt wieder: {basis}")
                elif new_u < u_now and new_u < low_lim and wf["u"] > u_floor + 1e-6:
                    reason = f"{reason}. Nicht tiefer als {pct(wf['o'])} Öffnung: {basis}"
            else:
                shift = (f"{points:.0f} Punkte darunter" if wf["allow"] >= 0.005
                         else f"{points:.0f} Punkte darüber" if wf["allow"] <= -0.005 else "genau dort")
                day_txt = (f"{low_txt}, bei im Mittel {wf['mean'] * 100:.0f} % Öffnung. Die Ventile bleiben mindestens "
                           f"{shift}")
                if new_u < u_now and new_u < low_lim and wf["u"] > u_floor + 1e-6:
                    reason = f"{reason}. Tagesgang: {day_txt}"    # nur wenn diese Grenze bremst, nicht der Mindest-Stellwert
                elif u_now < low_lim - WARM_REFILL_U and dev >= -tol and new_u <= u_now + 1e-9:
                    new_u, refill, mode = round(low_lim, 3), True, "Tagesgang"
                    pred = keep = soll
                    reason = (f"Raum {_de(ist, 2)} °C{where}, Soll {_de(soll)} °C: {day_txt}. Die Ventile stehen "
                              f"tiefer, der Boden lädt wieder")
        if new_u < u_now and not refill:
            # nicht unter den Anschlag rechnen (der Rückweg würde nur länger), aber dadurch nie nach oben stellen
            new_u = max(new_u, min(low_lim, u_now))
        outside = outside or keep < soll - tol or keep > soll + warm
        cold_danger = cold_danger or keep < soll - tol
        st.update({"mode": mode, "ist": round(ist, 2), "pred": round(pred, 2), "keep": round(keep, 2),
                   "pct": round(mean(current.values()), 1)})
        pcts = plan(new_u)
        if not force:
            # kleine Änderungen nicht fahren: schont die Antriebe (ein Ventil am Mindest-/Maximalwert darf dorthin)
            for v in valves:
                if abs(pcts[v] - current[v]) < MIN_STEP_PCT and not (pcts[v] <= mins[v] + 0.1 or pcts[v] >= 99.9):
                    pcts[v] = current[v]
        # 0.7.2: stehen die Ventile unter der berechneten Haltestellung, darf ein zu kleiner Schritt ebenfalls nicht
        # verfallen. Sonst bleibt der Raum auf Dauer ein Zehntel unter Soll stehen, weil die fehlenden zwei Punkte nie
        # gefahren werden (lieber einen Punkt zu weit auf).
        up_hold = refill and wf is not None and wf["hold"] is not None
        if (all(abs(pcts[v] - current[v]) < 0.5 for v in valves) and (outside or force or up_hold) and not catch
                and abs(new_u - u_now) > 1e-9):
            # außerhalb der Toleranz darf ein zu kleiner Schritt nicht verfallen: bis zum kleinsten Schritt weitergehen,
            # den ein Antrieb wirklich fährt. Sonst rechnet die Automatik jedes Mal dasselbe und bleibt stehen.
            need_dir = 1 if (up_hold or new_u > u_now) else -1
            if (soll - ist) * need_dir < 0 and (soll - keep) * need_dir < 0:
                need_dir = 0            # nie vom Soll weg: weder der Raum noch die Prognose verlangen diese Richtung
            end = 1.0 if need_dir > 0 else low_lim
            if up_hold:
                end = min(1.0, new_u + HALT_STEP_OVER_U)
            u_try = new_u
            while need_dir and (end - u_try) * need_dir > 1e-6:
                u_try = round(min(1.0, max(low_lim, u_try + 0.02 * need_dir)), 3)
                trial = plan(u_try)
                if any(abs(trial[v] - current[v]) >= MIN_STEP_PCT for v in valves):
                    new_u, pcts = u_try, trial
                    break
            else:
                trial = plan(end)       # bis zum Ende nichts Größeres: dann eben den kleinen Rest fahren
                if need_dir and not up_hold and any(abs(trial[v] - current[v]) >= 0.5 for v in valves):
                    new_u, pcts = end, trial
        if all(abs(pcts[v] - current[v]) < 0.5 for v in valves):
            if catch:
                st["u"] = round(new_u, 3)
            if keep > soll + tol and all(current[v] <= mins[v] + 0.5 for v in valves):
                return wait(f"{reason}. Am Mindest-Stellwert: mit diesen Ventilen geht nicht weniger. "
                            f"Mindest-Stellwert oder Heizkurve prüfen.", True)
            tried = (dt_util.parse_datetime(st.get("over_block") or "") or now) > now
            tried = tried or all(current[v] >= 99.5 for v in valves)
            more = ("mehr geht nur über die Heizkurve" if tried
                    else f"bleibt es zu kalt, wenn der letzte Schritt ganz im Raum angekommen ist "
                         f"({self._over_settle_min(unit) // 60} h), wird trotzdem weiter geöffnet")
            if keep < soll - tol and all(curves[v].u(current[v]) >= 0.999 for v in valves):
                return wait(f"{reason}. Ventile laut Kennlinie voll offen: {more}.", True)
            if dev > tol and all(current[v] <= mins[v] + 0.5 for v in valves):
                return wait(f"{reason}. Am Mindest-Stellwert, der Raum ist über Soll.", True)
            if dev < -tol and all(curves[v].u(current[v]) >= 0.999 for v in valves):
                return wait(f"{reason}. Ventile laut Kennlinie voll offen, der Raum ist unter Soll: {more}.", True)
            return wait(f"{reason}. Bleibt bei {now_txt}.", not outside)
        direction = 1 if (new_u > u_now or (new_u == u_now and sum(pcts.values()) > sum(current.values()))) else -1
        if refill:
            direction = 1               # zur Haltestellung hinauf, auch wenn die Ventile anders verteilt standen
        cold_open = direction > 0 and dev < -tol
        # leichtes Überschwingen (bis +warm) nicht wegdrosseln: der Boden soll geladen bleiben. 0.6.11: auch keine
        # Vorhersage drosselt im warmen Band (18./19.12.: Trend +0,15 K/h bei +0,1 K → Zone zu, abends 21,6 °C).
        # Gedrosselt wird erst, wenn der Raum wirklich über +warm liegt.
        if direction < 0 and not force and not back_down and dev <= warm:
            return wait(f"{reason}. Im warmen Halteband bis +{_de(warm)} K: nicht drosseln, der Boden bleibt geladen.",
                        True)
        if pause and direction < 0:
            return wait("Kein Heizbetrieb (Abtauung, Warmwasser): geschlossen wird erst wieder im Heizbetrieb.", True)
        if pause:
            reason = f"{reason}. Heizung macht gerade Warmwasser oder taut ab: der zu kalte Raum öffnet schon"
        if force:
            pass                        # Abfang oder Wächter: keine Wartezeit
        elif refill or back_down:
            if mins_since is not None and mins_since < WARM_REFILL_GAP_MIN:
                return wait(f"{reason}. Wartet: letzte Änderung vor {mins_since} min, der nächste Schritt frühestens "
                            f"nach {WARM_REFILL_GAP_MIN} min.", True)
        elif mode == "Modell":
            if cold_open:
                gap = min(gap, COLD_STEP_MIN)
            if direction < 0 and st.get("last_dir") == -1:
                gap = max(gap, THROTTLE_GAP_MIN)
            if mins_since is not None and mins_since < gap:
                return wait(f"{reason}. Wartet: letzte Änderung vor {mins_since} min, Abstand mindestens {gap} min.")
        else:
            same = st.get("last_dir") == direction
            need = TREND_SAME_DIR_MIN if same else TREND_OTHER_DIR_MIN
            if same and far and (soll - ist) * direction > 0:
                need = FAST_STEP_MIN        # deutlich daneben und nicht auf dem Weg: nicht drei Stunden warten
                if direction < 0:
                    need = max(need, THROTTLE_GAP_MIN)
            if direction < 0:
                need = max(need, self._lk_gap(unit, 0))     # 0.7.0: gelernte Antwortzeit, nur beim Drosseln
            if cold_open:
                need = min(need, COLD_STEP_MIN)     # zu kalt: Öffnen wird nicht ausgebremst
            if mins_since is not None and mins_since < need:
                return wait(f"{reason}. Wartet: letzte Änderung vor {mins_since} min, "
                            f"{'noch ein Schritt in dieselbe Richtung' if same else 'ein Schritt zurück'} "
                            f"frühestens nach {need} min (die letzte Änderung wirkt noch nicht im Raum).")
            if (ist - soll) * direction > FALLBACK_MIN_K:
                return wait(f"{reason}. Kein Schritt gegen die Abweichung: der Raum ist "
                            f"{'über' if ist > soll else 'unter'} Soll.", True)
            if same and trend is not None and (soll - ist) * trend > 0 and abs(trend) >= TREND_TURN_K:
                return wait(f"{reason}. Der Raum bewegt sich schon Richtung Soll: kein weiterer Schritt.", True)
        want: dict[int, float] = {}
        capped = []
        for v in valves:
            p = pcts[v]
            if p < current[v] - MAX_DOWN_PCT:
                p = current[v] - MAX_DOWN_PCT       # 0.6.11: nie mehr als MAX_DOWN_PCT auf einmal zu
                capped.append(v)
            want[v] = p
        # 0.6.13: alle Ventile des Schritts zusammen gegen die Durchflussgrenze prüfen, nicht jedes für sich
        sent, blocked = self._safe_plan(want, "Automatik")
        limited = [f"V{v}: {why}" for v, why in blocked.items()]
        if all(abs(sent[v] - current[v]) < 0.5 for v in valves):
            return wait(f"{reason}. Sicherheitsgrenze: {'; '.join(limited)}.", True)
        self._day_entry(unit)["steps"] += 1
        for v, p in sent.items():
            if abs(p - current[v]) >= 0.5:
                self._send_pct(v, p)
                self.data["changed"][str(v)] = now.isoformat()
                self.data["step"][str(v)] = {"d": round(p - current[v]), "t": now.isoformat()}
        u_sent = new_u if not (limited or capped) else self._u_for(sent, curves, mins, shares, weights)
        st.update({"u": round(u_sent, 3), "last": now.isoformat(), "last_dir": direction})
        st.pop("stuck", None)
        to = f", damit erwartet {_de(pred, 2)} °C" if mode == "Modell" else ""
        new_txt = " · ".join(f"V{v} {sent[v]:.0f} %" for v in valves)
        corr_now = u_sent - base
        cap_txt = (f". Höchstens {MAX_DOWN_PCT:.0f} %-Punkte je Schritt zu: " + ", ".join(f"V{v}" for v in capped)
                   if capped else "")
        text = (f"{reason}{to}. Stellwert {now_txt} → {new_txt} (Wirkung {u_now * 100:.0f} → {u_sent * 100:.0f} %, "
                f"Grundstellung {base * 100:.0f} %, Korrektur {corr_now * 100:+.0f} %)"
                f"{'. Begrenzt: ' + '; '.join(limited) if limited else ''}"
                f"{cap_txt}.")
        st["why"] = text
        self.log("Automatik", unit, f"{mode}: {text}",
                 before=" ".join(f"{current[v]:.0f}" for v in valves), after=" ".join(f"{sent[v]:.0f}" for v in valves))

    def _dev_low(self, room: str, now: datetime) -> float | None:
        """Lowest hourly mean of (room − Soll) in the last WARM_LOW_H hours, the running hour included."""
        hour = int(now.timestamp() // 3600)
        vals = []
        for h in self.data["hist"][-(WARM_LOW_H + 6):]:
            if int(h["t"]) < hour - WARM_LOW_H:
                continue
            t, s = (h.get("T") or {}).get(room), (h.get("S") or {}).get(room)
            if t is not None and s is not None:
                vals.append(float(t) - float(s))
        cur = self.data.get("hist_cur") or {}
        t, s = (cur.get("T") or {}).get(room), (cur.get("S") or {}).get(room)
        if t and s and t[1] >= 3 and s[1]:
            vals.append(t[0] / t[1] - s[0] / s[1])
        return min(vals) if len(vals) >= WARM_LOW_MIN_H else None

    def _open_mean(self, unit: str, now: datetime) -> float | None:
        """Mean opening 0..1 of the room's valves over the last WARM_LOW_H hours (weighted by design flow)."""
        valves = self.unit_valves(unit)
        hour = int(now.timestamp() // 3600)
        vals = []
        for h in self.data["hist"][-(WARM_LOW_H + 6):]:
            if int(h["t"]) < hour - WARM_LOW_H:
                continue
            pcts = {v: (h.get("p") or {}).get(str(v)) for v in valves}
            if all(x is not None for x in pcts.values()):
                vals.append(self._lk_opening(unit, pcts, cap=True))
        cur = self._lk_opening(unit, cap=True)
        if cur is not None:
            vals.append(cur)
        vals = [x for x in vals if x is not None]
        return sum(vals) / len(vals) if len(vals) >= WARM_LOW_MIN_H else None

    def _u_at(self, unit: str, plan: Any, want: float, up: bool = True) -> float | None:
        """Smallest effect at which the valves of the room reach this opening (counted up to "fully open").

        up: rounded upward, so the plan never lies just below what was asked for. The rule without a holding
        position keeps its plain rounding: it was checked that way."""
        top = self._lk_opening(unit, plan(1.0), cap=True)
        if top is None:
            return None
        lo, hi = 0.0, 1.0
        if want >= top:
            lo = 1.0
        for _ in range(16):
            mid = (lo + hi) / 2.0
            o = self._lk_opening(unit, plan(mid), cap=True)
            if o is None:
                return None
            if o < want:
                lo = mid
            else:
                hi = mid
        if not up:
            return round(hi, 3)
        return min(1.0, math.ceil(hi * 1000 - 1e-6) / 1000)     # aufrunden: abgerundet läge der Plan knapp darunter

    def _hold_u(self, unit: str, soll: float | None, plan: Any, now: datetime) -> float | None:
        """Effect at which the valves stand at the calculated holding position. None while it is not known."""
        try:
            hold = self._lk_halt(unit, soll, now)["o"]
            return None if hold is None else self._u_at(unit, plan, hold)
        except Exception:  # noqa: BLE001 - ein Lerner darf die Automatik nie anhalten
            _LOGGER.exception("Haltestellung")
            return None

    def _warm_floor(self, unit: str, room: str, dev: float, back: float, plan: Any,
                    now: datetime, soll: float | None = None) -> dict[str, Any] | None:
        """The opening this room is held at right now, as the lowest effect the valves may have (0.7.2).

        With a holding position (learn.halt_*, from the last days): that position, corrected by what the last
        24 hours say (learn.halt_want). It is the target in both directions: valves below it open again, valves
        above it return once the room is at Soll.

        Without one (the first days): the valves hold their mean opening of the last day, shifted by how the room
        stood at its coolest point in that day. A high that was gone again at the coolest point is the daily swing
        (sun, cooking, people): throttling against it only arrives hours later, when the room needs the heat. What
        was still too warm at the coolest point is real surplus and is taken away; a room that dipped below Soll
        gets a little more. A boost after a cold phase does not count as "mean opening": then the position the room
        was last held at is the reference.

        Openings count only up to "fully open" of the curve: more adds no heat.
        Returns {"u": lowest effect, "o": opening wanted, "low": low of the last 24 h, "allow": opening below (+)
        or above (−) the reference, "mean": mean opening, "hold": holding position or None, "n", "src", "run",
        "ret"/"u_ret": opening and effect the valves return to from above, "sure": whether they may (the holding
        position is measured at the Soll of now)} or None while there are not enough hourly values.
        """
        proven = self._lk_resp_gain(unit)
        o_mean = self._open_mean(unit, now)
        halt = self._lk_halt(unit, soll, now)
        if halt["o"] is not None:
            hold = halt["o"]
            want = halt_want(hold, halt["run"], dev, halt["gain"], WARM_SHARE, WARM_FREE_K, WARM_PUSH_MAX_K)
            # nach dem Aufheizen nicht unter das zurück, was die letzten 24 h verlangen: dort zählt ihr voller Wert.
            # (Bad ELW am 31.12.: aus den Tagen gerechnet 53 %, in den letzten 24 h mit ganz offenem Ventil 0,4 K
            # unter Soll.)
            ret = want if halt["run"] is None else max(want, halt["run"])
            u, u_ret = self._u_at(unit, plan, want), self._u_at(unit, plan, ret)
            if u is None or u_ret is None:
                return None
            # Von oben zurück nur mit einer Haltestellung, die an der Wunschtemperatur von jetzt gemessen ist: die
            # Mehrzahl ihrer Tage oder die letzten 24 h liefen an diesem Soll (oder die Formel nach Wetter entscheidet,
            # sie rechnet das Soll selbst ein). Tage von einem anderen Soll sind mit einer festen Zahl umgerechnet, und
            # die war in zwei von drei Fällen im Haus zu klein: Bad ELW am 30.12. um 18 Uhr (Soll am Vortag +0,5 K, der
            # Raum gerade am Soll, V5 90 %): umgerechnet 54 %, die Tage am neuen Soll sagten danach 73 und 74 %, und
            # am Tag darauf lag der Raum mit 90 % noch 0,5 K unter Soll. Thea am 31.12.: umgerechnet 60 und 64 %, danach
            # 72 bis 74 %. Eine bewiesene Raumantwort hilft hier nicht: Bad ELW hatte sie. Untergrenze und Nachladen
            # gelten weiter, sie wirken zur warmen Seite; über Soll drosselt die normale Regelung bis zur Untergrenze.
            sure = ((halt["run"] is not None and halt["run_same"]) or halt["src"] == "Wetter"
                    or halt["same"] * 2 > halt["n"])
            return {"u": u, "low": None if halt["low"] is None else round(halt["low"], 2),
                    "allow": round(hold - want, 3), "mean": None if o_mean is None else round(o_mean, 3),
                    "o": round(want, 3), "hold": round(hold, 3), "n": halt["n"], "src": halt["src"],
                    "run": None if halt["run"] is None else round(halt["run"], 3), "ret": round(ret, 3),
                    "u_ret": u_ret, "sure": sure}
        low = self._dev_low(room, now)
        o_ref = self._lk_opening(unit, plan(back), cap=True)
        if low is None or o_mean is None or o_ref is None:
            return None
        hot = max(0.0, dev - WARM_FREE_K)
        if low >= 0:
            surplus = max(min(max(0.0, dev), low), hot)
        else:
            surplus = hot if hot > 0 else max(low, -WARM_PUSH_MAX_K)
        gain = max(WARM_GAIN_MIN, min(WARM_GAIN_MAX, WARM_GAIN_DEFAULT if proven is None else proven[0]))
        allow = (WARM_SHARE if proven is None else WARM_SHARE_PROVEN) * surplus / gain
        want = min(o_mean, o_ref) - allow
        u = self._u_at(unit, plan, want, up=False)
        if u is None:
            return None
        return {"u": u, "low": round(low, 2), "allow": round(allow, 3), "mean": round(o_mean, 3), "o": round(want, 3),
                "hold": None, "n": 0, "src": None, "run": None, "ret": None, "u_ret": u, "sure": False}

    def _room_limit(self, slug: str) -> str | None:
        """'cold': all valves fully open and still too cold. 'warm': all at their minimum and still too warm."""
        ist, soll = self.ist(slug), self.data["soll"].get(slug)
        valves = [v for v in self.unit_valves(self.unit_of(slug)) if self.is_knx(v)]
        pcts = {v: self.pct(v) for v in valves}
        if ist is None or soll is None or not valves or any(p is None for p in pcts.values()):
            return None
        tol = float(self.settings["tolerance"])
        if ist < soll - tol and all(self.vcurve(v).u(pcts[v]) >= 0.999 for v in valves):
            return "cold"
        if ist > soll + tol and all(pcts[v] <= self.min_pct(v) + 0.5 for v in valves):
            return "warm"
        return None

    def _room_wait(self, slug: str, now: datetime) -> dict[str, Any] | None:
        """Why the automatic of this room does nothing right now (for the small sign in the panel)."""
        unit = self.unit_of(slug)
        st = self.data["auto"].get(unit) or {}
        if not st.get("on"):
            return None
        if unit in self.data["probe"]:
            t = dt_util.parse_datetime(self.data["probe"][unit]["t"]) or now
            left = (3 - self.data["probe"][unit]["phase"]) * PROBE_STEP_MIN
            return {"kind": "probe", "until": (t + timedelta(minutes=left)).isoformat()}
        if any(str(v) in self.data["learn"] for v in self.unit_valves(unit)):
            return {"kind": "learn", "until": None}
        hold = dt_util.parse_datetime(st.get("hold") or "")
        if hold is not None and now < hold:
            return {"kind": "hold", "until": hold.isoformat()}
        if any(self.airing(r) for r in self.unit_rooms(unit)):
            return {"kind": "air", "until": None}
        if not self._last_heating:
            return {"kind": "heat", "until": None}
        return None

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

    def _vcurve_view(self, v: int) -> dict[str, Any]:
        entry = self.data["vcurve"].get(str(v)) or {}
        c = self.vcurve(v)
        cand = entry.get("cand")
        return {"active": c.as_dict(), "text": self._curve_txt(c), "cand": cand,
                "cand_text": self._curve_txt(with_floor(Curve.from_dict(cand))) if cand else None,
                "why": entry.get("why") or "", "check": entry.get("check") or "",
                "room_check": entry.get("room_check") or "", "pts": entry.get("pts") or []}

    def _unit_view(self, unit: str) -> dict[str, Any]:
        st = self.data["auto"].get(unit) or {"on": False}
        valves = self.unit_valves(unit)
        base = st.get("base")
        out = dict(st)
        out.pop("acc", None)
        if base is not None and st.get("on"):
            out["base_txt"] = self._base_txt(unit, float(base))
            out["corr"] = None if st.get("u") is None else round(float(st["u"]) - float(base), 3)
            t = dt_util.parse_datetime(st.get("base_t") or "")
            out["base_next"] = None if t is None else (t + timedelta(hours=BASE_INTERVAL_H)).isoformat()
            out["base_fixed"] = self.settings.get("leitraum") == unit
        res = self.reserve(unit)
        lim = self.limits(unit)
        return {"key": unit, "name": self.unit_name(unit), "zone": unit in ZONES,
                "rooms": self.unit_rooms(unit), "valves": valves, "knx": self.unit_knx(unit),
                "reserve": res, "reserve_class": reserve_class(res), "max_du": lim["max_du"], "corr_max": lim["corr"],
                "auto": out, "model": self.data["models"].get(unit), "trend": self._unit_trend(unit),
                "flow": None if self.unit_flow(unit) is None else round(self.unit_flow(unit), 3)}

    @staticmethod
    def _view_safe(fn: Any) -> Any:
        """A view for the panel must never break the whole snapshot."""
        try:
            return fn()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Ansicht %s", getattr(fn, "__name__", "?"))
            return None

    def snapshot(self) -> dict[str, Any]:
        now = dt_util.utcnow()
        ex = self.excluded()
        base_pct: dict[int, float] = {}
        for unit in self.units():
            st = self.data["auto"].get(unit) or {}
            if st.get("on") and st.get("base") is not None:
                vs = self.unit_valves(unit)
                base_pct.update(self._plan(vs, float(st["base"]), {}))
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
                    "min_pct": self.min_pct(v), "min_own": str(v) in (self.settings.get("min_pct") or {}),
                    "learn": self._learn_view(v, now), "curve": self.data["curve"].get(str(v)),
                    "vcurve": self._vcurve_view(v) if self.is_knx(v) else None,
                    "base_pct": base_pct.get(v), "effect": None if self.flow(v) is None else round(self.flow(v), 3),
                    "weight": round(self.weight(v), 2), "share": round(self.share(v), 2),
                    "set": self.data["knx_set"].get(str(v)), "points": self.passive_steps(v),
                    "step": self.data["step"].get(str(v)),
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
                st = "auto" if self.auto_on(slug) else "knx"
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
                    "foreign": self.foreign(slug), "airing": self.airing(slug), "window": self.window_open(slug),
                    "window_state": self.window_state(slug),
                    "windows": self.windows(slug), "limit": self._room_limit(slug), "wait": self._room_wait(slug, now),
                    "paused": self.data["paused"].get(slug),
                    "spread_min": min(sp) if sp else None, "spread_max": max(sp) if sp else None,
                    "knx": self.room_knx(slug), "auto": self._unit_view(self.unit_of(slug))["auto"],
                    "model": self.data["models"].get(self.unit_of(slug)), "trend": self._room_trend(slug),
                    "unit": self.unit_of(slug), "zone": ZONES[ZONE_OF[slug]]["name"] if slug in ZONE_OF else None,
                    "zone_rooms": ZONES[ZONE_OF[slug]]["rooms"] if slug in ZONE_OF else None,
                    "zone_text": ZONES[ZONE_OF[slug]]["text"] if slug in ZONE_OF else None,
                    "reserve": (ROOM_DESIGN.get(slug) or {}).get("reserve"),
                    "reserve_class": reserve_class((ROOM_DESIGN.get(slug) or {}).get("reserve")),
                    "design": ROOM_DESIGN.get(slug),
                    "unit_knx": self.unit_knx(self.unit_of(slug)),
                    "unit_view": self._unit_view(self.unit_of(slug)),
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
            "hist_hours": len(self.data["hist"]),
            "curve_eval": self.data.get("curve_eval") or {}, "forecast": self.data.get("forecast") or None,
            "comp": self._comp_view(),
            "bilanz": self._view_safe(self.bilanz_view),
            "learn": self._view_safe(self.learn_view),
            "leitraum": self.settings.get("leitraum") or "",
            "units": [{"key": u, "name": self.unit_name(u)} for u in self.units()],
            "safety": {"total": round(self.total_share() * 100, 1),
                       "notes": {f"V{k}": t for k, t in self.data["safety_note"].items()},
                       "flow": self._num((self.settings.get("safety") or {}).get("flow_entity") or None)},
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
        was = first.lstrip("\ufeff").rstrip("\r\n").split(";")
        if was == header:
            _HEADER_OK.add(mark)
            return
        rest = handle.read()
    line = io.StringIO()
    csv.writer(line, delimiter=";").writerow(header)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as handle:
        handle.write(line.getvalue())
        if header[: len(was)] == was:
            handle.write(rest)              # der Normalfall: nur Spalten am Ende dazu, alte Zeilen bleiben, wie sie sind
        else:
            # 0.7.2: stehen die Spalten anders (sehr alte Datei), wandert jeder Wert unter seinen Namen. Sonst läse
            # die App alte Zeilen unter falschen Überschriften.
            at = {name: i for i, name in enumerate(was)}
            writer = csv.writer(handle, delimiter=";")
            for row in csv.reader(io.StringIO(rest), delimiter=";"):
                writer.writerow([row[at[name]] if name in at and at[name] < len(row) else "" for name in header])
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


def _num_de(text: str | None) -> float | None:
    if text in (None, ""):
        return None
    try:
        val = float(str(text).replace(",", "."))
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def _curve_jobs(hours: list[dict[str, Any]], jobs: list[tuple]) -> list[tuple]:
    """Executor: curve checks per unit (fits many room models, too slow for the event loop)."""
    out = []
    for unit, valves, weights, curves, knx, tau, cands in jobs:
        checks = {}
        for v, cand in cands.items():
            trial = dict(curves)
            trial[v] = cand
            checks[v] = compare_curves(hours, unit, valves, weights, curves, trial, knx, tau)
        out.append((unit, knx, checks, curve_from_room(hours, unit, valves, weights, curves, knx, tau)))
    return out


def _hist_from_csv(path: str, tz, layout: dict[str, list[int]], close: dict[int, float],
                   weights: dict[int, float] | None = None) -> list[dict[str, Any]]:
    """Hourly rows for the room model from the protocol file (measurement lines only)."""
    if not os.path.exists(path):
        return []
    cells: dict[int, dict[str, Any]] = {}
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=";")
        head = next(reader, None)
        if not head:
            return []
        idx = {name: i for i, name in enumerate(head)}

        def get(row: list[str], name: str) -> str:
            i = idx.get(name)
            return row[i] if i is not None and i < len(row) else ""

        for row in reader:
            if get(row, "typ") != "Messung":
                continue
            stamp = dt_util.parse_datetime(get(row, "zeit"))
            if stamp is None:
                continue
            hour = int(stamp.replace(tzinfo=tz).timestamp() // 3600)
            c = cells.setdefault(hour, {"n": 0, "nh": 0, "vl": 0.0, "out": [0.0, 0], "pv": [0.0, 0], "T": {}, "u": {},
                                        "p": {}, "f": {}, "Q": [0.0, 0], "w": [0.0, 0], "S": {}, "uv": {}, "air": {}})
            c["n"] += 1
            for key, col in (("Q", "wp_waermeleistung"), ("w", "weiche")):      # 0.7.2: für die Kennlinie aus der Wärme
                val = _num_de(get(row, col))
                if val is not None:
                    c[key][0] += val
                    c[key][1] += 1
            flag = get(row, "app_heizbetrieb")
            heat = flag == "1" if flag in ("0", "1") else "heating" in get(row, "betrieb")
            vl = _num_de(get(row, "vorlauf"))
            if heat and vl is not None:
                c["nh"] += 1
                c["vl"] += vl
            for key, col in (("out", "aussen"), ("pv", "pv")):
                val = _num_de(get(row, col))
                if val is not None:
                    c[key][0] += val
                    c[key][1] += 1
            for slug, valves in layout.items():
                ist = _num_de(get(row, f"{slug}_ist"))
                if ist is not None and get(row, f"{slug}_lueften") != "1" and not get(row, f"{slug}_pause"):
                    t = c["T"].setdefault(slug, [0.0, 0])
                    t[0] += ist
                    t[1] += 1
                if get(row, f"{slug}_lueften") == "1":
                    c["air"][slug] = c["air"].get(slug, 0) + 1
                soll = _num_de(get(row, f"{slug}_soll"))
                if soll is not None:
                    t = c["S"].setdefault(slug, [0.0, 0])
                    t[0] += soll
                    t[1] += 1
                us = []
                for v in valves:
                    if get(row, f"V{v}_modus") == "knx":
                        p = _num_de(get(row, f"V{v}_stellwert"))
                        if p is not None:
                            us.append(((weights or {}).get(v, 1.0), DEFAULT_CURVE.u(p)))
                            t = c["p"].setdefault(str(v), [0.0, 0])
                            t[0] += p
                            t[1] += 1
                            label = [_num_de(x) for x in get(row, f"V{v}_kennlinie").split("/")]
                            if len(label) == 3 and None not in label:       # Wirkung nach der damals geltenden Kennlinie
                                t = c["uv"].setdefault(str(v), [0.0, 0])
                                t[0] += curve_shape(p, label[0], label[1], label[2])
                                t[1] += 1
                        continue
                    pos = _num_de(get(row, f"V{v}_grad"))
                    if pos is not None:
                        f = hand_flow(pos, _num_de(get(row, f"V{v}_zustand")), OPEN_MAX, close[v])
                        us.append(((weights or {}).get(v, 1.0), f))
                        t = c["f"].setdefault(str(v), [0.0, 0])
                        t[0] += f
                        t[1] += 1
                if us:
                    t = c["u"].setdefault(slug, [0.0, 0])
                    t[0] += unit_u(us)
                    t[1] += 1
    out = []
    for hour in sorted(cells):
        c = cells[hour]
        if c["n"] < 6:
            continue
        row_out = {
            "t": hour, "heat": round(c["nh"] / c["n"], 2),
            "vl": round(c["vl"] / c["nh"], 2) if c["nh"] else None,
            "out": c["out"][0] / c["out"][1] if c["out"][1] else None,
            "pv": c["pv"][0] / c["pv"][1] if c["pv"][1] else None,
            "T": {k: round(v[0] / v[1], 3) for k, v in c["T"].items() if v[1] >= 6},
            "u": {k: round(v[0] / v[1], 3) for k, v in c["u"].items() if v[1]},
            "p": {k: round(v[0] / v[1], 1) for k, v in c["p"].items() if v[1] >= 6},
            "f": {k: round(v[0] / v[1], 3) for k, v in c["f"].items() if v[1] >= 6},
            "S": {k: round(v[0] / v[1], 2) for k, v in c["S"].items() if v[1]},
        }
        for key, digits in (("Q", 0), ("w", 2)):
            if c[key][1] >= 6:
                row_out[key] = round(c[key][0] / c[key][1], digits)
        if c["uv"]:
            row_out["uv"] = {k: round(v[0] / v[1], 3) for k, v in c["uv"].items() if v[1] >= 6}
        if c["air"]:
            row_out["air"] = dict(c["air"])
        out.append(row_out)
    return out
