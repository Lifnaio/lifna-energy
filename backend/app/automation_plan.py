"""Comfort settings and the practice-mode plan for one household.

Collects what the planner needs from data lifnaEnergy already holds: Octopus
import and export prices for the next 24 hours and Intelligent Octopus
smart-charge slots, the weather forecast, room temperatures and hot water from
the heat pump, battery charge and household use from GivEnergy, and a degree-day
model of how much the heat pump uses on colder days. Then it runs
``domain.planner.build_plan``.

Nothing here talks to equipment. Plans are also logged every half-hour so they
can later be compared with what actually happened.
"""
from __future__ import annotations

import json
import logging
import statistics
from collections import defaultdict
from dataclasses import asdict, fields
from datetime import datetime, timedelta, timezone
from math import cos, exp, pi

from sqlalchemy import select

from .db import ReadingRecord, SessionLocal, SettingRecord
from .domain.planner import (SLOT, ComfortSettings, HouseModel, PlanInputs, SlotInput, build_plan,
                             ASSUMED_BASE_KWH_PER_SLOT, LONDON)

logger = logging.getLogger(__name__)
HORIZON_SLOTS = 48
PROFILE_DAYS = 3
FRESH_ROOM = timedelta(hours=2)
FRESH_BATTERY = timedelta(minutes=30)
PERFORMANCE_RATIO = 0.8
LOG_DAYS = 30


def _key(household_id: int) -> str:
    return f"comfort:{household_id}"


def load_settings(household_id: int, sessions=SessionLocal) -> tuple[ComfortSettings, bool]:
    """Saved comfort settings (or the defaults), and whether any were saved."""
    with sessions() as db:
        record = db.get(SettingRecord, _key(household_id))
    if record is None:
        return ComfortSettings(), False
    try:
        raw = json.loads(record.value)
    except ValueError:
        return ComfortSettings(), False
    known = {f.name for f in fields(ComfortSettings)}
    values = {k: v for k, v in raw.items() if k in known}
    values["events"] = tuple(values.get("events") or ())
    return ComfortSettings(**values), True


def save_settings(household_id: int, settings: ComfortSettings, sessions=SessionLocal) -> None:
    value = json.dumps({**asdict(settings), "events": list(settings.events)})
    now = datetime.now(timezone.utc)
    with sessions() as db:
        record = db.get(SettingRecord, _key(household_id))
        if record is None:
            db.add(SettingRecord(key=_key(household_id), value=value, updated_at=now))
        else:
            record.value, record.updated_at = value, now
        db.commit()


def settings_view(settings: ComfortSettings, saved: bool, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    events = [e for e in settings.events if _ends_after(e, now)]
    return {**asdict(settings), "events": events, "saved": saved}


def _ends_after(event: dict, now: datetime) -> bool:
    try:
        return datetime.fromisoformat(event["end"]) > now
    except (KeyError, TypeError, ValueError):
        return False


def _floor_slot(when: datetime) -> datetime:
    when = when.astimezone(timezone.utc)
    return when.replace(minute=0 if when.minute < 30 else 30, second=0, microsecond=0)


def _rows(household_id: int, metric: str, since: datetime, sessions=SessionLocal) -> list[tuple[datetime, float]]:
    with sessions() as db:
        rows = db.execute(select(ReadingRecord.observed_at, ReadingRecord.value).where(
            ReadingRecord.household_id == household_id, ReadingRecord.metric == metric,
            ReadingRecord.observed_at >= since)).all()
    return [((at if at.tzinfo else at.replace(tzinfo=timezone.utc)), value) for at, value in rows if value is not None]


def _slot_of_day(when: datetime) -> int:
    local = when.astimezone(LONDON)
    return local.hour * 2 + (1 if local.minute >= 30 else 0)


def base_profile(household_id: int, now: datetime, sessions=SessionLocal) -> tuple[dict[int, float] | None, str | None]:
    """Typical household use per half-hour of the day, heat pump excluded, from GivEnergy readings.

    Medians, so one evening of EV charging or the oven does not set the plan.
    """
    since = now - timedelta(days=PROFILE_DAYS)
    home = _rows(household_id, "home_power_w", since, sessions)
    if len(home) < 48:
        return None, None
    heat_pump = _rows(household_id, "heat_pump_electric_power_w", since, sessions)

    def medians(rows):
        buckets = defaultdict(list)
        for at, value in rows:
            buckets[_slot_of_day(at)].append(value)
        return {k: statistics.median(v) for k, v in buckets.items()}
    home_w, hp_w = medians(home), medians(heat_pump)
    overall = statistics.median(v for _, v in home)
    profile = {}
    for index in range(48):
        watts = home_w.get(index, overall) - hp_w.get(index, 0.0)
        profile[index] = max(0.05, watts / 1000 * 0.5)
    note = None if heat_pump else "Household use comes from GivEnergy and still includes the heat pump, so heating is counted twice; connect Vaillant to separate them."
    return profile, note


def _hourly_weather(current: dict) -> dict[datetime, tuple[float | None, float | None]]:
    """(outdoor °C, sunshine W/m²) per UTC hour from the hourly forecast."""
    hourly = (current or {}).get("hourly") or {}
    out = {}
    for i, stamp in enumerate(hourly.get("time") or []):
        try:
            at = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            continue
        at = (at if at.tzinfo else at.replace(tzinfo=LONDON)).astimezone(timezone.utc)
        temps, sun = hourly.get("temperature_2m") or [], hourly.get("shortwave_radiation") or []
        out[at] = (temps[i] if i < len(temps) else None, sun[i] if i < len(sun) else None)
    return out


def _daily_temperature(daily: dict, when: datetime) -> float | None:
    """A smooth day curve between the forecast low (06:00) and high (15:00)."""
    local = when.astimezone(LONDON)
    day = next((d for d in (daily or {}).get("days") or [] if d.get("date") == local.date().isoformat()), None)
    if not day or day.get("min_c") is None or day.get("max_c") is None:
        return None
    hour = local.hour + local.minute / 60
    # 0 at 06:00, 1 at 15:00, back towards 0 overnight.
    if 6 <= hour <= 15:
        share = (1 - cos(pi * (hour - 6) / 9)) / 2
    else:
        hours_after = (hour - 15) % 24
        share = exp(-hours_after / 5)
    return round(day["min_c"] + (day["max_c"] - day["min_c"]) * share, 1)


def solar_factor(household_id: int, now: datetime, sessions=SessionLocal) -> tuple[float | None, str | None]:
    """kW of solar per kW/m² of sunshine: from the array size in Octopus settings, or the highest output seen."""
    from .integrations.octopus_platform.store import Store
    config = Store(household_id, sessions).get("config", default={}) or {}
    if config.get("solar_kwp"):
        return float(config["solar_kwp"]) * PERFORMANCE_RATIO, None
    rows = _rows(household_id, "solar_power_w", now - timedelta(days=30), sessions)
    if not rows:
        return None, None
    peak = max(v for _, v in rows)
    if peak < 300:
        return None, None
    return peak / 1000 / 0.85 * PERFORMANCE_RATIO, (
        f"Solar is estimated from the highest output seen recently ({peak / 1000:.1f} kW). Add your array size (kWp) in Octopus settings for a better figure.")


def house_model(household_id: int, daily: dict, now: datetime, sessions=SessionLocal) -> HouseModel:
    """kWh of heat pump electricity per heating degree day, learnt from Vaillant readings and the weather."""
    from .domain.heating_forecast import fit
    from .integrations.octopus_platform.forecast import HISTORY_DAYS, plugin_daily
    if not (daily or {}).get("available"):
        return HouseModel()
    hp_daily, _ = plugin_daily(household_id, "heat_pump_electric_kwh", now - timedelta(days=HISTORY_DAYS), sessions)
    temps = {d["date"]: d.get("mean_c") for d in daily.get("days") or []}
    today = now.astimezone(LONDON).date().isoformat()
    samples = [(temps[d], kwh) for d, kwh in hp_daily.items() if d < today and temps.get(d) is not None]
    model, _reason = fit(samples)
    if model is None:
        return HouseModel(days_used=len(samples))
    return HouseModel(kwh_per_degree_day=model.slope_kwh_per_hdd, source="measured", days_used=model.days)


def _latest(household_id: int, metric: str, now: datetime, fresh: timedelta, store=None) -> list[float]:
    from .plugins.store import PluginStore
    store = store or PluginStore()
    return [r["value"] for r in store.latest_for_household(household_id)
            if r["metric"] == metric and isinstance(r["value"], (int, float)) and now - r["observed_at"] <= fresh]


def gather(household_id: int, weather_source, now: datetime | None = None, sessions=SessionLocal) -> PlanInputs:
    from .heating import OctopusPricer
    from .integrations.octopus_platform.policy import instant
    from .integrations.octopus_platform.store import Store
    from .plugins.store import PluginStore

    now = now or datetime.now(timezone.utc)
    settings, _ = load_settings(household_id, sessions)
    notes: list[str] = []
    importer, exporter = OctopusPricer(household_id), OctopusPricer(household_id, "export")
    try:
        current = weather_source.current()
    except Exception:  # noqa: BLE001 - the plan still runs on prices alone
        logger.exception("planner weather failed")
        current = {}
    try:
        daily = weather_source.daily_forecast()
    except Exception:  # noqa: BLE001
        logger.exception("planner daily forecast failed")
        daily = {"available": False}
    hourly = _hourly_weather(current)
    if not hourly and not daily.get("available"):
        notes.append("No weather forecast, so outdoor temperature is taken as 8° and solar as none.")
    factor, solar_note = solar_factor(household_id, now, sessions)
    if solar_note:
        notes.append(solar_note)
    profile, profile_note = base_profile(household_id, now, sessions)
    if profile is None:
        notes.append("Household use is a typical 0.4 kW until a few days of GivEnergy readings are in.")
    elif profile_note:
        notes.append(profile_note)
    dispatch = Store(household_id, sessions).get("dispatch", default={}) or {}
    windows = []
    for slot in dispatch.get("slots") or []:
        try:
            windows.append((instant(slot["start"]), instant(slot["end"])))
        except (KeyError, TypeError, ValueError):
            continue

    first = _floor_slot(now)
    slots = []
    for i in range(HORIZON_SLOTS):
        start = first + SLOT * i
        end = start + SLOT
        hour = start.replace(minute=0)
        outdoor, sun = hourly.get(hour, (None, None))
        if outdoor is None:
            outdoor = _daily_temperature(daily, start)
        if outdoor is None and isinstance(current.get("temperature_c"), (int, float)):
            outdoor = current["temperature_c"]
        imp, exp_ = importer.pence(start, end), exporter.pence(start, end)
        slots.append(SlotInput(
            start=start, import_pence=float(imp) if imp is not None else None,
            export_pence=float(exp_) if exp_ is not None else None, outdoor_c=outdoor,
            solar_kwh=(sun or 0) / 1000 * factor * 0.5 if factor and sun is not None else 0.0,
            base_kwh=profile[_slot_of_day(start)] if profile else ASSUMED_BASE_KWH_PER_SLOT,
            ev_dispatch=any(a < end and b > start for a, b in windows)))
    if any(s.import_pence is None for s in slots) and any(s.import_pence is not None for s in slots):
        notes.append("Some half-hours have no Octopus price yet; they are left out of the cost and treated as standard price.")
    store = PluginStore(sessions)
    rooms = _latest(household_id, "room_temp_c", now, FRESH_ROOM, store)
    soc = _latest(household_id, "battery_soc_pct", now, FRESH_BATTERY, store)
    hot_water = _latest(household_id, "dhw_temp_c", now, timedelta(days=1), store)
    room_c = round(sum(rooms) / len(rooms), 1) if rooms else None
    from . import plan_adjustments
    adjustments = plan_adjustments.active(household_id, sessions)
    if adjustments:
        from .heating import _labels
        fresh = [r for r in store.latest_for_household(household_id) if r["metric"] == "room_temp_c"
                 and isinstance(r["value"], (int, float)) and now - r["observed_at"] <= FRESH_ROOM]
        labels = _labels(store, household_id, {r["plugin_id"] for r in fresh})
        room_c, note = plan_adjustments.comfort_room_c(
            room_c, [(labels.get((r["plugin_id"], r["device_id"])) or "", float(r["value"])) for r in fresh], adjustments)
        if note:
            notes.append(note)
    return PlanInputs(now=now, slots=slots, settings=settings,
                      room_c=room_c,
                      battery_soc_pct=soc[-1] if soc else None, house=house_model(household_id, daily, now, sessions),
                      hot_water_connected=bool(hot_water), notes=tuple(notes))


def plan_for(household_id: int, weather_source, now: datetime | None = None, sessions=SessionLocal) -> dict:
    """The plan shown on the Comfort page: the v2 optimiser by default, or the legacy planner if chosen or if v2 fails."""
    from . import optimiser_service
    settings, _ = optimiser_service.load_settings(household_id, sessions)
    plan = None
    if settings.engine == "v2":
        try:
            plan = optimiser_service.plan(household_id, weather_source, now, sessions)
        except Exception:  # noqa: BLE001 - fall back to the planner that has run for months
            logger.exception("v2 optimiser failed; using the legacy planner")
            plan = None
    if plan is None:
        plan = build_plan(gather(household_id, weather_source, now, sessions))
        if plan.get("available"):
            plan["engine"] = "legacy"
            if settings.engine == "v2":
                plan.setdefault("notes", []).append("The new optimiser couldn't run, so this is the previous planner's plan.")
    if not plan.get("available"):
        return plan
    from . import plan_adjustments
    adjustments = plan_adjustments.active(household_id, sessions)
    plan["suggested_adjustments"] = [{"id": a["id"], "kind": a["kind"], "text": plan_adjustments.describe(a)}
                                     for a in plan_adjustments.pending(household_id, sessions)]
    plan["adjustments"] = [{"id": a["id"], "kind": a["kind"], "text": plan_adjustments.describe(a)} for a in adjustments]
    if adjustments:
        plan.setdefault("notes", []).extend(f"From your notes: {item['text']}" for item in plan["adjustments"])
    from . import control
    gate = control.gate(household_id, now, sessions)
    plan["control"] = {"battery": "live" if gate["open"] else "practice", "reason": gate["reason"]}
    if gate["open"]:
        live_engine = control.live_engine(plan)
        plan["control"]["engine"] = live_engine
        plan["message"] = ("Battery control is on: lifnaEnergy sets the GivEnergy charge slot and exports in saving events. "
                           "Heating and hot water are still in practice mode and nothing is sent to the heat pump.")
        if live_engine != plan.get("engine"):
            plan["message"] += (" Live battery commands still come from the previous planner until the new optimiser is "
                                "allowed for live control (OPTIMISER_V2_LIVE=true on the server).")
        else:
            for item in plan["would_send"]:
                if item["device"].startswith("givenergy"):
                    item["state"] = "live"
    return plan


def live_plan(household_id: int, plan: dict, weather_source, now: datetime | None = None, sessions=SessionLocal) -> dict:
    """The plan battery control may act on. New optimiser behaviour is not used live unless the server allows it."""
    from . import control
    if not plan.get("available") or control.live_engine(plan) == plan.get("engine"):
        return plan
    legacy = build_plan(gather(household_id, weather_source, now, sessions))
    legacy["engine"] = "legacy"
    return legacy


def request_replan(household_id: int, reason: str, sessions=SessionLocal) -> None:
    """Ask the planner loop to plan again soon (an Octopus dispatch or event changed)."""
    from .integrations.octopus_platform.store import Store
    Store(household_id, sessions).put("replan", {"reason": reason, "at": datetime.now(timezone.utc).isoformat()})


def _take_replan(household_id: int, sessions=SessionLocal) -> str | None:
    from .integrations.octopus_platform.store import Store
    store = Store(household_id, sessions)
    request = store.get("replan")
    if not request:
        return None
    store.put("replan", {})
    return request.get("reason")


# Logging: one compact line per half-hour, kept for a month, to compare plans with what happened.

def log_plan(household_id: int, plan: dict, sessions=SessionLocal) -> None:
    from .integrations.octopus_platform.store import Store
    if not plan.get("available"):
        return
    store = Store(household_id, sessions)
    first = plan["slots"][0]
    store.put("planner_log", {"generated_at": plan["generated_at"], "slot": first["start"], "season": plan["season"],
                              "battery": first["battery"], "heating": first["heating"], "hot_water": first["hot_water"],
                              "import_pence": first["import_pence"], "summary": plan["summary"]}, key=first["start"])


def prune_log(household_id: int, now: datetime, sessions=SessionLocal) -> None:
    from sqlalchemy import delete

    from .db import ProviderRecord
    cutoff = (now - timedelta(days=LOG_DAYS)).astimezone(timezone.utc).isoformat()
    with sessions() as db:
        db.execute(delete(ProviderRecord).where(ProviderRecord.household_id == household_id,
                                                ProviderRecord.kind == "planner_log", ProviderRecord.key < cutoff))
        db.commit()


def households_with_settings(sessions=SessionLocal) -> list[int]:
    with sessions() as db:
        keys = db.scalars(select(SettingRecord.key).where(
            SettingRecord.key.like("comfort:%") | SettingRecord.key.like("control:%"))).all()
    out = set()
    for key in keys:
        try:
            out.add(int(key.split(":", 1)[1]))
        except ValueError:
            continue
    return sorted(out)


async def planner_loop(stop, weather_for) -> None:
    """Every half-hour, and soon after an Octopus dispatch or event changes, plan for each household and log it.

    Battery commands are queued only through ``control.sync_battery``, which checks the safety gate and the plan's
    validation. Heating and hot water are never sent.
    """
    import asyncio

    from . import optimiser_service

    last_slot: dict[int, datetime] = {}

    def run_once():
        now = datetime.now(timezone.utc)
        slot = _floor_slot(now)
        for household_id in households_with_settings():
            reason = _take_replan(household_id)
            if last_slot.get(household_id) == slot and not reason:
                continue
            last_slot[household_id] = slot
            try:
                weather = weather_for(household_id)
                plan = plan_for(household_id, weather, now)
                if reason and plan.get("available"):
                    plan.setdefault("notes", []).append(f"Re-planned because {reason.replace('_', ' ')}.")
                log_plan(household_id, plan)
                from . import control
                result = control.sync_battery(household_id, live_plan(household_id, plan, weather, now), now)
                plan["dispatched"], plan["dispatch_note"] = bool(result), control.last_dispatch_note(household_id)
                optimiser_service.log_decision(household_id, plan)
                prune_log(household_id, now)
                optimiser_service.prune(household_id, now)
            except Exception:  # noqa: BLE001 - one household must not stop the others
                logger.exception("practice plan failed for a household")

    while not stop.is_set():
        try:
            await asyncio.to_thread(run_once)
        except Exception:  # noqa: BLE001
            logger.exception("practice planner loop failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
        except asyncio.TimeoutError:
            pass
