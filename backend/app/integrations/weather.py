"""Open-Meteo weather forecast adapter.

Open-Meteo's public forecast API is used without an API key. Household
coordinates are read only from private server configuration and are never
returned by this module or exposed to the browser.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

_DAILY_CACHE: dict[tuple, dict[str, Any]] = {}
# Last good daily forecast per location: (fetched at, result). Served for up to a
# day when Open-Meteo is briefly unreachable or rate limits a shared server.
_LAST_GOOD: dict[tuple, tuple[float, dict[str, Any]]] = {}
LAST_GOOD_FOR = 24 * 3600
HEADERS = {"User-Agent": "lifnaEnergy (+https://github.com/Lifnaio/lifna-energy)", "Accept": "application/json"}


def _reason(error: Exception) -> str:
    """Short, location-free reason for the page, e.g. 'HTTP 429' or 'timed out'."""
    text = str(getattr(error, "reason", None) or error) or type(error).__name__
    return re.sub(r"https?://\S+", "", text).strip()[:120] or type(error).__name__


def _get_json(url: str, timeout: float = 15, attempts: int = 2) -> dict[str, Any]:
    """GET JSON with a named client and one retry; raises OSError/ValueError with the reason."""
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            with urlopen(Request(url, headers=HEADERS), timeout=timeout) as response:  # noqa: S310 -- fixed HTTPS endpoints
                return json.load(response)
        except HTTPError as error:
            reason = ""
            try:
                reason = str(json.load(error).get("reason") or "")[:200]
            except (OSError, ValueError, AttributeError):
                pass
            last = OSError(f"HTTP {error.code}{': ' + reason if reason else ''}")
            if error.code < 500 and error.code != 429:
                break
        except (OSError, ValueError) as error:
            last = error
        if attempt + 1 < attempts:
            time.sleep(1)
    raise last or OSError("request failed")


class WeatherIntegration:
    name = "Open-Meteo"
    endpoint = "https://api.open-meteo.com/v1/forecast"

    def __init__(self, latitude: float | None, longitude: float | None, timezone_name: str):
        self.latitude = latitude
        self.longitude = longitude
        self.timezone_name = timezone_name

    @property
    def configured(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    def current(self) -> dict[str, Any]:
        if not self.configured:
            return {"provider": self.name, "connected": False, "state": "not_configured", "message": "Add WEATHER_LATITUDE and WEATHER_LONGITUDE to private server configuration."}
        if not -90 <= self.latitude <= 90 or not -180 <= self.longitude <= 180:
            return {"provider": self.name, "connected": False, "state": "invalid_configuration", "message": "Weather coordinates are outside valid bounds."}
        query = urlencode({"latitude": self.latitude, "longitude": self.longitude, "current": "temperature_2m,relative_humidity_2m,weather_code", "hourly": "temperature_2m,relative_humidity_2m,cloud_cover,precipitation_probability,precipitation,wind_speed_10m,shortwave_radiation", "daily": "temperature_2m_max,temperature_2m_min", "forecast_days": 2, "timezone": self.timezone_name})
        try:
            with urlopen(f"{self.endpoint}?{query}", timeout=8) as response:  # noqa: S310 -- fixed HTTPS endpoint
                payload = json.load(response)
            current = payload.get("current", {})
            daily = payload.get("daily", {})
            hourly = payload.get("hourly", {})
            return {"provider": self.name, "connected": True, "state": "connected", "updated_at": datetime.now(timezone.utc).isoformat(), "temperature_c": current.get("temperature_2m"), "humidity_percent": current.get("relative_humidity_2m"), "weather_code": current.get("weather_code"), "observed": False, "provenance": self.name, "hourly": {key: hourly.get(key, [])[:24] for key in ("time", "temperature_2m", "relative_humidity_2m", "cloud_cover", "precipitation_probability", "precipitation", "wind_speed_10m", "shortwave_radiation")}, "tomorrow_high_c": (daily.get("temperature_2m_max") or [None, None])[1], "tomorrow_low_c": (daily.get("temperature_2m_min") or [None, None])[1]}
        except (OSError, ValueError, json.JSONDecodeError):
            return {"provider": self.name, "connected": False, "state": "unavailable", "message": "Weather forecast could not be reached. Existing plans remain observation-only."}

    def daily_forecast(self, past_days: int = 60, forecast_days: int = 7) -> dict[str, Any]:
        """Daily temperature, solar radiation and sunshine for recent days and the coming week.

        Open-Meteo serves recent history (`past_days`, up to 92) and the forecast
        from the same endpoint, so one request covers model fitting and prediction.
        Results are cached for an hour per location.
        """
        if not self.configured:
            return {"available": False, "message": "Set your location in setup to use the weather forecast."}
        key = (round(self.latitude, 3), round(self.longitude, 3), past_days, forecast_days, datetime.now(timezone.utc).strftime("%Y%m%d%H"))
        if key in _DAILY_CACHE:
            return _DAILY_CACHE[key]
        query = urlencode({"latitude": self.latitude, "longitude": self.longitude, "daily": "temperature_2m_mean,temperature_2m_min,temperature_2m_max,shortwave_radiation_sum,sunshine_duration,cloud_cover_mean", "past_days": max(0, min(92, past_days)), "forecast_days": max(1, min(16, forecast_days)), "timezone": self.timezone_name})
        place = key[:4]
        try:
            daily = _get_json(f"{self.endpoint}?{query}").get("daily", {})
        except (OSError, ValueError) as error:
            logger.warning("Open-Meteo daily forecast failed: %s", error)
            saved = _LAST_GOOD.get(place)
            if saved and time.time() - saved[0] < LAST_GOOD_FOR:
                return {**saved[1], "stale": True}
            return {"available": False, "message": f"The weather forecast could not be reached ({_reason(error)}). Try again shortly."}
        times = daily.get("time", [])
        column = lambda name: (daily.get(name) or [None] * len(times)) + [None] * max(0, len(times) - len(daily.get(name) or []))
        days = [{"date": day, "mean_c": mean, "min_c": low, "max_c": high,
                 # MJ/m² per day to kWh/m² per day.
                 "radiation_kwh_m2": round(radiation / 3.6, 3) if radiation is not None else None,
                 "sunshine_hours": round(sunshine / 3600, 1) if sunshine is not None else None, "cloud_cover_pct": cloud}
                for day, mean, low, high, radiation, sunshine, cloud in zip(times, column("temperature_2m_mean"), column("temperature_2m_min"), column("temperature_2m_max"), column("shortwave_radiation_sum"), column("sunshine_duration"), column("cloud_cover_mean"))]
        result = {"available": bool(days), "provider": self.name, "days": days}
        if len(_DAILY_CACHE) > 64:
            _DAILY_CACHE.clear()
        _DAILY_CACHE[key] = result
        if days:
            _LAST_GOOD[place] = (time.time(), result)
        return result

    def resolve_location(self, query_text: str) -> list[dict[str, Any]]:
        if not query_text or len(query_text) > 120:
            return []
        # Open-Meteo's place search is not a reliable UK postcode resolver. Use
        # the public postcode lookup only for an input that looks like a UK code,
        # then continue to use the selected coordinates with the weather source.
        normalized_postcode = query_text.strip().upper()
        if re.fullmatch(r"[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}", normalized_postcode):
            try:
                with urlopen(f"https://api.postcodes.io/postcodes/{quote(normalized_postcode)}", timeout=8) as response:  # noqa: S310
                    result = json.load(response).get("result") or {}
                if result:
                    return [{"name": result.get("postcode"), "admin1": result.get("region") or result.get("admin_district"), "country": "United Kingdom", "timezone": "Europe/London", "latitude": result.get("latitude"), "longitude": result.get("longitude"), "provider": "Postcodes.io"}]
            except (OSError, ValueError, json.JSONDecodeError):
                return []
        query = urlencode({"name": query_text, "count": 5, "language": "en", "format": "json"})
        try:
            with urlopen(f"https://geocoding-api.open-meteo.com/v1/search?{query}", timeout=8) as response:  # noqa: S310
                payload = json.load(response)
            return [{"name": item.get("name"), "admin1": item.get("admin1"), "country": item.get("country"), "timezone": item.get("timezone"), "latitude": item.get("latitude"), "longitude": item.get("longitude"), "provider": self.name} for item in payload.get("results", [])]
        except (OSError, ValueError, json.JSONDecodeError):
            return []
