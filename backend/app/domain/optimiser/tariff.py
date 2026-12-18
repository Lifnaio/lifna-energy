"""Half-hour price intervals: how cheap, how reliable, and who the rate applies to.

* A *reliable* cheap interval comes from the published tariff (for Intelligent
  Octopus Go, the standard off-peak window). Essential needs, such as enough
  battery charge for tomorrow, are met in reliable intervals only.
* An *opportunistic* cheap interval is an Intelligent Octopus smart-charge
  dispatch outside the standard window. Octopus can move or withdraw it, so it
  is used when it is there and never depended on.
* A dispatch only lowers the household price when the tariff says so (smart
  dispatches on Intelligent Octopus Go). Bump/boost charges are EV-only.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")
SLOT = timedelta(minutes=30)
CHEAP_SPREAD = 0.15
FLAT_SPREAD_PENCE = 3.0
HOUSEHOLD_DISPATCH_TYPES = {"SMART", "SMART_CHARGE", None, ""}
DISPATCH_STALE = timedelta(hours=2)


@dataclass(frozen=True)
class Interval:
    start: datetime  # UTC, on the half-hour
    import_pence: float | None
    export_pence: float | None = None
    outdoor_c: float | None = None
    solar_kwh: float = 0.0  # central forecast
    solar_low_kwh: float = 0.0  # conservative forecast
    base_kwh: float = 0.2  # household use excluding heat pump and EV
    ev_kwh: float = 0.0  # planned EV charging energy in this half-hour
    cheap: bool = False
    reliable: bool = True  # the price is published, not a dispatch that may move
    price_source: str = "tariff"  # tariff, dispatch, event, unknown
    dispatch: bool = False
    event: str | None = None  # saving_session, happy_hour
    minutes: int = 30

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.minutes)

    @property
    def reliable_cheap(self) -> bool:
        return self.cheap and self.reliable

    @property
    def opportunistic_cheap(self) -> bool:
        return self.cheap and not self.reliable


def local(when: datetime) -> datetime:
    return when.astimezone(LONDON)


def hm(when: datetime) -> str:
    return local(when).strftime("%H:%M")


def span(start: datetime, end: datetime) -> str:
    return f"{hm(start)}–{hm(end)}"


def half_hours(start: datetime, count: int) -> list[datetime]:
    """UTC half-hour starts. Working in UTC keeps the 23- and 25-hour days at the clock changes correct."""
    first = start.astimezone(timezone.utc)
    first = first.replace(minute=0 if first.minute < 30 else 30, second=0, microsecond=0)
    return [first + SLOT * i for i in range(count)]


def cheap_ceiling(prices: list[float | None]) -> float | None:
    known = [p for p in prices if p is not None]
    if not known:
        return None
    low, high = min(known), max(known)
    if high - low < FLAT_SPREAD_PENCE:
        return None
    return low + (high - low) * CHEAP_SPREAD


def dispatch_windows(dispatch: dict | None, now: datetime, household_rate: bool = True) -> list[tuple[datetime, datetime, bool]]:
    """(start, end, applies_to_household) for each planned dispatch, or none when the data is stale."""
    if not dispatch or dispatch.get("state") not in (None, "available"):
        return []
    updated = dispatch.get("updated_at")
    if updated:
        try:
            if now - datetime.fromisoformat(updated) > DISPATCH_STALE:
                return []
        except (TypeError, ValueError):
            return []
    out = []
    for slot in dispatch.get("slots") or []:
        try:
            start, end = datetime.fromisoformat(slot["start"]), datetime.fromisoformat(slot["end"])
        except (KeyError, TypeError, ValueError):
            continue
        kind = (slot.get("type") or "").upper() or None
        out.append((start, end, household_rate and kind in HOUSEHOLD_DISPATCH_TYPES))
    return out


def classify(intervals: list[Interval], dispatches: list[tuple[datetime, datetime, bool]] = (),
             events: tuple = (), ev_charger_kw: float = 7.0) -> list[Interval]:
    """Mark cheap, reliable and dispatch half-hours, apply Happy Hours, and spread planned EV charging."""
    out = []
    tariff_prices = [i.import_pence for i in intervals]
    ceiling = cheap_ceiling(tariff_prices)
    low = min((p for p in tariff_prices if p is not None), default=None)
    for interval in intervals:
        event = _event_at(events, interval.start)
        price, source = interval.import_pence, "tariff" if interval.import_pence is not None else "unknown"
        cheap = ceiling is not None and price is not None and price <= ceiling
        reliable, is_dispatch, ev_kwh = True, False, interval.ev_kwh
        for start, end, household in dispatches:
            overlap = (min(end, interval.end) - max(start, interval.start)).total_seconds() / 60
            if overlap <= 0:
                continue
            is_dispatch = True
            ev_kwh = max(ev_kwh, ev_charger_kw * overlap / 60)
            if household and not cheap and low is not None:
                # The cheap rate for this half-hour depends on a dispatch that Octopus may move or withdraw.
                price, source, cheap, reliable = low, "dispatch", True, False
        if event == "happy_hour":
            price, source, cheap, reliable = 0.0, "event", True, True
        out.append(replace(interval, import_pence=price, cheap=cheap, reliable=reliable, price_source=source,
                           dispatch=is_dispatch, event=event, ev_kwh=round(ev_kwh, 3)))
    return out


def _event_at(events, start: datetime) -> str | None:
    for event in events or ():
        try:
            begin, finish = datetime.fromisoformat(event["start"]), datetime.fromisoformat(event["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if begin <= start < finish:
            return event.get("kind")
    return None


def runs(flags: list[bool]) -> list[tuple[int, int]]:
    """(first, last) index of each run of True values."""
    out, first = [], None
    for i, flag in enumerate(flags + [False]):
        if flag and first is None:
            first = i
        elif not flag and first is not None:
            out.append((first, i - 1))
            first = None
    return out
