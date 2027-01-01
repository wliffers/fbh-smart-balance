"""Lernkern im Betrieb (0.7.0): hängt die Lerner aus learn.py an Messwerte, Protokoll und Regelung.

Alles hier läuft neben der Automatik her. Ein Fehler in einem Lerner darf sie nie anhalten: die Aufrufe aus dem
Manager sind abgesichert. Ein Lerner entscheidet erst mit, wenn er auf neuen Daten besser war (learn.Score).
"""
from __future__ import annotations

from collections import deque
import csv
from datetime import datetime, timedelta
import logging
import os
from statistics import mean
from typing import Any, Callable

from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    EXTRA_SENSORS,
    EXTRA_SENSORS_4,
    HIST_KEEP_HOURS,
    VALVES,
    WARM_GAIN_DEFAULT,
    WARM_GAIN_MAX,
)
from .control import FALLBACK_GAIN_U, Curve
from .learn import (
    HALT_LAG_H,
    HALT_SOLL_SPAN,
    HEAT_MIN_DAYS,
    HEAT_MIN_HOURS,
    RESP_H,
    RESP_LAGS,
    RESP_MIN_REC,
    RESP_MIN_STEP,
    RESP_TREND_H,
    halt_add,
    halt_est,
    halt_new,
    halt_record,
    halt_view,
    heat_learn,
    heat_switch,
    hold_add,
    hold_new,
    hold_view,
    resp_add,
    resp_new,
    resp_replay,
    resp_view,
    response_x,
)

_LOGGER = logging.getLogger(__name__)

LK_KEY = "lernkern"             # eigener Speicherbereich ("learn" gehört den Lernläufen je Ventil)
LK_HIST_LEN = 110               # Messpunkte Raumtemperatur je Raum im Arbeitsspeicher (gut 9 h)
LK_HEAT_EVERY_H = 24            # Kennlinie aus der Wärmemenge so oft neu prüfen
LK_GAIN_MIN = 0.5               # gelernte Schrittgröße höchstens so weit von der festen weg (Faktor)
LK_GAIN_MAX = 2.0
LK_GAP_MIN = 120                # Abstand zwischen zwei Drosselschritten [min]: nie kürzer …
LK_GAP_MAX = 240                # … und nie länger als das, auch bei langsamer gelernter Antwort
LK_HALT_HOUR = 12               # 0.7.2: der Tag für die Haltestellung endet mittags (das Tief liegt am Morgen davor)
LK_HALT_STALE_H = 3             # ... sind die letzten Stundenwerte älter, sagen die letzten 24 h nichts über jetzt
LK_BOOT_TRIES = 3               # 0.7.2: Vorgeschichte aus dem Protokoll, so oft versucht …
LK_BOOT_RETRY_MIN = 30          # … im Abstand von so vielen Minuten
HOLD_BLOCK_H = 6                # ein Haltepunkt ist ein so langer ruhiger Block
HOLD_BAND_K = 0.2               # Raum im Mittel so nah am Soll und so wenig Bewegung im Block
HOLD_OPEN_SPAN = 0.08           # Öffnung im Block höchstens so weit auseinander
ENT_HEAT_W = next(e for n, e, _ in EXTRA_SENSORS if n == "wp_waermeleistung")       # Wärmeleistung der Wärmepumpe [W]
ENT_WEICHE = next(e for n, e, _ in EXTRA_SENSORS_4 if n == "weiche")                # Temperatur, die in den Boden geht


def _de(x: float | None, d: int = 1, sign: bool = False) -> str:
    if x is None:
        return ""
    return (f"{x:+.{d}f}" if sign else f"{x:.{d}f}").replace(".", ",")


def _csv_num(text: str) -> float | None:
    try:
        return float(text.replace(",", ".")) if text else None
    except ValueError:
        return None


def resp_from_csv(path: str, tz: Any, units: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Replay the measurement lines of the protocol through the room-response learner (0.7.2).

    units: {unit: {"valves": [..], "w": {valve: weight}, "rooms": [lead room first, ..]}}. Runs in a worker thread.
    Only lines where every valve of the room has an actuator and a value count, as in live operation.
    """
    if not os.path.exists(path):
        return {}
    samples: dict[str, list[tuple[float, float, float, bool]]] = {u: [] for u in units}
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=";")
        head = next(reader, None)
        if not head:
            return {}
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
            t_h = stamp.replace(tzinfo=tz).timestamp() / 3600.0
            flag = get(row, "app_heizbetrieb")
            heating = flag == "1" if flag in ("0", "1") else "heating" in get(row, "betrieb")
            for unit, cfg in units.items():
                tot = acc = 0.0
                for v in cfg["valves"]:
                    pct = _csv_num(get(row, f"V{v}_stellwert")) if get(row, f"V{v}_modus") == "knx" else None
                    if pct is None:
                        tot = -1.0
                        break
                    tot += cfg["w"][v]
                    acc += cfg["w"][v] * pct
                if tot <= 0:
                    continue
                temp = next((x for x in (_csv_num(get(row, f"{r}_ist")) for r in cfg["rooms"]) if x is not None), None)
                if temp is None:
                    continue
                calm = heating and not any(get(row, f"{r}_lueften") == "1" or get(row, f"{r}_pause")
                                           for r in cfg["rooms"])
                samples[unit].append((t_h, acc / tot / 100.0, temp, calm))
    return {unit: resp_replay(rows) for unit, rows in samples.items() if rows}


class LearnMixin:
    """Mixed into the Manager. Uses its data, log, units, valves, curves and the hourly history."""

    data: dict[str, Any]

    # ------------------------------------------------------------------ state

    def _lk(self) -> dict[str, Any]:
        lk = self.data.setdefault(LK_KEY, {})
        for key in ("resp", "hold", "heat", "steps", "halt"):
            lk.setdefault(key, {})
        return lk

    def _lk_units(self) -> list[str]:
        """Rooms the learners look at: all valves with actuator, not heated by neighbours."""
        out = []
        for unit in self.units():                                            # type: ignore[attr-defined]
            rooms = self.unit_rooms(unit)                                    # type: ignore[attr-defined]
            if self.unit_knx(unit) and not any(self.foreign(r) for r in rooms):  # type: ignore[attr-defined]
                out.append(unit)
        return out

    def _lk_opening(self, unit: str, pcts: dict[int, float] | None = None, cap: bool = False) -> float | None:
        """Opening of a room 0..1: percent of its valves weighted by design flow. Means the same under every curve.

        cap: count a valve only up to where its curve calls it fully open (more adds no heat). The holding position
        is calculated with it, so 90 % and 60 % are the same opening once 60 % is "full".
        """
        valves = self.unit_valves(unit)                                      # type: ignore[attr-defined]
        tot = acc = 0.0
        for v in valves:
            pct = self.pct(v) if pcts is None else pcts.get(v)               # type: ignore[attr-defined]
            if pct is None:
                return None
            if cap:
                pct = min(pct, self.vcurve(v).p1)                            # type: ignore[attr-defined]
            w = self.weight(v)                                               # type: ignore[attr-defined]
            tot += w
            acc += w * pct
        return acc / tot / 100.0 if tot > 0 else None

    def _lk_lead(self, unit: str) -> float | None:
        for r in self.unit_rooms(unit):                                      # type: ignore[attr-defined]
            ist = self.ist(r)                                                # type: ignore[attr-defined]
            if ist is not None:
                return ist
        return None

    @staticmethod
    def _lk_temp(hist: deque, at_h: float) -> float | None:
        """Room temperature around a time: mean of the quarter hour before it (the sensors step in 0.1 K)."""
        vals = [x[1] for x in hist if at_h - 0.26 <= x[0] <= at_h + 0.01]
        return mean(vals) if vals else None

    # ------------------------------------------------------------------ Raumantwort

    def _lk_tick(self, now: datetime, heating: bool) -> None:
        lk = self._lk()
        self._lk_boot_due(now)
        hists: dict[str, deque] = self.__dict__.setdefault("_lk_hist", {})
        regs: dict[str, float] = self.__dict__.setdefault("_lk_reg", {})
        pends: dict[str, list[tuple[float, float, float]]] = self.__dict__.setdefault("_lk_pend", {})
        t_h = now.timestamp() / 3600.0
        for unit in self._lk_units():
            opening, temp = self._lk_opening(unit), self._lk_lead(unit)
            if opening is None or temp is None:
                continue
            rooms = self.unit_rooms(unit)                                    # type: ignore[attr-defined]
            calm = heating and not any(self.airing(r) or self.paused(r) for r in rooms)  # type: ignore[attr-defined]
            hist = hists.setdefault(unit, deque(maxlen=LK_HIST_LEN))
            hist.append((t_h, temp, calm))
            steps = lk["steps"].setdefault(unit, [])
            reg = regs.get(unit)
            if reg is None:
                regs[unit] = opening
            elif abs(opening - reg) >= RESP_MIN_STEP:
                steps.append([round(t_h, 3), round(opening - reg, 4)])
                regs[unit] = opening
                t_now, t_before = self._lk_temp(hist, t_h), self._lk_temp(hist, t_h - RESP_TREND_H)
                if t_now is not None and t_before is not None:
                    pends.setdefault(unit, []).append((t_h, t_now, (t_now - t_before) / RESP_TREND_H))
            oldest = t_h - (max(RESP_LAGS) + RESP_TREND_H + RESP_H + 1.0)
            steps[:] = [s for s in steps if s[0] >= oldest]
            for p in list(pends.get(unit, [])):
                if t_h < p[0] + RESP_H:
                    continue
                pends[unit].remove(p)
                win = [x for x in hist if p[0] - RESP_TREND_H - 0.05 <= x[0] <= p[0] + RESP_H + 0.05]
                t_end = self._lk_temp(hist, p[0] + RESP_H)
                if (t_end is None or t_h > p[0] + RESP_H + 0.5 or not win or not all(x[2] for x in win)
                        or win[0][0] > p[0] - RESP_TREND_H + 0.5):
                    continue        # Lüften, Warmwasser, Lücke in den Messwerten: der Schritt sagt nichts
                y = t_end - p[1] - RESP_H * p[2]
                xs = {lag: response_x([(s[0], s[1]) for s in steps], p[0], lag) for lag in RESP_LAGS}
                self._lk_resp_done(unit, now, p[0], y, xs)

    def _lk_resp_done(self, unit: str, now: datetime, t_h: float, y: float, xs: dict[float, float]) -> None:
        lk = self._lk()
        state = lk["resp"].setdefault(unit, resp_new())
        before = resp_view(state)
        key = state.get("lag") or (str(int(RESP_LAGS[1])) if state["gain"].get(str(int(RESP_LAGS[1]))) is not None else None)
        gain = state["gain"].get(key) if key else None
        event = resp_add(state, t_h, y, xs)
        at = dt_util.as_local(dt_util.utc_from_timestamp(t_h * 3600)).strftime("%H:%M")
        if gain is None:
            tail = f"Die Raumantwort lernt noch ({before['records'] + 1} von {RESP_MIN_REC} Schritten)."
        else:
            want = gain * xs.get(float(key), 0.0)
            tail = (f"Die gelernte Raumantwort hatte {_de(want, 2, True)} K erwartet "
                    f"(daneben {_de(abs(y - want), 2)} K, ohne sie {_de(abs(y), 2)} K).")
        self.log("Prüfung", unit, f"Stellschritt von {at} nach {RESP_H:.0f} h geprüft: der Raum liegt "    # type: ignore[attr-defined]
                                  f"{_de(y, 2, True)} K neben dem, was sein Trend vorher erwarten ließ. {tail}")
        if event:
            view = resp_view(state)
            if event == "on":
                gain_pct = 0.0
                if view["mae_base"]:
                    gain_pct = 100.0 * (1.0 - (view["mae"] or 0.0) / view["mae_base"])
                self.log("Lernen", unit,                                                                  # type: ignore[attr-defined]
                         f"Raumantwort entscheidet ab jetzt über Schrittgröße und Wartezeit: "
                         f"{_de((view['gain'] or 0.0) / 10, 2)} K je 10 Punkte Öffnung, nach {view['lag']} h ganz im Raum. "
                         f"Auf {view['n']} neuen Schritten im Mittel {gain_pct:.0f} % genauer als der Trend allein.")
            else:
                self.log("Lernen", unit,                                                                  # type: ignore[attr-defined]
                         "Raumantwort entscheidet nicht mehr mit: auf den letzten Schritten ungenauer als der Trend "
                         "allein. Die feste Schrittweite gilt wieder, gelernt wird weiter.")

    # ------------------------------------------------------------------ Vorgeschichte aus dem Protokoll (0.7.2)

    def _lk_boot_due(self, now: datetime) -> None:
        """Once: the learners take what the protocol file already holds, instead of starting from nothing."""
        st = self._lk().setdefault("boot", {})
        if st.get("done") or getattr(self, "_lk_boot_busy", False):
            return
        last = dt_util.parse_datetime(st.get("try_t") or "")
        if last is not None and now - last < timedelta(minutes=LK_BOOT_RETRY_MIN):
            return
        st["try_t"], st["tries"] = now.isoformat(), int(st.get("tries", 0)) + 1
        self._lk_boot_busy = True
        self.hass.async_create_task(self._lk_boot_job(now), name=f"{DOMAIN}_vorgeschichte")  # type: ignore[attr-defined]

    async def _lk_boot_job(self, now: datetime) -> None:
        st = self._lk()["boot"]
        try:
            units = {u: {"valves": list(self.unit_valves(u)),                               # type: ignore[attr-defined]
                         "w": {v: self.weight(v) for v in self.unit_valves(u)},             # type: ignore[attr-defined]
                         "rooms": list(self.unit_rooms(u))} for u in self._lk_units()}     # type: ignore[attr-defined]
            hours = await self._protocol_hours()                                            # type: ignore[attr-defined]
            path, tz = self._protocol_path()                                                # type: ignore[attr-defined]
            resp = await self.hass.async_add_executor_job(resp_from_csv, path, tz, units)   # type: ignore[attr-defined]
            self._lk_boot_apply(now, hours, resp)
            await self._lk_heat_job()
            self._lk()["heat"]["t"] = now.isoformat()
            self._lk_halt_note(now)             # nach der Kennlinie: die Öffnungen zählen bis "voll offen"
            self._save()                                                                    # type: ignore[attr-defined]
        except Exception as err:  # noqa: BLE001 - die Vorgeschichte darf nie etwas anhalten
            _LOGGER.warning("FBH Smart Balance: Vorgeschichte aus dem Protokoll (Versuch %s): %s", st.get("tries"), err)
            if int(st.get("tries", 0)) >= LK_BOOT_TRIES and not st.get("done"):
                st["done"] = "fehler"
                self.log("Lernen", None, "Vorgeschichte: Das Protokoll war nicht lesbar "              # type: ignore[attr-defined]
                                         f"({type(err).__name__}). Die Lerner lernen ab jetzt im Betrieb weiter.")
        finally:
            self._lk_boot_busy = False

    def _lk_boot_apply(self, now: datetime, hours: list[dict[str, Any]], resp: dict[str, dict[str, Any]]) -> None:
        lk = self._lk()
        st = lk["boot"]
        hist = self.data["hist"]
        by_t = {int(h["t"]): h for h in hist}
        added = filled = 0
        for row in hours:
            have = by_t.get(int(row["t"]))
            if have is None:
                hist.append(row)
                added += 1
                continue
            got = False
            for key in ("Q", "w"):
                if have.get(key) is None and row.get(key) is not None:
                    have[key], got = row[key], True
            for key in ("S", "uv", "air"):
                if not have.get(key) and row.get(key):
                    have[key], got = row[key], True
            filled += got
        hist.sort(key=lambda h: h["t"])
        del hist[: max(0, len(hist) - HIST_KEEP_HOURS)]
        with_q = sum(1 for h in hist if h.get("Q") is not None)
        checked, names, first = 0, [], None
        for unit, res in resp.items():
            if not res["checked"] and not res["state"]["rec"]:
                continue
            lk["resp"][unit] = res["state"]
            lk["steps"][unit] = res["steps"]
            checked += res["checked"]
            names.append(f"{self.unit_name(unit)} {res['checked']}")                         # type: ignore[attr-defined]
            first = res["first"] if first is None else min(first, res["first"])
        blocks = self._lk_hold_rebuild()
        lk["halt"] = {}                         # die Tage für die Haltestellung entstehen neu aus diesen Stunden
        st.update({"done": "ok", "t": now.isoformat(), "hours": added + filled, "checked": checked, "blocks": blocks})
        if not (added or filled or checked):
            return
        since = ""
        if first is not None:
            since = f" seit {dt_util.as_local(dt_util.utc_from_timestamp(first * 3600)).strftime('%d.%m.')}"
        self.log("Lernen", None,                                                                          # type: ignore[attr-defined]
                 f"Vorgeschichte aus dem Protokoll übernommen: {with_q} Stunden mit Wärmeleistung für die Kennlinie, "
                 f"{checked} Stellschritte{since} nachgeprüft ({', '.join(names) if names else 'keine'}), {blocks} ruhige "
                 f"Blöcke für die Haltepunkte. Geprüft wird wie im Betrieb: jede Vorhersage an dem, was danach kam.")
        for unit, res in resp.items():
            view = resp_view(lk["resp"].get(unit))
            if not view["active"]:
                continue
            better = 100.0 * (1.0 - (view["mae"] or 0.0) / view["mae_base"]) if view["mae_base"] else 0.0
            self.log("Lernen", unit,                                                                      # type: ignore[attr-defined]
                     f"Raumantwort entscheidet ab jetzt mit (aus der Vorgeschichte): "
                     f"{_de((view['gain'] or 0.0) / 10, 2)} K je 10 Punkte Öffnung, nach {view['lag']} h ganz im Raum. "
                     f"Auf {view['n']} nachgeprüften Schritten im Mittel {better:.0f} % genauer als der Trend allein.")

    def _lk_hold_rebuild(self) -> int:
        """Holding points from every calm six-hour block the hourly values hold (replaces what was collected)."""
        lk = self._lk()
        lk["hold"] = {}
        hours = self._hours()                                                # type: ignore[attr-defined]
        for i in range(HOLD_BLOCK_H - 1, len(hours)):
            if int(hours[i]["t"]) % HOLD_BLOCK_H != HOLD_BLOCK_H - 1:
                continue
            block = hours[i - HOLD_BLOCK_H + 1: i + 1]
            if [int(h["t"]) for h in block] != list(range(int(block[0]["t"]), int(block[0]["t"]) + HOLD_BLOCK_H)):
                continue
            for unit in self._lk_units():
                self._lk_hold_block(unit, block)
        return sum(hold_view(s)["points"] for s in lk["hold"].values())

    # ------------------------------------------------------------------ Haltestellung aus den Tagen (0.7.2)

    def _lk_halt_gain(self, unit: str) -> tuple[float, float]:
        """(K per 1.0 opening, hours until a step has arrived) for the holding position.

        The proven room response if there is one, but never a smaller gain than the fixed value: the response is
        learned from single steps over a few hours, a whole day moves the room more. A gain taken too small makes
        every correction too large (see learn.py).
        """
        proven = self._lk_resp_gain(unit)
        if proven is None:
            return WARM_GAIN_DEFAULT, float(HALT_LAG_H)
        return max(WARM_GAIN_DEFAULT, min(WARM_GAIN_MAX, proven[0])), float(proven[1])

    def _lk_halt_hours(self, unit: str, hours: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rooms = self.unit_rooms(unit)                                        # type: ignore[attr-defined]
        valves = self.unit_valves(unit)                                      # type: ignore[attr-defined]
        out = []
        for h in hours:
            pcts = {v: (h.get("p") or {}).get(str(v)) for v in valves}
            opening = self._lk_opening(unit, pcts, cap=True) if all(x is not None for x in pcts.values()) else None
            air = h.get("air") or {}
            out.append({"t": int(h["t"]), "T": (h.get("T") or {}).get(rooms[0]), "S": (h.get("S") or {}).get(rooms[0]),
                        "o": opening, "out": h.get("out"), "heat": h.get("heat"), "air": any(air.get(r) for r in rooms),
                        "w": h.get("w") if h.get("w") is not None else h.get("vl")})
        return out

    @staticmethod
    def _lk_day_ends(hour: int) -> bool:
        """Does the hour with this index end at LK_HALT_HOUR local time?"""
        return dt_util.as_local(dt_util.utc_from_timestamp((hour + 1) * 3600)).hour == LK_HALT_HOUR

    def _lk_halt_sig(self, unit: str) -> list[float]:
        """What the stored days depend on besides the hourly values: the response time and "fully open" per valve."""
        return [self._lk_halt_gain(unit)[1]] + [float(self.vcurve(v).p1) for v in self.unit_valves(unit)]  # type: ignore[attr-defined]

    def _lk_halt_build(self, unit: str, sig: list[float]) -> dict[str, Any]:
        """All days the hourly values hold, in order: each is checked against the ones before it, then learned."""
        state = halt_new()
        state["sig"] = sig
        hist = self.data.get("hist") or []
        gain, lag = self._lk_halt_gain(unit)
        span = 24 + int(lag) + 8
        for i, h in enumerate(hist):
            if i >= 23 and self._lk_day_ends(int(h["t"])):
                rec = halt_record(self._lk_halt_hours(unit, hist[max(0, i + 1 - span): i + 1]), lag)
                if rec is not None:
                    halt_add(state, rec, gain)
        return state

    def _lk_halt_state(self, unit: str) -> dict[str, Any] | None:
        """Days of this room. Recalculated from the hourly values when "fully open" of a valve or the response
        time has changed: the openings of the days count only up to fully open, so they mean something else then."""
        if unit not in self._lk_units():
            return None
        halt = self._lk()["halt"]
        state, sig = halt.get(unit), self._lk_halt_sig(unit)
        if state is None or state.get("sig") != sig:
            was = None if state is None else bool(state.get("w"))
            state = halt[unit] = self._lk_halt_build(unit, sig)
            if bool(state.get("w")) != bool(was):
                self._lk_halt_say(unit, "on" if state.get("w") else "off", state)
        return state

    def _lk_halt_say(self, unit: str, event: str, state: dict[str, Any]) -> None:
        view = halt_view(state, None, self._lk_halt_gain(unit)[0], 0.0)
        if event == "on":
            self.log("Lernen", unit,                                                                      # type: ignore[attr-defined]
                     f"Haltestellung nach Vorlauf und Außentemperatur entscheidet ab jetzt: auf {view['checked']} "
                     f"neuen Tagen im Mittel {_de((view['mae'] or 0) * 100, 1)} statt "
                     f"{_de((view['mae_base'] or 0) * 100, 1)} Punkte neben der Stellung, die der Tag gebraucht hätte.")
        else:
            self.log("Lernen", unit,                                                                      # type: ignore[attr-defined]
                     "Haltestellung nach Vorlauf und Außentemperatur entscheidet nicht mehr: zuletzt ungenauer als "
                     "der Median der letzten Tage. Der gilt wieder, gerechnet wird weiter.")

    def _lk_halt_close(self, hours: list[dict[str, Any]]) -> None:
        """The day that ends with the last of these hours becomes a measuring point for every room."""
        for unit in self._lk_units():
            state = self._lk_halt_state(unit)
            if state is None:
                continue
            gain, lag = self._lk_halt_gain(unit)
            rec = halt_record(self._lk_halt_hours(unit, hours[-(24 + int(lag) + 8):]), lag)
            if rec is None:
                continue
            event = halt_add(state, rec, gain)          # ein Tag, den der Neuaufbau schon kennt, kommt nicht doppelt
            if event:
                self._lk_halt_say(unit, event, state)

    def _lk_halt_run(self, unit: str, now: datetime) -> dict[str, Any] | None:
        """The last 24 finished hours as a measuring point (the same calculation as for a day), None if they say
        nothing. Calculated once per hour."""
        hist = self.data.get("hist") or []
        if not hist or now.timestamp() / 3600.0 - (int(hist[-1]["t"]) + 1) > LK_HALT_STALE_H:
            return None
        key = (int(hist[-1]["t"]), len(hist), tuple(self._lk_halt_sig(unit)))
        cache = self.__dict__.setdefault("_lk_run", {})
        if (cache.get(unit) or (None,))[0] != key:
            lag = self._lk_halt_gain(unit)[1]
            cache[unit] = (key, halt_record(self._lk_halt_hours(unit, hist[-(24 + int(lag) + 8):]), lag))
        return cache[unit][1]

    def _lk_need(self, soll: float | None, lag: float) -> float | None:
        """Need of the room now: (Soll − outside) / (Weiche − Soll), from the heating hours of the last lag hours."""
        if soll is None:
            return None
        rows = [h for h in (self.data.get("hist") or [])[-int(lag):] if (h.get("heat") or 0) >= 0.6]
        outs = [h["out"] for h in rows if h.get("out") is not None]
        ws = [h.get("w") if h.get("w") is not None else h.get("vl") for h in rows]
        ws = [w for w in ws if w is not None]
        if not outs or not ws or mean(ws) - soll < 2.0:
            return None
        return (soll - mean(outs)) / (mean(ws) - soll)

    def _lk_halt(self, unit: str, soll: float | None, now: datetime) -> dict[str, Any]:
        """Holding position of a room right now (see learn.halt_view), with the gain it was calculated with and
        what the last 24 hours say: "run" (opening they ask for, None if nothing), "low" (their low, K to Soll) and
        "run_same" (they ran at the Soll of now, so "run" is measured and not converted)."""
        gain, lag = self._lk_halt_gain(unit)
        state = self._lk_halt_state(unit)
        view = halt_view(state, soll, gain, now.timestamp() / 3600.0, self._lk_need(soll, lag))
        view.update({"gain": gain, "run": None, "low": None, "run_same": False})
        if state is not None and soll is not None:
            rec = self._lk_halt_run(unit, now)
            if rec is not None:
                view.update({"run": halt_est(rec, soll, gain, 1.0), "low": float(rec["T"]) - float(rec["S"]),
                             "run_same": abs(float(rec["S"]) - float(soll)) <= HALT_SOLL_SPAN})
        return view

    def _lk_halt_note(self, now: datetime) -> None:
        """One line in the log with the holding position of every room (after the history was taken over)."""
        parts = []
        for unit in self._lk_units():
            show = self._lk_halt_show(unit, now)
            if show["pct"] is None:
                continue
            text = f"{self.unit_name(unit)} {show['pct']} %"                                              # type: ignore[attr-defined]
            if show["reach"] == "min":
                text = f"{self.unit_name(unit)} unter dem Mindest-Stellwert"                              # type: ignore[attr-defined]
            elif show["reach"] == "max":
                text = f"{self.unit_name(unit)} über voll offen"                                          # type: ignore[attr-defined]
            parts.append(text)
        if parts:
            self.log("Lernen", None,                                                                      # type: ignore[attr-defined]
                     "Haltestellung je Raum aus den letzten Tagen berechnet (Öffnung, bei der das Tagestief am Soll "
                     f"liegt): {' · '.join(parts)}. Dorthin kehren die Ventile zurück, sobald der Raum am Soll ist.")

    def _lk_resp_gain(self, unit: str) -> tuple[float, int] | None:
        """Proven room response: (K per 1.0 opening once a step has fully arrived, hours until then)."""
        state = self._lk()["resp"].get(unit)
        if not state or not state.get("active") or not state.get("lag"):
            return None
        gain = state["gain"].get(state["lag"])
        return (float(gain), int(state["lag"])) if gain and gain > 0 else None

    def _lk_gain(self, unit: str, plan: Callable[[float], dict[int, float]], u_now: float) -> tuple[float, str] | None:
        """Factor on the fixed step size from the learned room response, with a short text. None = not proven yet."""
        state = self._lk()["resp"].get(unit)
        if not state or not state.get("active") or not state.get("lag"):
            return None
        gain = state["gain"].get(state["lag"])
        if not gain or gain <= 0:
            return None
        lo, hi = max(0.0, u_now - 0.1), min(1.0, u_now + 0.1)
        o_lo, o_hi = self._lk_opening(unit, plan(lo)), self._lk_opening(unit, plan(hi))
        if o_lo is None or o_hi is None or hi - lo < 0.05:
            return None
        slope = (o_hi - o_lo) / (hi - lo)       # Öffnung je Wirkung an der jetzigen Stelle
        if slope < 0.05:
            return None
        factor = (1.0 / (gain * slope)) / FALLBACK_GAIN_U
        factor = max(LK_GAIN_MIN, min(LK_GAIN_MAX, factor))
        return factor, f"gelernte Raumantwort {_de(gain / 10, 2)} K je 10 Punkte nach {state['lag']} h"

    def _lk_gap(self, unit: str, default: int) -> int:
        """Minutes between two throttle steps: from the learned response time once it is proven."""
        state = self._lk()["resp"].get(unit)
        if not state or not state.get("active") or not state.get("lag"):
            return default
        return int(max(LK_GAP_MIN, min(LK_GAP_MAX, float(state["lag"]) * 15)))

    # ------------------------------------------------------------------ Haltepunkt nach Wetter (läuft mit)

    def _lk_hour(self, now: datetime) -> None:
        """After every finished hour: a calm six-hour block becomes a holding point; the heat check runs daily."""
        hours = self._hours()                                                # type: ignore[attr-defined]
        lk = self._lk()
        if len(hours) >= 24 and self._lk_day_ends(int(hours[-1]["t"])):
            self._lk_halt_close(self.data["hist"])
        if len(hours) >= HOLD_BLOCK_H and int(hours[-1]["t"]) % HOLD_BLOCK_H == HOLD_BLOCK_H - 1:
            block = hours[-HOLD_BLOCK_H:]
            if [int(h["t"]) for h in block] == list(range(int(block[0]["t"]), int(block[0]["t"]) + HOLD_BLOCK_H)):
                for unit in self._lk_units():
                    self._lk_hold_block(unit, block)
        last = dt_util.parse_datetime(lk["heat"].get("t") or "")
        if last is None or now - last >= timedelta(hours=LK_HEAT_EVERY_H):
            lk["heat"]["t"] = now.isoformat()
            self.hass.async_create_task(self._lk_heat_job(), name=f"{DOMAIN}_waermemenge")  # type: ignore[attr-defined]

    def _lk_hold_block(self, unit: str, block: list[dict[str, Any]]) -> None:
        rooms = self.unit_rooms(unit)                                        # type: ignore[attr-defined]
        valves = self.unit_valves(unit)                                      # type: ignore[attr-defined]
        temps, devs, opens, needs, suns = [], [], [], [], []
        for h in block:
            t = (h.get("T") or {}).get(unit)
            soll = (h.get("S") or {}).get(rooms[0])
            w = h.get("w") if h.get("w") is not None else h.get("vl")
            pcts = {v: (h.get("p") or {}).get(str(v)) for v in valves}
            o = self._lk_opening(unit, pcts) if all(x is not None for x in pcts.values()) else None
            if (t is None or soll is None or w is None or h.get("out") is None or o is None
                    or (h.get("heat") or 0) < 0.9 or h.get("ww") or w - t < 2.0):
                return
            temps.append(t)
            devs.append(t - soll)
            opens.append(o)
            needs.append((t - h["out"]) / (w - t))
            suns.append((h.get("pv") or 0.0) / 1000.0)
        if (abs(temps[-1] - temps[0]) > HOLD_BAND_K or abs(mean(devs)) > HOLD_BAND_K
                or max(opens) - min(opens) > HOLD_OPEN_SPAN):
            return
        state = self._lk()["hold"].setdefault(unit, hold_new())
        was = hold_view(state)["better"]
        hold_add(state, float(block[-1]["t"]), mean(opens), mean(needs), mean(suns))
        view = hold_view(state)
        if view["better"] and not was:
            self.log("Lernen", unit,                                                                      # type: ignore[attr-defined]
                     f"Haltepunkt nach Wetter trifft jetzt besser als der einfache Mittelwert: im Mittel "
                     f"{_de((view['mae'] or 0) * 100, 0)} statt {_de((view['mae_base'] or 0) * 100, 0)} Punkte daneben "
                     f"({view['n']} Blöcke). Er läuft in dieser Version weiter nur mit.")

    # ------------------------------------------------------------------ Kennlinie aus der Wärmemenge

    def _lk_heat_curve(self) -> Curve | None:
        act = self._lk()["heat"].get("active")
        if not act:
            return None
        return Curve(float(act["p0"]), float(act["p1"]), float(act["g"]), "Wärmemenge", t=act.get("t"))

    def _lk_heat_hours(self) -> tuple[list[dict[str, Any]], dict[int, float], dict[str, list[int]]]:
        q = {v: float(c["q"]) for v, c in VALVES.items()
             if c["q"] is not None and self.is_knx(v) and v not in self.excluded()}   # type: ignore[attr-defined]
        units = {u: [v for v in self.unit_valves(u) if v in q] for u in self.units()}  # type: ignore[attr-defined]
        hours = []
        for h in self.data.get("hist") or []:
            if h.get("Q") is None:
                continue
            temps = h.get("T") or {}
            hours.append({
                "t": float(h["t"]), "Q": h["Q"], "w": h.get("w"), "out": h.get("out"),
                "ww": bool(h.get("ww")) or (h.get("heat") or 0) < 0.9,
                "p": {v: (h.get("p") or {}).get(str(v)) for v in q},
                "T": {v: temps.get(VALVES[v]["room"]) for v in q},
                "u": {v: x for v in q if (x := (h.get("uv") or {}).get(str(v))) is not None},
            })
        return hours, q, units

    async def _lk_heat_job(self) -> None:
        try:
            hours, q, units = self._lk_heat_hours()
            res = await self.hass.async_add_executor_job(heat_learn, hours, q, units)   # type: ignore[attr-defined]
            self._lk_heat_result(res)
        except Exception:  # noqa: BLE001 - ein Lerner darf nie etwas anhalten
            _LOGGER.exception("FBH Smart Balance: Kennlinie aus der Wärmemenge")

    def _lk_heat_result(self, res: dict[str, Any]) -> None:
        heat = self._lk()["heat"]
        old = heat.get("res") or {}
        heat["res"] = res
        active = heat.get("active")
        if not res.get("ok"):
            if (old.get("why") or "")[:20] != (res.get("why") or "")[:20] and res["n"] >= HEAT_MIN_HOURS:
                self.log("Lernen", None, f"Kennlinie aus der Wärmemenge: noch kein Ergebnis, {res.get('why')}.")  # type: ignore[attr-defined]
            return
        best = res["best"]
        txt = self._lk_curve_txt(best)
        cur = res.get("current")
        if heat_switch(res, active):
            total_before = self._lk_total()
            before = {v: self.vcurve(v) for v in VALVES if self.is_knx(v)}                 # type: ignore[attr-defined]
            heat["active"] = {"p0": best["p0"], "p1": best["p1"], "g": best["g"], "t": dt_util.utcnow().isoformat(),
                              "r2": res["r2"], "cur": cur}
            # 0.7.2: "voll erst ab" aus den Raumversuchen gilt nicht gegen die Wärmemenge. Die Versuche haben den
            # verspäteten Anstieg nach dem vorigen Öffnen für ihre Wirkung gehalten (29.12.: ELW bis 90 %), und am
            # Rücklauf zeigen 45 Stellschritte über 70 % kein zusätzliches Wasser (Protokoll bis 1.1.).
            # Geprüft und verworfen (1.1.): den Beweis dort behalten, wo ein Raum alles braucht. Am Raummodell hat die
            # gestreckte Kennlinie einem Raum mit mehreren Kreisen Wärme genommen (Tief 0,29 statt 0,11 K unter Soll):
            # der Stellplan verteilt dann Öffnung in einen Bereich, in dem kein Wasser mehr dazukommt.
            dropped = []
            for v in VALVES:
                entry = self.data["vcurve"].get(str(v)) or {}                              # type: ignore[attr-defined]
                low = entry.get("p1_min")
                if low and self.is_knx(v) and float(low["p"]) > float(best["p1"]):          # type: ignore[attr-defined]
                    dropped.append(f"V{v} {float(low['p']):.0f} %")
                    entry.pop("p1_min", None)
            for unit, st in (self.data.get("auto") or {}).items():
                st["u"] = None                                  # die Wirkung wird neu aus den Stellwerten gelesen
                self._floor_convert(unit, st, before, force=True)                          # type: ignore[attr-defined]
            total_after = self._lk_total()
            flow = ""
            if total_before is not None and total_after is not None:
                flow = (f" Der geschätzte Gesamtdurchfluss liest sich jetzt {total_after * 100:.0f} statt "
                        f"{total_before * 100:.0f} %, die Grenze bleibt, wie sie eingestellt ist.")
            was = "" if cur is None else f", die bisherigen Kennlinien zu {max(0.0, cur) * 100:.0f} %"
            self.log("Kennlinie", None,                                                                   # type: ignore[attr-defined]
                     f"Kennlinie aus der Wärmemenge gilt ab jetzt für alle Ventile mit Stellantrieb: {txt}. Sie erklärt "
                     f"die Wärmeleistung der Wärmepumpe auf neuen Stunden zu {res['r2'] * 100:.0f} %{was} "
                     f"({res['n']} Heizstunden über {res['days']:.0f} Tage). Grundstellungen und Haltepunkte sind "
                     f"umgerechnet, dadurch bewegt sich kein Ventil.{flow}"
                     + (f" „Voll erst ab“ aus den Raumversuchen entfällt ({', '.join(dropped)}): darüber zeigt die "
                        f"Wärmemenge keine zusätzliche Wärme." if dropped else ""))
            self.log("Lernen", None, f"Kennlinie aus der Wärmemenge entscheidet ab jetzt: {txt}.")         # type: ignore[attr-defined]
        elif not active and (old.get("best") != best or not old.get("ok")):
            self.log("Lernen", None,                                                                      # type: ignore[attr-defined]
                     f"Kennlinie aus der Wärmemenge läuft mit: am besten passt {txt} (Güte auf neuen Stunden "
                     f"{_de(res['r2'], 2)}, bisherige Kennlinien {_de(cur, 2) if cur is not None else 'noch ohne Vergleich'}). "
                     f"Noch nicht deutlich genug besser, um zu übernehmen.")
        fac, old_fac = res.get("factors"), old.get("factors")
        if fac and fac != old_fac:
            names = ", ".join(f"{self.unit_name(u)} {_de(f, 2)}" for u, f in fac.items())                # type: ignore[attr-defined]
            self.log("Lernen", None,                                                                      # type: ignore[attr-defined]
                     f"Eigener Faktor je Raum besteht die Prüfung an neuen Stunden (Güte {_de(res.get('factor_r2'), 2)} "
                     f"statt {_de(res['r2'], 2)}): {names}. Er wird in dieser Version nur mitgeschrieben.")

    @staticmethod
    def _lk_curve_txt(best: dict[str, float]) -> str:
        form = {0.5: "bauchig", 1.0: "gerade", 2.0: "gewölbt"}.get(float(best["g"]), f"Form {_de(best['g'], 2)}")
        return f"{form} von {best['p0']:.0f} bis {best['p1']:.0f} %"

    def _lk_total(self) -> float | None:
        """Estimated total flow 0..1 with the curves that hold right now."""
        tot = acc = 0.0
        for v in VALVES:
            if v in self.excluded() or not self.is_knx(v):                                 # type: ignore[attr-defined]
                continue
            pct = self.pct(v)                                                              # type: ignore[attr-defined]
            if pct is None:
                continue
            w = self.weight(v)                                                             # type: ignore[attr-defined]
            tot += w
            acc += w * self.vcurve(v).u(pct)                                               # type: ignore[attr-defined]
        return acc / tot if tot > 0 else None

    # ------------------------------------------------------------------ Anzeige und Protokoll

    def learn_view(self) -> dict[str, Any]:
        lk = self._lk()
        rooms = []
        now = dt_util.utcnow()
        for unit in self._lk_units():
            rooms.append({"unit": unit, "name": self.unit_name(unit),                      # type: ignore[attr-defined]
                          "resp": resp_view(lk["resp"].get(unit)), "hold": hold_view(lk["hold"].get(unit)),
                          "halt": self._lk_halt_show(unit, now)})
        heat = lk["heat"]
        res = heat.get("res") or {}
        act = heat.get("active")
        return {"rooms": rooms, "heat": {
            "active": bool(act), "curve": self._lk_curve_txt(act) if act else None,
            "best": self._lk_curve_txt(res["best"]) if res.get("best") else None,
            "r2": res.get("r2"), "current": res.get("current"), "none": res.get("none"), "n": res.get("n", 0),
            "days": res.get("days", 0), "need_n": HEAT_MIN_HOURS, "need_days": HEAT_MIN_DAYS, "why": res.get("why"),
        }}

    def _lk_halt_show(self, unit: str, now: datetime) -> dict[str, Any]:
        """Holding position for the panel: percent opening, days, the low of the last 24 h, the opening the valves
        are held at right now, and whether the valves can reach it at all."""
        room = self.unit_rooms(unit)[0]                                      # type: ignore[attr-defined]
        soll = self.data["soll"].get(room)
        view = self._lk_halt(unit, soll, now)
        valves = self.unit_valves(unit)                                      # type: ignore[attr-defined]
        low = self._lk_opening(unit, {v: self.min_pct(v) for v in valves}, cap=True)       # type: ignore[attr-defined]
        top = self._lk_opening(unit, {v: self.vcurve(v).p1 for v in valves}, cap=True)     # type: ignore[attr-defined]
        reach = ""
        if view["o"] is not None and low is not None and top is not None:
            reach = "min" if view["o"] < low - 0.02 else "max" if view["o"] > top + 0.02 else ""
        wf = ((self.data.get("auto") or {}).get(unit) or {}).get("wf") or {}
        want = wf.get("o") if wf.get("hold") is not None else None
        pct = lambda x: None if x is None else int(round(max(0.0, min(1.0, x)) * 100))  # noqa: E731
        return {"pct": pct(view["o"]), "n": view["n"], "same": view["same"], "tage": view["tage"], "src": view["src"],
                "reach": reach,
                "formel": bool(view["w"]), "checked": view["checked"], "min": pct(low), "max": pct(top),
                "low": None if view["low"] is None else round(view["low"], 1), "run": pct(view["run"]),
                "ziel": pct(want), "rueck": pct(wf.get("ret")), "jetzt": pct(self._lk_opening(unit, cap=True))}

    def _lk_head(self) -> list[str]:
        head = []
        for unit in self.units():                                                          # type: ignore[attr-defined]
            head += [f"{unit}_oeffnung", f"{unit}_antwort", f"{unit}_antwort_h", f"{unit}_antwort_aktiv",
                     f"{unit}_antwort_n", f"{unit}_antwort_fehler", f"{unit}_antwort_fehler_ohne",
                     f"{unit}_halte_n", f"{unit}_halte_fehler", f"{unit}_halte_fehler_ohne"]
        return head + ["wm_kennlinie", "wm_aktiv", "wm_guete", "wm_guete_bisher", "wm_guete_ohne", "wm_stunden"]

    def _lk_head2(self) -> list[str]:
        """0.7.2, appended at the very end: steps the response learner holds, 24-h low and throttle limit per room."""
        head = []
        for unit in self.units():                                                          # type: ignore[attr-defined]
            head += [f"{unit}_antwort_schritte", f"{unit}_tief24", f"{unit}_oeffnung24", f"{unit}_drossel_frei",
                     f"{unit}_drossel_grenze", f"{unit}_haltestellung", f"{unit}_halt_tage", f"{unit}_halt_median",
                     f"{unit}_halt_formel", f"{unit}_halt_formel_aktiv", f"{unit}_halt_geprueft", f"{unit}_halt_24h",
                     f"{unit}_halt_tief", f"{unit}_halt_ziel", f"{unit}_halt_rueck", f"{unit}_halt_am_soll",
                     f"{unit}_halt_rueck_frei"]
        return head + ["vorgeschichte"]

    def _lk_cols2(self) -> list[str]:
        lk = self._lk()
        row = []
        now = dt_util.utcnow()
        pct = lambda x: "" if x is None else _de(x * 100, 1)  # noqa: E731
        for unit in self.units():                                                          # type: ignore[attr-defined]
            wf = ((self.data.get("auto") or {}).get(unit) or {}).get("wf") or {}
            row += [str(len((lk["resp"].get(unit) or {}).get("rec") or [])), _de(wf.get("low"), 2),
                    "" if wf.get("mean") is None else _de(wf["mean"] * 100, 1),
                    "" if wf.get("allow") is None else _de(wf["allow"] * 100, 1),
                    "" if wf.get("u") is None else _de(wf["u"] * 100, 0)]
            rooms = self.unit_rooms(unit)                                                  # type: ignore[attr-defined]
            halt = self._lk_halt(unit, self.data["soll"].get(rooms[0]) if rooms else None, now)
            row += [pct(halt["o"]), str(halt["tage"]), pct(halt["plain"]), pct(halt["formula"]),
                    "1" if halt["w"] else "0", str(halt["checked"]), pct(halt["run"]), _de(halt["low"], 2),
                    pct(wf.get("o") if wf.get("hold") is not None else None), pct(wf.get("ret")),
                    str(halt["same"]) if halt["o"] is not None else "",
                    "" if wf.get("hold") is None else ("1" if wf.get("sure") else "0")]
        return row + [str((lk.get("boot") or {}).get("done") or "")]

    def _lk_cols(self) -> list[str]:
        lk = self._lk()
        row = []
        for unit in self.units():                                                          # type: ignore[attr-defined]
            r, h = resp_view(lk["resp"].get(unit)), hold_view(lk["hold"].get(unit))
            row += [_de(self._lk_opening(unit), 3), _de(None if r["gain"] is None else r["gain"] / 10, 3),
                    "" if r["lag"] is None else str(r["lag"]), "1" if r["active"] else "0", str(r["n"]),
                    _de(r["mae"], 2), _de(r["mae_base"], 2), str(h["points"]), _de(h["mae"], 3), _de(h["mae_base"], 3)]
        heat = lk["heat"]
        res = heat.get("res") or {}
        shown = heat.get("active") or res.get("best")
        row += ["" if not shown else f"{shown['p0']:.0f}/{shown['p1']:.0f}/{_de(shown['g'], 2)}",
                "1" if heat.get("active") else "0", _de(res.get("r2"), 3), _de(res.get("current"), 3),
                _de(res.get("none"), 3), str(res.get("n", ""))]
        return row

