"""Gathering inputs for the v2 optimiser, keeping its decision history, and heat pump performance.

Everything here reads data lifnaEnergy already stores; nothing talks to equipment.
The optimiser itself (``domain.optimiser``) stays pure.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .db import SessionLocal, SettingRecord
from .domain.optimiser import compressor, learning
from .domain.optimiser.battery import BatterySpec
from .domain.optimiser.engine import EngineInputs, HouseState, optimise
from .domain.optimiser.settings import OptimiserSettings, from_dict, to_dict
from .domain.optimiser.solar import Array, forecast as solar_forecast
from .domain.optimiser.tariff import Interval, dispatch_windows, half_hours
from .domain.optimiser.thermal import HeatPumpParams, preset

logger = logging.getLogger(__name__)
HORIZON_SLOTS = 96  # 48 hours where prices and forecasts allow
MIN_SLOTS = 48
FRESH_ROOM = timedelta(hours=2)
FRESH_BATTERY = timedelta(minutes=30)
FRESH_THERMOSTAT = timedelta(hours=1)
LOG_DAYS = 30
ROOM_INFLUENCE = {"NON": "inactive", "NONE": "inactive", "MODULATING": "active", "THERMOSTAT": "active", "EXPANDED": "active"}


def _key(household_id: int) -> str:
    return f"optimiser:{household_id}"


def load_settings(household_id: int, sessions=SessionLocal) -> tuple[OptimiserSettings, bool]:
    with sessions() as db:
        row = db.get(SettingRecord, _key(household_id))
    if row is None:
        return OptimiserSettings(), False
    try:
        return from_dict(json.loads(row.value)), True
    except (ValueError, TypeError):
        return OptimiserSettings(), False


def save_settings(household_id: int, settings: OptimiserSettings, sessions=SessionLocal) -> None:
    now = datetime.now(timezone.utc)
    value = json.dumps(to_dict(settings))
    with sessions() as db:
        row = db.get(SettingRecord, _key(household_id))
        if row is None:
            db.add(SettingRecord(key=_key(household_id), value=value, updated_at=now))
        else:
            row.value, row.updated_at = value, now
        db.commit()


def _store(household_id: int, sessions=SessionLocal):
    from .integrations.octopus_platform.store import Store
    return Store(household_id, sessions)


# Readings ---------------------------------------------------------------------

def _latest(household_id: int, sessions=SessionLocal) -> list[dict]:
    from .plugins.store import PluginStore
    try:
        return PluginStore(sessions).latest_for_household(household_id)
    except Exception:  # noqa: BLE001 - planning goes on with what it has
        logger.exception("latest readings failed")
        return []


def _fresh(rows: list[dict], metric: str, now: datetime, fresh: timedelta) -> list[dict]:
    return [r for r in rows if r["metric"] == metric and r["value"] is not None and now - r["observed_at"] <= fresh]


def _numbers(rows: list[dict]) -> list[float]:
    return [float(r["value"]) for r in rows if isinstance(r["value"], (int, float)) and not isinstance(r["value"], bool)]


def house_state(household_id: int, now: datetime, sessions=SessionLocal) -> tuple[HouseState, dict]:
    rows = _latest(household_id, sessions)
    info: dict = {}
    vaillant_rooms = [r for r in _fresh(rows, "room_temp_c", now, FRESH_ROOM) if r.get("plugin_id", "").endswith("vaillant")]
    rooms = _numbers(vaillant_rooms or _fresh(rows, "room_temp_c", now, FRESH_ROOM))
    room_rows = vaillant_rooms or _fresh(rows, "room_temp_c", now, FRESH_ROOM)
    soc_rows = sorted(_fresh(rows, "battery_soc_pct", now, timedelta(days=1)), key=lambda r: r["observed_at"])
    setpoints = _numbers([r for r in _fresh(rows, "room_setpoint_c", now, FRESH_ROOM) if r.get("plugin_id", "").endswith("vaillant")])
    thermostats = [r for r in _fresh(rows, "x-meross-heating", now, FRESH_THERMOSTAT)]
    calling = sum(1 for r in thermostats if r["value"] in (1, 1.0, True, "True", "true"))
    cylinder = _numbers(_fresh(rows, "dhw_temp_c", now, timedelta(hours=3)))
    cylinder_target = _numbers(_fresh(rows, "dhw_setpoint_c", now, timedelta(days=1)))
    veto = _numbers(_fresh(rows, "x-vaillant-quick_veto", now, FRESH_ROOM))
    for metric, name in (("x-vaillant-heating_curve", "heating_curve"), ("x-vaillant-min_flow_c", "min_flow_c"),
                         ("x-vaillant-max_flow_c", "max_flow_c")):
        values = _numbers(_fresh(rows, metric, now, timedelta(days=2)))
        if values:
            info[name] = values[0]
    influence = [r["value"] for r in _fresh(rows, "x-vaillant-room_influence", now, timedelta(days=2))]
    if influence:
        info["room_influence"] = ROOM_INFLUENCE.get(str(influence[0]).upper(), "unknown")
        info["room_influence_raw"] = str(influence[0])
    last_room = max((r["observed_at"] for r in room_rows), default=None)
    room_c = round(sum(rooms) / len(rooms), 1) if rooms else None
    from . import plan_adjustments
    adjustments = plan_adjustments.active(household_id, sessions)
    if adjustments:
        from .heating import _labels
        from .plugins.store import PluginStore
        all_rooms = _fresh(rows, "room_temp_c", now, FRESH_ROOM)
        labels = _labels(PluginStore(sessions), household_id, {r.get("plugin_id", "") for r in all_rooms})
        named = [(labels.get((r.get("plugin_id"), r.get("device_id"))) or "", float(r["value"])) for r in all_rooms
                 if isinstance(r["value"], (int, float))]
        room_c, note = plan_adjustments.comfort_room_c(room_c, named, adjustments)
        if note:
            info["adjustment_notes"] = [note]
    state = HouseState(
        room_c=room_c,
        room_age=(now - last_room) if last_room else None,
        battery_soc_pct=float(soc_rows[-1]["value"]) if soc_rows else None,
        battery_age=(now - soc_rows[-1]["observed_at"]) if soc_rows else None,
        current_setpoint_c=setpoints[0] if setpoints else None,
        zones_total=len(thermostats), zones_calling=calling if thermostats else None,
        cylinder_c=cylinder[0] if cylinder else None, cylinder_target_c=cylinder_target[0] if cylinder_target else None,
        quick_veto_active=bool(veto and max(veto) > 0),
        manual_override="A Vaillant quick veto is active, so the plan keeps the current heating target for now." if veto and max(veto) > 0 else None,
    )
    return state, info


def heat_pump_params(settings: OptimiserSettings, info: dict) -> HeatPumpParams:
    sources = {}

    def pick(name, configured, default):
        if configured is not None:
            sources[name] = "configured"
            return configured
        if name in info and info[name] not in (None, "unknown"):
            sources[name] = "measured"
            return info[name]
        sources[name] = "assumed"
        return default

    influence = settings.room_influence if settings.room_influence != "auto" else None
    hp = HeatPumpParams(
        heating_curve=pick("heating_curve", settings.heating_curve, 0.4),
        min_flow_c=pick("min_flow_c", settings.min_flow_c, 25.0),
        max_flow_c=pick("max_flow_c", settings.max_flow_c, 45.0),
        room_influence=pick("room_influence", influence, "inactive"),
        min_output_kw=pick("min_output", settings.heat_pump_min_output_kw, 2.0),
        max_output_kw=pick("max_output", settings.heat_pump_max_output_kw, 5.0),
        sources=sources)
    return hp


def counter_samples(household_id: int, since: datetime, now: datetime, sessions=SessionLocal) -> list[compressor.CounterSample]:
    """Cumulative counters from the device with the most compressor running time."""
    from .plugins.store import PluginStore
    rows = PluginStore(sessions).readings_between(household_id, ["x-vaillant-compressor_starts", "x-vaillant-compressor_minutes"],
                                                  since, now)
    by_device: dict[str, dict[datetime, dict]] = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        by_device[r["device_id"]][r["observed_at"]][r["metric"]] = r["value"]
    if not by_device:
        return []
    best = max(by_device, key=lambda d: max((v.get("x-vaillant-compressor_minutes") or 0) for v in by_device[d].values()))
    return [compressor.CounterSample(at, v.get("x-vaillant-compressor_starts"), v.get("x-vaillant-compressor_minutes"))
            for at, v in sorted(by_device[best].items())]


def performance(household_id: int, now: datetime | None = None, settings: OptimiserSettings | None = None,
                sessions=SessionLocal) -> dict:
    """Observed compressor cycling and COP, with unavailable metrics named, never estimated."""
    from .plugins.store import PluginStore
    now = now or datetime.now(timezone.utc)
    settings = settings or load_settings(household_id, sessions)[0]
    day = compressor.counter_metrics(counter_samples(household_id, now - timedelta(days=1), now, sessions))
    week = compressor.counter_metrics(counter_samples(household_id, now - timedelta(days=7), now, sessions))
    rows = PluginStore(sessions).readings_between(household_id, ["heat_pump_electric_kwh", "heat_pump_heat_kwh"],
                                                  now - timedelta(days=7), now)
    electric, heat = {}, {}
    for r in rows:
        mode = r["device_id"].split(":")[-1] if ":" in r["device_id"] else "total"
        target = electric if r["metric"] == "heat_pump_electric_kwh" else heat
        target[(mode, r["observed_at"])] = target.get((mode, r["observed_at"]), 0.0) + r["value"]
    cop = compressor.cop_metrics(electric, heat)
    # Daily trend from the week's counters.
    samples = counter_samples(household_id, now - timedelta(days=7), now, sessions)
    trend = []
    for offset in range(6, -1, -1):
        start = (now - timedelta(days=offset + 1))
        m = compressor.counter_metrics([s for s in samples if start <= s.at <= start + timedelta(days=1)])
        if m.available:
            trend.append({"day": (start + timedelta(days=1)).date().isoformat(), "starts_per_hour": m.starts_per_hour,
                          "average_runtime_min": m.average_runtime_min, "duty_cycle": m.duty_cycle})
    assessment = compressor.assess(day, None, settings.cycling_investigation_starts_per_hour,
                                   settings.preferred_compressor_runtime_min)

    def view(m: compressor.CounterMetrics) -> dict:
        return {"available": m.available, "hours_covered": m.hours_covered, "starts": m.starts, "starts_per_hour": m.starts_per_hour,
                "starts_per_day": m.starts_per_day, "average_runtime_min": m.average_runtime_min, "duty_cycle": m.duty_cycle,
                "worst_interval_starts_per_hour": m.worst_hour_starts, "resets": m.resets, "gaps": m.gaps, "source": m.source}

    unavailable = {**week.unavailable, **day.unavailable, **cop.unavailable}
    return {"last_24h": view(day), "last_7d": view(week), "trend": trend, "assessment": assessment,
            "cop": {"heating": cop.heating_cop, "hot_water": cop.hot_water_cop, "heating_hours": cop.heating_hours,
                    "hot_water_hours": cop.hot_water_hours, "source": "measured: Vaillant hourly heat and electricity"},
            "thresholds": {"short_cycle_min": settings.short_cycle_threshold_min,
                           "investigate_starts_per_hour": settings.cycling_investigation_starts_per_hour,
                           "preferred_runtime_min": settings.preferred_compressor_runtime_min},
            "unavailable": unavailable,
            "note": "Starts are Vaillant's on/off cycle counter for the heat pump. Counters are read every 10–15 minutes, "
                    "so individual short cycles can't be seen; only averages over each interval are reported."}


def thermal_model(household_id: int, settings: OptimiserSettings, daily: dict, now: datetime, sessions=SessionLocal):
    from .automation_plan import house_model
    from .plugins.store import PluginStore
    base = preset(settings.heating_system, settings.thermal_mass)
    try:
        model = house_model(household_id, daily, now, sessions)
    except Exception:  # noqa: BLE001
        logger.exception("house model failed")
        model = None
    kwh_per_hdd = model.kwh_per_degree_day if model is not None and model.source == "measured" else None
    days = model.days_used if model is not None else 0
    spells = []
    try:
        store = PluginStore(sessions)
        since = now - timedelta(days=14)
        rows = store.readings_between(household_id, ["room_temp_c", "outdoor_temp_c", "heat_pump_electric_power_w"], since, now)
        from . import plan_adjustments
        adjustments = plan_adjustments.active(household_id, sessions)
        series = defaultdict(list)
        for r in rows:
            # Hours warmed by a log burner or other secondary heat would make the home look slower to cool.
            if r["metric"] == "room_temp_c" and plan_adjustments.in_secondary_heat(r["observed_at"], adjustments):
                continue
            series[r["metric"]].append((r["observed_at"], r["value"]))
        spells = learning.cooling_spells(series["room_temp_c"], series["outdoor_temp_c"], series["heat_pump_electric_power_w"])
    except Exception:  # noqa: BLE001
        logger.exception("cooling spells failed")
    perf = None
    try:
        perf = performance(household_id, now, settings, sessions)
    except Exception:  # noqa: BLE001
        logger.exception("performance failed")
    cop = (perf or {}).get("cop", {}).get("heating")
    learned = learning.learn(base, kwh_per_hdd=kwh_per_hdd, days=days, heat_measured=False, cop=cop, spells=spells)
    return learned, perf


# Planning -----------------------------------------------------------------------

def events_for(household_id: int, comfort, sessions=SessionLocal) -> tuple:
    """Events the household added by hand plus those joined through Octopus, without duplicates."""
    octopus = (_store(household_id, sessions).get("octopus_events", default={}) or {}).get("events") or []
    seen, out = set(), []
    for event in list(comfort.events) + octopus:
        key = (event.get("kind"), event.get("start"), event.get("end"))
        if key not in seen:
            seen.add(key)
            out.append({"kind": event["kind"], "start": event["start"], "end": event["end"], "source": event.get("source", "you")})
    return tuple(out)


def gather(household_id: int, weather_source, now: datetime | None = None, sessions=SessionLocal) -> EngineInputs:
    from dataclasses import replace

    from .automation_plan import (_daily_temperature, _hourly_weather, _slot_of_day, base_profile, load_settings as comfort_settings)
    from .heating import OctopusPricer

    now = now or datetime.now(timezone.utc)
    comfort, _ = comfort_settings(household_id, sessions)
    settings, _ = load_settings(household_id, sessions)
    notes: list[str] = []
    importer, exporter = OctopusPricer(household_id), OctopusPricer(household_id, "export")
    try:
        current = weather_source.current()
    except Exception:  # noqa: BLE001
        logger.exception("optimiser weather failed")
        current = {}
    try:
        daily = weather_source.daily_forecast()
    except Exception:  # noqa: BLE001
        logger.exception("optimiser daily forecast failed")
        daily = {"available": False}
    hourly = _hourly_weather(current)
    clouds = {}
    raw_hourly = (current or {}).get("hourly") or {}
    for i, stamp in enumerate(raw_hourly.get("time") or []):
        try:
            at = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            continue
        from .domain.optimiser.tariff import LONDON
        at = (at if at.tzinfo else at.replace(tzinfo=LONDON)).astimezone(timezone.utc)
        cover = raw_hourly.get("cloud_cover") or []
        clouds[at] = cover[i] if i < len(cover) else None
    forecast_available = bool(hourly) or bool(daily.get("available"))
    profile, profile_note = base_profile(household_id, now, sessions)
    if profile is None:
        notes.append("Household use is a typical 0.4 kW until a few days of GivEnergy readings are in.")
    elif profile_note:
        notes.append(profile_note)

    starts = half_hours(now, HORIZON_SLOTS)
    prices = [importer.pence(s, s + timedelta(minutes=30)) for s in starts]
    last_known = max((i for i, p in enumerate(prices) if p is not None), default=-1)
    count = max(MIN_SLOTS, last_known + 1)
    starts, prices = starts[:count], prices[:count]

    from .integrations.octopus_platform.store import Store
    config = Store(household_id, sessions).get("config", default={}) or {}
    kwp = float(config["solar_kwp"]) if config.get("solar_kwp") else None
    array = Array(kwp=kwp, tilt_deg=settings.solar_tilt_deg, azimuth_deg=settings.solar_azimuth_deg,
                  latitude=getattr(weather_source, "latitude", None) or 54.5,
                  longitude=getattr(weather_source, "longitude", None) or -3.0) if kwp else None
    if not kwp:
        notes.append("Add your solar array size (kWp) in Octopus settings so the plan can forecast solar.")
    radiation = {at: (sun, clouds.get(at)) for at, (_, sun) in hourly.items()}
    central, low, confidence = solar_forecast(array, starts, radiation, settings.solar_conservatism)
    intervals = []
    for i, start in enumerate(starts):
        outdoor = hourly.get(start.replace(minute=0), (None, None))[0]
        if outdoor is None:
            outdoor = _daily_temperature(daily, start)
        if outdoor is None and isinstance(current.get("temperature_c"), (int, float)):
            outdoor = current["temperature_c"]
        exp_ = exporter.pence(start, start + timedelta(minutes=30))
        intervals.append(Interval(start=start, import_pence=float(prices[i]) if prices[i] is not None else None,
                                  export_pence=float(exp_) if exp_ is not None else None, outdoor_c=outdoor,
                                  solar_kwh=central[i], solar_low_kwh=low[i],
                                  base_kwh=profile[_slot_of_day(start)] if profile else 0.2))
    dispatch = Store(household_id, sessions).get("dispatch", default={}) or {}
    dispatches = dispatch_windows(dispatch, now, settings.dispatch_household_rate)
    comfort = replace(comfort, events=events_for(household_id, comfort, sessions))

    state, info = house_state(household_id, now, sessions)
    hp = heat_pump_params(settings, info)
    learned, perf = thermal_model(household_id, settings, daily, now, sessions)
    battery = BatterySpec(usable_kwh=comfort.battery_capacity_kwh, reserve_pct=comfort.battery_reserve_pct,
                          max_charge_kw=comfort.battery_max_kw,
                          max_discharge_kw=settings.battery_discharge_kw or comfort.battery_max_kw,
                          inverter_kw=settings.inverter_kw, charge_efficiency=settings.battery_charge_efficiency,
                          discharge_efficiency=settings.battery_discharge_efficiency,
                          taper_from_pct=settings.battery_taper_from_pct,
                          sources={"capacity": "configured", "charge_kw": "configured",
                                   "discharge_kw": "configured" if settings.battery_discharge_kw else "assumed equal to charge rate"})
    notes.extend(info.get("adjustment_notes") or [])
    if hp.sources.get("room_influence") == "assumed":
        notes.append("Room influence isn't reported by your controller, so the plan assumes it's off (weather compensation only).")
    observed = (perf or {}).get("assessment")
    return EngineInputs(now=now, intervals=intervals, comfort=comfort, settings=settings, state=state,
                        dispatches=tuple(dispatches), thermal=learned.params, heat_pump=hp, battery=battery,
                        hot_water_connected=state.cylinder_c is not None,
                        forecast_available=forecast_available,
                        forecast_confidence=max(confidence, 0.5 if forecast_available else 0.0) if kwp else (0.6 if forecast_available else 0.0),
                        observed_cycling=observed, notes=tuple(notes), model_notes=tuple(learned.notes),
                        sources={"min_output": hp.sources.get("min_output")})


def plan(household_id: int, weather_source, now: datetime | None = None, sessions=SessionLocal) -> dict:
    inputs = gather(household_id, weather_source, now, sessions)
    result = optimise(inputs)
    if result.get("available"):
        result["house_model"]["days_used"] = 0
    return result


# Decision history -------------------------------------------------------------

def log_decision(household_id: int, plan: dict, sessions=SessionLocal) -> None:
    """One auditable record per plan: what was decided, why, validation and whether it was dispatchable. No secrets."""
    if not plan.get("available"):
        return
    store = _store(household_id, sessions)
    record = {"generated_at": plan["generated_at"], "plan_id": plan.get("plan_id"), "engine": plan.get("engine"),
              "validation": {"status": plan["validation"]["status"], "counts": plan["validation"]["counts"],
                             "findings": plan["validation"]["findings"][:20]},
              "summary": {k: plan["summary"].get(k) for k in ("cost_gbp", "baseline_gbp", "saving_gbp", "import_kwh",
                                                               "soc_at_end_of_cheap_pct", "room_min_c", "room_max_c",
                                                               "target_changes", "penalty_points")},
              "decisions": [d.get("text") for d in plan.get("decisions") or []][:20],
              "commands": [{k: c.get(k) for k in ("device", "action", "start", "end", "params", "key")} for c in plan.get("commands") or []],
              "dispatched": plan.get("dispatched", False), "dispatch_note": plan.get("dispatch_note"),
              "first_slot": plan["slots"][0]["start"], "day_costs": _day_costs(plan)}
    store.put("decision_log", record, key=plan["generated_at"])
    logger.info("plan %s for household %s: %s, %d commands, saving £%.2f", plan.get("plan_id"), household_id,
                plan["validation"]["status"], len(plan.get("commands") or []), plan["summary"]["saving_gbp"])


def _day_costs(plan: dict) -> dict:
    from .domain.optimiser.tariff import local
    out: dict[str, float] = defaultdict(float)
    for slot in plan.get("slots") or []:
        out[local(datetime.fromisoformat(slot["start"])).date().isoformat()] += slot["cost_gbp"]
    return {k: round(v, 2) for k, v in out.items()}


def decision_history(household_id: int, limit: int = 20, sessions=SessionLocal) -> list[dict]:
    rows = _store(household_id, sessions).rows("decision_log")
    return sorted(rows, key=lambda r: r["generated_at"], reverse=True)[:limit]


def prune(household_id: int, now: datetime, sessions=SessionLocal) -> None:
    from sqlalchemy import delete

    from .db import ProviderRecord
    cutoff = (now - timedelta(days=LOG_DAYS)).astimezone(timezone.utc).isoformat()
    with sessions() as db:
        db.execute(delete(ProviderRecord).where(ProviderRecord.household_id == household_id,
                                                ProviderRecord.kind == "decision_log", ProviderRecord.key < cutoff))
        db.commit()


def actual_vs_predicted(household_id: int, now: datetime | None = None, sessions=SessionLocal) -> list[dict]:
    """Completed days: the cost the first plan of the day predicted (energy only) against Octopus-measured cost."""
    from .domain.optimiser.tariff import LONDON, local
    now = now or datetime.now(timezone.utc)
    today = local(now).date()
    records = decision_history(household_id, limit=48 * 8, sessions=sessions)
    out = []
    for back in range(7, 0, -1):
        day = (today - timedelta(days=back)).isoformat()
        day_start = datetime.fromisoformat(day).replace(tzinfo=LONDON)
        covering = [r for r in records if r.get("first_slot") and r.get("day_costs", {}).get(day) is not None
                    and datetime.fromisoformat(r["first_slot"]) <= day_start + timedelta(minutes=30)]
        if not covering:
            continue
        first = max(covering, key=lambda r: r["first_slot"])
        measured = None
        try:
            from .integrations.octopus_platform.service import overview
            costs = (overview(household_id, "today", day) or {}).get("costs") or {}
            if costs.get("available") and costs.get("cost_confidence") != "partial_estimate" and costs.get("net_gbp") is not None:
                measured = round(float(costs["net_gbp"]) - float(costs.get("standing_gbp") or 0), 2)
        except Exception:  # noqa: BLE001 - comparison is informational
            logger.exception("actual cost for %s failed", day)
        out.append({"day": day, "predicted_gbp": first["day_costs"][day], "actual_gbp": measured,
                    "note": None if measured is not None else "No complete Octopus readings for this day yet."})
    return out
