"""Small, read-only adapter for the official Octopus Energy REST API.

This adapter intentionally never invokes Octopus control endpoints.  It reads
the authenticated account only to discover electricity meters, then retrieves
recent half-hourly consumption.  Raw account details and identifiers stay on
the server and are not returned from the API.
"""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


class OctopusIntegration:
    name = "Octopus Energy"
    api_base = "https://api.octopus.energy/v1"

    def __init__(self, account_number: str | None, api_key: str | None):
        self.account_number = (account_number or "").strip()
        self.api_key = (api_key or "").strip()

    @property
    def configured(self) -> bool:
        return bool(self.account_number and self.api_key)

    def _request(self, path: str, query: dict[str, str] | None = None) -> dict[str, Any]:
        target = f"{self.api_base}{path}"
        if query:
            target = f"{target}?{urlencode(query)}"
        token = base64.b64encode(f"{self.api_key}:".encode()).decode()
        request = Request(target, headers={"Authorization": f"Basic {token}", "Accept": "application/json"})
        with urlopen(request, timeout=12) as response:  # noqa: S310 -- fixed HTTPS API base
            return json.load(response)

    def _public_request(self, path: str, query: dict[str, str] | None = None) -> dict[str, Any]:
        target = f"{self.api_base}{path}"
        if query:
            target = f"{target}?{urlencode(query)}"
        request = Request(target, headers={"Accept": "application/json"})
        with urlopen(request, timeout=12) as response:  # noqa: S310 -- fixed HTTPS API base
            return json.load(response)

    def _account(self) -> dict[str, Any]:
        return self._request(f"/accounts/{quote(self.account_number, safe='')}/")

    @staticmethod
    def _electricity_points(account: dict[str, Any]) -> list[dict[str, Any]]:
        """Octopus returns meter points under properties on account responses."""
        points = list(account.get("electricity_meter_points") or [])
        for property_record in account.get("properties") or []:
            points.extend(property_record.get("electricity_meter_points") or [])
        # An export MPAN is not household electricity import. Some responses
        # omit is_export, so recognise explicit export tariff codes as well.
        return [point for point in points if not point.get("is_export") and not any(
            "EXPORT" in agreement.get("tariff_code", "").upper()
            for agreement in point.get("agreements", [])
        )]

    @classmethod
    def _electricity_meters(cls, account: dict[str, Any]) -> list[tuple[str, str]]:
        meters: list[tuple[str, str]] = []
        for point in cls._electricity_points(account):
            mpan = point.get("mpan")
            for meter in point.get("meters", []):
                serial = meter.get("serial_number")
                if mpan and serial:
                    meters.append((str(mpan), str(serial)))
        return meters

    def status(self) -> dict[str, Any]:
        """Validate credentials without leaking personal or meter data."""
        if not self.configured:
            return {"provider": self.name, "connected": False, "state": "not_configured", "message": "Add OCTOPUS_ACCOUNT_NUMBER and OCTOPUS_API_KEY to private server configuration."}
        try:
            account = self._account()
            meters = self._electricity_meters(account)
            return {"provider": self.name, "connected": True, "state": "connected", "electricity_meter_count": len(meters), "message": "Read-only connection verified. lifnaEnergy cannot change Octopus, EV, battery, or heating settings."}
        except (OSError, ValueError, json.JSONDecodeError):
            return {"provider": self.name, "connected": False, "state": "unavailable", "message": "Octopus Energy could not be reached or did not accept the local credentials."}

    def recent_consumption(self, days: int = 3) -> dict[str, Any]:
        """Return a minimal aggregate, never raw account, MPAN, or serial data."""
        if not self.configured:
            return {"provider": self.name, "connected": False, "state": "not_configured", "message": "Configure the local read-only trial first."}
        bounded_days = min(max(days, 1), 7)
        try:
            meters = self._electricity_meters(self._account())
            if not meters:
                return {"provider": self.name, "connected": True, "state": "no_electricity_meter", "message": "The connected Octopus account has no readable electricity meter."}
            mpan, serial = meters[0]
            now = datetime.now(timezone.utc)
            payload = self._request(
                f"/electricity-meter-points/{quote(mpan, safe='')}/meters/{quote(serial, safe='')}/consumption/",
                {"period_from": (now - timedelta(days=bounded_days)).isoformat(), "period_to": now.isoformat(), "page_size": "25000", "order_by": "period"},
            )
            readings = payload.get("results") or []
            values = [item.get("consumption") for item in readings if isinstance(item.get("consumption"), (int, float))]
            return {"provider": self.name, "connected": True, "state": "connected" if values else "awaiting_intervals", "period_days": bounded_days, "interval_count": len(values), "total_kwh": round(sum(values), 3) if values else None, "message": "Recent import consumption from Octopus Energy." if values else "Connected. Octopus has not returned consumption intervals for the last 24 hours."}
        except (OSError, ValueError, json.JSONDecodeError):
            return {"provider": self.name, "connected": False, "state": "unavailable", "message": "Recent Octopus consumption could not be retrieved. No device settings were changed."}

    @staticmethod
    def _parse_time(value: str) -> datetime:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        # Account agreements can use a date-only value; interpret it as the
        # start/end of that UTC date rather than silently rejecting it as a
        # naive datetime during a comparison with API timestamps.
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed

    @staticmethod
    def _product_code(tariff_code: str) -> str | None:
        # Domestic tariff codes are normally E-1R-<product-code>-<GSP>.
        match = re.fullmatch(r"E-\d+R-(.+)-[A-Z]", tariff_code)
        return match.group(1) if match else None

    def _active_tariff(self, account: dict[str, Any], now: datetime) -> str | None:
        for point in self._electricity_points(account):
            for agreement in point.get("agreements", []):
                tariff = agreement.get("tariff_code")
                if not tariff:
                    continue
                try:
                    starts = self._parse_time(agreement["valid_from"]) if agreement.get("valid_from") else None
                    ends = self._parse_time(agreement["valid_to"]) if agreement.get("valid_to") else None
                    if (starts is None or starts <= now) and (ends is None or now < ends):
                        return str(tariff)
                except (TypeError, ValueError):
                    continue
        return None

    def today_costs(self, timezone_name: str = "Europe/London") -> dict[str, Any]:
        """Calculate a local estimate from official interval readings and tariff rates.

        This is intentionally an estimate, not an Octopus bill: it excludes
        export, rewards, adjustments and any readings that have not yet arrived.
        """
        if not self.configured:
            return {"provider": self.name, "connected": False, "state": "not_configured", "message": "Configure the local read-only trial first."}
        try:
            now = datetime.now(timezone.utc)
            account = self._account()
            meters = self._electricity_meters(account)
            tariff_code = self._active_tariff(account, now)
            product_code = self._product_code(tariff_code or "")
            if not meters or not tariff_code or not product_code:
                return {"provider": self.name, "connected": False, "state": "tariff_unavailable", "message": "The current Octopus electricity tariff could not be identified for a live cost estimate."}
            local_now = now.astimezone(ZoneInfo(timezone_name))
            local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
            start, end = local_start.astimezone(timezone.utc), now
            mpan, serial = meters[0]
            readings = self._request(f"/electricity-meter-points/{quote(mpan, safe='')}/meters/{quote(serial, safe='')}/consumption/", {"period_from": start.isoformat(), "period_to": end.isoformat(), "page_size": "25000", "order_by": "period"}).get("results") or []
            rate_path = f"/products/{quote(product_code, safe='')}/electricity-tariffs/{quote(tariff_code, safe='')}/standard-unit-rates/"
            rate_rows = self._public_request(rate_path, {"period_from": start.isoformat(), "period_to": end.isoformat(), "page_size": "25000"}).get("results") or []
            rates = [(self._parse_time(row["valid_from"]), self._parse_time(row["valid_to"]) if row.get("valid_to") else None, float(row["value_inc_vat"])) for row in rate_rows if row.get("valid_from") and isinstance(row.get("value_inc_vat"), (int, float))]
            interval_costs: list[float] = []
            for reading in readings:
                consumption, interval_start = reading.get("consumption"), reading.get("interval_start")
                if not isinstance(consumption, (int, float)) or not interval_start:
                    continue
                point = self._parse_time(interval_start)
                rate = next((value for begins, ends, value in rates if begins <= point and (ends is None or point < ends)), None)
                if rate is not None:
                    interval_costs.append(round(float(consumption) * rate / 100, 4))
            if not interval_costs:
                return {"provider": self.name, "connected": True, "state": "awaiting_intervals", "message": "Octopus is connected, but there are no priced half-hour intervals available for today yet."}
            standing_path = f"/products/{quote(product_code, safe='')}/electricity-tariffs/{quote(tariff_code, safe='')}/standing-charges/"
            standing_rows = self._public_request(standing_path, {"period_from": start.isoformat(), "period_to": end.isoformat(), "page_size": "100"}).get("results") or []
            standing_pence = next((float(row["value_inc_vat"]) for row in standing_rows if isinstance(row.get("value_inc_vat"), (int, float))), 0.0)
            imported = round(sum(interval_costs), 2)
            standing = round(standing_pence / 100, 2)
            return {"provider": self.name, "connected": True, "state": "connected", "estimate": True, "interval_count": len(interval_costs), "imported_gbp": imported, "standing_gbp": standing, "net_gbp": round(imported + standing, 2), "bars": [round(value * 100, 2) for value in interval_costs], "message": "Live Octopus estimate from available import intervals and current tariff rates. It is not a bill."}
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            return {"provider": self.name, "connected": False, "state": "unavailable", "message": "A live Octopus cost estimate could not be retrieved. No device settings were changed."}

    def tariff_summary(self) -> dict[str, Any]:
        """Read the currently active import tariff without requiring meter reads."""
        if not self.configured:
            return {"provider": self.name, "connected": False, "state": "not_configured", "message": "Connect Octopus Energy to view a tariff."}
        try:
            now = datetime.now(timezone.utc)
            tariff_code = self._active_tariff(self._account(), now)
            product_code = self._product_code(tariff_code or "")
            if not tariff_code or not product_code:
                return {"provider": self.name, "connected": False, "state": "tariff_unavailable", "message": "No active electricity tariff was available from this Octopus account."}
            rate_path = f"/products/{quote(product_code, safe='')}/electricity-tariffs/{quote(tariff_code, safe='')}/standard-unit-rates/"
            rate_rows = self._public_request(rate_path, {"period_from": now.isoformat(), "period_to": (now + timedelta(minutes=30)).isoformat(), "page_size": "100"}).get("results") or []
            if not rate_rows:
                return {"provider": self.name, "connected": True, "state": "rates_unavailable", "tariff_code": tariff_code, "message": f"Tariff {tariff_code} is identified, but Octopus has not published a current unit rate for it."}
            rate = next((float(row["value_inc_vat"]) for row in rate_rows if isinstance(row.get("value_inc_vat"), (int, float))), None)
            standing_path = f"/products/{quote(product_code, safe='')}/electricity-tariffs/{quote(tariff_code, safe='')}/standing-charges/"
            standing_rows = self._public_request(standing_path, {"period_from": now.isoformat(), "period_to": (now + timedelta(days=1)).isoformat(), "page_size": "100"}).get("results") or []
            standing = next((float(row["value_inc_vat"]) for row in standing_rows if isinstance(row.get("value_inc_vat"), (int, float))), None)
            if rate is None:
                return {"provider": self.name, "connected": True, "state": "rates_unavailable", "tariff_code": tariff_code, "message": f"Tariff {tariff_code} is identified, but Octopus did not return a usable current unit rate."}
            return {"provider": self.name, "connected": True, "state": "connected", "tariff_code": tariff_code, "unit_rate_pence": round(rate, 3), "standing_charge_pence": round(standing, 3) if standing is not None else None, "message": "Current import tariff from Octopus Energy."}
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            return {"provider": self.name, "connected": False, "state": "unavailable", "message": "The current Octopus tariff could not be retrieved."}
