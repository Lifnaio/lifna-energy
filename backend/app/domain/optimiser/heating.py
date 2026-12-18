"""Heating targets in long, stable blocks.

The legacy planner raised or lowered the room target in any half-hour whose price
looked cheap or dear, so one extra 30-minute smart-charge slot produced
21° → 20° → 21° → 20° in two hours. Here the heating plan is a few candidate
schedules, each made of blocks of at least ``min_target_duration_min``:

* steady: the comfort target (with the household's own night setback);
* pre-heat: up to ``max_preheat_uplift_c`` above target, in half-degree steps,
  through a *reliable* cheap window long enough for a full block, optionally
  followed by a coast block below target within the comfort band;
* coast through a long expensive peak, with a pre-heat block before it;
* around Octopus saving events the household joined.

Each candidate is simulated with the building model, rejected if comfort leaves
the band, then scored. Financial cost (£) and optimisation penalties (points:
target changes, short blocks, low-load running that leads to cycling, high flow
temperatures, overlap with hot water) are kept apart. A candidate replaces the
steady schedule only when its estimated saving exceeds the household's minimum
worthwhile saving plus an allowance per extra penalty point.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from .settings import OptimiserSettings
from .tariff import Interval, hm, runs, span
from .thermal import HeatPumpParams, SlotConditions, ThermalParams, ThermalStep, calibrate, simulate

COMFORT_LOW_SLACK = 0.15
COMFORT_HIGH_SLACK = 0.3
PREHEAT_BELOW_C = 12.0


@dataclass
class Block:
    first: int
    last: int
    setpoint_c: float | None
    kind: str  # steady, preheat, coast, setback, event, off
    reason: str = ""


@dataclass
class Candidate:
    name: str
    setpoints: list[float | None]
    kinds: list[str]
    steps: list[ThermalStep] = field(default_factory=list)
    cost_gbp: float = 0.0
    penalties: dict = field(default_factory=dict)
    comfort_ok: bool = True
    min_room: float = 0.0
    max_room: float = 0.0
    note: str = ""

    @property
    def points(self) -> float:
        return sum(self.penalties.values())


@dataclass
class HeatingPlan:
    season: str
    setpoints: list[float | None]
    kinds: list[str]
    blocks: list[Block]
    steps: list[ThermalStep]
    chosen: Candidate
    baseline: Candidate
    considered: list[Candidate]
    decisions: list[dict]


def in_window(when, start: str, end: str) -> bool:
    from datetime import time
    from .tariff import local
    a, b = (time(*map(int, start.split(":"))), time(*map(int, end.split(":"))))
    clock = local(when).time()
    return a <= clock < b if a <= b else clock >= a or clock < b


def penalties(c: Candidate, intervals: list[Interval], dhw: list[float], settings: OptimiserSettings,
              baseline: Candidate | None = None) -> dict:
    changes = sum(1 for a, b in zip(c.setpoints, c.setpoints[1:]) if a != b)
    short = sum(1 for block in to_blocks(c.setpoints, c.kinds)
                if block.kind not in ("event",) and (block.last - block.first + 1) * 30 < settings.min_target_duration_min
                and block.first > 0 and block.last < len(c.setpoints) - 1)
    low_load = sum(s.low_load_share * 0.5 for s in c.steps)
    high_flow = sum(0.5 for s in c.steps if s.flow_c is not None and s.heat_kwh > 0 and s.flow_c > settings.max_efficient_flow_c)
    interruptions = sum(1 for a, b in zip(c.steps, c.steps[1:]) if a.heat_kwh > 0.05 and b.heat_kwh < 0.01)
    overlap = sum(0.5 for i, k in enumerate(c.kinds) if k == "preheat" and dhw[i] > 0)
    out = {"target_changes": float(changes), "short_blocks": 3.0 * short, "low_load_hours": round(low_load, 2),
           "high_flow_hours": high_flow, "interruptions": 2.0 * interruptions, "hot_water_overlap_hours": overlap}
    if baseline is not None:
        # Only the extra low-load running caused by the candidate counts; the weather causes the rest.
        out["low_load_hours"] = round(max(0.0, low_load - sum(s.low_load_share * 0.5 for s in baseline.steps)), 2)
    return out


def to_blocks(setpoints: list[float | None], kinds: list[str]) -> list[Block]:
    blocks: list[Block] = []
    for i, (sp, kind) in enumerate(zip(setpoints, kinds)):
        if blocks and blocks[-1].setpoint_c == sp and blocks[-1].last == i - 1:
            blocks[-1].last = i
            if blocks[-1].kind == "steady" and kind != "steady":
                blocks[-1].kind = kind
        else:
            blocks.append(Block(first=i, last=i, setpoint_c=sp, kind=kind))
    return blocks


def season_for(intervals: list[Interval], room_c: float | None, target_c: float, band_c: float, configured: str) -> str:
    if configured in ("heating", "off"):
        return configured
    if configured == "cooling":
        return "cooling"
    temps = [iv.outdoor_c for iv in intervals if iv.outdoor_c is not None]
    if not temps:
        return "heating"
    mean = sum(temps) / len(temps)
    return "heating" if mean < 15.5 or (room_c is not None and room_c < target_c - band_c) else "off"


def plan_heating(intervals: list[Interval], *, params: ThermalParams, hp: HeatPumpParams, settings: OptimiserSettings,
                 target_c: float, band_c: float, room_c: float | None, prices: list[float], dhw_minutes: list[float],
                 open_fraction: float = 1.0, setback: tuple | None = None, season: str = "heating",
                 emitter_c: float | None = None, manual_hold_until: int = 0) -> HeatingPlan:
    """Pick the heating schedule. ``prices`` are the marginal pence per kWh of heat pump electricity per half-hour."""
    n = len(intervals)
    outdoor = [iv.outdoor_c if iv.outdoor_c is not None else 5.0 for iv in intervals]
    room = room_c if room_c is not None else target_c
    conductance = calibrate(params, hp, target_c, sum(outdoor) / max(1, n))
    step = settings.adjustment_step_c
    min_slots = max(1, settings.min_target_duration_min // 30)
    uplift_cap = min(settings.max_preheat_uplift_c, band_c)
    coast_floor = target_c - band_c
    decisions: list[dict] = []

    def base_setpoints() -> tuple[list[float | None], list[str]]:
        sps, kinds = [], []
        for iv in intervals:
            if season == "off":
                sps.append(None)
                kinds.append("off")
            elif setback and in_window(iv.start, setback[0], setback[1]):
                sps.append(setback[2])
                kinds.append("setback")
            else:
                sps.append(target_c)
                kinds.append("steady")
        return sps, kinds

    def evaluate(c: Candidate, baseline: Candidate | None = None) -> Candidate:
        conditions = [SlotConditions(outdoor_c=outdoor[i], setpoint_c=c.setpoints[i], dhw_minutes=dhw_minutes[i],
                                     open_fraction=open_fraction, solar_kw=intervals[i].solar_kwh * 2)
                      for i in range(n)]
        c.steps = simulate(params, hp, room, conditions, conductance=conductance, emitter_c=emitter_c)
        c.cost_gbp = sum(s.elec_kwh * prices[i] for i, s in enumerate(c.steps)) / 100
        rooms = [s.room_c for s in c.steps]
        c.min_room, c.max_room = (min(rooms), max(rooms)) if rooms else (room, room)
        # Comfort is judged against the setpoints the household asked for, after the first two hours
        # (the house starts where it is).
        lows = [s.room_c for i, s in enumerate(c.steps) if i >= 4 and c.kinds[i] not in ("setback", "off")]
        floor = coast_floor - COMFORT_LOW_SLACK
        ceiling = target_c + band_c + COMFORT_HIGH_SLACK
        c.comfort_ok = (not lows or min(lows) >= floor) and c.max_room <= max(ceiling, room + 0.05)
        if baseline is not None and baseline.steps:
            # A candidate is not blamed for a dip the steady schedule would have too.
            base_low = min((s.room_c for i, s in enumerate(baseline.steps) if i >= 4 and baseline.kinds[i] not in ("setback", "off")),
                           default=floor)
            if lows and min(lows) >= min(floor, base_low - 0.05) and c.max_room <= max(ceiling, room + 0.05):
                c.comfort_ok = True
        c.penalties = penalties(c, intervals, dhw_minutes, settings, baseline)
        return c

    sps, kinds = base_setpoints()
    baseline = evaluate(Candidate("steady", sps, kinds))
    considered = [baseline]
    if season != "heating":
        return HeatingPlan(season, sps, kinds, to_blocks(sps, kinds), baseline.steps, baseline, baseline, considered, decisions)

    def cold_ahead(i: int) -> bool:
        ahead = outdoor[i:i + 24]
        return sum(ahead) / max(1, len(ahead)) < PREHEAT_BELOW_C

    candidates: list[Candidate] = []
    reliable = runs([iv.reliable_cheap for iv in intervals])
    for first, last in reliable:
        length = last - first + 1
        if length < min_slots:
            decisions.append({"kind": "heating", "at": intervals[first].start.isoformat(), "code": "skip_short_window",
                              "text": f"Skipping the {length * 30}-minute cheap window at {span(intervals[first].start, intervals[last].end)} "
                                      f"for heating: it is shorter than the {settings.min_target_duration_min}-minute minimum block."})
            continue
        if not cold_ahead(first):
            continue
        uplift = step
        while uplift <= uplift_cap + 1e-9:
            for start in range(first, last - min_slots + 2, 2):
                for coast in (0, min_slots, min_slots + 2, min_slots + 4):
                    s2, k2 = list(sps), list(kinds)
                    for i in range(start, last + 1):
                        if k2[i] != "setback":
                            s2[i], k2[i] = target_c + uplift, "preheat"
                    if coast and target_c - step >= coast_floor - 1e-9:
                        for i in range(last + 1, min(n, last + 1 + coast)):
                            if k2[i] == "steady":
                                s2[i], k2[i] = target_c - step, "coast"
                    elif coast:
                        continue
                    name = f"preheat {hm(intervals[start].start)}–{hm(intervals[last].end)} +{uplift:.1f}" + (f", coast {coast * 30}m" if coast else "")
                    candidates.append(Candidate(name, s2, k2))
            uplift += step
    # Coast through long expensive runs on tariffs with peaks (not the flat Intelligent Octopus Go day rate).
    known = [p for p in prices if p is not None]
    if known:
        high = max(known)
        peak = [prices[i] >= high * 0.95 and not intervals[i].cheap for i in range(n)]
        for first, last in runs(peak):
            length = last - first + 1
            if length < min_slots or length * 30 > 6 * 60 or first == 0 or last == n - 1:
                continue
            s2, k2 = list(sps), list(kinds)
            for i in range(first, last + 1):
                if k2[i] == "steady":
                    s2[i], k2[i] = target_c - step, "coast"
            for i in range(max(0, first - min_slots), first):
                if k2[i] == "steady":
                    s2[i], k2[i] = target_c + step, "preheat"
            candidates.append(Candidate(f"coast through peak {span(intervals[first].start, intervals[last].end)}", s2, k2))
    # Saving events the household joined: pre-heat for a full block before, coast during.
    for first, last in runs([iv.event == "saving_session" for iv in intervals]):
        s2, k2 = list(sps), list(kinds)
        for i in range(first, last + 1):
            s2[i], k2[i] = coast_floor, "event"
        for i in range(max(0, first - min_slots), first):
            s2[i], k2[i] = target_c + step, "preheat"
        candidates.append(Candidate(f"saving event {span(intervals[first].start, intervals[last].end)}", s2, k2))

    for c in candidates:
        if manual_hold_until and any(c.setpoints[i] != sps[i] for i in range(min(n, manual_hold_until))):
            continue
        considered.append(evaluate(c, baseline))

    allowance = settings.penalty_allowance_gbp
    best, best_score = baseline, 0.0
    for c in considered[1:]:
        if not c.comfort_ok:
            continue
        saving = baseline.cost_gbp - c.cost_gbp
        extra_points = max(0.0, c.points - baseline.points)
        event = "saving event" in c.name
        score = saving - extra_points * allowance
        if (saving >= settings.min_saving_gbp or event) and score > best_score:
            best, best_score = c, score
    if best is baseline:
        better = [c for c in considered[1:] if c.comfort_ok and c.cost_gbp < baseline.cost_gbp]
        if better:
            top = min(better, key=lambda c: c.cost_gbp)
            decisions.append({"kind": "heating", "code": "keep_steady",
                              "text": f"Maintaining a steady {target_c:.1f}° target: the best alternative ({top.name}) "
                                      f"would save only about £{baseline.cost_gbp - top.cost_gbp:.2f}, below the "
                                      f"£{settings.min_saving_gbp:.2f} worth changing the heating for."})
        elif reliable and cold_ahead(0):
            decisions.append({"kind": "heating", "code": "keep_steady",
                              "text": f"Maintaining a steady {target_c:.1f}° target: the floors and fabric are predicted to hold "
                                      "enough heat, and pre-heating would not pay for its extra losses."})
    else:
        saving = baseline.cost_gbp - best.cost_gbp
        if best.kinds.count("preheat"):
            idx = best.kinds.index("preheat")
            ends = max(i for i, k in enumerate(best.kinds) if k == "preheat")
            decisions.append({"kind": "heating", "code": "preheat", "at": intervals[idx].start.isoformat(),
                              "text": f"Raising the target to {best.setpoints[idx]:.1f}° for "
                                      f"{span(intervals[idx].start, intervals[ends].end)} in cheap electricity, then back to "
                                      f"{target_c:.1f}°: the floor stores the heat and releases it later (saves about £{saving:.2f})."})
        if best.kinds.count("coast"):
            idx = best.kinds.index("coast")
            decisions.append({"kind": "heating", "code": "coast", "at": intervals[idx].start.isoformat(),
                              "text": f"Letting rooms coast to {target_c - step:.1f}° from {hm(intervals[idx].start)} on heat stored earlier."})
    for i, iv in enumerate(intervals):
        if iv.opportunistic_cheap and best.kinds[i] not in ("preheat",):
            decisions.append({"kind": "heating", "code": "skip_short_slot", "at": iv.start.isoformat(),
                              "text": f"Skipping the extra cheap slot at {span(iv.start, iv.end)} for heating, to avoid "
                                      "unnecessary heating target changes; the battery uses it instead."})
            break
    if open_fraction < 0.5 and season == "heating":
        decisions.append({"kind": "heating", "code": "zones_closed",
                          "text": f"Only {open_fraction:.0%} of heating zones are open, so the system can absorb little heat; "
                                  "the plan avoids extra pre-heating that would make the heat pump cycle."})
    blocks = to_blocks(best.setpoints, best.kinds)
    for block in blocks:
        block.reason = _block_reason(block, target_c, hp)
    return HeatingPlan(season, best.setpoints, best.kinds, blocks, best.steps, best, baseline, considered, decisions)


def _block_reason(block: Block, target_c: float, hp: HeatPumpParams) -> str:
    curve = (" With room influence off, the target shifts the heating curve; it does not switch the compressor."
             if hp.room_influence == "inactive" and block.setpoint_c is not None and block.setpoint_c != target_c else "")
    if block.kind == "preheat":
        return f"Pre-heat to {block.setpoint_c:.1f}° in reliable cheap electricity so the floors hold heat for later.{curve}"
    if block.kind == "coast":
        return f"Coast towards {block.setpoint_c:.1f}° on heat stored in the floors and fabric.{curve}"
    if block.kind == "event":
        return f"Octopus saving event: coast down to {block.setpoint_c:.1f}° and use as little as possible."
    if block.kind == "setback":
        return f"Night setback to {block.setpoint_c:.1f}°, as set in your comfort settings."
    if block.kind == "off":
        return "No heating needed."
    return f"Hold a steady {block.setpoint_c:.1f}°."


def block_minutes(block: Block) -> int:
    return (block.last - block.first + 1) * 30


def heating_hours(steps: list[ThermalStep]) -> float:
    return sum(0.5 for s in steps if s.heat_kwh > 0.02)


__all__ = ["Block", "Candidate", "HeatingPlan", "plan_heating", "to_blocks", "season_for", "heating_hours", "block_minutes",
           "in_window", "timedelta"]
