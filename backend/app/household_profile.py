"""What lifnaEnergy has learned about the household's heating, hot water and cooling needs.

Built from the household's own readings: every thermostat and room sensor (Vaillant
zones, Meross thermostats and valves), the heat pump's hourly energy by mode, the
hot water cylinder temperature, and the calibrated building model the optimiser
already learns (heat loss and how quickly the home cools). Plus notes the household
has told the assistant, such as when the home is empty or how many showers a day.

Everything is summarised to a few numbers and short schedules so it fits in one
assistant tool result. Pure helpers are kept free of I/O for testing.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import mean
from zoneinfo import ZoneInfo

from .db import SessionLocal, SettingRecord

log = logging.getLogger(__name__)
LONDON = ZoneInfo("Europe/London")
DAYS = 14
COOLING_DAYS = 30
MAX_NOTES = 30
MAX_NOTE_CHARS = 300
DRAW_DROP_C = 2.0


def _local_hour(when: datetime) -> int:
    return when.astimezone(LONDON).hour


def _hhmm(hour: int) -> str:
    return f"{hour % 24:02d}:00"


def hourly_profile(rows: list[tuple[datetime, float]]) -> list[float | None]:
    """Average value for each local hour of the day (0-23)."""
    buckets: dict[int, list[float]] = defaultdict(list)
    for when, value in rows:
        buckets[_local_hour(when)].append(value)
    return [round(mean(buckets[h]), 1) if buckets[h] else None for h in range(24)]


def schedule(profile: list[float | None]) -> list[dict]:
    """Join hours with the same (rounded to 0.5°) value into runs, such as 06:00-22:00 at 20.5°."""
    runs: list[dict] = []
    for hour, value in enumerate(profile):
        level = None if value is None else round(value * 2) / 2
        if runs and runs[-1]["c"] == level:
            runs[-1]["to"] = _hhmm(hour + 1)
        else:
            runs.append({"from": _hhmm(hour), "to": _hhmm(hour + 1), "c": level})
    if len(runs) > 1 and runs[0]["c"] == runs[-1]["c"]:  # Overnight runs wrap past midnight.
        runs[0]["from"] = runs.pop()["from"]
    return [run for run in runs if run["c"] is not None]


def _pair(temps: list[tuple[datetime, float]], targets: list[tuple[datetime, float]]) -> list[tuple[float, float]]:
    """Each room reading with the most recent target before it."""
    targets = sorted(targets)
    pairs, index, current = [], 0, None
    for when, temp in sorted(temps):
        while index < len(targets) and targets[index][0] <= when:
            current = targets[index][1]
            index += 1
        if current is not None:
            pairs.append((temp, current))
    return pairs


def room_summary(name: str, source: str, temps: list[tuple[datetime, float]], targets: list[tuple[datetime, float]],
                 cooling_target_c: float | None) -> dict:
    temp_profile = hourly_profile(temps)
    pairs = _pair(temps, targets)
    known = [(h, v) for h, v in enumerate(temp_profile) if v is not None]
    summary = {
        "room": name, "source": source, "readings": len(temps),
        "average_c": round(mean(v for _, v in temps), 1) if temps else None,
        "coldest_hour": _hhmm(min(known, key=lambda x: x[1])[0]) if known else None,
        "warmest_hour": _hhmm(max(known, key=lambda x: x[1])[0]) if known else None,
        "temperature_by_time": schedule(temp_profile),
        "learned_target_schedule": schedule(hourly_profile(targets)) if targets else None,
    }
    if pairs:
        summary["share_below_target_pct"] = round(100 * sum(t < s - 0.5 for t, s in pairs) / len(pairs))
        summary["share_above_target_pct"] = round(100 * sum(t > s + 1.0 for t, s in pairs) / len(pairs))
    if cooling_target_c is not None and temps:
        summary["share_above_cooling_target_pct"] = round(100 * sum(t > cooling_target_c for _, t in temps) / len(temps))
    return summary


def draw_events(dhw: list[tuple[datetime, float]], reheating_hours: set[datetime]) -> list[tuple[datetime, float]]:
    """Falls in cylinder temperature of at least DRAW_DROP_C within an hour, outside reheats: hot water being used."""
    events, readings = [], sorted(dhw)
    start = 0
    for end in range(1, len(readings)):
        while readings[end][0] - readings[start][0] > timedelta(hours=1):
            start += 1
        drop = max(v for _, v in readings[start:end]) - readings[end][1]
        when = readings[end][0]
        if drop >= DRAW_DROP_C and when.replace(minute=0, second=0, microsecond=0) not in reheating_hours:
            if not events or when - events[-1][0] > timedelta(hours=1):
                events.append((when, round(drop, 1)))
                start = end
    return events


def hot_water_summary(dhw: list[tuple[datetime, float]], dhw_energy: list[tuple[datetime, float, str]],
                      days: int, configured_kwh: float | None) -> dict:
    """Hot water use from the cylinder temperature and the heat pump's hot water energy."""
    electric = sum(v for _, v, metric in dhw_energy if metric == "heat_pump_electric_kwh")
    heat = sum(v for _, v, metric in dhw_energy if metric == "heat_pump_heat_kwh")
    reheats = {when.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
               for when, value, metric in dhw_energy if metric == "heat_pump_electric_kwh" and value > 0.05}
    reheats |= {h + timedelta(hours=1) for h in reheats}
    events = draw_events(dhw, reheats)
    by_hour: dict[int, int] = defaultdict(int)
    for when, _ in events:
        by_hour[_local_hour(when)] += 1
    reheat_hours: dict[int, int] = defaultdict(int)
    for when, value, metric in dhw_energy:
        if metric == "heat_pump_electric_kwh" and value > 0.05:
            reheat_hours[_local_hour(when - timedelta(minutes=1))] += 1
    observed_days = max(1, len({w.astimezone(LONDON).date() for w, _ in dhw}) or days)
    return {
        "connected": bool(dhw or dhw_energy),
        "daily_heat_kwh": round(heat / days, 2) if heat else None,
        "daily_electric_kwh": round(electric / days, 2) if electric else None,
        "configured_daily_kwh": configured_kwh,
        "typical_cylinder_c": round(mean(v for _, v in dhw), 1) if dhw else None,
        "lowest_cylinder_c": round(min(v for _, v in dhw), 1) if dhw else None,
        "uses_per_day": round(len(events) / observed_days, 1) if dhw else None,
        "busiest_use_times": [{"hour": _hhmm(h), "uses": n} for h, n in sorted(by_hour.items(), key=lambda x: -x[1])[:4]],
        "reheat_times": [{"hour": _hhmm(h), "days": n} for h, n in sorted(reheat_hours.items(), key=lambda x: -x[1])[:4]],
    }


def cooling_summary(cooling_energy: list[tuple[datetime, float]], outdoor: list[tuple[datetime, float]],
                    rooms: list[dict], comfort: dict | None, days: int) -> dict:
    hottest = max((r for r in rooms if r.get("share_above_cooling_target_pct") is not None),
                  key=lambda r: r["share_above_cooling_target_pct"], default=None)
    warm_days: dict = defaultdict(float)
    for when, value in outdoor:
        day = when.astimezone(LONDON).date()
        warm_days[day] = max(warm_days[day], value)
    used = sum(v for _, v in cooling_energy)
    return {
        "season_setting": (comfort or {}).get("season"),
        "cooling_enabled": (comfort or {}).get("cooling_enabled"),
        "cooling_target_c": (comfort or {}).get("cooling_target_c"),
        "cooling_electric_kwh_last_30_days": round(used, 1) if cooling_energy else None,
        "days_cooling_ran": len({w.astimezone(LONDON).date() for w, v in cooling_energy if v > 0.05}),
        "days_above_24c_outdoors": sum(1 for v in warm_days.values() if v >= 24),
        "warmest_outdoor_c": round(max(warm_days.values()), 1) if warm_days else None,
        "room_most_often_over_cooling_target": hottest and {"room": hottest["room"], "share_pct": hottest["share_above_cooling_target_pct"]},
    }


# Household notes ---------------------------------------------------------------

def _notes_key(household_id: int) -> str:
    return f"assistant_notes:{household_id}"


def notes(household_id: int, sessions=SessionLocal) -> list[dict]:
    with sessions() as db:
        record = db.get(SettingRecord, _notes_key(household_id))
        try:
            value = json.loads(record.value) if record else []
        except ValueError:
            value = []
    return value if isinstance(value, list) else []


def _write_notes(household_id: int, value: list[dict], sessions=SessionLocal) -> None:
    with sessions() as db:
        record = db.get(SettingRecord, _notes_key(household_id))
        if record is None:
            db.add(SettingRecord(key=_notes_key(household_id), value=json.dumps(value)))
        else:
            record.value = json.dumps(value)
        db.commit()


def add_note(household_id: int, note: str, now: datetime | None = None, sessions=SessionLocal) -> dict:
    text = " ".join(str(note).split())[:MAX_NOTE_CHARS]
    if not text:
        raise ValueError("The note is empty.")
    current = notes(household_id, sessions)
    if any(item.get("text") == text for item in current):
        return {"saved": False, "reason": "Already noted.", "notes": len(current)}
    current = [*current, {"text": text, "saved_at": (now or datetime.now(timezone.utc)).isoformat(timespec="minutes")}][-MAX_NOTES:]
    _write_notes(household_id, current, sessions)
    return {"saved": True, "notes": len(current)}


def remove_note(household_id: int, number: int, sessions=SessionLocal) -> dict:
    current = notes(household_id, sessions)
    if not 1 <= number <= len(current):
        raise ValueError(f"There is no note {number}.")
    removed = current.pop(number - 1)
    _write_notes(household_id, current, sessions)
    return {"removed": removed["text"], "notes": len(current)}


# Setup answers -----------------------------------------------------------------
# Optional questions asked while setting up the home. Each answer becomes a household note with
# source "setup", so the assistant reads them like its own notes. They change nothing by themselves:
# the plan and devices only change once the household has approved a suggestion.

SETUP_SOURCE = "setup"
SECONDARY_HEAT = {"log_burner": "a log burner", "open_fire": "an open fire", "other": "another heat source"}
THERMOSTATS = {"vaillant": "Vaillant heat pump controls", "meross": "Meross smart thermostats", "hive": "Hive",
               "nest": "Nest", "tado": "tado", "trvs": "radiator valves (TRVs)"}
DEVICES = {"ev_charger": "an EV charger", "home_battery": "a home battery", "solar": "solar panels",
           "cylinder": "a hot water cylinder"}


def _clean(text: str | None, limit: int = 200) -> str:
    return " ".join(str(text or "").split())[:limit].rstrip(" .")


def _span(start: str | None, end: str | None) -> str:
    return f" from {start} to {end}" if start and end else f" from {start}" if start else f" until {end}" if end else ""


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def setup_sentences(answers: dict) -> list[tuple[str, str]]:
    """(question, note) pairs in the household's terms, leaving out unanswered questions."""
    a = {k: v for k, v in answers.items() if v not in (None, "", [])}
    out: list[tuple[str, str]] = []
    daytime = a.get("home_daytime")
    if daytime == "usually_home":
        out.append(("routine", "Someone is usually at home during the day."))
    elif daytime == "out_weekdays":
        out.append(("routine", f"The home is usually empty on weekdays{_span(a.get('out_from'), a.get('out_to'))}."))
    elif daytime == "varies":
        out.append(("routine", "Who is at home during the day varies from week to week."))
    if a.get("wake_time") or a.get("bed_time"):
        parts = [f"get up around {a['wake_time']}" if a.get("wake_time") else "", f"go to bed around {a['bed_time']}" if a.get("bed_time") else ""]
        out.append(("sleep", f"The household usually {' and '.join(p for p in parts if p)}."))
    heat = a.get("secondary_heat")
    if heat == "none":
        out.append(("secondary_heat", "The home has no log burner or other heat source besides the heat pump."))
    elif heat in SECONDARY_HEAT:
        room = _clean(a.get("secondary_heat_room"), 60)
        room = room[:1].lower() + room[1:] if room[1:2].islower() else room  # "Living room" -> "living room"
        out.append(("secondary_heat", f"The home has {SECONDARY_HEAT[heat]}{' in the ' + room if room else ''}, usually lit"
                                      f"{_span(a.get('secondary_heat_from'), a.get('secondary_heat_to')) or ' at times'}."))
    cold = _clean(a.get("cold_rooms"))
    if cold:
        out.append(("cold_rooms", f"Rooms that run cold: {cold}."))
    feels = {"cold": "Someone in the home feels the cold.", "heat": "Someone in the home feels the heat.",
             "neither": "Nobody in the home is especially sensitive to cold or heat."}.get(a.get("feels"))
    if feels:
        out.append(("feels", feels))
    water = []
    if a.get("showers_per_day") is not None:
        water.append(f"about {a['showers_per_day']} shower{'s' if a['showers_per_day'] != 1 else ''} a day")
    if a.get("baths_per_week") is not None:
        water.append(f"about {a['baths_per_week']} bath{'s' if a['baths_per_week'] != 1 else ''} a week")
    busy = {"morning": "mostly in the morning", "evening": "mostly in the evening", "both": "in the morning and evening",
            "spread": "spread through the day"}.get(a.get("hot_water_busy"))
    if water or busy:
        out.append(("hot_water", f"Hot water use: {_list(water) if water else 'showers and baths'}{', ' + busy if busy else ''}."))
    cooling = {"none": "The home doesn't use cooling in summer.",
               "heat_pump": "The heat pump is used for cooling in summer.",
               "air_con": "The home uses air conditioning or portable coolers in summer.",
               "would_like": "The household would like cooling in summer but doesn't use it yet."}.get(a.get("cooling"))
    if cooling:
        out.append(("cooling", cooling))
    stats = [THERMOSTATS[t] for t in a.get("thermostats", []) if t in THERMOSTATS]
    if stats:
        out.append(("thermostats", f"Thermostats and controls in the home: {_list(stats)}."))
    if a.get("thermostats_held_open") is True:
        out.append(("thermostats_held_open", "Some thermostats are left at a high setpoint so their valves stay open."))
    devices = [DEVICES[d] for d in a.get("devices", []) if d in DEVICES]
    other = _clean(a.get("other_devices"), 120)
    if devices or other:
        out.append(("devices", f"Other energy devices: {_list(devices + ([other] if other else []))}."))
    extra = _clean(a.get("anything_else"), MAX_NOTE_CHARS - 20)
    if extra:
        out.append(("anything_else", f"{extra}."))
    return out


def _setup_key(household_id: int) -> str:
    return f"household_setup:{household_id}"


def setup_answers(household_id: int, sessions=SessionLocal) -> dict:
    with sessions() as db:
        record = db.get(SettingRecord, _setup_key(household_id))
        try:
            value = json.loads(record.value) if record else {}
        except ValueError:
            value = {}
    return value if isinstance(value, dict) else {}


def save_setup_answers(household_id: int, answers: dict, now: datetime | None = None, sessions=SessionLocal) -> dict:
    """Replace earlier setup notes with these answers. Notes from chat are kept."""
    stamp = (now or datetime.now(timezone.utc)).isoformat(timespec="minutes")
    setup = [{"text": text, "saved_at": stamp, "source": SETUP_SOURCE, "question": question}
             for question, text in setup_sentences(answers)]
    chat = [n for n in notes(household_id, sessions) if n.get("source") != SETUP_SOURCE]
    keep = MAX_NOTES - len(setup)
    _write_notes(household_id, setup + (chat[-keep:] if keep > 0 else []), sessions)
    with sessions() as db:
        record = db.get(SettingRecord, _setup_key(household_id))
        if record is None:
            db.add(SettingRecord(key=_setup_key(household_id), value=json.dumps(answers)))
        else:
            record.value = json.dumps(answers)
        db.commit()
    return {"saved": len(setup), "notes": [n["text"] for n in setup]}


# The profile -------------------------------------------------------------------

def build(household_id: int, weather_source, now: datetime | None = None, sessions=SessionLocal) -> dict:
    from .automation_plan import load_settings as load_comfort
    from .heating import _labels
    from .optimiser_service import load_settings as load_optimiser, thermal_model
    from .plugins.store import PluginStore

    now = now or datetime.now(timezone.utc)
    store = PluginStore(sessions)
    comfort, comfort_saved = load_comfort(household_id, sessions)
    comfort_view = {"season": comfort.season, "cooling_enabled": comfort.cooling_enabled,
                    "cooling_target_c": comfort.cooling_target_c, "target_c": comfort.target_c,
                    "setback": {"enabled": comfort.setback_enabled, "from": comfort.setback_start,
                                "to": comfort.setback_end, "c": comfort.setback_c},
                    "saved": comfort_saved}
    since = now - timedelta(days=DAYS)
    rows = store.readings_between(household_id, ["room_temp_c", "room_setpoint_c", "outdoor_temp_c", "dhw_temp_c"], since, now)
    labels = _labels(store, household_id, {r["plugin_id"] for r in rows})
    series: dict[tuple, list] = defaultdict(list)
    for r in rows:
        if isinstance(r["value"], (int, float)):
            series[(r["plugin_id"], r["device_id"], r["metric"])].append((r["observed_at"], float(r["value"])))

    from . import plan_adjustments
    adjustments = plan_adjustments.active(household_id, sessions)
    rooms = []
    for plugin_id, device_id in sorted({(p, d) for p, d, m in series if m == "room_temp_c"}):
        # Thermostats held open (for example at 26°) are valves, not comfort targets.
        held = plan_adjustments.held_open(plugin_id, adjustments)
        room = room_summary(labels.get((plugin_id, device_id)) or "Room", plugin_id.rsplit(".", 1)[-1],
                            series[(plugin_id, device_id, "room_temp_c")],
                            [] if held else series.get((plugin_id, device_id, "room_setpoint_c"), []),
                            comfort.cooling_target_c if comfort.cooling_enabled else None)
        if held:
            room["setpoint_ignored"] = "Held open as a valve, per your notes."
        rooms.append(room)

    dhw = [point for (p, d, m), points in series.items() if m == "dhw_temp_c" for point in points]
    energy = store.readings_between(household_id, ["heat_pump_electric_kwh", "heat_pump_heat_kwh"],
                                    now - timedelta(days=COOLING_DAYS), now)
    dhw_energy = [(r["observed_at"], float(r["value"]), r["metric"]) for r in energy
                  if r["device_id"].endswith(":domestic_hot_water") and r["observed_at"] > since]
    cooling_energy = [(r["observed_at"], float(r["value"])) for r in energy
                      if r["device_id"].endswith(":cooling") and r["metric"] == "heat_pump_electric_kwh"]
    outdoor_30 = [(r["observed_at"], float(r["value"])) for r in store.readings_between(
        household_id, ["outdoor_temp_c"], now - timedelta(days=COOLING_DAYS), now) if isinstance(r["value"], (int, float))]

    building = {"available": False}
    try:
        optimiser_settings, _ = load_optimiser(household_id, sessions)
        daily = weather_source.daily_forecast() if weather_source is not None else {"available": False}
        learned, _perf = thermal_model(household_id, optimiser_settings, daily, now, sessions)
        params = learned.params
        building = {
            "available": True, "confidence": round(learned.confidence, 2),
            "heat_loss_kw_per_k": round(getattr(params, "heat_loss_kw_per_k", 0) or 0, 3) or None,
            "heat_loss_source": learned.heat_loss_source,
            "cools_time_constant_h": round(learned.time_constant_h, 1) if learned.time_constant_h else None,
            "time_constant_source": learned.time_constant_source, "cooling_spells_used": learned.spells,
            "heating_system": optimiser_settings.heating_system, "thermal_mass_setting": optimiser_settings.thermal_mass,
            "notes": learned.notes[:6],
        }
    except Exception:  # noqa: BLE001 - the rest of the profile still helps
        log.exception("household profile: building model failed")

    return {
        "period_days": DAYS,
        "comfort_settings": comfort_view,
        "rooms": rooms,
        "building": building,
        "hot_water": hot_water_summary(dhw, dhw_energy, DAYS, comfort.hot_water_kwh),
        "cooling": cooling_summary(cooling_energy, outdoor_30, rooms, comfort_view, COOLING_DAYS),
        "household_notes": [{"number": i + 1, **n} for i, n in enumerate(notes(household_id, sessions))],
        "plan_adjustments": [{"id": a["id"], "kind": a["kind"], "params": a["params"], "status": a.get("status"),
                              "text": plan_adjustments.describe(a)} for a in plan_adjustments.load(household_id, sessions)],
    }
