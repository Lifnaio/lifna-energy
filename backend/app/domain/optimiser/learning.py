"""Calibrating the building model from the household's own history.

A simple calibrated model rather than machine learning:

* **Heat loss** (kW/K) from the degree-day fit of daily heat (or electricity × an
  assumed COP when heat isn't reported) against outdoor temperature.
* **Cooling rate** (building time constant) from spells of at least three hours
  with the heat pump off, fitting the exponential decay of room temperature
  towards the outdoor temperature. With heat loss known, this gives the
  building's effective thermal capacity.
* **COP** from the heat pump's own hourly heat and electricity.

Each value is labelled measured, learned, estimated or assumed, and the model's
confidence grows with the days and spells used. Until there is enough history,
the configured preset stands.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from math import log

from .thermal import ASSUMED_SEASONAL_COP, ThermalParams

MIN_SPELL = timedelta(hours=3)
MIN_SPELLS = 3


@dataclass
class Learned:
    params: ThermalParams
    notes: list[str] = field(default_factory=list)
    heat_loss_source: str = "assumed"
    time_constant_h: float | None = None
    time_constant_source: str = "assumed"
    spells: int = 0
    confidence: float = 0.2


def heat_loss_from_degree_days(kwh_per_hdd: float | None, heat_measured: bool, cop: float | None) -> tuple[float | None, str]:
    if not kwh_per_hdd:
        return None, "assumed"
    if heat_measured:
        return kwh_per_hdd / 24, "learned"
    return kwh_per_hdd * (cop or ASSUMED_SEASONAL_COP) / 24, "estimated"


def cooling_spells(room: list[tuple[datetime, float]], outdoor: list[tuple[datetime, float]],
                   heat_pump_w: list[tuple[datetime, float]], idle_w: float = 60.0) -> list[tuple[float, float, float, float]]:
    """(hours, start room-outdoor difference, end difference, mean outdoor) for each spell with the heat pump idle."""
    if not room or not heat_pump_w:
        return []
    room = sorted(room)
    hp = sorted(heat_pump_w)

    def outdoor_at(t: datetime) -> float | None:
        best = min(outdoor, key=lambda o: abs((o[0] - t).total_seconds()), default=None)
        return best[1] if best and abs((best[0] - t).total_seconds()) <= 3 * 3600 else None

    spells, start = [], None
    for i, (at, watts) in enumerate(hp):
        idle = watts <= idle_w
        if idle and start is None:
            start = at
        if (not idle or i == len(hp) - 1) and start is not None:
            end = at
            if end - start >= MIN_SPELL:
                inside = [r for r in room if start <= r[0] <= end]
                if len(inside) >= 3:
                    a, b = inside[0], inside[-1]
                    oa, ob = outdoor_at(a[0]), outdoor_at(b[0])
                    if oa is not None and ob is not None:
                        mean_out = (oa + ob) / 2
                        spells.append(((b[0] - a[0]).total_seconds() / 3600, a[1] - mean_out, b[1] - mean_out, mean_out))
            start = None
    return spells


def time_constant(spells: list[tuple[float, float, float, float]]) -> float | None:
    """Building time constant (hours) from exponential decay, median of the usable spells."""
    taus = []
    for hours, d0, d1, _ in spells:
        if d0 > 3 and 0 < d1 < d0 and hours > 0:
            taus.append(hours / log(d0 / d1))
    if len(taus) < MIN_SPELLS:
        return None
    taus.sort()
    tau = taus[len(taus) // 2]
    return max(5.0, min(250.0, tau))


def learn(base: ThermalParams, *, kwh_per_hdd: float | None, days: int, heat_measured: bool, cop: float | None,
          spells: list[tuple[float, float, float, float]]) -> Learned:
    params, notes = base, []
    out = Learned(params=base)
    loss, source = heat_loss_from_degree_days(kwh_per_hdd, heat_measured, cop)
    confidence = 0.2
    if loss:
        params = replace(params, heat_loss_kw_per_k=max(0.04, min(0.6, loss)),
                         sources={**params.sources, "heat_loss_kw_per_k": source})
        out.heat_loss_source = source
        confidence += min(0.4, days / 60)
        notes.append(f"Heat loss {params.heat_loss_kw_per_k * 1000:.0f} W/K, {source} from {days} days of readings.")
    else:
        notes.append(f"Heat loss is an assumed {params.heat_loss_kw_per_k * 1000:.0f} W/K until two weeks of heat pump readings are in.")
    tau = time_constant(spells)
    out.spells = len(spells)
    if tau:
        params = replace(params, building_kwh_per_k=round(tau * params.heat_loss_kw_per_k, 2),
                         sources={**params.sources, "building_kwh_per_k": "learned"})
        out.time_constant_h, out.time_constant_source = round(tau, 1), "learned"
        confidence += min(0.3, len(spells) * 0.05)
        notes.append(f"The house cools with a time constant of about {tau:.0f} hours, learned from {len(spells)} spells with the heat pump off.")
    else:
        out.time_constant_h = round(params.time_constant_h, 1)
        notes.append(f"Cooling rate uses the {params.building_kwh_per_k:.0f} kWh/K preset for the thermal mass you chose "
                     f"(time constant about {params.time_constant_h:.0f} hours) until spells with the heat pump off are seen.")
    out.confidence = round(min(1.0, confidence), 2)
    out.params = replace(params, confidence=out.confidence)
    out.notes = notes
    return out
