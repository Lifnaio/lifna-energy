# GivEnergy (local, via GivTCP)

Plugin id: `org.lifnaenergy.givenergy`. Read-only. Runs in the home: inside the
[lifnaEnergy Home Assistant add-on](../home-assistant.md), or on a self-hosted
server on the same network as GivTCP.

## Why local

Since 1 December 2026 GivEnergy's cloud API needs a Premium plan and allows about
333 calls a day. [GivTCP](https://github.com/GivEnergy/giv_tcp) reads the inverter
over the home network for free and without limits, so this plugin reads GivTCP.

## Sources

| Source | Use when | Setup |
| --- | --- | --- |
| Home Assistant GivTCP sensors (default) | lifnaEnergy runs as the Home Assistant add-on and GivTCP publishes to Home Assistant | None: the add-on gets Home Assistant's address and token from the Supervisor |
| GivTCP REST service | Self-hosted lifnaEnergy on the same network as GivTCP | GivTCP address, for example `http://192.168.1.20:6345` (reads `/getCache`) |

With the Home Assistant source the plugin reads entities named
`sensor.<prefix>_<serial>_…` (any GivTCP device prefix starting with `giv`, such
as `givtcp` or `givtcp2`) through Home Assistant's REST API. The add-on asks for
Home Assistant API access for this (`homeassistant_api: true`).

If Home Assistant has no GivTCP sensors (GivTCP's MQTT output or Home Assistant
auto discovery is off, or no MQTT broker is set up), the plugin reads GivTCP's own
REST service instead: the GivTCP address if one is entered, otherwise any running
GivTCP add-on it finds through the Supervisor, on port 6345. Finding the add-on
uses the Supervisor's read-only add-on list (`hassio_api: true`).

## Readings

Every 5 minutes by default (minimum 1 minute), one device per inverter:

| Metric | Meaning |
| --- | --- |
| `solar_power_w` | Solar generation |
| `grid_power_w` | Grid power, positive when importing, negative when exporting (GivTCP's sign is flipped) |
| `home_power_w` | House load |
| `battery_power_w` | Battery power, positive when discharging, negative when charging |
| `battery_soc_pct` | Battery state of charge |
| `x-givenergy-*_today_kwh` | GivTCP's daily counters (solar, import, export, home, battery charge and discharge), reset each day |

## Safety

The plugin only reads. It accepts only home-network addresses (private IP ranges,
`localhost`, `.local` names and single-label names such as Home Assistant add-on
hostnames) and refuses public and link-local addresses, including cloud metadata
addresses. Because it is meant to call the local network, do not add it to
`ENABLED_PLUGINS` on a shared cloud instance.

Battery control (charge and discharge slots, reserve) will come later through
GivTCP's control endpoints, behind lifnaEnergy's command queue and safety gate.
