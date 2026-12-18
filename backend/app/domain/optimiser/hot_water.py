"""Hot water: reheat only when the cylinder needs it, in reliable cheap power, by normal heat pump production.

The cylinder cools by standing losses and by draw-offs (a morning and an evening
peak by default). A reheat is planned only when the cylinder is predicted to fall
below the usable minimum within the horizon. It is placed at the end of the last
reliable cheap window before that, so it is fresh for the morning, and costed with
the heat pump's hot water COP. While the heat pump heats water it can't heat the
house, so the reheat minutes are passed to the heating model.

Safety: the plan never changes legionella (hygiene) programmes, frost protection
or the controller's own hot water schedule. The Vaillant "cylinder boost" may use
the immersion heater depending on installer settings, so it is only proposed when
the household has confirmed it uses the heat pump alone; otherwise the plan
proposes a normal hot water time window.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from .tariff import Interval, hm, local, runs, span

WATER_KWH_PER_LITRE_K = 0.001163
DEFAULT_TARGET_C = 50.0
STANDING_LOSS_KW = 0.06  # about 1.4 kWh a day for a well-insulated 200 litre cylinder
MORNING = (6, 9, 0.4)
EVENING = (18, 22, 0.6)


@dataclass(frozen=True)
class Cylinder:
    litres: float = 200.0
    temp_c: float | None = None
    target_c: float = DEFAULT_TARGET_C
    min_c: float = 40.0
    standing_loss_kw: float = STANDING_LOSS_KW
    daily_draw_kwh: float = 5.0  # heat drawn off per day
    output_kw: float = 3.5
    cop: float = 2.8
    boost_heat_pump_only: bool = False
    cold_c: float = 10.0
    # A stratified cylinder still delivers water above ``min_c`` from the top until roughly this share of the
    # heat above cold water is used, so a fully mixed model would ask for reheats far too often.
    stratification: float = 0.6
    legionella: tuple = ()  # (weekday 0-6, "HH:MM", minutes) programmes to stay clear of


@dataclass
class HotWaterPlan:
    minutes: list[float]  # reheat minutes per half-hour
    temps: list[float | None]
    reason: str
    command: str | None  # "dhw_window" (normal production) or "boost"
    heat_kwh: float = 0.0
    elec_kwh: float = 0.0
    skipped: bool = False
    decisions: list[dict] = field(default_factory=list)


def draw_kwh(iv: Interval, daily: float) -> float:
    hour = local(iv.start).hour
    for first, last, share in (MORNING, EVENING):
        if first <= hour < last:
            return daily * share / ((last - first) * 2)
    return 0.0


def _kwh_per_k(cyl: Cylinder) -> float:
    return cyl.litres * WATER_KWH_PER_LITRE_K


def predict(cyl: Cylinder, intervals: list[Interval], reheat: list[float] | None = None) -> list[float | None]:
    if cyl.temp_c is None:
        return [None] * len(intervals)
    temp, out = cyl.temp_c, []
    per_k = _kwh_per_k(cyl)
    for i, iv in enumerate(intervals):
        heat = (reheat[i] if reheat else 0.0) / 60 * cyl.output_kw
        temp += (heat - cyl.standing_loss_kw * 0.5 - draw_kwh(iv, cyl.daily_draw_kwh)) / per_k
        temp = min(temp, cyl.target_c)
        out.append(temp)
    return out


def _floor(cyl: Cylinder) -> float:
    """Mixed-equivalent temperature below which the top of the cylinder is no longer hot enough."""
    return cyl.cold_c + (cyl.min_c - cyl.cold_c) * cyl.stratification


def _clashes_legionella(cyl: Cylinder, iv: Interval) -> bool:
    when = local(iv.start)
    for weekday, start, minutes in cyl.legionella:
        h, m = map(int, start.split(":"))
        begin = when.replace(hour=h, minute=m, second=0, microsecond=0)
        if when.weekday() == weekday and begin <= when < begin + timedelta(minutes=minutes):
            return True
    return False


def plan_hot_water(cyl: Cylinder, intervals: list[Interval], connected: bool) -> HotWaterPlan:
    n = len(intervals)
    empty = [0.0] * n
    if not connected:
        return HotWaterPlan(empty, [None] * n, "", None, skipped=True)
    command = "boost" if cyl.boost_heat_pump_only else "dhw_window"
    temps = predict(cyl, intervals)
    reliable = runs([iv.reliable_cheap for iv in intervals])
    if cyl.temp_c is None:
        # No cylinder reading: one reheat a day in the first reliable cheap window, as an assumption.
        if not reliable:
            return HotWaterPlan(empty, temps, "", None, skipped=True)
        first, last = reliable[0]
        added, heat, reason = _place(cyl, intervals, first, last, [0.0] * n, temps,
                                     "No cylinder temperature reading, so one reheat a day is assumed.")
        return HotWaterPlan(added, temps, reason, command, heat_kwh=heat, elec_kwh=heat / cyl.cop,
                            decisions=[{"kind": "hot_water", "code": "reheat_assumed", "text": reason}])
    minutes = [0.0] * n
    reasons, decisions, total_heat = [], [], 0.0
    for _ in range(4):
        temps = predict(cyl, intervals, minutes)
        need_at = next((i for i, t in enumerate(temps) if t is not None and t < _floor(cyl)), None)
        if need_at is None:
            break
        window = next(((a, min(b, need_at)) for a, b in reversed(reliable) if a < need_at), None)
        if window and any(minutes[k] for k in range(window[0], window[1] + 1)):
            window = None  # Already reheating in that window and still short: top up just before it's needed.
        first, last = window if window else (max(0, need_at - 2), max(0, need_at - 1))
        placed = _place(cyl, intervals, first, last, minutes, temps,
                        f"The cylinder is predicted to fall below {cyl.min_c:.0f}° by {hm(intervals[need_at].start)}"
                        + ("." if window else ", before any cheap electricity, so it reheats just before."))
        if placed is None:
            break
        added, heat, reason = placed
        minutes = [a + b for a, b in zip(minutes, added, strict=False)]
        total_heat += heat
        reasons.append(reason)
        decisions.append({"kind": "hot_water", "code": "reheat", "at": intervals[added.index(next(m for m in added if m))].start.isoformat(),
                          "text": reason, "summary": True})
    temps = predict(cyl, intervals, minutes)
    if not reasons:
        lowest = min((t for t in temps if t is not None), default=cyl.temp_c)
        return HotWaterPlan(empty, temps, f"The cylinder is at {cyl.temp_c:.0f}° and is predicted to stay above "
                            f"{cyl.min_c:.0f}° (lowest about {lowest:.0f}°), so no reheat is needed.", None, skipped=True,
                            decisions=[{"kind": "hot_water", "code": "skip_hot",
                                        "text": f"No hot water reheat: the cylinder is already {cyl.temp_c:.0f}° and stays "
                                                f"above {cyl.min_c:.0f}° through the plan."}])
    return HotWaterPlan(minutes, temps, " ".join(reasons), command, heat_kwh=total_heat, elec_kwh=total_heat / cyl.cop,
                        decisions=decisions)


def _place(cyl: Cylinder, intervals: list[Interval], first: int, last: int, existing: list[float], temps: list,
           why: str) -> tuple[list[float], float, str] | None:
    """Reheat minutes ending at ``last`` (stepping back past legionella programmes), the heat, and why."""
    n = len(intervals)
    per_k = _kwh_per_k(cyl)
    begin_temp = temps[first - 1] if first > 0 and temps[first - 1] is not None else (cyl.temp_c or cyl.min_c)
    heat = max(0.5, per_k * (cyl.target_c - min(begin_temp, cyl.target_c)) + cyl.standing_loss_kw)
    minutes_needed = heat / cyl.output_kw * 60
    slots = max(1, int(-(-minutes_needed // 30)))
    end = last
    while end - slots + 1 >= first and any(_clashes_legionella(cyl, intervals[k]) for k in range(end - slots + 1, end + 1)):
        end -= 1
    begin = max(first, end - slots + 1)
    if begin >= n:
        return None
    added = [0.0] * n
    left = minutes_needed
    for k in range(begin, min(n, begin + slots)):
        added[k] = min(30.0 - existing[k], left)
        left -= added[k]
    a, b = intervals[begin], intervals[min(n - 1, begin + slots - 1)]
    how = ("cylinder boost (confirmed to use the heat pump only)" if cyl.boost_heat_pump_only
           else "normal heat pump hot water production")
    reason = (f"{why} Reheat to {cyl.target_c:.0f}° {span(a.start, b.end)} ({minutes_needed:.0f} minutes, about "
              f"{heat:.1f} kWh of heat) by {how}.")
    if not cyl.boost_heat_pump_only:
        reason += " Boost isn't used because it may switch on the immersion heater."
    return added, heat, reason
