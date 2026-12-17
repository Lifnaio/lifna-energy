"""Met Office Weather DataHub (site-specific forecast), used when Open-Meteo is unavailable.

Each household can save its own DataHub API key (free "Global Spot" plan: 360
calls a day). The key is encrypted at rest and never returned. Forecasts are
cached per location for 30 minutes, so a household uses at most about 100 calls
a day. The forecast is for the location saved during setup.

API: https://data.hub.api.metoffice.gov.uk/sitespecific/v0/point/{hourly,daily}
with the key in the ``apikey`` header.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..config import get_settings
from ..db import SessionLocal, SettingRecord
from ..local_secrets import decrypt, encrypt

logger = logging.getLogger(__name__)

NAME = "Met Office"
ENDPOINT = "https://data.hub.api.metoffice.gov.uk/sitespecific/v0/point"
KEY = "met-office:"
CACHE_FOR = 30 * 60
_CACHE: dict[tuple, tuple[float, Any]] = {}


class MetOfficeError(Exception):
    pass


def _fetch(kind: str, latitude: float, longitude: float, api_key: str) -> dict:
    query = urlencode({"latitude": round(latitude, 4), "longitude": round(longitude, 4),
                       "excludeParameterMetadata": "true", "includeLocationName": "false"})
    request = Request(f"{ENDPOINT}/{kind}?{query}", headers={"apikey": api_key, "Accept": "application/json",
                                                            "User-Agent": "lifnaEnergy (+https://github.com/Lifnaio/lifna-energy)"})
    try:
        with urlopen(request, timeout=10) as response:  # noqa: S310 -- fixed HTTPS endpoint
            return json.load(response)
    except HTTPError as error:
        if error.code in (401, 403):
            raise MetOfficeError("The Met Office did not accept this API key. Check it is a Site Specific (Global Spot) key.") from None
        if error.code == 429:
            raise MetOfficeError("The Met Office daily call limit for this key was reached.") from None
        raise MetOfficeError(f"The Met Office forecast failed (HTTP {error.code}).") from None
    except (OSError, ValueError) as error:
        raise MetOfficeError(f"The Met Office could not be reached ({getattr(error, 'reason', error)}).") from None


def _series(payload: dict) -> list[dict]:
    try:
        series = payload["features"][0]["properties"]["timeSeries"]
    except (KeyError, IndexError, TypeError):
        raise MetOfficeError("The Met Office answered without a forecast for this location.") from None
    return [item for item in series if isinstance(item, dict) and item.get("time")]


class MetOffice:
    def __init__(self, latitude: float | None, longitude: float | None, api_key: str,
                 fetch: Callable[[str, float, float, str], dict] | None = None):
        self.latitude, self.longitude, self.api_key = latitude, longitude, api_key
        self._fetch = fetch or (lambda *args: _fetch(*args))

    def _get(self, kind: str) -> list[dict]:
        if self.latitude is None or self.longitude is None:
            raise MetOfficeError("Set your location in setup to use the Met Office forecast.")
        key = (kind, round(self.latitude, 3), round(self.longitude, 3), hash(self.api_key))
        cached = _CACHE.get(key)
        if cached and time.time() - cached[0] < CACHE_FOR:
            return cached[1]
        series = _series(self._fetch(kind, self.latitude, self.longitude, self.api_key))
        _CACHE[key] = (time.time(), series)
        return series

    def current(self) -> dict[str, Any]:
        hourly = self._get("hourly")
        now = datetime.now(timezone.utc)
        upcoming = [h for h in hourly if _time(h) >= now.replace(minute=0, second=0, microsecond=0)] or hourly[-1:]
        first = upcoming[0]
        daily = {d["time"][:10]: d for d in self._get("daily")}
        tomorrow = daily.get(sorted(daily)[1]) if len(daily) > 1 else None
        next24 = upcoming[:24]
        return {"provider": NAME, "connected": True, "state": "connected", "updated_at": now.isoformat(),
                "temperature_c": first.get("screenTemperature"), "humidity_percent": first.get("screenRelativeHumidity"),
                "weather_code": None, "observed": False, "provenance": NAME,
                "hourly": {"time": [h["time"] for h in next24], "temperature_2m": [h.get("screenTemperature") for h in next24],
                           "relative_humidity_2m": [h.get("screenRelativeHumidity") for h in next24],
                           "precipitation_probability": [h.get("probOfPrecipitation") for h in next24],
                           "wind_speed_10m": [round(h["windSpeed10m"] * 3.6, 1) if h.get("windSpeed10m") is not None else None
                                              for h in next24]},
                "tomorrow_high_c": tomorrow.get("dayMaxScreenTemperature") if tomorrow else None,
                "tomorrow_low_c": tomorrow.get("nightMinScreenTemperature") if tomorrow else None}

    def daily_forecast(self) -> dict[str, Any]:
        days = []
        for item in self._get("daily"):
            high, low = item.get("dayMaxScreenTemperature"), item.get("nightMinScreenTemperature")
            days.append({"date": item["time"][:10], "mean_c": round((high + low) / 2, 1) if high is not None and low is not None else None,
                         "min_c": low, "max_c": high, "radiation_kwh_m2": None, "sunshine_hours": None, "cloud_cover_pct": None})
        return {"available": bool(days), "provider": NAME, "days": days}


def _time(item: dict) -> datetime:
    return datetime.fromisoformat(item["time"].replace("Z", "+00:00"))


# Saved key, per household -------------------------------------------------------

def _record(household_id: int) -> dict | None:
    with SessionLocal() as db:
        row = db.get(SettingRecord, f"{KEY}{household_id}")
        return json.loads(row.value) if row else None


def _write(household_id: int, record: dict | None) -> None:
    with SessionLocal() as db:
        row = db.get(SettingRecord, f"{KEY}{household_id}")
        if record is None:
            if row:
                db.delete(row)
        elif row:
            row.value = json.dumps(record)
        else:
            db.add(SettingRecord(key=f"{KEY}{household_id}", value=json.dumps(record)))
        db.commit()


def saved_key(household_id: int) -> str | None:
    record = _record(household_id)
    return decrypt(record["api_key"], get_settings().credentials_key_path) if record else None


def save_key(household_id: int, api_key: str, client: MetOffice) -> dict:
    """Check the key with one forecast for the household's location, then save it encrypted."""
    result = client.current()
    _write(household_id, {"api_key": encrypt(api_key, get_settings().credentials_key_path),
                          "saved_at": datetime.now(timezone.utc).isoformat()})
    return result


def remove_key(household_id: int) -> None:
    _write(household_id, None)


def status(household_id: int) -> dict:
    record = _record(household_id)
    if not record:
        return {"provider": NAME, "configured": False, "connected": False, "state": "not_configured",
                "message": "Add a Met Office DataHub API key to use it as a backup forecast."}
    return {"provider": NAME, "configured": True, "connected": True, "state": "connected", "saved_at": record.get("saved_at"),
            "message": "Saved. Used when Open-Meteo is unavailable."}
