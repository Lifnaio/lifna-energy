"""Solar forecast per half-hour with a conservative estimate.

From the hourly forecast's shortwave radiation (global horizontal, W/m²) and
cloud cover, the array's size and, where known, its tilt and orientation:

* the sun's position comes from the date, time and location;
* radiation is split into beam and diffuse using cloud cover, and transposed to
  the panel plane (isotropic sky), which matters most in winter when the sun is low;
* a performance ratio covers inverter, temperature and wiring losses;
* a calibration factor, learnt from past generation against the same model,
  corrects for shading and soiling when there is enough history.

The *low* estimate is what essential decisions (overnight battery charge) rely on:
the central estimate scaled by the household's conservatism and reduced further
when the sky is changeable. Forecast generation is never treated as guaranteed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import asin, cos, degrees, pi, radians, sin

PERFORMANCE_RATIO = 0.8


@dataclass(frozen=True)
class Array:
    kwp: float
    tilt_deg: float | None = None
    azimuth_deg: float | None = None  # 180 = south
    latitude: float = 54.5
    longitude: float = -3.0
    calibration: float = 1.0
    calibration_confidence: float = 0.0


def sun_position(when: datetime, latitude: float, longitude: float) -> tuple[float, float]:
    """(elevation, azimuth) in degrees, accurate to about a degree, which is plenty here."""
    when = when.astimezone(timezone.utc)
    day = when.timetuple().tm_yday
    hour = when.hour + when.minute / 60
    gamma = 2 * pi / 365 * (day - 1 + (hour - 12) / 24)
    decl = (0.006918 - 0.399912 * cos(gamma) + 0.070257 * sin(gamma) - 0.006758 * cos(2 * gamma)
            + 0.000907 * sin(2 * gamma) - 0.002697 * cos(3 * gamma) + 0.00148 * sin(3 * gamma))
    eqtime = 229.18 * (0.000075 + 0.001868 * cos(gamma) - 0.032077 * sin(gamma) - 0.014615 * cos(2 * gamma)
                       - 0.040849 * sin(2 * gamma))
    solar_minutes = hour * 60 + eqtime + 4 * longitude
    hour_angle = radians(solar_minutes / 4 - 180)
    lat = radians(latitude)
    sin_el = sin(lat) * sin(decl) + cos(lat) * cos(decl) * cos(hour_angle)
    elevation = asin(max(-1.0, min(1.0, sin_el)))
    cos_az = (sin(decl) - sin(elevation) * sin(lat)) / max(1e-6, cos(elevation) * cos(lat))
    azimuth = degrees(_acos(cos_az))
    if hour_angle > 0:
        azimuth = 360 - azimuth
    return degrees(elevation), azimuth


def _acos(x: float) -> float:
    from math import acos
    return acos(max(-1.0, min(1.0, x)))


def plane_factor(ghi: float, cloud_pct: float | None, elevation: float, sun_az: float, tilt: float, azimuth: float) -> float:
    """Ratio of radiation on the panel to radiation on the ground."""
    if ghi <= 0 or elevation <= 0.5:
        return 1.0 if ghi > 0 else 0.0
    cloud = (cloud_pct if cloud_pct is not None else 50.0) / 100
    diffuse_share = min(1.0, 0.2 + 0.75 * cloud)
    beam_h = ghi * (1 - diffuse_share)
    diffuse = ghi * diffuse_share
    el, t = radians(elevation), radians(tilt)
    incidence = sin(el) * cos(t) + cos(el) * sin(t) * cos(radians(sun_az - azimuth))
    beam = beam_h / max(0.087, sin(el)) * max(0.0, incidence)
    sky = diffuse * (1 + cos(t)) / 2
    ground = ghi * 0.2 * (1 - cos(t)) / 2
    return (beam + sky + ground) / ghi


def forecast(array: Array | None, starts: list[datetime], hourly: dict[datetime, tuple[float | None, float | None]],
             conservatism: float = 0.7) -> tuple[list[float], list[float], float]:
    """(central kWh, low kWh) per half-hour, and a 0–1 confidence for the horizon.

    ``hourly`` maps UTC hour to (shortwave radiation W/m², cloud cover %).
    """
    if array is None or array.kwp <= 0:
        return [0.0] * len(starts), [0.0] * len(starts), 0.0
    central, low, covered = [], [], 0
    for start in starts:
        ghi, cloud = hourly.get(start.replace(minute=0), (None, None))
        if ghi is None:
            central.append(0.0)
            low.append(0.0)
            continue
        covered += 1
        factor = 1.0
        if array.tilt_deg is not None:
            mid = start.replace(minute=start.minute + 15) if start.minute < 45 else start
            el, az = sun_position(mid, array.latitude, array.longitude)
            factor = plane_factor(ghi, cloud, el, az, array.tilt_deg, array.azimuth_deg if array.azimuth_deg is not None else 180)
        kwh = max(0.0, ghi / 1000 * factor * array.kwp * PERFORMANCE_RATIO * array.calibration * 0.5)
        central.append(round(kwh, 3))
        changeable = 1.0 - 0.3 * (4 * (cloud or 50) / 100 * (1 - (cloud or 50) / 100))  # most uncertain at 50% cloud
        low.append(round(kwh * conservatism * changeable, 3))
    coverage = covered / len(starts) if starts else 0.0
    confidence = round(min(1.0, coverage * (0.6 + 0.4 * array.calibration_confidence)), 2)
    return central, low, confidence


def calibrate(pairs: list[tuple[float, float]], min_days: int = 7) -> tuple[float, float]:
    """(factor, confidence) from (modelled kWh, actual kWh) per day. Bounded so one odd day can't skew it."""
    usable = [(m, a) for m, a in pairs if m > 0.2]
    if len(usable) < min_days:
        return 1.0, 0.0
    ratio = sum(a for _, a in usable) / sum(m for m, _ in usable)
    return max(0.5, min(1.5, ratio)), min(1.0, len(usable) / 30)
