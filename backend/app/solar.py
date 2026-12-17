"""GivEnergy history: the day graph on the Home page and solar figures on the Costs page.

GivEnergy readings (solar, battery, grid and home power, battery charge and the
inverter's daily counters) are stored as a time series, one row per reading. The
day graph averages them into five-minute buckets. Self-used solar is solar
generation minus what was exported at the same moment, integrated over time and
priced at the import rate of each half-hour, the cost it avoided.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from .plugins.store import PluginStore

LONDON = ZoneInfo("Europe/London")
POWER = ("solar_power_w", "battery_power_w", "grid_power_w", "home_power_w")
LEVELS = ("battery_soc_pct",)
COUNTERS = ("x-givenergy-solar_today_kwh", "x-givenergy-import_today_kwh", "x-givenergy-export_today_kwh",
            "x-givenergy-home_today_kwh", "x-givenergy-battery_charge_today_kwh",
            "x-givenergy-battery_discharge_today_kwh")
BUCKET = timedelta(minutes=5)
# A gap longer than this between readings is not filled in when adding up energy.
MAX_GAP = timedelta(minutes=10)
HALF_HOUR = timedelta(minutes=30)


def local_midnight(day: date) -> datetime:
    return datetime.combine(day, time(0), LONDON).astimezone(timezone.utc)


def day_series(household_id: int, day: date, store: PluginStore | None = None) -> dict:
    """Five-minute averages of power and battery charge for one London day, with the day's totals."""
    store = store or PluginStore()
    start, end = local_midnight(day), local_midnight(day + timedelta(days=1))
    rows = store.readings_between(household_id, (*POWER, *LEVELS, *COUNTERS), start, end)
    first = store.first_reading_at(household_id, POWER)
    buckets: dict[int, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    totals: dict[str, float] = {}
    for row in rows:
        if row["metric"] in COUNTERS:
            # Daily counters only grow, then reset at midnight; the latest value is the day's total.
            totals[row["metric"].removeprefix("x-givenergy-")] = row["value"]
            continue
        index = int((row["observed_at"] - start) / BUCKET)
        buckets[index][row["metric"]].append(row["value"])
    points = [{"at": (start + BUCKET * index).isoformat(),
               **{metric: round(sum(values) / len(values), 1) for metric, values in sorted(metrics.items())}}
              for index, metrics in sorted(buckets.items())]
    return {"date": day.isoformat(), "from": start.isoformat(), "to": end.isoformat(),
            "available": bool(points), "points": points, "totals": {k: round(v, 2) for k, v in totals.items()},
            "first_date": first.astimezone(LONDON).date().isoformat() if first else None}


def _power_steps(rows: list[dict]):
    """(time, seconds until the next reading, values so far) for readings ordered by time."""
    by_time: dict[datetime, dict[str, float]] = defaultdict(dict)
    for row in rows:
        by_time[row["observed_at"]][row["metric"]] = by_time[row["observed_at"]].get(row["metric"], 0.0) + row["value"]
    times = sorted(by_time)
    current: dict[str, float] = {}
    for here, after in zip(times, times[1:]):
        current = {**current, **by_time[here]}
        gap = after - here
        if gap <= MAX_GAP:
            yield here, gap.total_seconds(), current


def solar_between(household_id: int, start: datetime, end: datetime, store: PluginStore | None = None,
                  pricer=None) -> dict:
    """Solar generated, used at home and exported, battery charge and discharge, and the import cost solar avoided."""
    store = store or PluginStore()
    rows = store.readings_between(household_id, ("solar_power_w", "grid_power_w", "battery_power_w"), start, end)
    if not any(row["metric"] == "solar_power_w" for row in rows):
        return {"connected": False, "from": start.isoformat(), "to": end.isoformat()}
    generated = exported = charged = discharged = 0.0
    self_used: dict[datetime, float] = defaultdict(float)
    for at, seconds, values in _power_steps(rows):
        hours = seconds / 3600
        solar = max(0.0, values.get("solar_power_w", 0.0))
        export = max(0.0, -values.get("grid_power_w", 0.0))
        battery = values.get("battery_power_w", 0.0)
        generated += solar * hours / 1000
        exported += export * hours / 1000
        charged += max(0.0, -battery) * hours / 1000
        discharged += max(0.0, battery) * hours / 1000
        slot = start + HALF_HOUR * int((at - start) / HALF_HOUR)
        self_used[slot] += max(0.0, solar - export) * hours / 1000
    if pricer is None:
        from .heating import OctopusPricer
        pricer = OctopusPricer(household_id)
    avoided = Decimal(0)
    unpriced = 0.0
    for slot, kwh in self_used.items():
        if kwh <= 0:
            continue
        rate = pricer.pence(slot, slot + HALF_HOUR)
        if rate is None:
            unpriced += kwh
        else:
            avoided += Decimal(str(kwh)) * rate / 100
    used = sum(self_used.values())
    return {
        "connected": True, "from": start.isoformat(), "to": end.isoformat(),
        "generated_kwh": round(generated, 2), "self_used_kwh": round(used, 2), "exported_kwh": round(exported, 2),
        "self_use_pct": round(used / generated * 100) if generated >= 0.05 else None,
        "battery_charged_kwh": round(charged, 2), "battery_discharged_kwh": round(discharged, 2),
        "avoided_gbp": float(round(avoided, 2)) if used - unpriced > 0 or used == 0 else None,
        "unpriced_kwh": round(unpriced, 2),
        "through": max(row["observed_at"] for row in rows).isoformat(),
    }


def grid_halfhours(household_id: int, start: datetime, end: datetime, store: PluginStore | None = None) -> dict:
    """Grid import and export (kWh) per half-hour from GivEnergy grid power, keyed by slot start (UTC)."""
    store = store or PluginStore()
    rows = store.readings_between(household_id, ("grid_power_w",), start, end)
    slots: dict[datetime, dict[str, float]] = defaultdict(lambda: {"import_kwh": 0.0, "export_kwh": 0.0, "seconds": 0.0})
    for at, seconds, values in _power_steps(rows):
        grid = values.get("grid_power_w", 0.0)
        slot = slots[start + HALF_HOUR * int((at - start) / HALF_HOUR)]
        slot["import_kwh"] += max(0.0, grid) * seconds / 3600 / 1000
        slot["export_kwh"] += max(0.0, -grid) * seconds / 3600 / 1000
        slot["seconds"] += seconds
    return dict(slots)
