"""GivEnergy inverter, battery and solar read locally through GivTCP.

GivEnergy's cloud API needs a paid Premium plan and is capped at about 333
calls a day, so this plugin reads the inverter on the home network instead,
through GivTCP (https://github.com/GivEnergy/giv_tcp). It has two sources:

* ``homeassistant`` (default): the GivTCP sensors in Home Assistant, read through
  Home Assistant's REST API. Inside the lifnaEnergy Home Assistant add-on this
  needs no setup: the Supervisor provides the address and token.
* ``givtcp``: GivTCP's own REST service (``/getCache``), for self-hosted
  installs on the same network as GivTCP.

Both only read. GivTCP sign conventions are converted to lifnaEnergy's:
``grid_power_w`` is positive when importing and ``battery_power_w`` is positive
when discharging.

Because the plugin calls addresses on the local network, it refuses public
internet addresses and cloud metadata addresses, and it is meant for instances
that run in the home (the Home Assistant add-on or a self-hosted server). Do not
enable it on a shared cloud instance.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import os
import re
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from lifna_energy.sdk import (
    EXTENSION_API_VERSION, DeviceReading, ExtensionManifest, JobResult, Plugin, PluginContext, PluginError, PollJob,
)

PLUGIN_ID = "org.lifnaenergy.givenergy"
SUPERVISOR_URL = "http://supervisor/core"
TIMEOUT_SECONDS = 10

# Power in watts, GivTCP name -> (metric, sign). GivTCP reports grid power
# negative when importing; lifnaEnergy uses positive for import.
POWER = {
    "pv_power": ("solar_power_w", 1),
    "grid_power": ("grid_power_w", -1),
    "load_power": ("home_power_w", 1),
    "battery_power": ("battery_power_w", 1),
}
# Energy counters that reset each day, kept as plugin metrics so they are never
# mistaken for interval energy.
TODAY = {
    "pv_energy_today_kwh": "x-givenergy-solar_today_kwh",
    "import_energy_today_kwh": "x-givenergy-import_today_kwh",
    "export_energy_today_kwh": "x-givenergy-export_today_kwh",
    "load_energy_today_kwh": "x-givenergy-home_today_kwh",
    "battery_charge_energy_today_kwh": "x-givenergy-battery_charge_today_kwh",
    "battery_discharge_energy_today_kwh": "x-givenergy-battery_discharge_today_kwh",
}
# sensor.<prefix>_<serial>_<name>. GivTCP's prefix is configurable (HADEVICEPREFIX:
# GivTCP, GivTCP2, GivEnergy...), so any prefix starting "giv" is accepted.
# GivEnergy serials are ten characters, such as SA2114G047.
ENTITY = re.compile(r"^sensor\.giv[a-z0-9_]*?_([a-z]{2}[0-9][a-z0-9]{7})_(" + "|".join([*POWER, "soc", *TODAY]) + r")$")
SUPERVISOR_API = "http://supervisor"
GIVTCP_REST_PORT = 6345
HOSTNAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def check_local_url(url: str) -> str:
    """Accept only http(s) addresses on the home network; return the URL without a trailing slash.

    Allowed hosts: localhost, private IPv4/IPv6 ranges, ``*.local`` and single-label
    names (Home Assistant add-on hostnames such as ``a0d7b954-givtcp``, and ``supervisor``).
    Link-local addresses (including cloud metadata at 169.254.169.254) and public
    addresses are refused.
    """
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
        raise PluginError("Enter an address such as http://192.168.1.20:6345.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if host == "localhost" or host.endswith(".local") or HOSTNAME.match(host):
            return url.strip().rstrip("/")
        raise PluginError("Use the GivTCP device's local address (an IP such as 192.168.1.20 or a .local name).") from None
    if address.is_link_local or address.is_multicast or address.is_unspecified:
        raise PluginError("That address is not allowed.")
    if not (address.is_private or address.is_loopback):
        raise PluginError("Only addresses on your home network are allowed.")
    return url.strip().rstrip("/")


def _get_json(url: str, token: str | None = None) -> Any:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with urlopen(Request(url, headers=headers), timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 -- checked local URL
            return json.load(response)
    except HTTPError as error:
        if error.code in (401, 403):
            raise PluginError("Home Assistant refused access. Check the add-on has Home Assistant API access.") from None
        raise PluginError(f"GivTCP data request failed (HTTP {error.code}).") from None
    except (URLError, OSError, ValueError) as error:
        raise PluginError(f"Could not reach GivTCP data at {urlsplit(url).netloc}: {getattr(error, 'reason', error)}") from None


def readings_from_states(states: list[dict], now) -> tuple[list[DeviceReading], dict[str, str]]:
    """Map Home Assistant GivTCP sensor states to readings, one device per inverter serial."""
    readings: list[DeviceReading] = []
    labels: dict[str, str] = {}
    for state in states if isinstance(states, list) else []:
        match = ENTITY.match(str(state.get("entity_id", "")))
        value = _number(state.get("state"))
        if not match or value is None:
            continue
        serial, name = match.groups()
        unit = str((state.get("attributes") or {}).get("unit_of_measurement") or "")
        device = f"inverter:{serial}"
        labels[device] = f"GivEnergy inverter {serial.upper()}"
        if name in POWER:
            metric, sign = POWER[name]
            value = value * 1000 if unit == "kW" else value
            readings.append(DeviceReading(device, metric, round(value * sign, 1), now, "measured"))
        elif name == "soc":
            readings.append(DeviceReading(device, "battery_soc_pct", value, now, "measured"))
        else:
            value = value / 1000 if unit == "Wh" else value
            readings.append(DeviceReading(device, TODAY[name], round(value, 3), now, "measured"))
    return readings, labels


def _find_cache(data: Any, depth: int = 0) -> dict | None:
    """The part of a GivTCP cache that holds Power/Power (top level, or under an inverter serial)."""
    if not isinstance(data, dict) or depth > 3:
        return None
    if isinstance(data.get("Power"), dict) and isinstance(data["Power"].get("Power"), dict):
        return data
    for value in data.values():
        found = _find_cache(value, depth + 1)
        if found:
            return found
    return None


def readings_from_cache(data: Any, now) -> tuple[list[DeviceReading], dict[str, str]]:
    """Map a GivTCP ``/getCache`` response to readings."""
    cache = _find_cache(data)
    if cache is None:
        raise PluginError("GivTCP answered, but without inverter data yet. Check GivTCP is connected to the inverter.")
    power = cache["Power"]["Power"]
    today = ((cache.get("Energy") or {}).get("Today") or {})
    serial = str((cache.get("Invertor_Details") or {}).get("Invertor_Serial_Number") or "inverter").lower()
    device = f"inverter:{re.sub(r'[^a-z0-9]', '', serial) or 'inverter'}"
    readings: list[DeviceReading] = []
    for key, (metric, sign) in {"PV_Power": POWER["pv_power"], "Grid_Power": POWER["grid_power"],
                                "Load_Power": POWER["load_power"], "Battery_Power": POWER["battery_power"]}.items():
        value = _number(power.get(key))
        if value is not None:
            readings.append(DeviceReading(device, metric, round(value * sign, 1), now, "measured"))
    soc = _number(power.get("SOC"))
    if soc is not None:
        readings.append(DeviceReading(device, "battery_soc_pct", soc, now, "measured"))
    for key, metric in {"PV_Energy_Today_kWh": TODAY["pv_energy_today_kwh"],
                        "Import_Energy_Today_kWh": TODAY["import_energy_today_kwh"],
                        "Export_Energy_Today_kWh": TODAY["export_energy_today_kwh"],
                        "Load_Energy_Today_kWh": TODAY["load_energy_today_kwh"],
                        "Battery_Charge_Energy_Today_kWh": TODAY["battery_charge_energy_today_kwh"],
                        "Battery_Discharge_Energy_Today_kWh": TODAY["battery_discharge_energy_today_kwh"]}.items():
        value = _number(today.get(key))
        if value is not None:
            readings.append(DeviceReading(device, metric, round(value, 3), now, "measured"))
    return readings, {device: f"GivEnergy inverter {serial.upper()}"}


class GivEnergyPlugin(Plugin):
    manifest = ExtensionManifest(
        id=PLUGIN_ID,
        name="GivEnergy (local, via GivTCP)",
        api_version=EXTENSION_API_VERSION,
        version="0.1.0",
        trusted=True,
        capabilities=("readings",),
        supported_devices=("GivEnergy hybrid and AC inverters with batteries, read through GivTCP",),
        execution_location="local_agent",
        configuration_schema={"properties": {
            "source": {"type": "string", "title": "Where to read GivTCP", "enum": ["homeassistant", "givtcp"],
                       "default": "homeassistant",
                       "enumNames": ["Home Assistant GivTCP sensors", "GivTCP REST service"]},
            "givtcp_url": {"type": "string", "title": "GivTCP address",
                           "description": "For example http://192.168.1.20:6345 on your home network. Needed for the GivTCP REST source; with Home Assistant it is used when no GivTCP sensors are found."},
            "homeassistant_url": {"type": "string", "title": "Home Assistant address (outside the add-on only)",
                                  "description": "Leave empty inside the lifnaEnergy Home Assistant add-on."},
        }},
        secret_fields=(),
        required_permissions=("network:local",),
        license="Apache-2.0",
        documentation="docs/plugins/givenergy.md",
        jobs=(PollJob("live", default_seconds=300, minimum_seconds=60),),
    )

    def __init__(self, fetch: Callable[[str, str | None], Any] = _get_json, environ: dict | None = None):
        self._fetch = fetch
        self._environ = environ if environ is not None else os.environ

    def _homeassistant(self, context: PluginContext) -> tuple[str, str | None]:
        token = self._environ.get("SUPERVISOR_TOKEN") or self._environ.get("HASSIO_TOKEN")
        url = context.config.get("homeassistant_url") or (SUPERVISOR_URL if token else "")
        if not url:
            raise PluginError("Run lifnaEnergy as the Home Assistant add-on, or choose the GivTCP REST source.")
        if not token:
            raise PluginError("No Home Assistant token. Run lifnaEnergy as the Home Assistant add-on with Home Assistant API access.")
        return check_local_url(url), token

    def _givtcp_addons(self, token: str) -> list[str]:
        """REST addresses of GivTCP add-ons running in this Home Assistant (needs hassio_api)."""
        try:
            listed = self._fetch(f"{SUPERVISOR_API}/addons", token)
        except PluginError:
            return []
        addons = ((listed or {}).get("data") or {}).get("addons") or [] if isinstance(listed, dict) else []
        urls: list[str] = []
        for addon in addons:
            slug = str(addon.get("slug") or "")
            if "givtcp" not in f"{slug} {addon.get('name') or ''}".lower() or addon.get("state") not in (None, "started"):
                continue
            hosts = [slug.replace("_", "-")]
            try:
                info = (self._fetch(f"{SUPERVISOR_API}/addons/{slug}/info", token) or {}).get("data") or {}
                hosts = [str(info[key]) for key in ("hostname", "ip_address") if info.get(key)] or hosts
            except (PluginError, AttributeError):
                pass
            for host in hosts:
                try:
                    urls.append(check_local_url(f"http://{host}:{GIVTCP_REST_PORT}"))
                except PluginError:
                    continue
        return urls

    def _read_givtcp_rest(self, urls: list[str], context: PluginContext, now) -> tuple[list[DeviceReading], dict[str, str], list[str]]:
        """Try each GivTCP REST address in turn; remember the one that worked."""
        tried: list[str] = []
        for url in dict.fromkeys(urls):
            tried.append(urlsplit(url).netloc)
            try:
                readings, labels = readings_from_cache(self._fetch(f"{url}/getCache", None), now)
            except PluginError:
                continue
            context.state.put("givtcp_url_found", url)
            return readings, labels, tried
        return [], {}, tried

    async def validate(self, context: PluginContext) -> list[str]:
        try:
            if context.config.get("source", "homeassistant") == "givtcp":
                check_local_url(context.config.get("givtcp_url") or "")
            else:
                self._homeassistant(context)
        except PluginError as error:
            return [str(error)]
        return []

    async def run_job(self, job: str, context: PluginContext) -> JobResult:
        if job != "live":
            raise PluginError(f"Unknown job {job}")
        now = context.now()
        if context.config.get("source", "homeassistant") == "givtcp":
            url = check_local_url(context.config.get("givtcp_url") or "")
            data = await asyncio.to_thread(self._fetch, f"{url}/getCache", None)
            readings, labels = readings_from_cache(data, now)
        else:
            url, token = self._homeassistant(context)
            states = await asyncio.to_thread(self._fetch, f"{url}/api/states", token)
            readings, labels = readings_from_states(states, now)
            if not readings:
                # GivTCP often runs without publishing sensors to Home Assistant (no MQTT
                # broker or auto discovery off). Its own REST service still answers.
                candidates = [context.state.get("givtcp_url_found") or ""]
                if context.config.get("givtcp_url"):
                    candidates.append(check_local_url(context.config["givtcp_url"]))
                candidates += await asyncio.to_thread(self._givtcp_addons, token)
                readings, labels, tried = await asyncio.to_thread(
                    self._read_givtcp_rest, [c for c in candidates if c], context, now)
                if not readings:
                    where = f" GivTCP's REST service did not answer at {', '.join(tried)}." if tried else \
                        " No GivTCP add-on was found to read directly."
                    raise PluginError("No GivTCP sensors found in Home Assistant (entities named sensor.givtcp_…)." + where +
                                      " In GivTCP's settings turn on MQTT output and Home Assistant auto discovery,"
                                      " or enter GivTCP's address (for example http://192.168.1.20:6345).")
        if labels:
            context.state.put("device_labels", {**(context.state.get("device_labels") or {}), **labels})
        return JobResult(readings=tuple(readings), message=f"{len(readings)} values from GivTCP")
