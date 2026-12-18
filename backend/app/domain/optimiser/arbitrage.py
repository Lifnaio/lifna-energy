"""Night export check: does exporting the battery overnight, and charging either side, pay?

Some households empty the battery to the grid during the night and refill it from cheap
power before and after. Whether that pays depends on four numbers:

* the export price during the export hours;
* the import price in the cheap slots that refill the battery;
* the round-trip losses (a kWh exported needs about 1/(charge x discharge efficiency) kWh bought);
* battery wear: every extra cycle uses up some of the battery's life.

It also matters what the battery would otherwise have done: energy exported at night can't
run the house in the morning peak unless it is refilled in time, and the house's own use
during the export hours has to come from somewhere.

So this check doesn't use a rule of thumb. It takes the plan the optimiser chose, changes
only the night (export in the export hours, charge to full in the cheap slots either side),
simulates both across the whole horizon with the same battery model, and compares the
cost. It only evaluates; it never changes the plan or sends a command.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from math import ceil

from . import battery as bat
from .tariff import Interval, local

NIGHT_START = time(20, 0)
NIGHT_END = time(8, 0)
DEFAULT_WEAR_PENCE = 2.0  # pence of battery life per extra kWh cycled; an estimate, typical for home LFP batteries


@dataclass(frozen=True)
class ExportHours:
    start: time
    end: time

    def contains(self, when) -> bool:
        t = local(when).time()
        if self.start <= self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end


def _is_night(iv: Interval) -> bool:
    t = local(iv.start).time()
    return t >= NIGHT_START or t < NIGHT_END


def night_block(intervals: list[Interval]) -> tuple[int, int] | None:
    """(first, last) index of the first night in the plan, from 20:00 to 08:00 local time."""
    n = len(intervals)
    first = next((i for i, iv in enumerate(intervals) if _is_night(iv)), None)
    if first is None:
        return None
    last = first
    while last + 1 < n and _is_night(intervals[last + 1]):
        last += 1
    return first, last


def _default_export_slots(spec: bat.BatterySpec, intervals: list[Interval], first: int, last: int,
                          start_pct: float) -> list[int]:
    cheap = [i for i in range(first, last + 1) if intervals[i].reliable_cheap]
    if not cheap:
        return []
    # Dearer slots between two cheap windows: export there, charge in the windows either side.
    gap = [i for i in range(cheap[0], cheap[-1] + 1) if not intervals[i].reliable_cheap]
    if gap:
        return gap
    # One cheap window: fill the battery, export, then fill it again before the window ends.
    def slots_to_fill(from_pct: float) -> int:
        return ceil((bat.minutes_to_reach(spec, from_pct, 100) or 24 * 60) / 30)
    usable_out = spec.kwh(100) - spec.reserve_kwh
    export_slots = max(1, ceil(usable_out * spec.discharge_efficiency / max(bat.discharge_kw_limit(spec) * 0.5, 1e-6)))
    refill = slots_to_fill(max(spec.reserve_pct, spec.min_pct))
    before = slots_to_fill(start_pct)
    if len(cheap) - before - refill < 1:
        before = 0  # not enough time to fill first: export what is already stored
    room = len(cheap) - before - refill
    if room < 1:
        return []
    return cheap[before:before + min(export_slots, room)]


def _cost(rows: list[bat.SlotResult], intervals: list[Interval]) -> float:
    return sum(r.grid_in * (iv.import_pence or 0.0) - r.grid_out * (iv.export_pence or 0.0)
               for r, iv in zip(rows, intervals, strict=False)) / 100


def _hm(t: time) -> str:
    return t.strftime("%H:%M")


def night_export_check(spec: bat.BatterySpec, soc_pct: float, intervals: list[Interval], loads: list[float],
                       modes: list[str], targets: list[float | None], baseline: list[bat.SlotResult], *,
                       export_limit_kw: float | None = None, wear_pence: float = DEFAULT_WEAR_PENCE,
                       hours: ExportHours | None = None) -> dict:
    """Compare the chosen plan with the same plan plus a night export. Positive `gain_gbp` means the export pays."""
    block = night_block(intervals)
    if block is None:
        return {"available": False, "reason": "The plan doesn't cover a night yet."}
    first, last = block
    if hours is not None:
        export = [i for i in range(first, last + 1) if hours.contains(intervals[i].start)]
    else:
        window = next((i for i in range(first, last + 1) if intervals[i].reliable_cheap), first)
        start_pct = baseline[window - 1].soc_pct if window > 0 else soc_pct
        export = _default_export_slots(spec, intervals, first, last, start_pct)
    if not export:
        return {"available": False, "reason": "There are no cheap slots tonight to refill the battery around an export."}
    if any(intervals[i].export_pence is None for i in export):
        return {"available": False, "reason": "No export price is known for tonight. Connect an export tariff in Octopus."}

    new_modes, new_targets = list(modes), list(targets)
    refill = [i for i in range(first, last + 1) if intervals[i].reliable_cheap and i not in export]
    for i in refill:
        new_modes[i], new_targets[i] = "charge", 100.0
    for i in export:
        new_modes[i], new_targets[i] = "export", None
    rows, soc = [], soc_pct
    for i, iv in enumerate(intervals):
        r = bat.simulate_slot(spec, soc, new_modes[i], load_kwh=loads[i], solar_kwh=iv.solar_kwh, ev_kwh=iv.ev_kwh,
                              target_pct=new_targets[i], minutes=iv.minutes, export_limit_kw=export_limit_kw)
        rows.append(r)
        soc = r.soc_pct

    plan_cost, export_cost = _cost(baseline, intervals), _cost(rows, intervals)
    extra_cycled = max(0.0, sum(r.discharge for r in rows) - sum(r.discharge for r in baseline))
    wear = extra_cycled * wear_pence / 100
    refill_prices = [intervals[i].import_pence for i in refill if intervals[i].import_pence is not None]
    refill_p = min(refill_prices) if refill_prices else None
    # Leave both runs with the same stored energy: value any difference at tonight's refill price.
    end_diff_kwh = spec.kwh(rows[-1].soc_pct) - spec.kwh(baseline[-1].soc_pct)
    stored = end_diff_kwh / spec.charge_efficiency * (refill_p or 0.0) / 100
    gain = plan_cost - export_cost - wear + stored
    exported = sum(rows[i].grid_out - baseline[i].grid_out for i in export)
    export_p = sum(intervals[i].export_pence for i in export) / len(export)
    round_trip = spec.charge_efficiency * spec.discharge_efficiency
    break_even = (refill_p / round_trip + wear_pence) if refill_p is not None else None
    start, end = local(intervals[export[0]].start).time(), local(intervals[export[-1]].end).time()
    pays = gain > 0.05
    if pays:
        verdict = (f"Exporting {_hm(start)}–{_hm(end)} and charging either side earns about £{gain:.2f} more tonight "
                   f"than the current plan, after battery losses and an allowance for wear.")
    elif gain > -0.05:
        verdict = (f"Exporting {_hm(start)}–{_hm(end)} roughly breaks even tonight once battery losses and wear are "
                   f"counted, so it isn't worth the extra battery cycle.")
    else:
        verdict = (f"Exporting {_hm(start)}–{_hm(end)} and charging either side would cost about £{-gain:.2f} more "
                   f"tonight than the current plan.")
    if break_even is not None:
        verdict += (f" It pays only when the export price ({export_p:.1f}p) is above about {break_even:.1f}p: the "
                    f"{refill_p:.1f}p refill price grossed up for {round(round_trip * 100)}% round-trip efficiency, "
                    f"plus {wear_pence:.1f}p wear.")
    return {
        "available": True, "pays": pays, "gain_gbp": round(gain, 2), "verdict": verdict,
        "export_from": intervals[export[0]].start.isoformat(), "export_to": intervals[export[-1]].end.isoformat(),
        "exported_kwh": round(exported, 1), "average_export_pence": round(export_p, 2),
        "refill_pence": round(refill_p, 2) if refill_p is not None else None,
        "break_even_export_pence": round(break_even, 2) if break_even is not None else None,
        "round_trip_efficiency": round(round_trip, 3), "wear_pence_per_kwh": wear_pence,
        "extra_battery_kwh_cycled": round(extra_cycled, 1),
        "plan_cost_gbp": round(plan_cost, 2), "with_night_export_cost_gbp": round(export_cost, 2),
        "wear_gbp": round(wear, 2), "stored_energy_adjustment_gbp": round(stored, 2),
        "note": "An evaluation only. The plan doesn't export at night unless you change how the battery is run.",
    }
