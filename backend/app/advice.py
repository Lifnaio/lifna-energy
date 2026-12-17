"""Comfort, cost and suggestions for the Home page.

Builds one answer to "am I comfortable, and what is it costing me?" plus a short
list of advisory suggestions from data lifnaEnergy already holds: room
temperatures from the heat pump, today's Octopus prices, GivEnergy battery and
solar readings, and the weather forecast.

Everything here is advisory. Nothing is sent to equipment; each suggestion says
what the household could do and roughly what it is worth, and only appears when
the data behind it is present. ``build`` is a pure function so it can be tested
without a database or network.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")
# Within this many degrees of the target counts as comfortable.
COMFORT_BAND_C = 0.5
# A slot is "cheap" when it sits in the bottom 15% of the day's price range.
CHEAP_SPREAD = 0.15
# Days whose prices differ by less than this (pence) are treated as one flat price.
FLAT_SPREAD_PENCE = 3.0
# Typical usable capacity of a GivEnergy home battery, used only when no reading says otherwise.
DEFAULT_BATTERY_KWH = 9.5
OCTOPUS_EVENTS_URL = "https://octopus.energy/saving-sessions/"


def _local(value: str | datetime) -> datetime:
    when = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    return when.astimezone(LONDON)


def _hm(value: str | datetime) -> str:
    return _local(value).strftime("%H:%M")


def _num(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def price_windows(schedule: list[dict]) -> dict | None:
    """Cheapest and dearest windows from today's import price schedule.

    Joins the late-evening and early-morning cheap slots into one overnight
    window (e.g. 23:30–05:30 on Intelligent Octopus Go), as people think of it.
    """
    priced = [dict(s, pence=_num(s.get("pence"))) for s in schedule if _num(s.get("pence")) is not None]
    if len(priced) < 2:
        return None
    low = min(s["pence"] for s in priced)
    high = max(s["pence"] for s in priced)
    if high - low < FLAT_SPREAD_PENCE:
        return {"flat": True, "low_pence": low, "high_pence": high}
    ceiling = low + (high - low) * CHEAP_SPREAD
    cheap = [s for s in priced if s["pence"] <= ceiling]
    windows: list[dict] = []
    for slot in cheap:
        if windows and windows[-1]["end"] == slot["start"]:
            windows[-1]["end"] = slot["end"]
            windows[-1]["pence"] = max(windows[-1]["pence"], slot["pence"])
        else:
            windows.append({"start": slot["start"], "end": slot["end"], "pence": slot["pence"]})
    # Today's last window running to midnight continues into tomorrow's first one.
    if len(windows) > 1 and _hm(windows[-1]["end"]) == "00:00" and _hm(windows[0]["start"]) == "00:00":
        late, early = windows.pop(), windows.pop(0)
        windows.append({"start": late["start"], "end": early["end"], "pence": max(late["pence"], early["pence"]), "overnight": True})
    main = max(windows, key=lambda w: _local(w["end"]) - _local(w["start"]) + (timedelta(days=1) if w.get("overnight") else timedelta()))
    peak = [s for s in priced if s["pence"] >= high * 0.95]
    return {"flat": False, "low_pence": low, "high_pence": high, "cheap_ceiling": ceiling, "cheap": main,
            "cheap_label": f"{_hm(main['start'])}–{_hm(main['end'])}", "cheap_pence": main["pence"],
            # Only a short, distinct peak (like 16:00–19:00) is worth naming; on Intelligent Octopus Go the
            # "peak" is the whole day outside the cheap slot.
            "peak_label": f"{_hm(peak[0]['start'])}–{_hm(peak[-1]['end'])}"
            if peak and _local(peak[-1]["end"]) - _local(peak[0]["start"]) <= timedelta(hours=6) else None}


def comfort(heating: dict, weather: dict, now: datetime, settings: dict | None = None) -> dict:
    """Room temperature against the target: the one set in lifnaEnergy, else the heat pump's own."""
    zones = [z for z in (heating or {}).get("zones", []) if isinstance(z.get("temperature_c"), (int, float))]
    if not zones:
        return {"state": "unknown", "message": "Connect your heat pump to see room temperatures."}
    temps = [z["temperature_c"] for z in zones]
    targets = [z["target_c"] for z in zones if isinstance(z.get("target_c"), (int, float))]
    temperature = round(sum(temps) / len(temps), 1)
    target = round(sum(targets) / len(targets), 1) if targets else None
    outside = _num((heating.get("outdoor") or {}).get("value")) if heating.get("outdoor") else None
    if outside is None:
        outside = _num((weather or {}).get("temperature_c"))
    today = (heating.get("days") or [{}])[0]
    cooling_today = any(m.get("mode") == "Cooling" and m.get("electric_kwh") for m in today.get("modes") or [])
    season = "cooling" if cooling_today or (outside is not None and outside >= 22) else "heating"
    stale = all(z.get("stale") for z in zones)
    band = COMFORT_BAND_C
    if settings:
        target = settings["cooling_target_c"] if season == "cooling" and settings.get("cooling_enabled") else settings["target_c"]
        band = settings.get("band_c") or COMFORT_BAND_C
    if target is None:
        state, message = "unknown", f"{temperature:.1f}° inside. Set a target on the heat pump to track comfort."
    elif temperature < target - band:
        state, message = "cool", f"{target - temperature:.1f}° below your {target:.1f}° target."
    elif temperature > target + band:
        state, message = "warm", f"{temperature - target:.1f}° above your {target:.1f}° target."
    else:
        state, message = "comfortable", f"Within {band:g}° of your {target:.1f}° target."
    return {"state": state, "temperature_c": temperature, "target_c": target, "outdoor_c": outside, "season": season,
            "stale": stale, "message": message, "target_source": "lifna" if settings else "heat_pump",
            "rooms": [{"name": z.get("name"), "temperature_c": z["temperature_c"], "target_c": z.get("target_c")} for z in zones]}


def cost(overview: dict, today: dict | None = None) -> dict:
    if today and today.get("available") and today.get("source") != "meter":
        # Smart meter readings lag; the gap is filled from the Home Mini or GivEnergy.
        return {"available": True, "net_gbp": _num(today.get("net_gbp")), "import_gbp": _num(today.get("import_gbp")),
                "standing_gbp": _num(today.get("standing_gbp")), "export_gbp": _num(today.get("export_gbp")),
                "import_kwh": _num(today.get("import_kwh")), "complete": bool(today.get("complete")),
                "through": today.get("to"), "source": today.get("source"),
                "live_kwh": sum(_num(v) or 0 for v in (today.get("live_kwh") or {}).values())}
    costs = (overview or {}).get("costs") or {}
    if not costs.get("available"):
        return {"available": False, "message": "Today's Octopus readings haven't arrived yet. Smart meter data usually lands within a day."}
    return {"available": True, "net_gbp": _num(costs.get("net_gbp")), "import_gbp": _num(costs.get("import_gbp")),
            "standing_gbp": _num(costs.get("standing_gbp")), "export_gbp": _num(costs.get("export_gbp")),
            "import_kwh": _num(costs.get("import_kwh")), "complete": bool(costs.get("complete")),
            "through": costs.get("to"), "source": "meter"}


def _import_schedule(overview: dict) -> list[dict]:
    for item in (overview or {}).get("tariff_details") or []:
        if item.get("direction") == "import":
            return item.get("schedule") or []
    return []


def _current_price(overview: dict) -> float | None:
    for item in (overview or {}).get("tariff_details") or []:
        if item.get("direction") == "import":
            return _num(item.get("current_pence"))
    return _num(((overview or {}).get("tariff") or {}).get("unit_rate_pence"))


def _tomorrow(daily: dict, now: datetime) -> dict | None:
    if not (daily or {}).get("available"):
        return None
    date = (now.astimezone(LONDON).date() + timedelta(days=1)).isoformat()
    return next((d for d in daily.get("days", []) if d.get("date") == date), None)


def suggestions(*, comfort_view: dict, windows: dict | None, current_pence: float | None, battery: dict,
                tomorrow: dict | None, heating: dict, now: datetime) -> list[dict]:
    out: list[dict] = []
    values = (battery or {}).get("values") or {}
    has_battery = bool(battery.get("connected")) and "battery_soc_pct" in values
    soc = _num(values.get("battery_soc_pct"))
    local = now.astimezone(LONDON)
    sunny = tomorrow and ((tomorrow.get("sunshine_hours") or 0) >= 4)
    cold = tomorrow and tomorrow.get("min_c") is not None and tomorrow["min_c"] <= 3
    hot = tomorrow and tomorrow.get("max_c") is not None and tomorrow["max_c"] >= 24

    if windows and not windows["flat"]:
        cheap, peak, label = windows["cheap_pence"], windows["high_pence"], windows["cheap_label"]
        gap = peak - cheap
        if has_battery:
            used = _num(values.get("battery_discharge_today_kwh"))
            kwh = min(used, DEFAULT_BATTERY_KWH) if used and used > 0.5 else DEFAULT_BATTERY_KWH
            target = "80%" if sunny else "100%"
            why = (" Tomorrow looks sunny, so leaving 20% room lets the panels fill the rest for free." if sunny else "")
            out.append({"id": "battery-cheap-slot", "category": "battery", "priority": 1,
                        "title": f"Charge the battery to {target} in the {label} slot",
                        "detail": f"Grid power costs {cheap:.1f}p then, against {peak:.1f}p at the peak. "
                                  f"Running the house from the battery after that saves about £{kwh * gap / 100:.2f} a day.{why}",
                        "when": label, "saving_gbp": round(kwh * gap / 100, 2)})
            if current_pence is not None and current_pence >= peak * 0.95 and soc is not None and soc < 20:
                out.append({"id": "battery-empty-at-peak", "category": "battery", "priority": 0,
                            "title": "Battery is nearly empty during the peak",
                            "detail": f"It's at {soc:.0f}% while power costs {current_pence:.1f}p. If this happens most evenings, "
                                      "charge more overnight or stop the battery exporting during the day.",
                            "when": "Now"})
        hot_water = heating.get("hot_water") or {}
        if heating.get("connected") and (hot_water.get("temperature") or hot_water.get("target")):
            out.append({"id": "hot-water-cheap-slot", "category": "heating", "priority": 2,
                        "title": f"Heat hot water in the {label} slot",
                        "detail": f"Set the Vaillant hot water timer to run inside {label} so the cylinder is heated at {cheap:.1f}p, "
                                  "not during the day. A full tank lasts most households until the evening.",
                        "when": label})
        if comfort_view.get("season") == "heating" and cold:
            out.append({"id": "pre-heat", "category": "heating", "priority": 1,
                        "title": "Pre-heat before the evening peak tomorrow",
                        "detail": f"Tomorrow drops to {tomorrow['min_c']:.0f}°. Raise the target by 0.5–1° from early afternoon "
                                  f"and let it drift back {('during ' + windows['peak_label']) if windows.get('peak_label') else 'from about 16:00'}, "
                                  "so the house coasts through the evening on heat stored in the floors and walls.",
                        "when": "Tomorrow afternoon"})
    if comfort_view.get("season") == "cooling" and hot:
        out.append({"id": "pre-cool", "category": "heating", "priority": 1,
                    "title": "Pre-cool while the sun is up tomorrow",
                    "detail": f"Tomorrow reaches {tomorrow['max_c']:.0f}°. Run cooling late morning to mid-afternoon, when the "
                              "panels cover it, rather than in the evening when power comes from the grid.",
                    "when": "Tomorrow 11:00–15:00"})
    if sunny:
        hours = tomorrow.get("sunshine_hours") or 0
        out.append({"id": "sunny-loads", "category": "solar", "priority": 3,
                    "title": "Run the washing and dishwasher around midday tomorrow",
                    "detail": f"About {hours:.0f} hours of sunshine is forecast. Using solar power yourself is worth more than exporting it.",
                    "when": "Tomorrow 11:00–15:00"})

    state, target, temp = comfort_view.get("state"), comfort_view.get("target_c"), comfort_view.get("temperature_c")
    if state == "warm" and comfort_view.get("season") == "heating" and target is not None:
        out.append({"id": "too-warm", "category": "comfort", "priority": 1,
                    "title": f"The house is {temp - target:.1f}° warmer than needed",
                    "detail": "Each degree of overheating adds roughly 10% to heating costs. Check the heating curve or the "
                              "room target on the Vaillant controller.",
                    "when": "Now"})
    if state == "cool" and target is not None:
        out.append({"id": "too-cool", "category": "comfort", "priority": 0,
                    "title": f"Rooms are {target - temp:.1f}° below target",
                    "detail": "If this keeps happening at the same time of day, the heat pump may need a slightly higher heating "
                              "curve or an earlier start.",
                    "when": "Now"})

    if has_battery and local.month in (10, 11, 12, 1, 2, 3):
        out.append({"id": "octopus-events", "category": "octopus", "priority": 4,
                    "title": "Join Octopus Saving Sessions and Power Downs",
                    "detail": "When Octopus asks homes to use less, a charged battery can run the house so your grid use drops to "
                              "almost nothing, which earns Octopoints and free weekend Happy Hours. Opt in through the Octopus app.",
                    "when": "When Octopus announces one", "url": OCTOPUS_EVENTS_URL})
    out.sort(key=lambda s: s["priority"])
    return out


def build(*, heating: dict, battery: dict, overview: dict, weather: dict, daily: dict, now: datetime | None = None,
          settings: dict | None = None, today: dict | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    comfort_view = comfort(heating or {}, weather or {}, now, settings)
    windows = price_windows(_import_schedule(overview))
    current = _current_price(overview)
    price = None
    if current is not None:
        level = None
        if windows and not windows["flat"]:
            level = "cheap" if current <= windows["cheap_ceiling"] else "peak" if current >= windows["high_pence"] * 0.95 else "standard"
        price = {"current_pence": current, "level": level,
                 "cheap_label": windows.get("cheap_label") if windows else None,
                 "cheap_pence": windows.get("cheap_pence") if windows else None}
    return {"generated_at": now.isoformat(), "comfort": comfort_view, "cost": cost(overview, today), "price": price,
            "suggestions": suggestions(comfort_view=comfort_view, windows=windows, current_pence=current,
                                       battery=battery or {}, tomorrow=_tomorrow(daily or {}, now),
                                       heating=heating or {}, now=now),
            "advisory": "Suggestions only. lifnaEnergy does not change your battery, heat pump or EV charging."}
