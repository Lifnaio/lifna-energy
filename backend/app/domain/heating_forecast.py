"""Weather-driven heating demand: a degree-day regression, kept free of I/O.

Daily heat pump (or whole-home) electricity is modelled as
``kWh = base + slope × HDD``, where HDD is heating degree days below a 15.5 °C
base temperature (the UK convention). The fit uses recent complete days only and
is withheld when the data cannot support it.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import sqrt

HDD_BASE_C = 15.5
MIN_DAYS = 14
MIN_TEMPERATURE_SPREAD_C = 3.0


def degree_days(mean_c: float, base_c: float = HDD_BASE_C) -> float:
    return max(0.0, base_c - mean_c)


@dataclass(frozen=True)
class DegreeDayModel:
    base_kwh: float
    slope_kwh_per_hdd: float
    r_squared: float
    residual_kwh: float
    days: int

    def predict(self, mean_c: float) -> tuple[float, float]:
        """Return (total kWh, heating-only kWh) for a day with this mean temperature."""
        heating = self.slope_kwh_per_hdd * degree_days(mean_c)
        return max(0.0, self.base_kwh + heating), heating


def fit(samples: list[tuple[float, float]]) -> tuple[DegreeDayModel | None, str | None]:
    """Least-squares fit of (mean temperature °C, kWh) pairs. Returns (model, reason-if-none)."""
    if len(samples) < MIN_DAYS:
        return None, f'At least {MIN_DAYS} complete days of readings are needed; {len(samples)} available.'
    temps = [t for t, _ in samples]
    if max(temps) - min(temps) < MIN_TEMPERATURE_SPREAD_C:
        return None, 'Recent days have been too similar in temperature to learn how your heating responds.'
    xs = [degree_days(t) for t in temps]
    ys = [k for _, k in samples]
    n = len(xs)
    mean_x, mean_y = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return None, 'Recent days have all been above the heating threshold, so heating demand cannot be learned yet.'
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / sxx
    if slope <= 0:
        return None, 'Usage does not rise on colder days in recent readings, so a weather-based forecast would be misleading.'
    base = mean_y - slope * mean_x
    residuals = [y - (base + slope * x) for x, y in zip(xs, ys)]
    ss_res = sum(r * r for r in residuals)
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
    spread = sqrt(ss_res / (n - 2)) if n > 2 else 0.0
    return DegreeDayModel(base_kwh=base, slope_kwh_per_hdd=slope, r_squared=r2, residual_kwh=spread, days=n), None
