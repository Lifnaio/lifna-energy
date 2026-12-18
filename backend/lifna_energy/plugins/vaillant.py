"""Vaillant heat pumps through the myVAILLANT cloud (read-only).

Vaillant publishes no public API. This plugin uses the community myPyllant
library (MIT), which talks to the API behind the myVAILLANT app. It is
unofficial and not endorsed by Vaillant, and Vaillant enforces an undocumented
per-account quota, so the jobs poll slowly and back off for three hours when the
quota is hit. The plugin never writes to the heating system.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from lifna_energy.sdk import (
    EXTENSION_API_VERSION, DeviceReading, ExtensionManifest, JobResult, Plugin, PluginContext, PluginError, PollJob,
    RateLimited,
)

PLUGIN_ID = "org.lifnaenergy.vaillant"
QUOTA_BACKOFF_SECONDS = 3 * 3600
ENERGY_LOOKBACK = timedelta(days=2)
ENERGY_OVERLAP = timedelta(hours=6)
# Vaillant reports energy buckets in watt-hours.
ENERGY_METRICS = {
    "CONSUMED_ELECTRICAL_ENERGY": "heat_pump_electric_kwh",
    "HEAT_GENERATED": "heat_pump_heat_kwh",
    "EARNED_ENVIRONMENT_ENERGY": "x-vaillant-environment_kwh",
}
MODE_NAMES = {"heating": "heating", "domestic_hot_water": "hot water", "cooling": "cooling", "total": "total"}
BRANDS = ["vaillant", "sdbg", "glow-worm", "bulex", "demirdokum"]


def _api_factory(username: str, password: str, brand: str, country: str | None):
    from myPyllant.api import MyPyllantAPI  # Imported lazily: only needed when the plugin runs.
    return MyPyllantAPI(username, password, brand, country)


def _aware(value: datetime, tz) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=tz or timezone.utc)


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


class VaillantPlugin(Plugin):
    manifest = ExtensionManifest(
        id=PLUGIN_ID,
        name="Vaillant (myVAILLANT, unofficial)",
        api_version=EXTENSION_API_VERSION,
        version="0.1.0",
        trusted=True,
        capabilities=("readings",),
        supported_devices=("Vaillant aroTHERM heat pumps with a myVAILLANT internet gateway (VR920/VR921)",
                           "Saunier Duval, Glow-worm and Bulex systems on the same app platform"),
        execution_location="server",
        configuration_schema={"properties": {
            "brand": {"type": "string", "title": "Brand", "enum": BRANDS, "default": "vaillant",
                      "enumNames": ["Vaillant", "Saunier Duval", "Glow-worm", "Bulex", "DemirDöküm"]},
            "country": {"type": "string", "title": "Country (as chosen in the myVAILLANT app)",
                        "default": "unitedkingdom",
                        "description": "Lower case with no spaces, for example unitedkingdom, ireland or germany."},
        }, "secret_titles": {"username": "myVAILLANT email", "password": "myVAILLANT password"}},
        secret_fields=("username", "password"),
        required_permissions=("network:identity.vaillant-group.com", "network:api.vaillant-group.com"),
        license="Apache-2.0",
        documentation="docs/plugins/vaillant.md",
        jobs=(PollJob("live", default_seconds=900, minimum_seconds=600),
              PollJob("energy", default_seconds=7200, minimum_seconds=3600)),
    )

    def __init__(self, api_factory: Callable[..., Any] = _api_factory):
        self._api_factory = api_factory
        # Signed-in API clients, kept so each poll does not log in again (which
        # would spend quota). Keyed by household and a hash of its credentials.
        self._clients: dict[int, tuple[str, Any]] = {}

    async def validate(self, context: PluginContext) -> list[str]:
        problems = await super().validate(context)
        brand = context.config.get("brand", "vaillant")
        if brand not in BRANDS:
            problems.append("Choose a supported brand.")
        return problems

    async def _client(self, context: PluginContext):
        username, password = context.secrets.get("username"), context.secrets.get("password")
        if not username or not password:
            raise PluginError("Add your myVAILLANT email and password to start readings.")
        brand = context.config.get("brand", "vaillant")
        country = context.config.get("country", "unitedkingdom")
        fingerprint = hashlib.sha256(f"{username}\0{password}\0{brand}\0{country}".encode()).hexdigest()
        cached = self._clients.get(context.household_id)
        if cached and cached[0] == fingerprint:
            api = cached[1]
            expires = getattr(api, "oauth_session_expires", None)
            if expires and expires - context.now() < timedelta(minutes=2):
                try:
                    await api.refresh_token()
                except Exception:
                    await api.login()
            return api
        if cached:
            await self._close(cached[1])
        try:
            api = self._api_factory(username, password, brand, country)
        except ValueError as error:
            raise PluginError("Check the brand and country settings.") from error
        await api.login()
        self._clients[context.household_id] = (fingerprint, api)
        return api

    @staticmethod
    async def _close(api) -> None:
        session = getattr(api, "aiohttp_session", None)
        if session is not None and not session.closed:
            await session.close()

    async def _forget(self, household_id: int) -> None:
        cached = self._clients.pop(household_id, None)
        if cached:
            await self._close(cached[1])

    async def run_job(self, job: str, context: PluginContext) -> JobResult:
        try:
            api = await self._client(context)
            if job == "live":
                return await self._live(api, context)
            if job == "energy":
                return await self._energy(api, context)
            raise PluginError(f"Unknown job {job}")
        except (PluginError, RateLimited):
            raise
        except Exception as error:
            raise await self._translate(error, context) from None

    async def _translate(self, error: Exception, context: PluginContext) -> Exception:
        name = type(error).__name__
        status = getattr(error, "status", None)
        message = str(error).lower()
        if status == 429 or "quota" in message:
            return RateLimited(QUOTA_BACKOFF_SECONDS, "myVAILLANT quota exceeded; pausing for three hours.")
        if name in ("AuthenticationFailed", "LoginEndpointInvalid") or status == 401:
            await self._forget(context.household_id)
            return PluginError("myVAILLANT did not accept the email or password.")
        if name == "RealmInvalid":
            return PluginError("Check the brand and country settings.")
        if isinstance(error, (ConnectionError, OSError, TimeoutError)) or name.startswith(("ClientConnector", "ServerDisconnected", "ServerTimeout")):
            return PluginError("Could not reach myVAILLANT; it will try again automatically.")
        if status == 403:
            await self._forget(context.household_id)
            return PluginError("myVAILLANT refused access; it may be rate limiting this account.")
        return error

    async def _live(self, api, context: PluginContext) -> JobResult:
        now = context.now()
        readings: list[DeviceReading] = []
        devices: list[dict] = []

        def add(device_id: str, metric: str, value) -> None:
            number = _number(value)
            if number is not None:
                readings.append(DeviceReading(device_id, metric, number, now, "measured"))

        def add_text(device_id: str, metric: str, value) -> None:
            text = getattr(value, "value", value)
            if isinstance(text, str) and text:
                readings.append(DeviceReading(device_id, metric, text[:60], now, "measured"))

        # RTS adds on/off cycles and operating time per device (TLI controllers such as sensoCOMFORT);
        # myPyllant returns no statistics where the controller doesn't support it.
        async for system in api.get_systems(include_mpc=True, include_rts=True):
            sid = str(system.id)
            add(sid, "outdoor_temp_c", getattr(system, "outdoor_temperature", None))
            add(sid, "flow_temp_c", _flow_temperature(system))
            add(sid, "x-vaillant-water_pressure_bar", getattr(system, "water_pressure", None))
            devices.append({"id": sid, "kind": "heating_system", "name": getattr(system.home, "home_name", None) or "Heating system"})
            for circuit in getattr(system, "circuits", []) or []:
                circuit_id = f"{sid}:circuit:{getattr(circuit, 'index', 0)}"
                add(circuit_id, "x-vaillant-heating_curve", getattr(circuit, "heating_curve", None))
                add(circuit_id, "x-vaillant-min_flow_c", getattr(circuit, "heating_flow_temperature_minimum_setpoint", None))
                add(circuit_id, "x-vaillant-max_flow_c", getattr(circuit, "heating_flow_temperature_maximum_setpoint", None))
                add(circuit_id, "x-vaillant-target_flow_c", getattr(circuit, "heating_circuit_flow_setpoint", None))
                add(circuit_id, "x-vaillant-circuit_flow_c", getattr(circuit, "current_circuit_flow_temperature", None))
                add_text(circuit_id, "x-vaillant-circuit_state", getattr(circuit, "circuit_state", None))
                extra = getattr(circuit, "extra_fields", None) or {}
                add_text(circuit_id, "x-vaillant-room_influence", extra.get("room_temperature_control_mode")
                         or extra.get("roomTemperatureControlMode"))
            for zone in getattr(system, "zones", []):
                zone_id = f"{sid}:zone:{zone.index}"
                add(zone_id, "room_temp_c", zone.current_room_temperature)
                add(zone_id, "room_setpoint_c", zone.desired_room_temperature_setpoint)
                add(zone_id, "x-vaillant-quick_veto", 1.0 if getattr(zone, "quick_veto_end_date_time", None) else 0.0)
                devices.append({"id": zone_id, "kind": "heating_zone", "name": zone.general.name})
            for dhw in getattr(system, "domestic_hot_water", []):
                dhw_id = f"{sid}:dhw:{dhw.index}"
                add(dhw_id, "dhw_temp_c", dhw.current_dhw_temperature)
                add(dhw_id, "dhw_setpoint_c", dhw.tapping_setpoint)
                boosting = getattr(dhw, "is_cylinder_boosting", None)
                if isinstance(boosting, bool):
                    add(dhw_id, "x-vaillant-dhw_boost", 1.0 if boosting else 0.0)
                add_text(dhw_id, "x-vaillant-dhw_mode", getattr(dhw, "operation_mode_dhw", None))
                devices.append({"id": dhw_id, "kind": "hot_water", "name": "Hot water"})
            for device in getattr(system, "devices", []):
                power = getattr(device, "current_power", None)
                if _number(power) is not None:
                    add(device.device_uuid, "heat_pump_electric_power_w", power)
                # Cumulative counters; operation time is reported in minutes.
                add(device.device_uuid, "x-vaillant-compressor_starts", getattr(device, "on_off_cycles", None))
                add(device.device_uuid, "x-vaillant-compressor_minutes", getattr(device, "operation_time", None))
                devices.append({"id": device.device_uuid, "kind": device.type or "device", "name": device.name_display})
        if not devices:
            raise PluginError("No heating systems were found on this myVAILLANT account.")
        context.state.put("devices", devices)
        _merge_labels(context, {device["id"]: device["name"] for device in devices})
        return JobResult(readings=tuple(readings), message=f"{len(readings)} live values")

    async def _energy(self, api, context: PluginContext) -> JobResult:
        from myPyllant.enums import DeviceDataBucketResolution

        now = context.now()
        cursor = context.state.get("energy_cursor")
        start = now - ENERGY_LOOKBACK
        if cursor:
            start = max(start, datetime.fromisoformat(cursor) - ENERGY_OVERLAP)
        readings: list[DeviceReading] = []
        labels: dict[str, str] = {}
        async for system in api.get_systems():
            for device in getattr(system, "devices", []):
                if not getattr(device, "data", None):
                    continue
                tz = getattr(device, "timezone", None)
                name = getattr(device, "name_display", None) or "Heat generator"
                async for series in api.get_data_by_device(device, DeviceDataBucketResolution.HOUR, start, now):
                    # The bucket response names its type `energy_type`; the device listing uses `value_type`.
                    kind = getattr(series, "energy_type", None) or getattr(series, "value_type", None) or ""
                    metric = ENERGY_METRICS.get(kind)
                    if metric is None:
                        continue
                    mode = (series.operation_mode or "total").lower()
                    labels[f"{device.device_uuid}:{mode}"] = f"{name}, {MODE_NAMES.get(mode, mode.replace('_', ' '))}"
                    for bucket in series.data:
                        if bucket.value is None:
                            continue
                        readings.append(DeviceReading(
                            f"{device.device_uuid}:{mode}", metric, round(bucket.value / 1000, 4),
                            _aware(bucket.end_date, tz), "measured"))
        _merge_labels(context, labels)
        context.state.put("energy_cursor", now.isoformat())
        return JobResult(readings=tuple(readings), message=f"{len(readings)} hourly energy values")


def _flow_temperature(system):
    """System flow temperature, or the warmest heating circuit's when the system reports none.

    Many controllers (for example sensoCOMFORT without a system flow sensor) only
    report flow per heating circuit.
    """
    value = _number(getattr(system, "system_flow_temperature", None))
    if value is not None:
        return value
    circuits = [_number(getattr(c, "current_circuit_flow_temperature", None)) for c in getattr(system, "circuits", []) or []]
    circuits = [c for c in circuits if c is not None]
    return max(circuits) if circuits else None


def _merge_labels(context: PluginContext, labels: dict[str, str]) -> None:
    """Record display names for device ids under the SDK's ``device_labels`` state key."""
    if labels:
        context.state.put("device_labels", {**(context.state.get("device_labels") or {}), **labels})
