"""Time-stepped battery simulation and charge scheduling.

The battery is simulated in five-minute steps so that charge power limits, the
inverter's AC limit, charge taper near full and round-trip losses all bound what
a half-hour can achieve. Inverter rated power is never assumed to be battery
charge power: the configured or live charge limit is used, with the inverter
limit as a further cap.

Three numbers are kept apart throughout:

* the *requested* charge limit sent to the inverter (``target_pct``);
* the *predicted* state of charge the simulation says is achievable;
* the *required* state of charge at a deadline (the end of reliable cheap power).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil

from .tariff import Interval, runs

STEP_MIN = 5
TARGET_STEP_PCT = 5


@dataclass(frozen=True)
class BatterySpec:
    usable_kwh: float
    reserve_pct: float = 10.0
    max_charge_kw: float = 2.6
    max_discharge_kw: float = 2.6
    inverter_kw: float | None = None
    charge_efficiency: float = 0.95
    discharge_efficiency: float = 0.95
    taper_from_pct: float = 90.0
    taper_floor: float = 0.4  # share of charge power left at 100%
    min_pct: float = 4.0
    temperature_c: float | None = None
    sources: dict = field(default_factory=dict)

    def kwh(self, pct: float) -> float:
        return self.usable_kwh * pct / 100

    def pct(self, kwh: float) -> float:
        return kwh / self.usable_kwh * 100 if self.usable_kwh else 0.0

    @property
    def reserve_kwh(self) -> float:
        return self.kwh(max(self.reserve_pct, self.min_pct))


def charge_kw_at(spec: BatterySpec, soc_pct: float, ac_limit_kw: float | None = None) -> float:
    """AC charge power the battery accepts at this state of charge."""
    power = spec.max_charge_kw
    if spec.inverter_kw:
        power = min(power, spec.inverter_kw)
    if ac_limit_kw is not None:
        power = min(power, max(0.0, ac_limit_kw))
    if spec.taper_from_pct < 100 and soc_pct > spec.taper_from_pct:
        share = min(1.0, (soc_pct - spec.taper_from_pct) / (100 - spec.taper_from_pct))
        power *= 1 - (1 - spec.taper_floor) * share
    if spec.temperature_c is not None:
        if spec.temperature_c <= 0:
            return 0.0
        if spec.temperature_c < 5:
            power *= 0.5
    return max(0.0, power)


def discharge_kw_limit(spec: BatterySpec, solar_kw: float = 0.0) -> float:
    power = spec.max_discharge_kw
    if spec.inverter_kw:
        # A hybrid inverter carries solar and battery through the same AC stage.
        power = min(power, max(0.0, spec.inverter_kw - solar_kw))
    return max(0.0, power)


def charge(spec: BatterySpec, soc_pct: float, minutes: float, target_pct: float = 100.0,
           ac_limit_kw: float | None = None) -> tuple[float, float]:
    """(new state of charge %, AC energy drawn kWh) for charging at full permitted power for ``minutes``."""
    soc, drawn, left = spec.kwh(soc_pct), 0.0, minutes
    limit = spec.kwh(min(100.0, target_pct))
    while left > 1e-9 and soc < limit - 1e-9:
        step = min(STEP_MIN, left)
        power = charge_kw_at(spec, spec.pct(soc), ac_limit_kw)
        if power <= 0:
            break
        ac = min(power * step / 60, (limit - soc) / spec.charge_efficiency)
        soc += ac * spec.charge_efficiency
        drawn += ac
        left -= step
    return spec.pct(soc), drawn


def achievable_pct(spec: BatterySpec, soc_pct: float, minutes: float, target_pct: float = 100.0) -> float:
    return charge(spec, soc_pct, minutes, target_pct)[0]


def minutes_to_reach(spec: BatterySpec, from_pct: float, to_pct: float, cap_minutes: int = 24 * 60) -> float | None:
    """Minutes of full-power charging to go from one level to another, or None if it can't within the cap."""
    if to_pct <= from_pct:
        return 0.0
    soc, spent = from_pct, 0.0
    while spent < cap_minutes:
        soc, _ = charge(spec, soc, STEP_MIN, to_pct)
        spent += STEP_MIN
        if soc >= to_pct - 1e-6:
            return spent
    return None


def stored_kwh_needed(spec: BatterySpec, from_pct: float, to_pct: float) -> float:
    return max(0.0, spec.kwh(to_pct) - spec.kwh(from_pct))


@dataclass
class SlotResult:
    soc_pct: float
    grid_in: float = 0.0
    grid_out: float = 0.0
    charge_grid: float = 0.0  # AC kWh into the battery from the grid
    charge_solar: float = 0.0  # kWh of solar into the battery
    discharge: float = 0.0  # AC kWh out of the battery
    losses: float = 0.0
    curtailed: float = 0.0


def simulate_slot(spec: BatterySpec, soc_pct: float, mode: str, *, load_kwh: float, solar_kwh: float, ev_kwh: float = 0.0,
                  target_pct: float | None = None, minutes: int = 30, export_limit_kw: float | None = None) -> SlotResult:
    """One half-hour. Modes: charge (from the grid up to target), hold (no discharge), cover (run the house), export.

    Energy balance: solar + discharge + grid_in = load + ev + charge_grid + charge_solar + grid_out + curtailed.
    In ``cover`` the battery discharges into all demand, the EV included, as an inverter in eco mode would; the
    planner uses ``hold`` while the EV charges so the battery is not emptied into the car.
    """
    hours = minutes / 60
    soc = spec.kwh(soc_pct)
    demand = load_kwh + ev_kwh
    surplus = max(0.0, solar_kwh - demand)
    deficit = max(0.0, demand - solar_kwh)
    r = SlotResult(soc_pct=soc_pct)
    # Spare solar charges the battery in every mode except export.
    if surplus > 0 and mode != "export":
        room = max(0.0, spec.kwh(100) - soc) / spec.charge_efficiency
        into = min(surplus, room, charge_kw_at(spec, spec.pct(soc)) * hours)
        soc += into * spec.charge_efficiency
        r.charge_solar, r.losses = into, into * (1 - spec.charge_efficiency)
        surplus -= into
    if mode == "charge" and target_pct is not None:
        before = spec.pct(soc)
        if before < target_pct:
            left = max(0.0, hours * 60 - r.charge_solar / max(charge_kw_at(spec, before), 1e-6) * 60)
            after, drawn = charge(spec, before, left, target_pct)
            soc = spec.kwh(after)
            r.charge_grid = drawn
            r.losses += drawn * (1 - spec.charge_efficiency)
        r.grid_in = deficit + r.charge_grid
    elif mode in ("cover", "export"):
        available = max(0.0, soc - spec.reserve_kwh) * spec.discharge_efficiency
        limit = discharge_kw_limit(spec, solar_kwh / hours) * hours
        out = min(deficit, available, limit)
        extra = 0.0
        if mode == "export":
            extra = min(limit - out, available - out)
            extra = max(0.0, extra)
        r.discharge = out + extra
        soc -= r.discharge / spec.discharge_efficiency
        r.losses += r.discharge / spec.discharge_efficiency * (1 - spec.discharge_efficiency)
        r.grid_in = deficit - out
        surplus += extra
    else:  # hold, or no battery
        r.grid_in = deficit
    if export_limit_kw is not None and surplus > export_limit_kw * hours:
        r.curtailed = surplus - export_limit_kw * hours
        surplus = export_limit_kw * hours
    r.grid_out = surplus
    r.soc_pct = spec.pct(soc)
    return r


# Scheduling -------------------------------------------------------------------

@dataclass
class ChargeWindow:
    first: int
    last: int
    deadline: int  # index of the first slot after the window
    required_pct: float
    target_pct: float  # requested limit
    start_pct: float = 0.0
    achievable_pct: float = 0.0
    need_kwh: float = 0.0
    reason: str = ""
    feasible: bool = True
    reliable: bool = True
    chosen: list[int] = field(default_factory=list)


@dataclass
class BatteryPlan:
    modes: list[str]
    targets: list[float | None]
    windows: list[ChargeWindow]
    results: list[SlotResult]
    reasons: list[str]


def _round_up(pct: float) -> float:
    return float(min(100, ceil(pct / TARGET_STEP_PCT - 1e-9) * TARGET_STEP_PCT))


def _worth_charging(price: float, later: float, spec: BatterySpec, margin_pence: float = 1.0) -> bool:
    """Whether storing a kWh now is cheaper than buying it later, after round-trip losses."""
    return price / (spec.charge_efficiency * spec.discharge_efficiency) + margin_pence < later


def plan_battery(spec: BatterySpec, soc_pct: float, intervals: list[Interval], loads: list[float], *,
                 allow_battery_to_ev: bool = False, need_margin_pct: float = 10.0,
                 export_limit_kw: float | None = None) -> BatteryPlan:
    """Choose a mode per half-hour so that essential charge comes from reliable cheap power and is achievable.

    ``loads`` is household use per half-hour including the heat pump and hot water, excluding the EV.
    """
    n = len(intervals)
    modes = ["cover"] * n
    targets: list[float | None] = [None] * n
    reasons = [""] * n
    windows: list[ChargeWindow] = []
    household = [iv.import_pence is not None for iv in intervals]
    prices = [iv.import_pence or 0.0 for iv in intervals]

    for i, iv in enumerate(intervals):
        if iv.ev_kwh > 0 and not allow_battery_to_ev:
            modes[i] = "hold"
            reasons[i] = "The EV is charging: hold the battery so it isn't emptied into the car."
        if iv.event == "saving_session":
            modes[i] = "export"
            reasons[i] = "Octopus saving event: run the house from the battery and export the rest."

    reliable_runs = runs([iv.reliable_cheap and household[i] for i, iv in enumerate(intervals)])
    opportunistic = [iv.opportunistic_cheap for iv in intervals]

    def simulate(upto: int | None = None) -> list[SlotResult]:
        out, soc = [], soc_pct
        for k in range(n if upto is None else upto):
            iv = intervals[k]
            r = simulate_slot(spec, soc, modes[k], load_kwh=loads[k], solar_kwh=iv.solar_kwh, ev_kwh=iv.ev_kwh,
                              target_pct=targets[k], minutes=iv.minutes, export_limit_kw=export_limit_kw)
            out.append(r)
            soc = r.soc_pct
        return out

    for w, (first, last) in enumerate(reliable_runs):
        deadline = last + 1
        next_reliable = reliable_runs[w + 1][0] if w + 1 < len(reliable_runs) else n
        cheap_price = min(prices[first:last + 1])
        # Need until the next reliable cheap window, using the conservative solar forecast. Opportunistic
        # dispatches in between are not relied on, so their use is counted too.
        need = surplus = 0.0
        event_ahead = False
        later_prices = []
        for k in range(deadline, next_reliable):
            iv = intervals[k]
            net = loads[k] + (iv.ev_kwh if allow_battery_to_ev else 0.0) - iv.solar_low_kwh
            if iv.event == "saving_session":
                event_ahead = True
            if net > 0 and _worth_charging(cheap_price, prices[k], spec):
                need += net
                later_prices.append(prices[k])
            elif net < 0:
                surplus += -net
        cover_kwh = max(0.0, need - surplus * spec.charge_efficiency * 0.5)
        cover_kwh *= 1 + need_margin_pct / 100
        stored = cover_kwh / spec.discharge_efficiency
        required = min(100.0, spec.reserve_pct + spec.pct(stored))
        if event_ahead:
            required = 100.0
        window = ChargeWindow(first=first, last=last, deadline=deadline, required_pct=round(required, 1),
                              target_pct=_round_up(required), need_kwh=round(need, 2))
        sim = simulate(first)
        window.start_pct = sim[-1].soc_pct if sim else soc_pct
        if window.start_pct >= window.required_pct - 0.5 or (not later_prices and not event_ahead):
            window.target_pct = 0.0
            window.achievable_pct = window.start_pct
            window.reason = ("The battery already holds enough for the expensive hours ahead."
                             if later_prices or event_ahead else "Nothing later is worth storing cheap electricity for.")
            for k in range(first, last + 1):
                if modes[k] == "cover":
                    modes[k] = "hold"
                    reasons[k] = f"Cheap electricity ({prices[k]:.1f}p): the house runs from the grid and the battery keeps its charge."
            windows.append(window)
            continue
        # Charge in the earliest reliable slots first, so a late slot that turns out short doesn't leave a shortfall.
        minutes_needed = minutes_to_reach(spec, window.start_pct, window.target_pct)
        for k in range(first, last + 1):
            modes[k], targets[k] = "charge", window.target_pct
        window.chosen = list(range(first, last + 1))
        sim = simulate(deadline)
        window.achievable_pct = round(sim[-1].soc_pct, 1)
        window.feasible = window.achievable_pct >= window.required_pct - 0.5
        hours = (last - first + 1) * 0.5
        if window.feasible:
            window.reason = (f"Charge to {window.target_pct:.0f}% in the reliable cheap window to cover about "
                             f"{need:.1f} kWh until the next one; at the battery's charge rate that takes about "
                             f"{(minutes_needed or 0) / 60:.1f} hours of the {hours:.1f} available.")
        else:
            window.reason = (f"Asking for {window.target_pct:.0f}%, but in {hours:.1f} hours the battery can only reach "
                             f"about {window.achievable_pct:.0f}% at its charge rate.")
        for k in range(first, last + 1):
            reasons[k] = window.reason
        windows.append(window)

    # A window too short to reach what it needs pushes the shortfall into the reliable window before it.
    for w in range(len(windows) - 1, 0, -1):
        late, early = windows[w], windows[w - 1]
        if late.feasible or late.target_pct == 0:
            continue
        shortfall = late.required_pct - late.achievable_pct
        if early.target_pct >= 100:
            continue
        early.target_pct = _round_up(min(100.0, max(early.target_pct, early.required_pct) + shortfall))
        for k in range(early.first, early.last + 1):
            modes[k], targets[k] = "charge", early.target_pct
            reasons[k] = (f"Charging earlier, to {early.target_pct:.0f}%, because the later cheap window "
                          f"({(late.last - late.first + 1) * 30} minutes) is too short to reach the battery level needed.")
        early.reason = reasons[early.first]
        sim = simulate(early.deadline)
        early.achievable_pct = round(sim[-1].soc_pct, 1)
        sim = simulate(late.deadline)
        late.achievable_pct = round(sim[-1].soc_pct, 1)
        late.feasible = late.achievable_pct >= late.required_pct - 0.5

    # Opportunistic cheap slots (dispatches): never depended on, but used when there.
    for k in range(n):
        if not opportunistic[k] or modes[k] in ("export",):
            continue
        sim = simulate(k)
        before = sim[-1].soc_pct if sim else soc_pct
        later = [prices[j] for j in range(k + 1, n) if not intervals[j].cheap]
        if later and _worth_charging(prices[k], max(later), spec) and before < 100 - 0.5:
            modes[k], targets[k] = "charge", _round_up(min(100.0, before + spec.pct(charge_kw_at(spec, before) * 0.5)))
            reasons[k] = ("A cheap smart-charge slot Octopus has scheduled: top up the battery while it lasts. "
                          "The plan doesn't depend on it, in case Octopus moves it.")
        elif modes[k] == "cover":
            modes[k] = "hold"
            reasons[k] = "A cheap smart-charge slot: the house runs from the grid and the battery keeps its charge."

    results = simulate()
    for k in range(n):
        if reasons[k]:
            continue
        if modes[k] == "cover":
            if results[k].soc_pct <= spec.reserve_pct + 0.5 and loads[k] > intervals[k].solar_kwh:
                reasons[k] = f"Battery at its {spec.reserve_pct:.0f}% reserve; the house runs from the grid."
            else:
                reasons[k] = f"Run the house from the battery instead of buying at {prices[k]:.1f}p; spare solar charges it."
    return BatteryPlan(modes=modes, targets=targets, windows=windows, results=results, reasons=reasons)


def depletion_index(plan: BatteryPlan, spec: BatterySpec, after: int) -> int | None:
    """First half-hour from ``after`` where the battery is predicted at its reserve."""
    for k in range(after, len(plan.results)):
        if plan.results[k].soc_pct <= spec.reserve_pct + 0.5:
            return k
    return None
