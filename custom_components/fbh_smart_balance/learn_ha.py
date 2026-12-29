"""Lernkern im Betrieb (0.7.0): hängt die Lerner aus learn.py an Messwerte, Protokoll und Regelung.

Alles hier läuft neben der Automatik her. Ein Fehler in einem Lerner darf sie nie anhalten: die Aufrufe aus dem
Manager sind abgesichert. Ein Lerner entscheidet erst mit, wenn er auf neuen Daten besser war (learn.Score).
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta
import logging
from statistics import mean
from typing import Any, Callable

from homeassistant.util import dt as dt_util

from .const import DOMAIN, EXTRA_SENSORS, EXTRA_SENSORS_4, VALVES
from .control import FALLBACK_GAIN_U, Curve
from .learn import (
    HEAT_MIN_DAYS,
    HEAT_MIN_HOURS,
    RESP_H,
    RESP_LAGS,
    RESP_MIN_REC,
    RESP_MIN_STEP,
    RESP_TREND_H,
    heat_learn,
    heat_switch,
    hold_add,
    hold_new,
    hold_view,
    resp_add,
    resp_new,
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
HOLD_BLOCK_H = 6                # ein Haltepunkt ist ein so langer ruhiger Block
HOLD_BAND_K = 0.2               # Raum im Mittel so nah am Soll und so wenig Bewegung im Block
HOLD_OPEN_SPAN = 0.08           # Öffnung im Block höchstens so weit auseinander
ENT_HEAT_W = next(e for n, e, _ in EXTRA_SENSORS if n == "wp_waermeleistung")       # Wärmeleistung der Wärmepumpe [W]
ENT_WEICHE = next(e for n, e, _ in EXTRA_SENSORS_4 if n == "weiche")                # Temperatur, die in den Boden geht


def _de(x: float | None, d: int = 1, sign: bool = False) -> str:
    if x is None:
        return ""
    return (f"{x:+.{d}f}" if sign else f"{x:.{d}f}").replace(".", ",")


class LearnMixin:
    """Mixed into the Manager. Uses its data, log, units, valves, curves and the hourly history."""

    data: dict[str, Any]

    # ------------------------------------------------------------------ state

    def _lk(self) -> dict[str, Any]:
        lk = self.data.setdefault(LK_KEY, {})
        for key in ("resp", "hold", "heat", "steps"):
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

    def _lk_opening(self, unit: str, pcts: dict[int, float] | None = None) -> float | None:
        """Opening of a room 0..1: percent of its valves weighted by design flow. Means the same under every curve."""
        valves = self.unit_valves(unit)                                      # type: ignore[attr-defined]
        tot = acc = 0.0
        for v in valves:
            pct = self.pct(v) if pcts is None else pcts.get(v)               # type: ignore[attr-defined]
            if pct is None:
                return None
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
                     f"umgerechnet, dadurch bewegt sich kein Ventil.{flow}")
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
        for unit in self._lk_units():
            rooms.append({"unit": unit, "name": self.unit_name(unit),                      # type: ignore[attr-defined]
                          "resp": resp_view(lk["resp"].get(unit)), "hold": hold_view(lk["hold"].get(unit))})
        heat = lk["heat"]
        res = heat.get("res") or {}
        act = heat.get("active")
        return {"rooms": rooms, "heat": {
            "active": bool(act), "curve": self._lk_curve_txt(act) if act else None,
            "best": self._lk_curve_txt(res["best"]) if res.get("best") else None,
            "r2": res.get("r2"), "current": res.get("current"), "none": res.get("none"), "n": res.get("n", 0),
            "days": res.get("days", 0), "need_n": HEAT_MIN_HOURS, "need_days": HEAT_MIN_DAYS, "why": res.get("why"),
        }}

    def _lk_head(self) -> list[str]:
        head = []
        for unit in self.units():                                                          # type: ignore[attr-defined]
            head += [f"{unit}_oeffnung", f"{unit}_antwort", f"{unit}_antwort_h", f"{unit}_antwort_aktiv",
                     f"{unit}_antwort_n", f"{unit}_antwort_fehler", f"{unit}_antwort_fehler_ohne",
                     f"{unit}_halte_n", f"{unit}_halte_fehler", f"{unit}_halte_fehler_ohne"]
        return head + ["wm_kennlinie", "wm_aktiv", "wm_guete", "wm_guete_bisher", "wm_guete_ohne", "wm_stunden"]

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

