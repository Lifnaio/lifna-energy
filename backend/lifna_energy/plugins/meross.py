"""Meross smart thermostats through the Meross cloud.

Meross publishes no public developer API. This plugin uses the community
meross_iot library (MIT), which signs in like the Meross app and talks to the
devices through Meross's cloud MQTT broker. It is unofficial, not endorsed by
Meross, and may break if Meross changes its cloud.

Supported thermostats:

* MTS200 / MTS200B Wi-Fi thermostats (``Appliance.Control.Thermostat.Mode``)
* MTS960 thermostats (``Appliance.Control.Thermostat.ModeB``)
* MTS100 / MTS150 radiator valves behind an MSH300 hub (``Appliance.Hub.Mts100``)

The plugin reads room temperature, target temperature, mode and whether the
device is calling for heat. It can also set a target temperature or mode, but
only through :meth:`MerossPlugin.control`, which the core calls for declared
controls only; polling never writes to a device.
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from lifna_energy.sdk import (
    EXTENSION_API_VERSION, ControlRequest, ControlSpec, DeviceReading, ExtensionManifest, JobResult, Plugin,
    PluginContext, PluginError, PollJob, RateLimited,
)

PLUGIN_ID = "org.lifnaenergy.meross"
# The library follows Meross's redirect to the account's own region on sign-in.
DEFAULT_API_URL = "https://iotx-eu.meross.com"
DISCOVERY_SECONDS = 3600
DEVICE_TIMEOUT_SECONDS = 10
TOKEN_BACKOFF_SECONDS = 3600
SETPOINT_MIN_C, SETPOINT_MAX_C = 5.0, 35.0

# Mode numbers differ by family; these are the names the plugin reports and accepts.
MTS200_MODES = {0: "comfort", 1: "cool", 2: "economy", 3: "schedule", 4: "manual"}
MTS100_MODES = {0: "manual", 1: "comfort", 2: "economy", 3: "schedule", 4: "away"}
MODEB_MODES = {1: "heat", 2: "cool"}
FAMILY_MODES = {"mts200": MTS200_MODES, "mts100": MTS100_MODES, "modeb": MODEB_MODES}
# Preset whose temperature an MTS100 valve uses in each mode.
MTS100_PRESETS = {0: "custom", 1: "comfort", 2: "economy", 4: "away"}


@dataclass(frozen=True)
class Thermostat:
    """A thermostat's state, independent of the Meross library's classes."""
    device_id: str
    name: str
    model: str
    family: str
    online: bool
    room_temp_c: float | None = None
    target_temp_c: float | None = None
    mode: str | None = None
    heating: bool | None = None
    window_open: bool | None = None
    min_c: float | None = None
    max_c: float | None = None

    @property
    def modes(self) -> list[str]:
        return ["off", *FAMILY_MODES[self.family].values()]


def _family(device) -> str | None:
    names = {cls.__name__ for cls in type(device).__mro__}
    if "Mts100v3Valve" in names:
        return "mts100"
    if "ThermostatModeBMixin" in names:
        return "modeb"
    if "ThermostatModeMixin" in names:
        return "mts200"
    return None


def _online(device) -> bool:
    status = getattr(device, "online_status", None)
    return getattr(status, "value", status) == 1


def _device_id(device) -> str:
    sub = getattr(device, "subdevice_id", None)
    return f"{device.uuid}:{sub}" if sub is not None else str(device.uuid)


def _celsius(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _enum_value(value) -> int | None:
    value = getattr(value, "value", value)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def snapshot(device) -> Thermostat | None:
    """Translate a meross_iot device into a :class:`Thermostat`, or None if it is not one."""
    family = _family(device)
    if family is None:
        return None
    base = {"device_id": _device_id(device), "name": getattr(device, "name", None) or "Thermostat",
            "model": str(getattr(device, "type", "") or "").upper(), "family": family, "online": _online(device)}
    if not base["online"]:
        return Thermostat(**base)
    if family == "mts100":
        try:
            mode = MTS100_MODES.get(_enum_value(device.mode))
        except ValueError:  # A mode this library version does not know.
            mode = None
        if not device.is_on():
            mode = "off"
        return Thermostat(**base, room_temp_c=_celsius(device.last_sampled_temperature),
                          target_temp_c=_celsius(device.target_temperature), mode=mode,
                          heating=bool(device.is_heating), window_open=bool(device.is_window_open),
                          min_c=_celsius(device.min_supported_temperature), max_c=_celsius(device.max_supported_temperature))
    state = device.get_thermostat_state(channel=0)
    if state is None:
        return Thermostat(**base)
    raw = getattr(state, "_state", {}) or {}
    modes = FAMILY_MODES[family]
    mode = modes.get(raw.get("working" if family == "modeb" else "mode"))
    if state.is_on is False:
        mode = "off"
    # MTS200 reports 1 in `state` while heating; modeB uses 1 for heating or cooling.
    heating = raw.get("state") == 1 if "state" in raw else None
    return Thermostat(**base, room_temp_c=state.current_temperature_celsius, target_temp_c=state.target_temperature_celsius,
                      mode=mode, heating=heating, min_c=state.min_temperature_celsius, max_c=state.max_temperature_celsius)


class MerossCloud:
    """A signed-in Meross cloud session: HTTP for login and device list, MQTT for device state."""

    def __init__(self, http_client, manager):
        self.http_client, self.manager = http_client, manager
        self._discovered_at = 0.0
        self._devices: dict[str, Any] = {}

    @classmethod
    async def connect(cls, email: str, password: str) -> "MerossCloud":
        # Imported lazily: only needed when the plugin runs.
        from meross_iot.http_api import MerossHttpClient
        from meross_iot.manager import MerossManager

        http_client = await MerossHttpClient.async_from_user_password(api_base_url=DEFAULT_API_URL, email=email,
                                                                     password=password)
        return cls(http_client, MerossManager(http_client=http_client))

    async def _discover(self, force: bool = False) -> None:
        if not force and self._devices and time.monotonic() - self._discovered_at < DISCOVERY_SECONDS:
            return
        await self.manager.async_device_discovery()
        self._devices = {_device_id(device): device for device in self.manager.find_devices() if _family(device)}
        self._discovered_at = time.monotonic()

    async def thermostats(self) -> list[Thermostat]:
        await self._discover()
        found = []
        for device in self._devices.values():
            if _online(device):
                try:
                    await device.async_update(timeout=DEVICE_TIMEOUT_SECONDS)
                except Exception:
                    # One unreachable valve must not hide the others; report it offline.
                    found.append(Thermostat(_device_id(device), getattr(device, "name", None) or "Thermostat",
                                            str(getattr(device, "type", "") or "").upper(), _family(device), False))
                    continue
            item = snapshot(device)
            if item is not None:
                found.append(item)
        return found

    async def _find(self, device_id: str):
        await self._discover()
        device = self._devices.get(device_id)
        if device is None:
            await self._discover(force=True)
            device = self._devices.get(device_id)
        if device is None:
            raise PluginError("That thermostat is no longer on the Meross account.")
        if not _online(device):
            raise PluginError("That thermostat is offline.")
        return device

    async def set_target(self, device_id: str, celsius: float) -> Thermostat:
        """Set a target temperature. Thermostats following a schedule switch to manual so it sticks."""
        device = await self._find(device_id)
        family = _family(device)
        timeout = DEVICE_TIMEOUT_SECONDS
        if family == "mts100":
            from meross_iot.model.enums import ThermostatV3Mode

            current = _enum_value(device.mode)
            preset = MTS100_PRESETS.get(current)
            if preset is None:  # Following its schedule: hold the new temperature in manual mode.
                await device.async_set_mode(ThermostatV3Mode(0), timeout=timeout)
                preset = "custom"
            await device.async_set_preset_temperature(preset, celsius, timeout=timeout)
        elif family == "mts200":
            from meross_iot.model.enums import ThermostatMode

            await device.async_set_thermostat_config(channel=0, mode=ThermostatMode(4),
                                                     manual_temperature_celsius=celsius, timeout=timeout)
        else:
            await device.async_set_thermostat_config(channel=0, target_temperature_celsius=celsius, timeout=timeout)
        return await self._read_back(device)

    async def set_mode(self, device_id: str, mode: str) -> Thermostat:
        device = await self._find(device_id)
        family = _family(device)
        timeout = DEVICE_TIMEOUT_SECONDS
        numbers = {name: number for number, name in FAMILY_MODES[family].items()}
        if mode != "off" and mode not in numbers:
            raise PluginError(f"This thermostat does not support the {mode} mode.")
        if family == "mts100":
            from meross_iot.model.enums import ThermostatV3Mode

            if mode == "off":
                await device.async_turn_off(timeout=timeout)
            else:
                if not device.is_on():
                    await device.async_turn_on(timeout=timeout)
                await device.async_set_mode(ThermostatV3Mode(numbers[mode]), timeout=timeout)
        elif family == "mts200":
            from meross_iot.model.enums import ThermostatMode

            if mode == "off":
                await device.async_set_thermostat_config(channel=0, on_not_off=False, timeout=timeout)
            else:
                await device.async_set_thermostat_config(channel=0, mode=ThermostatMode(numbers[mode]), on_not_off=True,
                                                         timeout=timeout)
        else:
            from meross_iot.model.enums import ThermostatWorkingMode

            if mode == "off":
                await device.async_set_thermostat_config(channel=0, on_not_off=False, timeout=timeout)
            else:
                await device.async_set_thermostat_config(channel=0, mode=ThermostatWorkingMode(numbers[mode]),
                                                         on_not_off=True, timeout=timeout)
        return await self._read_back(device)

    @staticmethod
    async def _read_back(device) -> Thermostat:
        await device.async_update(timeout=DEVICE_TIMEOUT_SECONDS)
        result = snapshot(device)
        if result is None:
            raise PluginError("Could not read the thermostat back after the change.")
        return result

    async def close(self) -> None:
        try:
            self.manager.close()
        finally:
            try:
                await self.http_client.async_logout()
            except Exception:
                pass  # The token expires on its own; logging out only frees it sooner.


async def _connect(email: str, password: str):
    return await MerossCloud.connect(email, password)


class MerossPlugin(Plugin):
    manifest = ExtensionManifest(
        id=PLUGIN_ID,
        name="Meross thermostats (unofficial)",
        api_version=EXTENSION_API_VERSION,
        version="0.1.0",
        trusted=True,
        capabilities=("readings", "controls"),
        supported_devices=("Meross MTS200 and MTS200B Wi-Fi thermostats", "Meross MTS960 thermostats",
                           "Meross MTS100 and MTS150 radiator valves with an MSH300 hub"),
        execution_location="server",
        configuration_schema={"properties": {},
                              "secret_titles": {"email": "Meross account email", "password": "Meross password"}},
        secret_fields=("email", "password"),
        required_permissions=("network:iotx-eu.meross.com", "network:iotx-us.meross.com",
                              "network:iotx-ap.meross.com", "network:mqtt-*.meross.com"),
        license="Apache-2.0",
        documentation="docs/plugins/meross.md",
        jobs=(PollJob("live", default_seconds=300, minimum_seconds=120),),
        controls=(
            ControlSpec("thermostat.target_temp_c", "number",
                        "Set the target room temperature. A thermostat following its schedule switches to manual.",
                        minimum=SETPOINT_MIN_C, maximum=SETPOINT_MAX_C),
            ControlSpec("thermostat.mode", "string",
                        "Change the mode: off, manual, comfort, economy, away, schedule, heat or cool, as the model supports."),
        ),
    )

    def __init__(self, connect: Callable[[str, str], Any] = _connect):
        self._connect = connect
        # Signed-in sessions kept between polls so the plugin does not sign in every
        # few minutes. Keyed by household, with a hash of the login to spot changes.
        self._sessions: dict[int, tuple[str, Any]] = {}

    async def _cloud(self, context: PluginContext):
        email, password = context.secrets.get("email"), context.secrets.get("password")
        if not email or not password:
            raise PluginError("Add your Meross email and password to start readings.")
        fingerprint = hashlib.sha256(f"{email}\0{password}".encode()).hexdigest()
        cached = self._sessions.get(context.household_id)
        if cached and cached[0] == fingerprint:
            return cached[1]
        await self._forget(context.household_id)
        cloud = await self._connect(email, password)
        self._sessions[context.household_id] = (fingerprint, cloud)
        return cloud

    async def _forget(self, household_id: int) -> None:
        cached = self._sessions.pop(household_id, None)
        if cached:
            try:
                await cached[1].close()
            except Exception:
                pass

    async def _translate(self, error: Exception, context: PluginContext) -> Exception:
        names = {cls.__name__ for cls in type(error).__mro__}
        if "MissingMFA" in names or "WrongMFA" in names:
            await self._forget(context.household_id)
            return PluginError("This Meross account asks for a verification code at sign-in, which Lifna cannot answer "
                               "on its own. Turn off two-step verification in the Meross app, then connect again.")
        if "BadLoginException" in names:
            await self._forget(context.household_id)
            return PluginError("Meross did not accept the email or password.")
        if "TooManyTokensException" in names:
            await self._forget(context.household_id)
            return RateLimited(TOKEN_BACKOFF_SECONDS, "Meross has issued too many sign-ins for this account; pausing for an hour.")
        if names & {"TokenExpiredException", "UnauthorizedException"}:
            await self._forget(context.household_id)
            return PluginError("The Meross session expired; it will sign in again automatically.")
        if names & {"CommandTimeoutError", "UnconnectedError", "MqttError"}:
            return PluginError("Meross did not answer in time; it will try again automatically.")
        if isinstance(error, (ConnectionError, OSError, TimeoutError)) or any(
                name.startswith(("ClientConnector", "ServerDisconnected", "ServerTimeout")) for name in names):
            await self._forget(context.household_id)
            return PluginError("Could not reach the Meross cloud; it will try again automatically.")
        return error

    async def run_job(self, job: str, context: PluginContext) -> JobResult:
        if job != "live":
            raise PluginError(f"Unknown job {job}")
        try:
            thermostats = await (await self._cloud(context)).thermostats()
        except (PluginError, RateLimited):
            raise
        except Exception as error:
            raise await self._translate(error, context) from None
        if not thermostats:
            raise PluginError("No Meross thermostats were found on this account.")
        now = context.now()
        readings: list[DeviceReading] = []

        def add(device_id: str, metric: str, value) -> None:
            if value is not None:
                readings.append(DeviceReading(device_id, metric, value, now, "measured"))

        for item in thermostats:
            add(item.device_id, "x-meross-online", item.online)
            if not item.online:
                continue
            add(item.device_id, "room_temp_c", item.room_temp_c)
            add(item.device_id, "room_setpoint_c", item.target_temp_c)
            add(item.device_id, "x-meross-mode", item.mode)
            add(item.device_id, "x-meross-heating", item.heating)
            add(item.device_id, "x-meross-window_open", item.window_open)
        context.state.put("device_labels", {**(context.state.get("device_labels") or {}),
                                            **{item.device_id: item.name for item in thermostats}})
        context.state.put("devices", [
            {"id": item.device_id, "kind": "thermostat", "name": item.name, "model": item.model, "online": item.online,
             "modes": item.modes, "min_c": item.min_c, "max_c": item.max_c} for item in thermostats])
        online = sum(item.online for item in thermostats)
        return JobResult(readings=tuple(readings), message=f"{online} of {len(thermostats)} thermostats online")

    async def control(self, request: ControlRequest, context: PluginContext) -> str:
        """Set a target temperature or mode, then read it back. Returns "acknowledged" only when it matches."""
        if request.expires_at <= context.now():
            return "expired"
        spec = next((control for control in self.manifest.controls if control.action == request.action), None)
        if spec is None:
            return "unsupported"
        try:
            cloud = await self._cloud(context)
            if request.action == "thermostat.target_temp_c":
                value = request.value
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise PluginError("The target temperature must be a number.")
                if not spec.minimum <= value <= spec.maximum:
                    raise PluginError(f"Choose a temperature between {spec.minimum:g} and {spec.maximum:g} °C.")
                target = round(float(value) * 2) / 2  # Meross thermostats work in half degrees.
                result = await cloud.set_target(request.device_id, target)
                return "acknowledged" if result.target_temp_c == target else "not_confirmed"
            mode = str(request.value).strip().lower()
            result = await cloud.set_mode(request.device_id, mode)
            return "acknowledged" if result.mode == mode else "not_confirmed"
        except (PluginError, RateLimited):
            raise
        except Exception as error:
            raise await self._translate(error, context) from None
