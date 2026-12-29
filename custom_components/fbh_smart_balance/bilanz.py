"""Bilanz (0.7.0): wie viel Strom in die Heizung geht, woher er kommt und wie viel Wärme herauskommt.

Die App sammelt die Stundenwerte selbst (35 Tage). Strom und Wärme kommen aus Zählern, nicht aus Leistungen:
ein verpasster Messpunkt verliert so nichts. Der Netzanteil je Messpunkt ist Netzbezug / Hausverbrauch; was nicht
aus dem Netz kommt, kommt vom Dach (PV direkt oder aus dem Akku).

0.7.1: Die Stunden vor dem eigenen Sammeln kommen einmalig aus der Langzeitstatistik von Home Assistant
(Stundenwerte, bis 30 Tage zurück). Der Netzanteil ist dort das Stundenmittel Netzbezug / Hausverbrauch.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

BILANZ_KEEP_DAYS = 35
BILANZ_STROM = "sensor.heizung_gesamtverbrauch"                             # kWh, zählt durch
BILANZ_STROM_TAG = "sensor.heizung_verbrauch_tag"                           # kWh, beginnt täglich neu (Ersatz)
BILANZ_WAERME_TAG = "sensor.wh_statistik_evoblock_gesamt_energie_heute"     # kWh, Heizen + Warmwasser, täglich neu
BILANZ_IMPORT = "sensor.import_power"                                       # W, Bezug aus dem Netz
BILANZ_LOAD = "sensor.load_power"                                           # W, Verbrauch des Hauses
BILANZ_EXPORT = "sensor.export_power"                                       # W, Einspeisung (nur fürs Protokoll)
BILANZ_MAX_KWH_H = 6.0          # mehr kann die Heizung in einer Stunde nicht ziehen: größere Sprünge sind Zählerfehler
BILANZ_WAERME_MAX_KWH_H = 20.0
BILANZ_SHARE_KEEP_MIN = 15      # so lange gilt der letzte bekannte Netzanteil weiter, danach zählt alles als Netz
BILANZ_HIST_DAYS = 30           # so weit zurück werden Stundenwerte aus der Statistik von Home Assistant geholt
BILANZ_HIST_TRIES = 5           # so oft wird es versucht, wenn die Statistik nicht lesbar ist
BILANZ_HIST_RETRY_MIN = 30

MODES = (("1d", 1), ("7d", 7), ("30d", 30))


def counter_delta(prev: float | None, cur: float | None, daily: bool, gap_h: float, max_per_h: float) -> float:
    """Energy since the last sample from a counter. daily counters start again at midnight."""
    if prev is None or cur is None:
        return 0.0
    d = cur - prev
    if d < 0:
        d = cur if daily else 0.0       # neuer Tag: der Zähler steht bei dem, was seit Mitternacht kam
    return d if 0 <= d <= max_per_h * (gap_h + 0.25) else 0.0


def grid_share(imp: float | None, load: float | None) -> float | None:
    """Share of the house consumption that comes from the grid right now (0..1), None if unknown."""
    if imp is None or load is None:
        return None
    if load <= 0:
        return 1.0 if imp > 0 else 0.0
    return max(0.0, min(1.0, imp / load))


def hour_key(local: datetime) -> str:
    return local.strftime("%Y-%m-%dT%H")


def add(hours: dict[str, list[float]], key: str, strom: float, netz: float, waerme: float) -> None:
    row = hours.setdefault(key, [0.0, 0.0, 0.0])
    row[0] = round(row[0] + strom, 4)
    row[1] = round(row[1] + netz, 4)
    row[2] = round(row[2] + waerme, 3)


def prune(hours: dict[str, list[float]], today: datetime) -> None:
    first = (today - timedelta(days=BILANZ_KEEP_DAYS)).strftime("%Y-%m-%dT00")
    for key in [k for k in hours if k < first]:
        del hours[key]


def _stat_by_start(rows: list[dict[str, Any]] | None, field: str) -> dict[float, float]:
    out: dict[float, float] = {}
    for row in rows or []:
        start, val = row.get("start"), row.get(field)
        if isinstance(start, datetime):         # ältere Home-Assistant-Versionen liefern die Zeit statt Sekunden
            start = start.timestamp()
        if start is not None and val is not None:
            out[float(start)] = float(val)
    return out


def _stat_energy(by_start: dict[float, float], max_per_h: float) -> dict[float, float]:
    """Energy per hour from the change of a counter. After a gap the hour carries the gap (like the live counter)."""
    out: dict[float, float] = {}
    prev: float | None = None
    for start in sorted(by_start):
        gap_h = 1.0 if prev is None else min(24.0, max(1.0, (start - prev) / 3600))
        val = by_start[start]
        if 0 < val <= max_per_h * (gap_h + 0.25):
            out[start] = val
        prev = start
    return out


def from_statistics(stats: dict[str, list[dict[str, Any]]], key_of: Callable[[float], str]) -> dict[str, list[float]]:
    """Hourly rows from the long-term statistics: key -> [Strom, davon Netz, Wärme, Strom ohne bekannten Netzanteil]."""
    strom = _stat_energy(_stat_by_start(stats.get(BILANZ_STROM), "change"), BILANZ_MAX_KWH_H)
    if not strom:                                # kein durchzählender Zähler: der Tageszähler als Ersatz
        strom = _stat_energy(_stat_by_start(stats.get(BILANZ_STROM_TAG), "change"), BILANZ_MAX_KWH_H)
    waerme = _stat_energy(_stat_by_start(stats.get(BILANZ_WAERME_TAG), "change"), BILANZ_WAERME_MAX_KWH_H)
    imp = _stat_by_start(stats.get(BILANZ_IMPORT), "mean")
    load = _stat_by_start(stats.get(BILANZ_LOAD), "mean")
    out: dict[str, list[float]] = {}
    for start in sorted(set(strom) | set(waerme)):
        s, w = strom.get(start, 0.0), waerme.get(start, 0.0)
        share = grid_share(imp.get(start), load.get(start))
        row = out.setdefault(key_of(start), [0.0, 0.0, 0.0, 0.0])
        row[0] += s
        row[1] += s * (1.0 if share is None else share)     # unbekannt zählt als Netz, wie im laufenden Betrieb
        row[2] += w
        row[3] += s if share is None else 0.0
    return out


def merge_history(hours: dict[str, list[float]], hist: dict[str, list[float]]) -> dict[str, Any]:
    """Fill the hours before the app counted itself. Own values stay; only the first own hour (counted from the
    moment of the installation, so only in part) gives way when the statistics show more for it."""
    own_first = min(hours) if hours else None
    taken: list[str] = []
    strom = waerme = unknown = 0.0
    for key in sorted(hist):
        s, g, w, unk = hist[key]
        if own_first is not None and key > own_first:
            break
        if key == own_first and s <= hours[key][0]:
            break
        hours[key] = [round(s, 4), round(g, 4), round(w, 3)]
        taken.append(key)
        strom, waerme, unknown = strom + s, waerme + w, unknown + unk
    return {"n": len(taken), "first": taken[0] if taken else None,
            "strom": round(strom, 1), "waerme": round(waerme, 1), "unknown": round(unknown, 1)}


def _sum(rows: list[list[float]]) -> tuple[float, float, float]:
    return (sum(r[0] for r in rows), sum(r[1] for r in rows), sum(r[2] for r in rows))


def view(hours: dict[str, list[float]], now_local: datetime) -> dict[str, Any]:
    """What the Bilanz tab shows: today by the hour, the last 7 and 30 days by the day."""
    days: dict[str, list[list[float]]] = {}
    for key, row in hours.items():
        days.setdefault(key[:10], []).append(row)
    today = now_local.strftime("%Y-%m-%d")
    first = min(days) if days else today
    out: dict[str, Any] = {}
    for name, n in MODES:
        dates = [(now_local - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n - 1, -1, -1)]
        have = [d for d in dates if d in days]
        if n == 1:
            bars = []
            for h in range(24):
                row = hours.get(f"{today}T{h:02d}") or [0.0, 0.0, 0.0]
                bars.append([round(row[1], 2), round(max(0.0, row[0] - row[1]), 2)])
            strom, netz, waerme = _sum(days.get(today, []))
            rng, per, x = now_local.strftime("%d.%m."), "je Stunde", ["0 Uhr", "12 Uhr", "24 Uhr"]
        else:
            bars = []
            for d in dates:
                s, g, _ = _sum(days.get(d, []))
                bars.append([round(g, 1), round(max(0.0, s - g), 1)])
            strom, netz, waerme = _sum([r for d in have for r in days[d]])
            fmt = lambda d: f"{d[8:10]}.{d[5:7]}."  # noqa: E731
            if first > dates[0]:
                rng = f"seit {fmt(first)}"       # noch nicht so viele Tage gesammelt
            elif dates[0][5:7] == dates[-1][5:7]:
                rng = f"{dates[0][8:10]}.–{fmt(dates[-1])}"
            else:
                rng = f"{fmt(dates[0])}–{fmt(dates[-1])}"
            per, x = "je Tag", [fmt(dates[0]), fmt(dates[len(dates) // 2]), fmt(dates[-1])]
        pv = max(0.0, strom - netz)
        out[name] = {
            "range": rng, "per": per, "x": x, "bars": bars, "days": len(have), "want": n,
            "power": round(strom, 1), "grid": round(netz, 1), "pv": round(pv, 1), "heat": round(waerme, 1),
            "env": round(max(0.0, waerme - strom), 1),
            "az": round(waerme / strom, 1) if strom >= 0.5 and waerme > 0 else None,
            "pv_share": round(100 * pv / strom) if strom >= 0.1 else None,
        }
    return out


class BilanzMixin:
    """Collects the hourly energy values. Mixed into the Manager (uses its _num, data and log)."""

    data: dict[str, Any]

    def _bilanz_state(self) -> dict[str, Any]:
        b = self.data.setdefault("bilanz", {})
        b.setdefault("h", {})
        b.setdefault("last", {})
        return b

    def _bilanz_tick(self, now: datetime) -> None:
        b = self._bilanz_state()
        last = b["last"]
        prev_t = dt_util.parse_datetime(last.get("t") or "")
        gap_h = min(24.0, (now - prev_t).total_seconds() / 3600) if prev_t else 0.0
        strom, daily = self._num(BILANZ_STROM), False       # type: ignore[attr-defined]
        if strom is None:
            strom, daily = self._num(BILANZ_STROM_TAG), True  # type: ignore[attr-defined]
        waerme = self._num(BILANZ_WAERME_TAG)               # type: ignore[attr-defined]
        if last.get("sd") != daily:                         # Zählerquelle gewechselt: nicht voneinander abziehen
            last.pop("s", None)
        d_strom = counter_delta(last.get("s"), strom, daily, gap_h, BILANZ_MAX_KWH_H)
        d_waerme = counter_delta(last.get("w"), waerme, True, gap_h, BILANZ_WAERME_MAX_KWH_H)
        share = grid_share(self._num(BILANZ_IMPORT), self._num(BILANZ_LOAD))    # type: ignore[attr-defined]
        if share is None:
            st = dt_util.parse_datetime(last.get("share_t") or "")
            fresh = st is not None and now - st <= timedelta(minutes=BILANZ_SHARE_KEEP_MIN)
            share = float(last.get("share", 1.0)) if fresh else 1.0
        else:
            last["share"], last["share_t"] = round(share, 3), now.isoformat()
        last["used"] = round(share, 3)      # womit gerade gerechnet wird (fürs Protokoll)
        local = dt_util.as_local(now)
        if d_strom or d_waerme:
            add(b["h"], hour_key(local), d_strom, d_strom * share, d_waerme)
        if strom is not None:
            last["s"], last["sd"] = strom, daily
        if waerme is not None:
            last["w"] = waerme
        last["t"] = now.isoformat()
        if local.strftime("%Y-%m-%d") != last.get("pruned"):
            last["pruned"] = local.strftime("%Y-%m-%d")
            prune(b["h"], local)
        self._bilanz_hist_due(now)

    def _bilanz_hist_due(self, now: datetime) -> None:
        """0.7.1, once: the hours before the app counted itself, from Home Assistant's long-term statistics."""
        st = self._bilanz_state().setdefault("hist", {})
        if st.get("done") or getattr(self, "_bilanz_hist_busy", False):
            return
        last_try = dt_util.parse_datetime(st.get("try_t") or "")
        if last_try is not None and now - last_try < timedelta(minutes=BILANZ_HIST_RETRY_MIN):
            return
        st["try_t"], st["tries"] = now.isoformat(), int(st.get("tries", 0)) + 1
        self._bilanz_hist_busy = True
        self.hass.async_create_task(self._bilanz_hist_job(now), name=f"{DOMAIN}_bilanz_hist")  # type: ignore[attr-defined]

    async def _bilanz_hist_read(self, now: datetime) -> dict[str, list[dict[str, Any]]] | None:
        """Hourly statistics of the last 30 days. None: Home Assistant keeps no statistics (no recorder)."""
        hass = self.hass                                     # type: ignore[attr-defined]
        if "recorder" not in hass.config.components:
            return None
        from homeassistant.components.recorder import get_instance  # noqa: PLC0415 - nur wenn es den Recorder gibt
        from homeassistant.components.recorder.statistics import statistics_during_period  # noqa: PLC0415
        day0 = (dt_util.as_local(now) - timedelta(days=BILANZ_HIST_DAYS)).replace(hour=0, minute=0, second=0, microsecond=0)
        ids = {BILANZ_STROM, BILANZ_STROM_TAG, BILANZ_WAERME_TAG, BILANZ_IMPORT, BILANZ_LOAD}
        return await get_instance(hass).async_add_executor_job(
            statistics_during_period, hass, dt_util.as_utc(day0), now, ids, "hour",
            {"energy": "kWh", "power": "W"}, {"change", "mean"})

    async def _bilanz_hist_job(self, now: datetime) -> None:
        st = self._bilanz_state()["hist"]
        try:
            stats = await self._bilanz_hist_read(now)
        except Exception as err:  # noqa: BLE001 - die Statistik darf die App nie anhalten
            self._bilanz_hist_busy = False
            _LOGGER.warning("Bilanz: Statistik von Home Assistant nicht lesbar (Versuch %s): %s", st.get("tries"), err)
            if int(st.get("tries", 0)) >= BILANZ_HIST_TRIES:
                st["done"] = "fehler"
                self.log("System", None, "Bilanz: Die Statistik von Home Assistant war nicht lesbar "  # type: ignore[attr-defined]
                                         f"({type(err).__name__}). Ältere Werte fehlen, die Bilanz zählt ab der Installation.")
                self._save()                                 # type: ignore[attr-defined]
            return
        self._bilanz_hist_busy = False
        if stats is None:
            if int(st.get("tries", 0)) < BILANZ_HIST_TRIES:  # der Recorder kann beim Start noch fehlen: später noch einmal
                return
            st["done"] = "ohne"
            self.log("System", None, "Bilanz: Home Assistant führt keine Statistik (Recorder aus). "  # type: ignore[attr-defined]
                                     "Ältere Werte fehlen, die Bilanz zählt ab der Installation.")
            self._save()                                     # type: ignore[attr-defined]
            return
        hours = self._bilanz_state()["h"]
        key_of = lambda ts: hour_key(dt_util.as_local(dt_util.utc_from_timestamp(ts)))  # noqa: E731
        res = merge_history(hours, from_statistics(stats, key_of))
        st["done"] = "ok"
        st.update(res)
        if res["n"]:
            first = res["first"]
            text = (f"Bilanz: {res['n']} Stunden aus der Statistik von Home Assistant übernommen, ab "
                    f"{first[8:10]}.{first[5:7]}. {first[11:13]} Uhr: {_de(res['strom'], 1)} kWh Strom, "
                    f"{_de(res['waerme'], 1)} kWh Wärme. Der Netzanteil ist dort das Stundenmittel.")
            if res["unknown"] >= 0.1:
                text += (f" Für {_de(res['unknown'], 1)} kWh davon fehlt der Netzanteil in der Statistik, "
                         f"sie zählen als Netz.")
        else:
            text = ("Bilanz: In der Statistik von Home Assistant stehen keine älteren Stundenwerte der Heizung. "
                    "Die Bilanz zählt ab der Installation.")
        self.log("System", None, text)                       # type: ignore[attr-defined]
        self._save()                                         # type: ignore[attr-defined]

    def bilanz_view(self) -> dict[str, Any]:
        return view(self._bilanz_state()["h"], dt_util.as_local(dt_util.utcnow()))

    def _bilanz_cols(self) -> list[str]:
        """Protocol: grid share now and today's sums (Strom, davon Netz, Wärme)."""
        b = self._bilanz_state()
        today = dt_util.as_local(dt_util.utcnow()).strftime("%Y-%m-%d")
        rows = [r for k, r in b["h"].items() if k.startswith(today)]
        s, g, w = _sum(rows)
        share = b["last"].get("used")
        de = lambda x, d: f"{x:.{d}f}".replace(".", ",")  # noqa: E731
        return ["" if share is None else de(float(share) * 100, 0), de(s, 2), de(g, 2), de(w, 1)]


def _de(x: float, digits: int) -> str:
    return f"{x:.{digits}f}".replace(".", ",")


BILANZ_COLS = ["netzanteil", "bilanz_strom_heute", "bilanz_netz_heute", "bilanz_waerme_heute"]
