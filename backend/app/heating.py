"""Heat pump summary for the Heating page, built from plugin readings.

Live values are the newest readings; daily totals add up hourly energy readings
(heat_pump_electric_kwh, heat_pump_heat_kwh) from any plugin. Cost prices each
hour's electricity at the household's Octopus import rate, assuming use is even
across the hour's two half-hours. Hours without a known rate stay unpriced.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from .plugins.store import PluginStore

LONDON = ZoneInfo("Europe/London")
STALE_AFTER = timedelta(hours=1)
ENERGY = ("heat_pump_electric_kwh", "heat_pump_heat_kwh")
MODES = {"heating": "Heating", "domestic_hot_water": "Hot water", "cooling": "Cooling"}


def _local_midnight(day: date) -> datetime:
    return datetime.combine(day, time(0), LONDON).astimezone(timezone.utc)


def _labels(store: PluginStore, household_id: int, plugin_ids: set[str]) -> dict[tuple[str, str], str]:
    labels = {}
    for plugin_id in plugin_ids:
        names = store.state(household_id, plugin_id).get("device_labels") or {}
        if isinstance(names, dict):
            labels.update({(plugin_id, device): name for device, name in names.items()})
    return labels


def _mode(device_id: str) -> str:
    suffix = device_id.rsplit(":", 1)[-1] if ":" in device_id else ""
    return MODES.get(suffix, "Other")


class OctopusPricer:
    """Import rate per half-hour from stored Octopus rates (pence per kWh, inc VAT)."""

    def __init__(self, household_id: int):
        from .integrations.octopus_platform.discovery import selected_points
        from .integrations.octopus_platform.policy import RateIndex
        from .integrations.octopus_platform.store import Store
        store = Store(household_id)
        self.config = store.get("config", default={}) or {}
        self.points = [p for p in selected_points(store.get("properties", default=[]) or [], self.config) if not p["is_export"]]
        rows = store.rows("rate")
        self.rates = RateIndex(rows) if rows else None

    def pence(self, start: datetime, end: datetime) -> Decimal | None:
        from .integrations.octopus_platform.policy import agreement_at, meter_rate
        if self.rates is None or len(self.points) != 1:
            return None
        tariff = agreement_at(self.points[0], start, end)
        return meter_rate(self.rates, tariff, start, end, self.config) if tariff else None


def _hour_cost(pricer, end: datetime, kwh: float) -> Decimal | None:
    half = timedelta(minutes=30)
    total = Decimal(0)
    for slot_end in (end - half, end):
        rate = pricer.pence(slot_end - half, slot_end)
        if rate is None:
            return None
        total += Decimal(str(kwh)) / 2 * rate
    return total / 100


def summary(household_id: int, now: datetime | None = None, days: int = 7, store: PluginStore | None = None,
            pricer=None) -> dict:
    store = store or PluginStore()
    now = now or datetime.now(timezone.utc)
    latest = store.latest_for_household(household_id)
    heat_rows = [r for r in latest if r["metric"] in (
        "room_temp_c", "room_setpoint_c", "outdoor_temp_c", "flow_temp_c", "dhw_temp_c", "dhw_setpoint_c",
        "heat_pump_electric_power_w")]
    today = now.astimezone(LONDON).date()
    start = _local_midnight(today - timedelta(days=days - 1))
    energy = store.readings_between(household_id, ENERGY, start, now)
    if not heat_rows and not energy:
        return {"connected": False}
    plugins = {r["plugin_id"] for r in heat_rows} | {r["plugin_id"] for r in energy}
    labels = _labels(store, household_id, plugins)

    def value(metric):
        rows = [r for r in heat_rows if r["metric"] == metric and isinstance(r["value"], (int, float))]
        if not rows:
            return None
        row = max(rows, key=lambda r: r["observed_at"])
        return {"value": row["value"], "observed_at": row["observed_at"].isoformat(),
                "stale": now - row["observed_at"] > STALE_AFTER}

    zones: dict[tuple[str, str], dict] = {}
    for row in heat_rows:
        if row["metric"] in ("room_temp_c", "room_setpoint_c"):
            zone = zones.setdefault((row["plugin_id"], row["device_id"]), {
                "name": labels.get((row["plugin_id"], row["device_id"])) or "Room",
                "observed_at": row["observed_at"].isoformat(), "stale": now - row["observed_at"] > STALE_AFTER})
            zone["temperature_c" if row["metric"] == "room_temp_c" else "target_c"] = row["value"]
    power = [r for r in heat_rows if r["metric"] == "heat_pump_electric_power_w" and isinstance(r["value"], (int, float))
             and now - r["observed_at"] <= STALE_AFTER]

    pricer = pricer if pricer is not None else OctopusPricer(household_id)
    by_day: dict[date, dict] = defaultdict(lambda: {"electric_kwh": 0.0, "heat_kwh": 0.0, "cost": Decimal(0),
                                                     "unpriced_kwh": 0.0, "modes": defaultdict(lambda: [0.0, 0.0])})
    for row in energy:
        # A reading ending at local midnight belongs to the day before.
        day = (row["observed_at"] - timedelta(seconds=1)).astimezone(LONDON).date()
        bucket = by_day[day]
        mode = bucket["modes"][_mode(row["device_id"])]
        if row["metric"] == "heat_pump_electric_kwh":
            bucket["electric_kwh"] += row["value"]
            mode[0] += row["value"]
            cost = _hour_cost(pricer, row["observed_at"], row["value"]) if row["value"] else Decimal(0)
            if cost is None:
                bucket["unpriced_kwh"] += row["value"]
            else:
                bucket["cost"] += cost
        else:
            bucket["heat_kwh"] += row["value"]
            mode[1] += row["value"]

    daily = []
    for offset in range(days):
        day = today - timedelta(days=offset)
        bucket = by_day.get(day)
        if bucket is None:
            daily.append({"date": day.isoformat(), "electric_kwh": None, "heat_kwh": None, "cop": None,
                          "cost_gbp": None, "unpriced_kwh": 0, "modes": []})
            continue
        electric, heat = bucket["electric_kwh"], bucket["heat_kwh"]
        daily.append({
            "date": day.isoformat(), "electric_kwh": round(electric, 2), "heat_kwh": round(heat, 2),
            "cop": round(heat / electric, 2) if electric >= 0.1 else None,
            "cost_gbp": float(round(bucket["cost"], 2)) if electric - bucket["unpriced_kwh"] > 0 or electric == 0 else None,
            "unpriced_kwh": round(bucket["unpriced_kwh"], 2),
            "modes": [{"mode": name, "electric_kwh": round(values[0], 2), "heat_kwh": round(values[1], 2)}
                      for name, values in sorted(bucket["modes"].items()) if values[0] or values[1]],
        })
    last_energy = max((r["observed_at"] for r in energy), default=None)
    return {
        "connected": True,
        "zones": sorted(zones.values(), key=lambda zone: zone["name"]),
        "outdoor": value("outdoor_temp_c"), "flow": value("flow_temp_c"),
        "hot_water": {"temperature": value("dhw_temp_c"), "target": value("dhw_setpoint_c")},
        "power_w": round(sum(r["value"] for r in power)) if power else None,
        "days": daily,
        "energy_through": last_energy.isoformat() if last_energy else None,
    }


def costs_between(household_id: int, start: datetime, end: datetime, store: PluginStore | None = None,
                  pricer=None) -> dict:
    """Heat pump electricity, heat, efficiency and cost for one period (for the Costs page)."""
    store = store or PluginStore()
    energy = store.readings_between(household_id, ENERGY, start, end)
    if not energy:
        return {"connected": False, "from": start.isoformat(), "to": end.isoformat()}
    pricer = pricer if pricer is not None else OctopusPricer(household_id)
    electric = heat = unpriced = 0.0
    cost = Decimal(0)
    modes: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for row in energy:
        mode = modes[_mode(row["device_id"])]
        if row["metric"] == "heat_pump_electric_kwh":
            electric += row["value"]
            mode[0] += row["value"]
            hour = _hour_cost(pricer, row["observed_at"], row["value"]) if row["value"] else Decimal(0)
            if hour is None:
                unpriced += row["value"]
            else:
                cost += hour
                mode[2] += float(hour)
        else:
            heat += row["value"]
            mode[1] += row["value"]
    priced = electric - unpriced
    return {
        "connected": True, "from": start.isoformat(), "to": end.isoformat(),
        "electric_kwh": round(electric, 2), "heat_kwh": round(heat, 2),
        "cop": round(heat / electric, 2) if electric >= 0.1 else None,
        "cost_gbp": float(round(cost, 2)) if priced > 0 or electric == 0 else None,
        "unpriced_kwh": round(unpriced, 2),
        "average_pence": float(round(cost * 100 / Decimal(str(priced)), 2)) if priced > 0 else None,
        "modes": [{"mode": name, "electric_kwh": round(v[0], 2), "heat_kwh": round(v[1], 2), "cost_gbp": round(v[2], 2)}
                  for name, v in sorted(modes.items()) if v[0] or v[1]],
        "energy_through": max(r["observed_at"] for r in energy).isoformat(),
    }
