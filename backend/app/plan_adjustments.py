"""Planner adjustments that come from what the household told the energy assistant.

Chris chose for these to apply automatically: when a household note describes how the
home really works, the assistant records a matching adjustment and the practice plan
uses it straight away. Every adjustment is a fixed, bounded kind; the plan lists the
active ones in its notes, and the household removes one by asking the assistant.

Kinds:
* ``thermostats_held_open``: thermostats from one source (e.g. Meross) are held at a high
  setpoint so their valves stay open. Their setpoints are not comfort targets, so the
  plan and the learned profile ignore them.
* ``secondary_heat``: another heat source (e.g. a log burner) warms the home in a daily
  window. Room readings in that window are left out of learning how fast the home cools,
  because the burner's heat would make the building look better insulated than it is.
* ``priority_room``: a room that runs cold must still be comfortable, so the plan
  judges comfort by the cooler of the home's average and that room.

Adjustments change only what the plan *thinks*. They never send a command; heating and
hot water stay practice-only, and the battery stays behind the existing safety gate and
live flags.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, time, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from .db import SessionLocal, SettingRecord

LONDON = ZoneInfo("Europe/London")
MAX_ADJUSTMENTS = 10
KINDS = ("thermostats_held_open", "secondary_heat", "priority_room")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _key(household_id: int) -> str:
    return f"plan_adjustments:{household_id}"


def load(household_id: int, sessions=SessionLocal) -> list[dict]:
    with sessions() as db:
        record = db.get(SettingRecord, _key(household_id))
        try:
            value = json.loads(record.value) if record else []
        except ValueError:
            value = []
    return [a for a in value if isinstance(a, dict) and a.get("kind") in KINDS] if isinstance(value, list) else []


def _save(household_id: int, value: list[dict], sessions=SessionLocal) -> None:
    with sessions() as db:
        record = db.get(SettingRecord, _key(household_id))
        if record is None:
            db.add(SettingRecord(key=_key(household_id), value=json.dumps(value)))
        else:
            record.value = json.dumps(value)
        db.commit()


def _clean(text: str | None, limit: int = 60) -> str:
    return " ".join(str(text or "").split())[:limit]


def validate(kind: str, params: dict) -> dict:
    """Return the cleaned parameters for one adjustment, or raise ValueError with a reason."""
    if kind == "thermostats_held_open":
        source = _clean(params.get("source"), 30).lower()
        if not source:
            raise ValueError("Say which thermostats, for example meross.")
        return {"source": source}
    if kind == "secondary_heat":
        start, end = str(params.get("from", "")), str(params.get("to", ""))
        if not (_HHMM.match(start) and _HHMM.match(end)) or start == end:
            raise ValueError("Give the usual times as HH:MM, for example 17:00 to 23:00.")
        return {"heat_source": _clean(params.get("heat_source")) or "secondary heat", "room": _clean(params.get("room")) or None,
                "from": start, "to": end}
    if kind == "priority_room":
        room = _clean(params.get("room"))
        if not room:
            raise ValueError("Say which room.")
        return {"room": room}
    raise ValueError(f"Unknown adjustment {kind!r}.")


def add(household_id: int, kind: str, params: dict, note: str | None = None, now: datetime | None = None,
        sessions=SessionLocal) -> dict:
    cleaned = validate(kind, params)
    current = load(household_id, sessions)
    # One of each kind per source or room: a new one replaces the old.
    same = (lambda a: a["kind"] == kind and (
        (kind == "thermostats_held_open" and a["params"]["source"] == cleaned["source"])
        or (kind == "secondary_heat" and a["params"]["heat_source"].lower() == cleaned["heat_source"].lower())
        or (kind == "priority_room" and a["params"]["room"].lower() == cleaned["room"].lower())))
    current = [a for a in current if not same(a)]
    item = {"id": uuid4().hex[:8], "kind": kind, "params": cleaned, "note": _clean(note, 300) or None,
            "created_at": (now or datetime.now(timezone.utc)).isoformat(timespec="minutes")}
    current = [*current, item][-MAX_ADJUSTMENTS:]
    _save(household_id, current, sessions)
    return {"saved": True, "adjustment": item, "describe": describe(item)}


def remove(household_id: int, adjustment_id: str, sessions=SessionLocal) -> dict:
    current = load(household_id, sessions)
    kept = [a for a in current if a["id"] != adjustment_id]
    if len(kept) == len(current):
        raise ValueError(f"There is no adjustment {adjustment_id}.")
    _save(household_id, kept, sessions)
    return {"removed": adjustment_id, "remaining": len(kept)}


def describe(item: dict) -> str:
    p = item["params"]
    if item["kind"] == "thermostats_held_open":
        return f"{p['source'].title()} thermostats are held open, so the plan ignores their setpoints."
    if item["kind"] == "secondary_heat":
        where = f" in the {p['room']}" if p.get("room") else ""
        return (f"A {p['heat_source']}{where} heats the home {p['from']}–{p['to']}, so those hours are left out "
                "when learning how fast the home cools.")
    return f"The plan keeps the {p['room']} comfortable, judging comfort by the cooler of it and the home's average."


# Applying them --------------------------------------------------------------------

def held_open(plugin_id: str, adjustments: list[dict]) -> bool:
    sources = {a["params"]["source"] for a in adjustments if a["kind"] == "thermostats_held_open"}
    return any(source in plugin_id.lower() for source in sources)


def _in_window(when: datetime, start: str, end: str) -> bool:
    local = when.astimezone(LONDON).time()
    a, b = time.fromisoformat(start), time.fromisoformat(end)
    return a <= local < b if a < b else (local >= a or local < b)


def in_secondary_heat(when: datetime, adjustments: list[dict]) -> bool:
    return any(_in_window(when, a["params"]["from"], a["params"]["to"]) for a in adjustments if a["kind"] == "secondary_heat")


def priority_room_c(rooms: list[tuple[str, float]], adjustments: list[dict]) -> tuple[float, str] | None:
    """The coldest fresh reading from a priority room, matched by name: (temperature, room name)."""
    wanted = [a["params"]["room"].lower() for a in adjustments if a["kind"] == "priority_room"]
    found = [(temp, name) for name, temp in rooms
             if any(w in (name or "").lower() or (name or "").lower() in w for w in wanted if name)]
    return min(found) if found else None


def comfort_room_c(base: float | None, rooms: list[tuple[str, float]], adjustments: list[dict]) -> tuple[float | None, str | None]:
    """The room temperature the plan should judge comfort by, and a note when a priority room lowered it."""
    found = priority_room_c(rooms, adjustments)
    if found is None:
        return base, None
    temp, name = found
    if base is None or temp < base:
        return round(temp, 1), f"Judging comfort by the {name} ({temp:.1f}°) because you said it runs cold."
    return base, None
