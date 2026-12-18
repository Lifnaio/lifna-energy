"""Deterministic plan validation. A plan with any blocking error is never dispatched.

Findings are ``blocking`` (the plan must not be executed), ``warning`` (it may be
executed but the household should know) or ``info``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .tariff import LONDON, SLOT

BLOCKING, WARNING, INFO = "blocking", "warning", "info"
BALANCE_TOLERANCE_KWH = 0.02


@dataclass
class Context:
    now: datetime
    battery_reserve_pct: float = 10.0
    battery_soc_age: timedelta | None = None
    battery_fresh: timedelta = timedelta(minutes=30)
    room_age: timedelta | None = None
    prices_known: int = 0
    slots: int = 0
    forecast_available: bool = True
    forecast_confidence: float = 1.0
    min_forecast_confidence: float = 0.3
    target_c: float = 20.0
    band_c: float = 0.5
    min_target_duration_min: int = 120
    max_target_changes_per_day: int = 6
    battery_to_ev: bool = False
    grid_import_limit_kw: float | None = None
    export_limit_kw: float | None = None
    manual_override: str | None = None
    hot_water_min_c: float = 40.0
    supported_live: set = field(default_factory=lambda: {("givenergy:battery", "charge_slot"), ("givenergy:battery", "force_export")})


def _f(severity: str, code: str, message: str, at: str | None = None) -> dict:
    return {"severity": severity, "code": code, "message": message, "at": at}


def validate(plan: dict, commands: list[dict], ctx: Context) -> dict:
    findings: list[dict] = []
    slots = plan.get("slots") or []
    add = findings.append

    # Time grid: strictly consecutive UTC half-hours (handles the 23- and 25-hour days at the clock changes).
    starts = [datetime.fromisoformat(s["start"]) for s in slots]
    for a, b in zip(starts, starts[1:], strict=False):
        if b - a != SLOT:
            add(_f(BLOCKING, "time_grid", f"Half-hours are not consecutive at {a.isoformat()}.", a.isoformat()))
            break
    if len(set(starts)) != len(starts):
        add(_f(BLOCKING, "time_grid", "The plan has repeated half-hours."))

    # Data freshness and availability.
    if ctx.battery_soc_age is not None and ctx.battery_soc_age > ctx.battery_fresh:
        add(_f(WARNING, "stale_battery", f"The battery reading is {int(ctx.battery_soc_age.total_seconds() // 60)} minutes old."))
    if ctx.slots and ctx.prices_known < ctx.slots:
        sev = BLOCKING if ctx.prices_known < ctx.slots // 2 else WARNING
        add(_f(sev, "tariff", f"{ctx.slots - ctx.prices_known} of {ctx.slots} half-hours have no price."))
    if not ctx.forecast_available:
        add(_f(WARNING, "forecast", "No weather forecast: outdoor temperature and solar are assumed."))
    elif ctx.forecast_confidence < ctx.min_forecast_confidence:
        add(_f(WARNING, "forecast_confidence", f"Forecast confidence {ctx.forecast_confidence:.0%} is below the "
               f"{ctx.min_forecast_confidence:.0%} you asked for."))
    if ctx.manual_override:
        add(_f(INFO, "manual_override", ctx.manual_override))

    # Battery: reserve, energy balance, feasibility.
    for s in slots:
        b = s.get("battery") or {}
        soc = b.get("soc_pct")
        if soc is not None and soc < ctx.battery_reserve_pct - 1.0 and b.get("mode") in ("cover", "export"):
            add(_f(BLOCKING, "reserve", f"The battery is planned to go below its {ctx.battery_reserve_pct:.0f}% reserve.", s["start"]))
            break
    for s in slots:
        e = s.get("energy")
        if not e:
            continue
        supply = e["solar"] + e["discharge"] + e["grid_in"]
        demand = e["load"] + e["ev"] + e["charge_grid"] + e["charge_solar"] + e["grid_out"] + e.get("curtailed", 0.0)
        if abs(supply - demand) > BALANCE_TOLERANCE_KWH:
            add(_f(BLOCKING, "energy_balance", f"Energy doesn't balance by {supply - demand:+.2f} kWh.", s["start"]))
            break
        if ctx.grid_import_limit_kw and e["grid_in"] * 2 > ctx.grid_import_limit_kw + 1e-6:
            add(_f(WARNING, "import_limit", f"Grid import {e['grid_in'] * 2:.1f} kW exceeds the {ctx.grid_import_limit_kw:.1f} kW limit.", s["start"]))
        if ctx.export_limit_kw and e["grid_out"] * 2 > ctx.export_limit_kw + 1e-6:
            add(_f(BLOCKING, "export_limit", f"Export {e['grid_out'] * 2:.1f} kW exceeds the {ctx.export_limit_kw:.1f} kW limit.", s["start"]))
        if e["charge_grid"] > 0.01 and e["grid_out"] > 0.01:
            add(_f(BLOCKING, "import_export_loop", "The battery charges from the grid while exporting.", s["start"]))
        if not ctx.battery_to_ev and e["ev"] > 0 and e["discharge"] > 0.01 and (s.get("battery") or {}).get("mode") == "cover":
            add(_f(BLOCKING, "battery_to_ev", "The battery would discharge into the EV, which isn't enabled.", s["start"]))
    for w in plan.get("battery_windows") or []:
        if w["target_pct"] and not w["feasible"]:
            add(_f(WARNING, "battery_feasibility", f"Asking for {w['target_pct']:.0f}% but only about {w['achievable_pct']:.0f}% "
                   f"is achievable by {w['deadline_local']}; the plan uses the achievable figure.", w["start"]))
        if w["target_pct"] and not 4 <= w["target_pct"] <= 100:
            add(_f(BLOCKING, "battery_target", f"Charge target {w['target_pct']}% is outside 4–100%.", w["start"]))

    # Commands: capability, overlaps, conflicts, local-time sanity.
    by_device: dict[str, list[dict]] = {}
    for c in commands:
        by_device.setdefault(c["device"], []).append(c)
        start, end = datetime.fromisoformat(c["start"]), datetime.fromisoformat(c["end"])
        if end <= start:
            add(_f(BLOCKING, "command_window", f"{c['summary']} ends before it starts.", c["start"]))
        if start.astimezone(LONDON).strftime("%H:%M") == end.astimezone(LONDON).strftime("%H:%M"):
            add(_f(BLOCKING, "command_window", f"{c['summary']} starts and ends at the same local time.", c["start"]))
        if start.astimezone(LONDON).utcoffset() != end.astimezone(LONDON).utcoffset():
            add(_f(WARNING, "clock_change", f"{c['summary']} crosses a clock change; inverter slots use local time.", c["start"]))
        if (c["device"], c["action"]) not in ctx.supported_live:
            c["live_blocked"] = "practice only: this control isn't supported for live use yet"
        if c["action"] in ("charge_slot",) and not 4 <= (c["params"].get("target_pct") or 0) <= 100:
            add(_f(BLOCKING, "battery_target", f"{c['summary']}: target outside 4–100%.", c["start"]))
        price_known = all(s.get("import_pence") is not None for s in slots
                          if start <= datetime.fromisoformat(s["start"]) < end)
        if not price_known and c["device"].startswith("givenergy"):
            add(_f(BLOCKING, "tariff", f"{c['summary']} covers half-hours with no price.", c["start"]))
    for _device, items in by_device.items():
        items = sorted(items, key=lambda c: c["start"])
        for a, b in zip(items, items[1:], strict=False):
            if datetime.fromisoformat(b["start"]) < datetime.fromisoformat(a["end"]):
                add(_f(BLOCKING, "overlap", f"{a['summary']} overlaps {b['summary']}.", b["start"]))
    for a in by_device.get("givenergy:battery", []):
        for b in by_device.get("givenergy:battery", []):
            if a["action"] == "charge_slot" and b["action"] == "force_export" and a["start"] < b["end"] and b["start"] < a["end"]:
                add(_f(BLOCKING, "conflict", "A grid charge and a forced export overlap.", b["start"]))

    # Heating stability and comfort.
    setpoints = [(s.get("heating") or {}).get("setpoint_c") for s in slots]
    kinds = [(s.get("heating") or {}).get("action") for s in slots]
    changes = sum(1 for a, b in zip(setpoints, setpoints[1:], strict=False) if a != b)
    per_day = changes / max(1, len(slots) / 48)
    if per_day > ctx.max_target_changes_per_day:
        add(_f(WARNING, "heating_stability", f"{changes} heating target changes in the plan."))
    min_slots = max(1, ctx.min_target_duration_min // 30)
    i = 0
    while i < len(setpoints):
        j = i
        while j + 1 < len(setpoints) and setpoints[j + 1] == setpoints[i]:
            j += 1
        if 0 < i and j < len(setpoints) - 1 and (j - i + 1) < min_slots and kinds[i] not in ("event", "setback"):
            sev = BLOCKING if setpoints[i - 1] == setpoints[j + 1] else WARNING
            add(_f(sev, "heating_short_block", f"A {(j - i + 1) * 30}-minute heating target at {slots[i]['start']} is shorter "
                   f"than the {ctx.min_target_duration_min}-minute minimum" + (" and then switches back." if sev == BLOCKING else "."),
                   slots[i]["start"]))
        i = j + 1
    rooms = [s.get("room_c") for s in slots[4:] if s.get("room_c") is not None]
    if rooms:
        if min(rooms) < ctx.target_c - ctx.band_c - 0.5:
            add(_f(WARNING, "comfort_low", f"Rooms are predicted to fall to {min(rooms):.1f}°."))
        if max(rooms) > ctx.target_c + ctx.band_c + 0.5:
            add(_f(WARNING, "comfort_high", f"Rooms are predicted to reach {max(rooms):.1f}°."))
    risk = (plan.get("cycling") or {}).get("predicted", {}).get("risk")
    if risk == "high":
        add(_f(WARNING, "cycling", (plan.get("cycling") or {}).get("predicted", {}).get("text", "High cycling risk.")))
    hw = [s.get("cylinder_c") for s in slots if s.get("cylinder_c") is not None]
    if hw and min(hw) < ctx.hot_water_min_c - 1:
        add(_f(WARNING, "hot_water", "The hot water cylinder is predicted to run low before it can be reheated."))

    blocking = [f for f in findings if f["severity"] == BLOCKING]
    return {"eligible": not blocking, "status": "blocked" if blocking else ("warnings" if any(f["severity"] == WARNING for f in findings) else "valid"),
            "findings": findings, "counts": {sev: sum(1 for f in findings if f["severity"] == sev) for sev in (BLOCKING, WARNING, INFO)}}
