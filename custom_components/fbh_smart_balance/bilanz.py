"""Bilanz (0.7.0): wie viel Strom in die Heizung geht, woher er kommt und wie viel Wärme herauskommt.

Die App sammelt die Stundenwerte selbst (35 Tage). Strom und Wärme kommen aus Zählern, nicht aus Leistungen:
ein verpasster Messpunkt verliert so nichts. Der Netzanteil je Messpunkt ist Netzbezug / Hausverbrauch; was nicht
aus dem Netz kommt, kommt vom Dach (PV direkt oder aus dem Akku).

0.7.1: Die Stunden vor dem eigenen Sammeln kommen einmalig aus der Langzeitstatistik von Home Assistant
(Stundenwerte, bis 30 Tage zurück). Der Netzanteil ist dort das Stundenmittel Netzbezug / Hausverbrauch.

0.7.2: Das Hausnetz oben im Reiter: sechs Achsen, außen ist besser. Arbeitszahl und Strom vom Dach kommen aus den
Stundenwerten oben. Dazu hält die App je Tag, was sie ohnehin zählt: je Raum die Messpunkte unter und über dem
Regelband und die Stellschritte, und die Starts des Verdichters. Die Tage vor dem Update zählt sie einmalig aus dem
eigenen Protokoll nach, auf dieselbe Art.
"""
from __future__ import annotations

from collections.abc import Callable
import csv
from datetime import datetime, timedelta
import logging
import os
from typing import Any

from homeassistant.util import dt as dt_util

from .const import DOMAIN, SAMPLE_MINUTES, WARM_EXTRA_K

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

# Hausnetz (0.7.2): was auf einer Achse die Mitte und was außen ist. Prozentwerte laufen von 0 bis 100.
NET_AZ = (2.0, 7.0)             # Arbeitszahl
NET_STEPS = (60.0, 0.0)         # Stellschritte je Tag, alle Räume zusammen
NET_STARTS = (26.0, 2.0)        # Verdichterstarts je Tag
NET_TOP = 3                     # so viele Räume nennt die Erklärung einer Achse
NET_HIST_TRIES = 3              # Vortage aus dem Protokoll: so oft versucht ...
NET_HIST_RETRY_MIN = 30         # ... im Abstand von so vielen Minuten
NET_COLS = ["hausnetz_nicht_kalt", "hausnetz_nicht_warm", "hausnetz_schritte"]      # Protokoll: heute bis jetzt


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


def net_pct(value: float | None, lo: float, hi: float) -> float | None:
    """Length on an axis of the house web: 0 at lo (centre), 100 at hi (outer ring). None stays None."""
    if value is None:
        return None
    return round(max(0.0, min(100.0, 100.0 * (value - lo) / (hi - lo))), 1)


def _csv_num(text: str) -> float | None:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


def net_days_from_csv(path: str, units: dict[str, dict[str, Any]], tol: float, warm: float,
                      first: str = "") -> dict[str, dict[str, Any]]:
    """Day figures from the protocol file, counted the way the app counts them while it runs (days from first on).

    units: {unit: {"rooms": [slug, …], "name": name in the protocol, "auto": column that says the automatic is on}}.
    Per day {"u": {unit: [samples, below the band, above the band, steps]}, "c": [starts, running seconds] or None,
    "a": [sum of the outside temperature, samples] or None}.
    A measuring line counts for a unit when its automatic is on and no room of it is aired or paused; the first
    room with temperature and Soll leads. A step is an "Automatik" line that names the new Stellwert.
    Checked against the daily lines the app wrote in the house (protocol up to 1.1.): steps equal on all 171 room-days
    from 13.12. to 31.12., minutes below and above the band equal on all 36 room-days since the app counts them
    (28.12. to 31.12.), compressor starts equal on all 5 days.
    """
    out: dict[str, dict[str, Any]] = {}
    if not os.path.exists(path):
        return out
    by_name = {u["name"]: unit for unit, u in units.items()}
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=";")
        head = next(reader, None)
        if not head:
            return out
        idx = {name: i for i, name in enumerate(head)}

        def get(row: list[str], name: str) -> str:
            i = idx.get(name)
            return row[i] if i is not None and i < len(row) else ""

        for row in reader:
            date = get(row, "zeit")[:10]
            if len(date) != 10 or date < first:
                continue
            typ = get(row, "typ")
            if typ == "Messung":
                day = out.setdefault(date, {"u": {}, "c": None, "a": None})
                aussen = _csv_num(get(row, "aussen"))
                if aussen is not None:
                    a = day["a"] or [0.0, 0]
                    day["a"] = [a[0] + aussen, a[1] + 1]
                for unit, u in units.items():
                    if get(row, u["auto"]) != "1":
                        continue
                    if any(get(row, f"{r}_lueften") == "1" or get(row, f"{r}_pause") not in ("", "0") for r in u["rooms"]):
                        continue
                    dev = None
                    for r in u["rooms"]:
                        ist, soll = _csv_num(get(row, f"{r}_ist")), _csv_num(get(row, f"{r}_soll"))
                        if ist is not None and soll is not None:
                            dev = ist - soll
                            break
                    if dev is None:
                        continue
                    e = day["u"].setdefault(unit, [0, 0, 0, 0])
                    e[0] += 1
                    e[1] += dev < -tol - 1e-9
                    e[2] += dev > warm + 1e-9
                starts = _csv_num(get(row, "verdichter_starts_heute"))
                if starts is not None:
                    run = _csv_num(get(row, "verdichter_laufzeit_heute")) or 0.0       # Minuten
                    c = day["c"] or [0, 0.0]
                    day["c"] = [max(c[0], int(starts)), max(c[1], run * 60.0)]
            elif typ == "Automatik":
                unit = by_name.get(get(row, "raum"))
                text = get(row, "text")
                if unit and "Stellwert " in text and "→" in text:
                    out.setdefault(date, {"u": {}, "c": None, "a": None})["u"].setdefault(unit, [0, 0, 0, 0])[3] += 1
    return out


def net_merge(days: dict[str, dict[str, Any]], hist: dict[str, dict[str, Any]], today: str, first: str) -> dict[str, Any]:
    """Fills what the store lacks for the days first..yesterday. What the app counted itself stays.

    Rooms and compressor of today are not touched: the app has counted them all day, also before the update.
    The outside temperature is new in 0.7.2, so today takes the protocol when that has seen more of the day.
    """
    n_u = n_c = 0
    dates = []
    for date in sorted(hist):
        if not (first <= date <= today):
            continue
        src, have = hist[date], days.get(date) or {}
        a = src.get("a")
        if a and a[1] > int((have.get("a") or [0, 0])[1]):
            days.setdefault(date, {})["a"] = [round(float(a[0]), 2), int(a[1])]
        if date == today:
            continue
        took = False
        if src.get("u") and not have.get("u"):
            days.setdefault(date, {})["u"] = {u: [int(x) for x in e] for u, e in src["u"].items()}
            n_u, took = n_u + 1, True
        if src.get("c") and not have.get("c"):
            days.setdefault(date, {})["c"] = [int(src["c"][0]), round(float(src["c"][1]))]
            n_c, took = n_c + 1, True
        if took:
            dates.append(date)
    return {"n": len(dates), "rooms": n_u, "comp": n_c, "first": dates[0] if dates else None}


def net_prune(days: dict[str, dict[str, Any]], today: datetime) -> None:
    first = (today - timedelta(days=BILANZ_KEEP_DAYS)).strftime("%Y-%m-%d")
    for key in [k for k in days if k < first]:
        del days[key]


def net_view(days: dict[str, dict[str, Any]], dates: list[str], frac: float, foreign: set[str], names: dict[str, str],
             az: float | None, pv_share: float | None, minutes: float) -> dict[str, Any]:
    """The six axes for the days in dates (oldest first, the last one is today and counts with frac of a day).

    Rooms heated by neighbours (foreign) do not count for "never too cold" and "not too warm": their valves do not
    decide how warm they are. Steps count for every room. For one day the counts stand as they are ("today so
    far"), for several days they are per day. minutes: length of one sample.
    """
    cn = cold = hot = steps = starts = nu = nc = an = 0
    run = du = dc = asum = 0.0
    per: dict[str, list[int]] = {}
    for i, date in enumerate(dates):
        day = days.get(date) or {}
        w = frac if i == len(dates) - 1 else 1.0
        if day.get("a"):
            asum, an = asum + float(day["a"][0]), an + int(day["a"][1])
        if day.get("u"):
            du += w
            nu += 1
            for unit, e in day["u"].items():
                p = per.setdefault(unit, [0, 0, 0])
                steps += int(e[3])
                p[2] += int(e[3])
                if unit in foreign:
                    continue
                cn, cold, hot = cn + int(e[0]), cold + int(e[1]), hot + int(e[2])
                p[0] += int(e[1])
                p[1] += int(e[2])
        if day.get("c"):
            dc += w
            nc += 1
            starts += int(day["c"][0])
            run += float(day["c"][1])
    one = len(dates) == 1
    kalt = None if not cn else round(100.0 * (1.0 - cold / cn))
    warm = None if not cn else round(100.0 * (1.0 - hot / cn))
    v_steps = None if not du else (float(steps) if one else round(steps / du, 1))
    v_starts = None if not dc else (float(starts) if one else round(starts / dc, 1))
    run_h = None if not dc else round(run / 3600.0 if one else run / 3600.0 / dc, 1)

    order = {u: i for i, u in enumerate(names)}        # bei gleichem Wert in der Reihenfolge, in der die App die Räume zeigt

    def top(i: int, as_hours: bool) -> list[list[Any]]:
        rows = sorted(((v[i], u) for u, v in per.items() if v[i] > 0 and (i == 2 or u not in foreign)),
                      key=lambda x: (-x[0], order.get(x[1], len(order)), x[1]))
        return [[names.get(u, u), round(v * minutes / 60.0, 1) if as_hours else v] for v, u in rows[:NET_TOP]]

    return {
        "vals": {"az": az, "pv": pv_share, "kalt": kalt, "warm": warm, "steps": v_steps, "starts": v_starts},
        "pct": [net_pct(az, *NET_AZ), None if pv_share is None else float(max(0, min(100, pv_share))),
                None if kalt is None else float(kalt), None if warm is None else float(warm),
                net_pct(v_steps, *NET_STEPS), net_pct(v_starts, *NET_STARTS)],
        "tage": {"u": nu, "c": nc, "want": len(dates)}, "je_tag": not one, "run_h": run_h,
        "aussen": round(asum / an, 1) if an else None,
        "top": {"kalt": top(0, True), "warm": top(1, True), "steps": top(2, False)},
    }


class BilanzMixin:
    """Collects the hourly energy values. Mixed into the Manager (uses its _num, data and log)."""

    data: dict[str, Any]

    def _bilanz_state(self) -> dict[str, Any]:
        b = self.data.setdefault("bilanz", {})
        b.setdefault("h", {})
        b.setdefault("last", {})
        b.setdefault("d", {})               # 0.7.2: Tageswerte für das Hausnetz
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
            net_prune(b["d"], local)
        aussen = self.outdoor()                             # type: ignore[attr-defined]
        if aussen is not None:                              # 0.7.2: Tagesmittel außen, damit die Arbeitszahl vergleichbar wird
            a = b["d"].setdefault(local.strftime("%Y-%m-%d"), {}).setdefault("a", [0.0, 0])
            a[0], a[1] = round(float(a[0]) + float(aussen), 2), int(a[1]) + 1
        self._bilanz_hist_due(now)
        self._net_hist_due(now)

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
        local = dt_util.as_local(dt_util.utcnow())
        out = view(self._bilanz_state()["h"], local)
        try:
            self._net_into(out, local)
        except Exception:  # noqa: BLE001 - das Netz darf die Bilanz darunter nie verhindern
            _LOGGER.exception("FBH Smart Balance: Hausnetz")
        return out

    # ------------------------------------------------------------------ Hausnetz (0.7.2)

    def _net_units(self) -> dict[str, dict[str, Any]]:
        return {unit: {"rooms": list(self.unit_rooms(unit)), "name": self.unit_name(unit),    # type: ignore[attr-defined]
                       "auto": f"{unit}_automatik"} for unit in self.units()}                  # type: ignore[attr-defined]

    def _net_band(self) -> tuple[float, float]:
        """(below Soll by more than this = too cold, above Soll by more than this = too warm), as the daily lines."""
        tol = float(self.settings["tolerance"])                                               # type: ignore[attr-defined]
        return tol, tol + WARM_EXTRA_K

    def _net_day_units(self, date: str | None) -> None:
        """A day is over: keep what the automatic counted per room (called before the counters start again)."""
        units = self._net_counts()
        if date and units:
            self._bilanz_state()["d"].setdefault(date, {})["u"] = units

    def _net_day_comp(self, c: dict[str, Any]) -> None:
        if c.get("date") and (c.get("on") is not None or c.get("starts") or c.get("run_s")):
            self._bilanz_state()["d"].setdefault(c["date"], {})["c"] = [
                int(c.get("starts") or 0), round(min(float(c.get("run_s") or 0.0), 86400.0))]

    def _net_counts(self) -> dict[str, list[int]]:
        day = self.data.get("day") or {}
        out = {}
        for unit in self.units():                                                             # type: ignore[attr-defined]
            d = day.get(unit)
            if isinstance(d, dict) and (d.get("cn") or d.get("steps")):
                out[unit] = [int(d.get("cn") or 0), int(d.get("cold") or 0), int(d.get("warm") or 0), int(d.get("steps") or 0)]
        return out

    def _net_days(self, today: str) -> dict[str, dict[str, Any]]:
        """The stored days, with today as it stands right now."""
        days = dict(self._bilanz_state()["d"])
        live: dict[str, Any] = {}
        if (self.data.get("day") or {}).get("date") == today:
            units = self._net_counts()
            if units:
                live["u"] = units
        c = self.data.get("comp") or {}
        if c.get("date") == today and c.get("on") is not None:
            live["c"] = [int(c.get("starts") or 0), float(c.get("run_s") or 0.0)]
        if live:
            days[today] = {**(days.get(today) or {}), **live}
        return days

    def _net_into(self, out: dict[str, Any], local: datetime) -> None:
        today = local.strftime("%Y-%m-%d")
        days = self._net_days(today)
        frac = max(1.0 / 24.0, min(1.0, (local.hour * 3600 + local.minute * 60 + local.second) / 86400.0))
        foreign = {u for u in self.units() if any(self.foreign(r) for r in self.unit_rooms(u))}  # type: ignore[attr-defined]
        names = {u: self.unit_name(u) for u in self.units()}                                   # type: ignore[attr-defined]
        tol, warm = self._net_band()
        for name, n in MODES:
            m = out.get(name)
            if not isinstance(m, dict):
                continue
            dates = [(local - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n - 1, -1, -1)]
            m["net"] = net_view(days, dates, frac, foreign, names, m.get("az"), m.get("pv_share"), float(SAMPLE_MINUTES))
            # band: ab wie viel K unter / über Soll ein Messpunkt als zu kalt / zu warm zählt
            m["net"].update({"band": [round(tol, 2), round(warm, 2)],
                             "skala": {"az": list(NET_AZ), "steps": list(NET_STEPS), "starts": list(NET_STARTS)}})

    def _net_hist_due(self, now: datetime) -> None:
        """Once: the days before the update, counted from the protocol file the way the app counts them itself."""
        st = self._bilanz_state().setdefault("dh", {})
        if st.get("done") or getattr(self, "_net_hist_busy", False):
            return
        last_try = dt_util.parse_datetime(st.get("try_t") or "")
        if last_try is not None and now - last_try < timedelta(minutes=NET_HIST_RETRY_MIN):
            return
        st["try_t"], st["tries"] = now.isoformat(), int(st.get("tries", 0)) + 1
        self._net_hist_busy = True
        self.hass.async_create_task(self._net_hist_job(now), name=f"{DOMAIN}_hausnetz")       # type: ignore[attr-defined]

    async def _net_hist_job(self, now: datetime) -> None:
        st = self._bilanz_state()["dh"]
        try:
            path, _tz = self._protocol_path()                                                 # type: ignore[attr-defined]
            tol, warm = self._net_band()
            local = dt_util.as_local(now)
            first = (local - timedelta(days=BILANZ_KEEP_DAYS)).strftime("%Y-%m-%d")
            hist = await self.hass.async_add_executor_job(                                    # type: ignore[attr-defined]
                net_days_from_csv, path, self._net_units(), tol, warm, first)
            res = net_merge(self._bilanz_state()["d"], hist, local.strftime("%Y-%m-%d"), first)
            st["done"] = "ok"
            st.update(res)
            if res["n"]:
                f = res["first"]
                self.log("System", None,                                                      # type: ignore[attr-defined]
                         f"Bilanz: Tageswerte für das Hausnetz aus dem Protokoll nachgezählt, {res['n']} Tage ab "
                         f"{f[8:10]}.{f[5:7]}. (Zeit unter und über dem Regelband und Stellschritte für {res['rooms']} Tage, "
                         f"Verdichterstarts für {res['comp']} Tage).")
            self._save()                                                                      # type: ignore[attr-defined]
        except Exception as err:  # noqa: BLE001 - die Vortage dürfen die App nie anhalten
            _LOGGER.warning("Bilanz: Tageswerte aus dem Protokoll (Versuch %s): %s", st.get("tries"), err)
            if int(st.get("tries", 0)) >= NET_HIST_TRIES and not st.get("done"):
                st["done"] = "fehler"
                self.log("System", None, "Bilanz: Die Tageswerte für das Hausnetz ließen sich nicht aus dem Protokoll "  # type: ignore[attr-defined]
                                         f"nachzählen ({type(err).__name__}). Das Netz zählt ab jetzt.")
                self._save()                                                                  # type: ignore[attr-defined]
        finally:
            self._net_hist_busy = False

    def _net_cols(self) -> list[str]:
        """Protocol: today so far. Share of the room time not below / not above the band, and the steps of all rooms."""
        local = dt_util.as_local(dt_util.utcnow())
        today = local.strftime("%Y-%m-%d")
        foreign = {u for u in self.units() if any(self.foreign(r) for r in self.unit_rooms(u))}  # type: ignore[attr-defined]
        v = net_view(self._net_days(today), [today], 1.0, foreign, {}, None, None, float(SAMPLE_MINUTES))["vals"]
        return ["" if v["kalt"] is None else str(v["kalt"]), "" if v["warm"] is None else str(v["warm"]),
                "" if v["steps"] is None else str(int(v["steps"]))]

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
