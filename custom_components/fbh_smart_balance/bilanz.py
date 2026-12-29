"""Bilanz (0.7.0): wie viel Strom in die Heizung geht, woher er kommt und wie viel Wärme herauskommt.

Die App sammelt die Stundenwerte selbst (35 Tage). Strom und Wärme kommen aus Zählern, nicht aus Leistungen:
ein verpasster Messpunkt verliert so nichts. Der Netzanteil je Messpunkt ist Netzbezug / Hausverbrauch; was nicht
aus dem Netz kommt, kommt vom Dach (PV direkt oder aus dem Akku).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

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


BILANZ_COLS = ["netzanteil", "bilanz_strom_heute", "bilanz_netz_heute", "bilanz_waerme_heute"]
