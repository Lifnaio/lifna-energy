"""Device commands from a plan, with stable keys so re-planning never duplicates them.

A command's key is a hash of what it does (device, action, parameters, start), not
of when it was planned, so the same decision planned twice has the same key and is
queued once. The plan id is a hash of its command keys: when the commands change,
the plan id changes and queued commands from older plans are superseded.

GivEnergy has no "hold" mode. Holding the battery in cheap power is a charge slot
whose target is the charge the battery already has, which stops it discharging
while the house runs from the grid.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

from .tariff import Interval, runs, span

LIVE_CAPABLE = {("givenergy:battery", "charge_slot"), ("givenergy:battery", "force_export")}


def key_for(device: str, action: str, params: dict, start: str) -> str:
    raw = json.dumps([device, action, params, start], sort_keys=True, default=str)
    return f"{device}:{action}:{hashlib.sha1(raw.encode()).hexdigest()[:16]}"


def plan_id(commands: list[dict]) -> str:
    raw = "|".join(sorted(c["key"] for c in commands))
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def _command(device: str, action: str, start: datetime, end: datetime, params: dict, summary: str, reason: str) -> dict:
    s, e = start.isoformat(), end.isoformat()
    return {"device": device, "action": action, "start": s, "end": e, "params": params, "value": params.get("value"),
            "summary": summary, "reason": reason, "key": key_for(device, action, params, s),
            "live_capable": (device, action) in LIVE_CAPABLE}


def battery_commands(intervals: list[Interval], modes: list[str], targets: list, predicted: list[float],
                     reasons: list[str]) -> list[dict]:
    out: list[dict] = []
    i, n = 0, len(intervals)
    while i < n:
        mode = modes[i]
        if mode not in ("charge", "hold", "export"):
            i += 1
            continue
        j = i
        group = ("charge", "hold") if mode in ("charge", "hold") else ("export",)
        while j + 1 < n and modes[j + 1] in group:
            j += 1
        start, end = intervals[i].start, intervals[j].end
        if mode == "export":
            minutes = int((end - start).total_seconds() // 60)
            out.append(_command("givenergy:battery", "force_export", start, end, {"value": 0, "minutes": minutes},
                                f"GivEnergy: force export {span(start, end)}", reasons[i]))
        else:
            charge_targets = [targets[k] for k in range(i, j + 1) if modes[k] == "charge" and targets[k]]
            before = predicted[i - 1] if i > 0 else predicted[i]
            target = max(charge_targets) if charge_targets else float(min(100, max(4, round(before))))
            held = not charge_targets
            out.append(_command("givenergy:battery", "charge_slot", start, end, {"value": target, "target_pct": target},
                                f"GivEnergy: charge slot {span(start, end)} up to {target:.0f}%"
                                + (" (keeps the battery's charge)" if held else ""), reasons[i]))
        i = j + 1
    return out


def heating_commands(intervals: list[Interval], blocks: list, target_c: float, current_setpoint: float | None) -> list[dict]:
    """A Vaillant quick veto for each block that differs from the household's schedule."""
    out = []
    for block in blocks:
        if block.kind in ("steady", "setback", "off") or block.setpoint_c is None:
            continue
        start, end = intervals[block.first].start, intervals[block.last].end
        if block.first == 0 and current_setpoint is not None and abs(current_setpoint - block.setpoint_c) < 0.05:
            continue  # Already at this target: sending it again would be redundant.
        out.append(_command("vaillant:zones", "quick_veto", start, end, {"value": block.setpoint_c},
                            f"Vaillant: room target {block.setpoint_c:.1f}° {span(start, end)}, then back to the schedule",
                            block.reason))
    return out


def hot_water_commands(intervals: list[Interval], minutes: list[float], command: str | None, reason: str,
                       reasons_at: dict | None = None) -> list[dict]:
    """One command per reheat run, each with the reason for that reheat."""
    if not command:
        return []
    out = []
    for first, last in runs([m > 0 for m in minutes]):
        start, end = intervals[first].start, intervals[last].end
        why = (reasons_at or {}).get(start.isoformat(), reason)
        if command == "boost":
            out.append(_command("vaillant:hot_water", "boost", start, end, {"value": 0},
                                f"Vaillant: hot water boost {span(start, end)}", why))
        else:
            out.append(_command("vaillant:hot_water", "dhw_window", start, end, {"value": 0},
                                f"Vaillant: hot water time window {span(start, end)} (normal heat pump production)", why))
    return out


def unchanged(previous: list[dict], current: list[dict]) -> bool:
    return {c["key"] for c in previous} == {c["key"] for c in current}
