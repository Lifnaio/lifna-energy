"""Half-hourly comfort and cost planner, run in practice mode.

Given the household's comfort settings, prices for the next 24 hours, the
weather forecast, the battery's charge and a simple model of how the house
uses heat, it decides for each half-hour:

* the battery mode: charge from the grid, cover the house, export, or idle;
* the room temperature to aim for: pre-heat, hold, coast or pre-cool;
* when to heat hot water.

Every decision carries a plain reason, and the plan is costed against a
baseline that heats to the target all day and only charges the battery from
solar. The planner is rules-based so each choice is easy to check. It is pure:
no database, network or clock, so it is tested without devices.

Practice mode: nothing here sends anything. ``would_send`` lists the commands a
future version would issue, each passed through ``validate_command`` in
Simulate mode, which can only ever answer "simulated".
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta
from math import ceil
from zoneinfo import ZoneInfo

from .automation import AutomationMode, Command, validate_command
from .heating_forecast import HDD_BASE_C

LONDON = ZoneInfo("Europe/London")
SLOT = timedelta(minutes=30)
SLOTS_PER_DAY = 48
# A slot is "cheap" when it sits in the bottom 15% of the horizon's price range.
CHEAP_SPREAD = 0.15
FLAT_SPREAD_PENCE = 3.0
# Only a short, distinct expensive period (like 16:00–19:00) is treated as a peak.
MAX_PEAK = timedelta(hours=6)
# Heat stored by pre-heating is mostly recovered while coasting afterwards.
COAST_RECOVERY = 0.8
MAX_COAST_SLOTS = 10
# Pre-heat only when the next 12 hours are cold enough for it to matter.
PREHEAT_BELOW_C = 12.0
# Cooling demand per degree of outdoor temperature above the cooling target, per day.
ASSUMED_COOLING_KWH_PER_DEGREE_DAY = 1.0
ASSUMED_KWH_PER_DEGREE_DAY = 2.0
ASSUMED_BASE_KWH_PER_SLOT = 0.2
ASSUMED_HOT_WATER_KWH = 2.5
BATTERY_EFFICIENCY = 0.95
SOLAR_SURPLUS_KWH = 0.5  # per half-hour (1 kW) before solar counts as spare


@dataclass(frozen=True)
class ComfortSettings:
    target_c: float = 20.5
    band_c: float = 0.5
    season: str = "auto"  # auto, heating, cooling or off
    cooling_enabled: bool = True
    cooling_target_c: float = 23.0
    setback_enabled: bool = False
    setback_start: str = "22:30"
    setback_end: str = "06:30"
    setback_c: float = 18.5
    battery_capacity_kwh: float = 9.5
    battery_max_kw: float = 3.0
    battery_reserve_pct: float = 10.0
    hot_water_kwh: float = ASSUMED_HOT_WATER_KWH
    events: tuple = ()  # ({"kind": "saving_session" | "happy_hour", "start": iso, "end": iso}, ...)


@dataclass(frozen=True)
class SlotInput:
    start: datetime
    import_pence: float | None
    export_pence: float | None = None
    outdoor_c: float | None = None
    solar_kwh: float = 0.0
    base_kwh: float = ASSUMED_BASE_KWH_PER_SLOT
    ev_dispatch: bool = False


@dataclass(frozen=True)
class HouseModel:
    kwh_per_degree_day: float = ASSUMED_KWH_PER_DEGREE_DAY
    source: str = "assumed"  # measured (heat pump meter), whole_home, or assumed
    days_used: int = 0


@dataclass(frozen=True)
class PlanInputs:
    now: datetime
    slots: list[SlotInput]
    settings: ComfortSettings = field(default_factory=ComfortSettings)
    room_c: float | None = None
    battery_soc_pct: float | None = None
    house: HouseModel = field(default_factory=HouseModel)
    hot_water_connected: bool = False
    notes: tuple[str, ...] = ()


def _local(when: datetime) -> datetime:
    return when.astimezone(LONDON)


def _hm(when: datetime) -> str:
    return _local(when).strftime("%H:%M")


def _span(start: datetime, end: datetime) -> str:
    return f"{_hm(start)}–{_hm(end)}"


def _parse_hm(text: str) -> time:
    hours, minutes = text.split(":")
    return time(int(hours), int(minutes))


def _in_window(when: datetime, start: str, end: str) -> bool:
    """Whether local time of day falls in [start, end), which may run past midnight."""
    clock, a, b = _local(when).time(), _parse_hm(start), _parse_hm(end)
    return a <= clock < b if a <= b else clock >= a or clock < b


def _event_at(events, start: datetime) -> str | None:
    for event in events:
        try:
            begin, finish = datetime.fromisoformat(event["start"]), datetime.fromisoformat(event["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if begin <= start < finish:
            return event.get("kind")
    return None


def classify(prices: list[float | None]) -> tuple[list[str], dict]:
    """Price level per slot: cheap, standard or peak, plus the horizon's range."""
    known = [p for p in prices if p is not None]
    if not known:
        return ["unknown"] * len(prices), {}
    low, high = min(known), max(known)
    if high - low < FLAT_SPREAD_PENCE:
        return ["standard" if p is not None else "unknown" for p in prices], {"low": low, "high": high, "flat": True}
    ceiling = low + (high - low) * CHEAP_SPREAD
    levels = ["unknown" if p is None else "cheap" if p <= ceiling else "standard" for p in prices]
    # A peak is the dearest prices only when they form short runs; on Intelligent Octopus Go the whole day
    # outside the cheap slot is one price and is "standard", not "peak".
    peak = [i for i, p in enumerate(prices) if p is not None and p >= high * 0.95 and levels[i] != "cheap"]
    runs, run = [], []
    for i in peak:
        if run and i != run[-1] + 1:
            runs.append(run)
            run = []
        run.append(i)
    if run:
        runs.append(run)
    for run in runs:
        # A run cut off by the start or end of the horizon may be part of a long day rate, not a peak.
        if len(run) * SLOT <= MAX_PEAK and run[0] > 0 and run[-1] < len(prices) - 1:
            for i in run:
                levels[i] = "peak"
    return levels, {"low": low, "high": high, "flat": False, "cheap_ceiling": ceiling}


def _season(inputs: PlanInputs) -> tuple[str, str]:
    s = inputs.settings
    temps = [slot.outdoor_c for slot in inputs.slots if slot.outdoor_c is not None]
    mean = sum(temps) / len(temps) if temps else None
    high = max(temps) if temps else None
    if s.season == "off":
        return "off", "Heating and cooling are switched off in your comfort settings."
    if s.season == "heating":
        return "heating", "Heating season, as set in your comfort settings."
    if s.season == "cooling":
        return ("cooling", "Cooling season, as set in your comfort settings.") if s.cooling_enabled else \
            ("off", "Cooling season is chosen but cooling is turned off in your comfort settings.")
    room = inputs.room_c
    if s.cooling_enabled and ((room is not None and room > s.cooling_target_c + s.band_c)
                              or (high is not None and high >= s.cooling_target_c + 1)):
        return "cooling", (f"Rooms are {room:.1f}°, above your {s.cooling_target_c:.1f}° cooling target." if room is not None and room > s.cooling_target_c + s.band_c
                           else f"It reaches {high:.0f}° outside in the next day.")
    if (mean is not None and mean < HDD_BASE_C) or (room is not None and room < s.target_c - s.band_c):
        return "heating", (f"It averages {mean:.0f}° outside over the next day." if mean is not None else
                           f"Rooms are {room:.1f}°, below your {s.target_c:.1f}° target.")
    if mean is None:
        return "heating", "No outdoor forecast, so the planner assumes heating is needed."
    return "off", f"Mild weather ({mean:.0f}° average): neither heating nor cooling should be needed."


def _heat_kwh(house: HouseModel, setpoint: float, target: float, outdoor: float | None) -> float:
    """Heat pump electricity for one half-hour of space heating.

    The degree-day model was learnt at the household's usual temperature, taken as the
    target. Raising the setpoint by a degree moves the balance point up a degree.
    """
    if outdoor is None:
        outdoor = 8.0
    return house.kwh_per_degree_day * max(0.0, HDD_BASE_C + (setpoint - target) - outdoor) / SLOTS_PER_DAY


def _cool_kwh(setpoint: float, outdoor: float | None, solar_kwh: float) -> float:
    if outdoor is None:
        return 0.0
    # Sunshine heats the house as well as the outdoor air; count 1° per kWh of sunshine per half-hour.
    return ASSUMED_COOLING_KWH_PER_DEGREE_DAY * max(0.0, outdoor + solar_kwh - setpoint) / SLOTS_PER_DAY


@dataclass
class _Heating:
    setpoint: float | None
    action: str  # preheat, hold, coast, precool, setback, off
    reason: str


def _plan_heating(inputs: PlanInputs, season: str, levels: list[str], events: list[str | None],
                  surplus: list[bool]) -> list[_Heating]:
    s, slots = inputs.settings, inputs.slots
    n = len(slots)
    if season == "off":
        return [_Heating(None, "off", "No heating or cooling needed.") for _ in slots]
    prices = [slot.import_pence for slot in slots]
    high = max((p for p in prices if p is not None), default=None)
    plan: list[_Heating | None] = [None] * n

    if season == "cooling":
        target, band = s.cooling_target_c, s.band_c
        for i, slot in enumerate(slots):
            if events[i] == "saving_session":
                plan[i] = _Heating(target + band, "coast", f"Octopus saving event: let rooms drift up to {target + band:.1f}° and use as little as possible.")
            elif events[i + 1 if i + 1 < n else i] == "saving_session" and events[i] != "saving_session":
                plan[i] = _Heating(target - band, "precool", f"Pre-cool to {target - band:.1f}° before the Octopus saving event.")
            elif surplus[i]:
                plan[i] = _Heating(target - band, "precool", f"Pre-cool to {target - band:.1f}° while the panels cover it.")
            elif levels[i] == "cheap" or events[i] == "happy_hour":
                plan[i] = _Heating(target - band, "precool", f"Pre-cool to {target - band:.1f}° at {slot.import_pence or 0:.1f}p.")
            elif levels[i] == "peak":
                plan[i] = _Heating(target + band, "coast", f"Let rooms drift up to {target + band:.1f}° instead of cooling at {slot.import_pence:.1f}p.")
            else:
                plan[i] = _Heating(target, "hold", f"Cool to {target:.1f}°.")
        return plan  # type: ignore[return-value]

    target, band = s.target_c, s.band_c
    for i, slot in enumerate(slots):
        if s.setback_enabled and _in_window(slot.start, s.setback_start, s.setback_end):
            ends_soon = not _in_window(slot.start + timedelta(hours=2), s.setback_start, s.setback_end)
            if ends_soon and levels[i] == "cheap":
                plan[i] = _Heating(target, "preheat", f"Warm back up to {target:.1f}° at {slot.import_pence:.1f}p before the night setback ends.")
            else:
                plan[i] = _Heating(s.setback_c, "setback", f"Night setback to {s.setback_c:.1f}°.")

    def cold_ahead(i: int) -> bool:
        ahead = [x.outdoor_c for x in slots[i:i + 24] if x.outdoor_c is not None]
        return not ahead or sum(ahead) / len(ahead) < PREHEAT_BELOW_C

    # Pre-heat in cheap or free slots, and on spare solar; coast afterwards on the stored heat.
    stored = 0
    for i, slot in enumerate(slots):
        if plan[i] is not None:
            stored = 0
            continue
        nxt = events[i + 1] if i + 1 < n else None
        if events[i] == "saving_session":
            plan[i] = _Heating(target - band, "coast", f"Octopus saving event: coast down to {target - band:.1f}° on stored heat.")
            stored = 0
        elif nxt == "saving_session" or (i + 2 < n and events[i + 2] == "saving_session"):
            plan[i] = _Heating(target + band, "preheat", f"Pre-heat to {target + band:.1f}° before the Octopus saving event.")
            stored += 1
        elif events[i] == "happy_hour":
            plan[i] = _Heating(target + band, "preheat", f"Free electricity in an Octopus Happy Hour: pre-heat to {target + band:.1f}°.")
            stored += 1
        elif levels[i] == "cheap" and cold_ahead(i):
            plan[i] = _Heating(target + band, "preheat",
                               f"Pre-heat to {target + band:.1f}° at {slot.import_pence:.1f}p so the floors hold heat"
                               + (f" for later, when it costs {high:.1f}p." if high is not None else "."))
            stored += 1
        elif surplus[i] and cold_ahead(i):
            plan[i] = _Heating(target + band, "preheat", f"Spare solar: warm to {target + band:.1f}° while the panels cover it.")
            stored += 1
        elif stored > 0:
            coast = min(MAX_COAST_SLOTS, round(stored * COAST_RECOVERY))
            for j in range(i, min(n, i + coast)):
                if plan[j] is not None or levels[j] == "cheap" or events[j] or surplus[j]:
                    break
                plan[j] = _Heating(target - band, "coast", f"Coast down towards {target - band:.1f}° on heat stored earlier, "
                                   f"instead of buying it at {slots[j].import_pence or 0:.1f}p.")
            stored = 0
            if plan[i] is None:
                plan[i] = _Heating(target, "hold", f"Hold {target:.1f}°.")
        elif levels[i] == "peak":
            plan[i] = _Heating(target - band, "coast", f"Peak price {slot.import_pence:.1f}p: coast down towards {target - band:.1f}°.")
        else:
            plan[i] = _Heating(target, "hold", f"Hold {target:.1f}°.")
    return plan  # type: ignore[return-value]


def _hot_water_slots(inputs: PlanInputs, levels: list[str], events: list[str | None], surplus: list[bool]) -> tuple[set[int], str | None]:
    """The two consecutive slots in the next day where hot water is cheapest to heat."""
    if not inputs.hot_water_connected:
        return set(), None
    slots = inputs.slots[:SLOTS_PER_DAY]
    best, best_cost = None, None
    for i in range(len(slots) - 1):
        pair = (i, i + 1)
        if any(inputs.slots[j].import_pence is None for j in pair):
            continue
        cost = 0.0
        for j in pair:
            slot = inputs.slots[j]
            price = 0.0 if events[j] == "happy_hour" else slot.import_pence
            if surplus[j]:
                price = min(price, slot.export_pence or 0.0)  # Solar that would otherwise be exported.
            cost += price
        if best_cost is None or cost < best_cost - 1e-9:
            best, best_cost = i, cost
    if best is None:
        return set(), None
    a = inputs.slots[best]
    why = ("free electricity in an Octopus Happy Hour" if events[best] == "happy_hour"
           else "spare solar" if surplus[best] else f"the cheapest price in the next day ({a.import_pence:.1f}p)")
    return {best, best + 1}, f"Heat hot water {_span(a.start, inputs.slots[best + 1].start + SLOT)} using {why}."


def _battery_target(inputs: PlanInputs, i: int, net: list[float], levels: list[str], events: list[str | None]) -> tuple[float, float]:
    """Charge (%) needed at the end of the cheap run starting at i, and the kWh it covers."""
    s, n = inputs.settings, len(inputs.slots)
    j = i
    while j < n and (levels[j] == "cheap" or inputs.slots[j].ev_dispatch or events[j] == "happy_hour"):
        j += 1
    need = surplus = 0.0
    event_ahead = False
    k = j
    while k < n and not (levels[k] == "cheap" or inputs.slots[k].ev_dispatch or events[k] == "happy_hour"):
        if events[k] == "saving_session":
            event_ahead = True
        need += max(0.0, net[k])
        surplus += max(0.0, -net[k])
        k += 1
    if event_ahead:
        return 100.0, need
    kwh = max(0.0, need - surplus * BATTERY_EFFICIENCY) / BATTERY_EFFICIENCY
    pct = s.battery_reserve_pct + kwh / s.battery_capacity_kwh * 100 + 5
    return float(min(100, max(s.battery_reserve_pct, ceil(pct / 5) * 5))), need


def _simulate(inputs: PlanInputs, loads: list[float], modes: list[str], targets: list[float | None]):
    """Battery charge, grid import and export, and cost per slot for a set of battery modes."""
    s = inputs.settings
    capacity, step = s.battery_capacity_kwh, s.battery_max_kw * SLOT.total_seconds() / 3600
    reserve = capacity * s.battery_reserve_pct / 100
    has_battery = inputs.battery_soc_pct is not None
    soc = capacity * inputs.battery_soc_pct / 100 if has_battery else 0.0
    rows = []
    for i, slot in enumerate(inputs.slots):
        net = loads[i] - slot.solar_kwh
        grid_in = grid_out = 0.0
        mode = modes[i] if has_battery else "none"
        if mode == "charge":
            room = max(0.0, capacity * (targets[i] or 100) / 100 - soc)
            charge = min(step, room / BATTERY_EFFICIENCY)
            from_solar = min(charge, max(0.0, -net))
            soc += charge * BATTERY_EFFICIENCY
            grid_in = max(0.0, net) + (charge - from_solar)
            grid_out = max(0.0, -net - from_solar)
        elif mode in ("cover", "export"):
            if net >= 0:
                out = min(step, net, max(0.0, soc - reserve) * BATTERY_EFFICIENCY)
                soc -= out / BATTERY_EFFICIENCY
                grid_in = net - out
                if mode == "export":
                    extra = min(step - out, max(0.0, soc - reserve) * BATTERY_EFFICIENCY)
                    soc -= extra / BATTERY_EFFICIENCY
                    grid_out = extra
            else:
                into = min(step, -net, max(0.0, capacity - soc) / BATTERY_EFFICIENCY)
                if mode == "export":
                    into = 0.0
                soc += into * BATTERY_EFFICIENCY
                grid_out = -net - into
                if mode == "export":
                    extra = min(step, max(0.0, soc - reserve) * BATTERY_EFFICIENCY)
                    soc -= extra / BATTERY_EFFICIENCY
                    grid_out += extra
        elif mode == "hold":
            grid_in, grid_out = max(0.0, net), max(0.0, -net)
        else:  # no battery
            grid_in, grid_out = max(0.0, net), max(0.0, -net)
        price = slot.import_pence or 0.0
        cost = (grid_in * price - grid_out * (slot.export_pence or 0.0)) / 100
        rows.append({"soc_pct": round(soc / capacity * 100) if has_battery else None, "grid_in": grid_in,
                     "grid_out": grid_out, "cost": cost})
    return rows


def _would_send(windows: list[dict]) -> list[dict]:
    out = []
    for window in windows:
        command = Command(device_id=window["device"], action=window["action"], value=float(window.get("value") or 0),
                          idempotency_key=f"{window['device']}:{window['action']}:{window['start']}")
        state = validate_command(command, mode=AutomationMode.SIMULATE, telemetry_fresh=True, supported=True, enabled=False)
        out.append({**window, "state": state})
    return out


def _windows(slots: list[SlotInput], keys: list, describe) -> list[dict]:
    """Group consecutive slots with the same key into windows."""
    out: list[dict] = []
    for i, key in enumerate(keys):
        if key is None:
            continue
        if out and out[-1]["key"] == key and out[-1]["last"] == i - 1:
            out[-1]["last"] = i
            out[-1]["end"] = slots[i].start + SLOT
        else:
            out.append({"key": key, "first": i, "last": i, "start": slots[i].start, "end": slots[i].start + SLOT})
    return [describe(w) for w in out]


def build_plan(inputs: PlanInputs) -> dict:
    s = inputs.settings
    slots = list(inputs.slots)
    if not slots or all(slot.import_pence is None for slot in slots):
        return {"available": False, "mode": "practice",
                "message": "The planner needs Octopus prices for the next day. Check the Octopus connection in Settings."}
    events = [_event_at(s.events, slot.start) for slot in slots]
    # Free electricity in a Happy Hour.
    slots = [replace(slot, import_pence=0.0) if events[i] == "happy_hour" else slot for i, slot in enumerate(slots)]
    inputs = replace(inputs, slots=slots)
    levels, price_range = classify([slot.import_pence for slot in slots])
    levels = ["cheap" if slot.ev_dispatch else levels[i] for i, slot in enumerate(slots)]
    season, season_reason = _season(inputs)

    # Spare solar: more than the house's base use plus a margin.
    surplus = [slot.solar_kwh - slot.base_kwh >= SOLAR_SURPLUS_KWH for slot in slots]
    heating = _plan_heating(inputs, season, levels, events, surplus)
    hot_water, hot_water_reason = _hot_water_slots(inputs, levels, events, surplus)
    hw_kwh = s.hot_water_kwh / 2

    def hp(i: int, setpoint: float | None) -> float:
        slot = slots[i]
        if season == "heating" and setpoint is not None:
            return _heat_kwh(inputs.house, setpoint, s.target_c, slot.outdoor_c)
        if season == "cooling" and setpoint is not None:
            return _cool_kwh(setpoint, slot.outdoor_c, slot.solar_kwh)
        return 0.0

    loads = [slot.base_kwh + hp(i, heating[i].setpoint) + (hw_kwh if i in hot_water else 0.0) for i, slot in enumerate(slots)]
    baseline_setpoint = None if season == "off" else (s.cooling_target_c if season == "cooling" else s.target_c)
    baseline_loads = [slot.base_kwh + hp(i, s.setback_c if season == "heating" and s.setback_enabled
                                          and _in_window(slot.start, s.setback_start, s.setback_end) else baseline_setpoint)
                      + (hw_kwh if i in hot_water else 0.0) for i, slot in enumerate(slots)]
    net = [loads[i] - slot.solar_kwh for i, slot in enumerate(slots)]

    # Battery modes.
    modes: list[str] = []
    targets: list[float | None] = []
    battery_reasons: list[str] = []
    expensive = max((p for p in (x.import_pence for x in slots) if p is not None), default=0.0)
    run_target: tuple[float, float] | None = None
    for i, slot in enumerate(slots):
        cheap_now = levels[i] == "cheap" or events[i] == "happy_hour"
        if not cheap_now:
            run_target = None
        if events[i] == "saving_session":
            modes.append("export")
            targets.append(None)
            battery_reasons.append("Octopus saving event: run the house from the battery and export the rest, for Octopoints.")
        elif cheap_now:
            if run_target is None:
                run_target = _battery_target(inputs, i, net, levels, events)
            pct, need = run_target
            modes.append("charge")
            targets.append(pct)
            why = ("free electricity in an Octopus Happy Hour" if events[i] == "happy_hour"
                   else "an Intelligent Octopus smart-charge slot, when the whole house gets the cheap rate" if slot.ev_dispatch and price_range.get("cheap_ceiling") is not None and (slot.import_pence or 0) > price_range["cheap_ceiling"]
                   else f"{slot.import_pence:.1f}p")
            battery_reasons.append(f"Charge to {pct:.0f}% at {why}, to cover about {need:.1f} kWh later"
                                   + (f" that would cost up to {expensive:.1f}p." if expensive else "."))
        else:
            modes.append("cover")
            targets.append(None)
            battery_reasons.append(f"Run the house from the battery instead of buying at {slot.import_pence or 0:.1f}p; charge from spare solar.")
    rows = _simulate(inputs, loads, modes, targets)
    baseline_modes = ["cover"] * len(slots)
    baseline_rows = _simulate(inputs, baseline_loads, baseline_modes, [None] * len(slots))
    reserve = s.battery_reserve_pct
    for i, row in enumerate(rows):
        if inputs.battery_soc_pct is None:
            battery_reasons[i] = "No battery reading, so the house is planned from the grid."
        elif modes[i] == "cover" and row["soc_pct"] is not None and row["soc_pct"] <= reserve + 1 and net[i] > 0:
            battery_reasons[i] = f"Battery is at its {reserve:.0f}% reserve; the house runs from the grid at {slots[i].import_pence or 0:.1f}p."

    out_slots = []
    for i, slot in enumerate(slots):
        reasons = [heating[i].reason, battery_reasons[i]]
        if i in hot_water:
            reasons.append(hot_water_reason)
        out_slots.append({
            "start": slot.start.isoformat(), "end": (slot.start + SLOT).isoformat(), "level": levels[i], "event": events[i],
            "import_pence": slot.import_pence, "export_pence": slot.export_pence, "outdoor_c": slot.outdoor_c,
            "solar_kwh": round(slot.solar_kwh, 2), "load_kwh": round(loads[i], 2),
            "battery": {"mode": modes[i] if inputs.battery_soc_pct is not None else "none", "target_pct": targets[i],
                        "soc_pct": rows[i]["soc_pct"]},
            "heating": {"action": heating[i].action, "setpoint_c": heating[i].setpoint},
            "hot_water": i in hot_water,
            "grid_import_kwh": round(rows[i]["grid_in"], 2), "grid_export_kwh": round(rows[i]["grid_out"], 2),
            "cost_gbp": round(rows[i]["cost"], 3), "reasons": [r for r in reasons if r],
        })

    # Plain-English actions, one per window.
    actions: list[dict] = []
    commands: list[dict] = []
    if inputs.battery_soc_pct is not None:
        def battery_action(w):
            first = w["first"]
            mode = modes[first]
            label = (f"Charge the battery to {targets[first]:.0f}%" if mode == "charge"
                     else "Export from the battery" if mode == "export" else "Run the house from the battery")
            return {"kind": "battery", "mode": mode, "target_pct": targets[first], "start": w["start"].isoformat(), "end": w["end"].isoformat(),
                    "when": _span(w["start"], w["end"]), "title": label, "reason": battery_reasons[first]}
        battery_windows = _windows(slots, [(m, t) for m, t in zip(modes, targets)], battery_action)
        actions += battery_windows
        for w in battery_windows:
            if w["mode"] == "charge":
                commands.append({"device": "givenergy:battery", "action": "charge_slot", "value": w["target_pct"],
                                 "start": w["start"], "end": w["end"],
                                 "summary": f"GivEnergy: charge slot {w['when']} up to {w['target_pct']:.0f}%"})
            elif w["mode"] == "export":
                commands.append({"device": "givenergy:battery", "action": "force_export", "value": 0, "start": w["start"], "end": w["end"],
                                 "summary": f"GivEnergy: force export {w['when']}"})
    if season != "off":
        def heating_action(w):
            h = heating[w["first"]]
            verb = {"preheat": "Pre-heat", "coast": "Coast", "hold": "Hold", "precool": "Pre-cool", "setback": "Night setback"}.get(h.action, h.action)
            return {"kind": "cooling" if season == "cooling" else "heating", "mode": h.action, "start": w["start"].isoformat(),
                    "end": w["end"].isoformat(), "when": _span(w["start"], w["end"]),
                    "title": f"{verb} at {h.setpoint:.1f}°" if h.setpoint is not None else verb, "reason": h.reason,
                    "setpoint_c": h.setpoint}
        heating_windows = _windows(slots, [(h.action, h.setpoint) for h in heating], heating_action)
        actions += heating_windows
        for w in heating_windows:
            if w["mode"] != "hold":
                commands.append({"device": "vaillant:zones", "action": "quick_veto", "value": w["setpoint_c"], "start": w["start"],
                                 "end": w["end"], "summary": f"Vaillant: room target {w['setpoint_c']:.1f}° {w['when']}, then back to the schedule"})
    if hot_water:
        first = min(hot_water)
        start, end = slots[first].start, slots[first].start + 2 * SLOT
        actions.append({"kind": "hot_water", "mode": "heat", "start": start.isoformat(), "end": end.isoformat(),
                        "when": _span(start, end), "title": "Heat hot water", "reason": hot_water_reason})
        commands.append({"device": "vaillant:hot_water", "action": "boost", "value": 0, "start": start.isoformat(), "end": end.isoformat(),
                         "summary": f"Vaillant: hot water boost {_span(start, end)}"})
    actions.sort(key=lambda a: (a["start"], a["kind"]))
    # Hold windows and battery cover windows are the default; list the changes first.
    highlights = [a for a in actions if a["mode"] not in ("hold", "cover")]

    plan_cost = sum(r["cost"] for r in rows)
    base_cost = sum(r["cost"] for r in baseline_rows)
    notes = list(inputs.notes)
    if inputs.house.source == "assumed":
        notes.append(f"Heat use is a typical figure ({inputs.house.kwh_per_degree_day:.1f} kWh per degree day) until two weeks of heat pump readings are in.")
    if season == "cooling":
        notes.append("Cooling use is a rough estimate until there is a summer of readings.")
    if inputs.battery_soc_pct is None:
        notes.append("No battery reading, so the plan leaves the battery out.")
    if inputs.room_c is None:
        notes.append("No room temperature reading; the plan cannot check comfort right now.")
    if inputs.hot_water_connected:
        notes.append("Hot water is costed the same in the plan and the baseline, so its saving is not counted.")
    comfort = None
    if inputs.room_c is not None and season != "off":
        goal = s.cooling_target_c if season == "cooling" else s.target_c
        diff = inputs.room_c - goal
        comfort = {"room_c": inputs.room_c, "target_c": goal, "band_c": s.band_c,
                   "state": "comfortable" if abs(diff) <= s.band_c else ("warm" if diff > 0 else "cool")}
    return {
        "available": True, "mode": "practice", "generated_at": inputs.now.isoformat(),
        "from": slots[0].start.isoformat(), "to": (slots[-1].start + SLOT).isoformat(),
        "season": season, "season_reason": season_reason, "comfort": comfort,
        "settings": {"target_c": s.target_c, "band_c": s.band_c, "cooling_target_c": s.cooling_target_c},
        "prices": price_range,
        "summary": {"cost_gbp": round(plan_cost, 2), "baseline_gbp": round(base_cost, 2),
                    "saving_gbp": round(base_cost - plan_cost, 2),
                    "import_kwh": round(sum(r["grid_in"] for r in rows), 1),
                    "export_kwh": round(sum(r["grid_out"] for r in rows), 1),
                    "baseline": "Heats to your target all day, the battery charges only from solar and covers the house when it can."},
        "highlights": highlights, "actions": actions, "slots": out_slots,
        "would_send": _would_send(commands),
        "house_model": {"kwh_per_degree_day": round(inputs.house.kwh_per_degree_day, 2), "source": inputs.house.source,
                        "days_used": inputs.house.days_used},
        "notes": notes,
        "message": "Practice mode: this is what lifnaEnergy would do. Nothing is sent to your battery, heat pump or EV charger.",
    }
