"""Open-Meteo weather forecast adapter.

Open-Meteo's public forecast API is used without an API key. Household
coordinates are read only from private server configuration and are never
returned by this module or exposed to the browser.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import urlopen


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
