"""Heat pump performance and compressor cycling, from the telemetry that really exists.

Two kinds of source:

* **Cumulative counters** (Vaillant reports on/off cycles and operating time per
  device, read every 10–15 minutes because of the myVAILLANT quota). These give
  reliable starts per hour and day, average runtime per start and duty cycle over
  each interval. They cannot show individual cycles, so median runtime, short
  cycles and time between cycles are reported as unavailable, not estimated.
* **Per-sample operating state** (for example a local integration reporting the
  compressor's state every minute). This gives individual runs, so short cycles
  can be counted. Defrost inside a run, and a switch between space heating and hot
  water while the compressor keeps running, don't split a run, so neither is
  mistaken for short cycling.

Counter resets (a decrease), gaps longer than ``max_gap`` and out-of-order or
repeated readings are handled; intervals that can't be trusted are skipped and
counted. Nothing is ever filled in.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median

MODES = ("space_heating", "hot_water", "defrost", "auxiliary", "idle", "unknown")
UNAVAILABLE_FROM_COUNTERS = {
    "median_runtime_min": "Needs per-cycle telemetry; Vaillant only reports cumulative counters every 10–15 minutes.",
    "short_cycles": "Needs per-cycle telemetry; a 10-minute cycle can't be seen in 15-minute counter readings.",
    "mean_time_between_cycles_min": "Needs per-cycle telemetry.",
    "average_modulation_pct": "Vaillant's cloud API does not report compressor modulation.",
    "flow_return_delta_c": "Vaillant's cloud API does not report return temperature.",
    "defrost_cycles": "Vaillant's cloud API does not report defrost operation.",
    "auxiliary_heater_hours": "Vaillant's cloud API does not report the auxiliary heater separately.",
}


@dataclass(frozen=True)
class CounterSample:
    at: datetime
    starts: float | None  # cumulative on/off cycles
    operating_minutes: float | None  # cumulative compressor operating time


@dataclass
class CounterMetrics:
    available: bool
    hours_covered: float = 0.0
    starts: float = 0.0
    starts_per_hour: float | None = None
    starts_per_day: float | None = None
    average_runtime_min: float | None = None
    duty_cycle: float | None = None
    resets: int = 0
    gaps: int = 0
    samples: int = 0
    worst_hour_starts: float | None = None
    unavailable: dict = field(default_factory=dict)
    source: str = "measured: cumulative counters"


def counter_metrics(samples: list[CounterSample], max_gap: timedelta = timedelta(hours=1)) -> CounterMetrics:
    clean = sorted({s.at: s for s in samples if s.starts is not None}.values(), key=lambda s: s.at)
    out = CounterMetrics(available=False, samples=len(clean), unavailable=dict(UNAVAILABLE_FROM_COUNTERS))
    if len(clean) < 2:
        out.unavailable["starts_per_hour"] = "Fewer than two compressor counter readings so far."
        return out
    seconds = starts = runtime = runtime_seconds = 0.0
    worst = None
    for a, b in zip(clean, clean[1:], strict=False):
        gap = b.at - a.at
        if gap > max_gap:
            out.gaps += 1
            continue
        if b.starts < a.starts or (a.operating_minutes is not None and b.operating_minutes is not None
                                   and b.operating_minutes < a.operating_minutes):
            out.resets += 1  # The controller was reset or replaced: start counting again from here.
            continue
        d_starts = b.starts - a.starts
        seconds += gap.total_seconds()
        starts += d_starts
        rate = d_starts / (gap.total_seconds() / 3600) if gap.total_seconds() else 0
        worst = rate if worst is None else max(worst, rate)
        if a.operating_minutes is not None and b.operating_minutes is not None:
            d_run = b.operating_minutes - a.operating_minutes
            if d_run <= gap.total_seconds() / 60 + 1:  # can't run longer than the interval
                runtime += d_run
                runtime_seconds += gap.total_seconds()
    if seconds <= 0:
        out.unavailable["starts_per_hour"] = "No trustworthy interval between counter readings (gaps or resets)."
        return out
    hours = seconds / 3600
    out.available, out.hours_covered, out.starts = True, round(hours, 2), starts
    out.starts_per_hour = round(starts / hours, 2)
    out.starts_per_day = round(starts / hours * 24, 1) if hours >= 6 else None
    out.worst_hour_starts = round(worst, 1) if worst is not None else None
    if runtime_seconds > 0:
        out.duty_cycle = round(runtime / (runtime_seconds / 60), 3)
        out.average_runtime_min = round(runtime / starts, 1) if starts > 0 else None
    else:
        out.unavailable["average_runtime_min"] = "No compressor operating-time counter."
        out.unavailable["duty_cycle"] = "No compressor operating-time counter."
    if hours < 6:
        out.unavailable["starts_per_day"] = "Less than six hours of trustworthy counter readings."
    return out


@dataclass(frozen=True)
class StateSample:
    at: datetime
    running: bool | None  # compressor running; None = unknown
    mode: str = "unknown"  # one of MODES
    modulation_pct: float | None = None
    flow_c: float | None = None
    return_c: float | None = None


@dataclass
class Run:
    start: datetime
    end: datetime
    modes: set
    defrost: bool = False

    @property
    def minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60


@dataclass
class EventMetrics:
    available: bool
    runs: list = field(default_factory=list)
    starts_per_hour: float | None = None
    average_runtime_min: float | None = None
    median_runtime_min: float | None = None
    short_cycles: int = 0
    short_cycles_excluded: int = 0  # short runs next to defrost or a mode change: not counted
    mean_time_between_cycles_min: float | None = None
    duty_cycle: float | None = None
    average_modulation_pct: float | None = None
    flow_return_delta_c: float | None = None
    by_mode_minutes: dict = field(default_factory=dict)
    defrost_runs: int = 0
    unavailable: dict = field(default_factory=dict)
    source: str = "measured: operating state samples"


def event_metrics(samples: list[StateSample], short_cycle_min: float = 10.0,
                  max_gap: timedelta = timedelta(minutes=10)) -> EventMetrics:
    clean = sorted({s.at: s for s in samples}.values(), key=lambda s: s.at)
    out = EventMetrics(available=False)
    if len(clean) < 2:
        out.unavailable["runs"] = "Not enough operating state samples."
        return out
    runs: list[Run] = []
    current: Run | None = None
    observed = 0.0
    on_seconds = 0.0
    by_mode: dict[str, float] = {}
    modulation, deltas = [], []
    broken_by_gap = set()
    for a, b in zip(clean, clean[1:], strict=False):
        gap = b.at - a.at
        if gap > max_gap or a.running is None:
            if current is not None:
                broken_by_gap.add(id(current))
                runs.append(current)
                current = None
            continue
        observed += gap.total_seconds()
        mode = a.mode if a.mode in MODES else "unknown"
        by_mode[mode] = by_mode.get(mode, 0.0) + gap.total_seconds() / 60
        if a.running:
            on_seconds += gap.total_seconds()
            if a.modulation_pct is not None:
                modulation.append(a.modulation_pct)
            if a.flow_c is not None and a.return_c is not None and mode == "space_heating":
                deltas.append(a.flow_c - a.return_c)
            if current is None:
                current = Run(start=a.at, end=b.at, modes={mode}, defrost=mode == "defrost")
            else:
                current.end = b.at
                current.modes.add(mode)
                current.defrost |= mode == "defrost"
        elif current is not None:
            runs.append(current)
            current = None
    if current is not None:
        broken_by_gap.add(id(current))
        runs.append(current)
    if observed <= 0:
        out.unavailable["runs"] = "No continuous operating state telemetry."
        return out
    complete = [r for r in runs if id(r) not in broken_by_gap and r.start > clean[0].at]
    hours = observed / 3600
    out.available = True
    out.runs = runs
    out.starts_per_hour = round(len([r for r in runs if r.start > clean[0].at]) / hours, 2)
    if complete:
        minutes = [r.minutes for r in complete]
        out.average_runtime_min = round(sum(minutes) / len(minutes), 1)
        out.median_runtime_min = round(median(minutes), 1)
        for r in complete:
            if r.minutes < short_cycle_min:
                # Defrost and a hand-over between space heating and hot water aren't short cycling.
                if r.defrost or len(r.modes) > 1 or r.modes <= {"defrost", "hot_water", "unknown"}:
                    out.short_cycles_excluded += 1
                else:
                    out.short_cycles += 1
    gaps_between = [(b.start - a.end).total_seconds() / 60 for a, b in zip(runs, runs[1:], strict=False)]
    if gaps_between:
        out.mean_time_between_cycles_min = round(sum(gaps_between) / len(gaps_between), 1)
    out.duty_cycle = round(on_seconds / observed, 3)
    out.defrost_runs = sum(1 for r in runs if r.defrost)
    out.by_mode_minutes = {k: round(v, 1) for k, v in by_mode.items()}
    if modulation:
        out.average_modulation_pct = round(sum(modulation) / len(modulation), 1)
    else:
        out.unavailable["average_modulation_pct"] = "No modulation telemetry."
    if deltas:
        out.flow_return_delta_c = round(sum(deltas) / len(deltas), 1)
    else:
        out.unavailable["flow_return_delta_c"] = "No return temperature telemetry."
    return out


@dataclass
class CopMetrics:
    heating_cop: float | None = None
    hot_water_cop: float | None = None
    heating_hours: int = 0
    hot_water_hours: int = 0
    unavailable: dict = field(default_factory=dict)


def cop_metrics(electric: dict[tuple[str, datetime], float], heat: dict[tuple[str, datetime], float]) -> CopMetrics:
    """COP per mode from hourly energy, using only hours where both electricity and heat were reported."""
    out = CopMetrics()
    for mode, attr in (("heating", "heating"), ("domestic_hot_water", "hot_water")):
        hours = [k for k in electric if k[0] == mode and k in heat and electric[k] > 0.01]
        e = sum(electric[k] for k in hours)
        h = sum(heat[k] for k in hours)
        setattr(out, f"{attr}_hours", len(hours))
        if len(hours) >= 3 and e > 0.1:
            setattr(out, f"{attr}_cop", round(h / e, 2))
        else:
            out.unavailable[f"{attr}_cop"] = "Not enough hours with both electricity and heat reported."
    return out


def assess(counters: CounterMetrics | None, events: EventMetrics | None, investigate_starts_per_hour: float = 3.0,
           preferred_runtime_min: float = 30.0) -> dict:
    """Observed cycling risk: low, medium, high or unknown, with the reason."""
    if events and events.available and events.starts_per_hour is not None:
        if events.short_cycles >= 3 or events.starts_per_hour >= investigate_starts_per_hour:
            return {"risk": "high", "source": "measured", "text": f"{events.short_cycles} short cycles and "
                    f"{events.starts_per_hour:.1f} starts an hour: worth investigating."}
        if events.median_runtime_min is not None and events.median_runtime_min < preferred_runtime_min:
            return {"risk": "medium", "source": "measured", "text": f"Median run {events.median_runtime_min:.0f} minutes, "
                    f"shorter than the preferred {preferred_runtime_min:.0f}."}
        return {"risk": "low", "source": "measured", "text": "Long, steady compressor runs."}
    if counters and counters.available and counters.starts_per_hour is not None:
        worst = counters.worst_hour_starts or counters.starts_per_hour
        if counters.starts_per_hour >= investigate_starts_per_hour:
            return {"risk": "high", "source": "measured", "text": f"{counters.starts_per_hour:.1f} starts an hour on average: "
                    "worth investigating."}
        if (counters.average_runtime_min is not None and counters.average_runtime_min < preferred_runtime_min) \
                or worst >= investigate_starts_per_hour:
            return {"risk": "medium", "source": "measured", "text": "Some short runs between counter readings "
                    f"(average {counters.average_runtime_min or 0:.0f} minutes a start)."}
        return {"risk": "low", "source": "measured", "text": f"{counters.starts_per_hour:.1f} starts an hour on average."}
    return {"risk": "unknown", "source": "unavailable", "text": "No compressor start telemetry yet."}
