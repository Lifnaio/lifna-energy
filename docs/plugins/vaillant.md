# Vaillant (myVAILLANT, unofficial)

Plugin id: `org.lifnaenergy.vaillant`. Read-only. Runs on the server (including
Laravel Cloud); no home hardware is needed beyond the heat pump's own internet
gateway (VR920/VR921) that the myVAILLANT app already uses.

## API status

Vaillant publishes no public API. This plugin uses the community
[myPyllant](https://pypi.org/project/myPyllant/) library (MIT), which talks to the
API behind the myVAILLANT app. It is unofficial, not affiliated with or endorsed by
Vaillant, and may break if Vaillant changes its app API. It also works for
Saunier Duval, Glow-worm and Bulex systems on the same platform.

## Limits

Vaillant enforces an undocumented per-account quota. When it is exceeded, the API
answers "Quota Exceeded" and the plugin pauses that job for three hours. To stay
well inside it, the plugin signs in once and reuses its session, and polls slowly:

| Job | Default | Minimum | What it reads |
| --- | --- | --- | --- |
| `live` | 15 min | 10 min | Outdoor, flow and room temperatures, room setpoints, hot water temperature and target, water pressure, current heat pump power where the system reports it |
| `energy` | 2 hours | 1 hour | Hourly electricity used and heat generated, per device and per mode (heating, hot water, cooling), for the last 2 days on first run, then since the last run |

The myVAILLANT app keeps working alongside it, but both count against the same
account quota.

## Readings

| Metric | Device id | Unit |
| --- | --- | --- |
| `outdoor_temp_c`, `flow_temp_c`, `x-vaillant-water_pressure_bar` | system id | °C, bar |
| `room_temp_c`, `room_setpoint_c` | `<system>:zone:<n>` | °C |
| `dhw_temp_c`, `dhw_setpoint_c` | `<system>:dhw:<n>` | °C |
| `heat_pump_electric_power_w` | device uuid | W |
| `heat_pump_electric_kwh`, `heat_pump_heat_kwh`, `x-vaillant-environment_kwh` | `<device uuid>:<mode>` | kWh per hour |

Vaillant reports energy in watt-hours; the plugin converts to kWh. Vaillant's
energy figures are its own estimates, not a separate meter, and can lag by a few
hours. Device names (zone names, product names) are stored in the plugin's state
for display.

## Set up

1. Add `org.lifnaenergy.vaillant` to `ENABLED_PLUGINS` and redeploy.
2. In the app, open Settings › Integrations › Vaillant, enter the myVAILLANT email
   and password, check the brand and country, and choose **Save and connect**.
   The login is encrypted with `CREDENTIALS_KEY` and never shown again. The first
   readings usually arrive within a minute.

The same can be done through the API: `PUT /api/v1/plugins/org.lifnaenergy.vaillant/credentials`
with `{"values": {"username": "…", "password": "…"}}`, then
`PUT /api/v1/plugins/org.lifnaenergy.vaillant` with
`{"enabled": true, "config": {"brand": "vaillant", "country": "unitedkingdom"}}`.

Controls (quick veto, hot water boost) are not implemented; they come in a later
phase behind the safety gate.
