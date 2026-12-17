# Meross thermostats (unofficial)

Plugin id: `org.lifnaenergy.meross`. Runs on the server (including Laravel Cloud)
through the Meross cloud, so no home hardware is needed beyond what the Meross app
already uses.

## API status

Meross publishes no public developer API. This plugin uses the community
[meross_iot](https://pypi.org/project/meross-iot/) library (MIT), which signs in
like the Meross app and talks to the devices through Meross's cloud MQTT broker.
It is unofficial, not affiliated with or endorsed by Meross, and may break if
Meross changes its cloud.

## Supported devices

| Device | How it is reached |
| --- | --- |
| MTS200 / MTS200B Wi-Fi thermostat | Directly on the account |
| MTS960 thermostat | Directly on the account |
| MTS100 / MTS150 radiator valves | Through an MSH300 hub on the account |

Other Meross devices on the account (plugs, lights, sensors) are ignored.

## Set up

1. Add `org.lifnaenergy.meross` to `ENABLED_PLUGINS` and redeploy.
2. In the app, open Settings › Integrations › Meross thermostats, enter the email
   and password you use in the Meross app, and choose **Save and connect**. There
   is nothing else to choose: the plugin finds your region and your thermostats by
   itself. The login is encrypted with `CREDENTIALS_KEY` and never shown again.
   The first readings usually arrive within a minute.

If your Meross account uses two-step verification, sign-in needs a code that Lifna
cannot answer on its own; the connection screen says so. Turn it off in the Meross
app to connect.

The same can be done through the API: `PUT /api/v1/plugins/org.lifnaenergy.meross/credentials`
with `{"values": {"email": "…", "password": "…"}}`, then
`PUT /api/v1/plugins/org.lifnaenergy.meross` with `{"enabled": true}`.

## Polling and limits

| Job | Default | Minimum | What it reads |
| --- | --- | --- | --- |
| `live` | 5 min | 2 min | Every thermostat's state |

Meross publishes no rate limit. The plugin signs in once and keeps the session
(and its MQTT connection) between polls, lists devices over HTTP at most once an
hour, and otherwise asks each thermostat for its state over MQTT. If Meross says
too many sign-ins were issued for the account, the plugin pauses for an hour. One
unreachable valve is reported offline without hiding the others.

## Readings

| Metric | Unit | Notes |
| --- | --- | --- |
| `room_temp_c` | °C | Measured room temperature |
| `room_setpoint_c` | °C | The temperature the thermostat is aiming for now |
| `x-meross-mode` | text | `off`, `manual`, `comfort`, `economy`, `away`, `schedule`, `heat` or `cool`, depending on model |
| `x-meross-heating` | true/false | Whether it is calling for heat (MTS960: heating or cooling) |
| `x-meross-window_open` | true/false | Valves only: open-window detection |
| `x-meross-online` | true/false | Offline thermostats report only this |

Device ids are the Meross device uuid for thermostats, and `<hub uuid>:<valve id>`
for valves. Names, models, supported modes and temperature limits are stored in
the plugin's state under `devices` for display, and names go under `device_labels` so Settings shows each room by name.

## Controls

The plugin declares two controls and implements them, each followed by reading
the thermostat back. It reports `acknowledged` only when the new value is seen.

| Action | Value | Behaviour |
| --- | --- | --- |
| `thermostat.target_temp_c` | number, 5 to 35 °C | Rounded to half a degree. A thermostat following its schedule switches to manual so the change sticks; a valve in comfort, economy or away mode changes that preset's temperature. |
| `thermostat.mode` | text | One of the modes the model supports, or `off`. Choosing a mode turns a thermostat that is off back on. |

Nothing in lifnaEnergy issues these controls yet: connecting the plugin only reads.
They will be used once the command queue and safety gate (Simulate first, then
Auto with `ALLOW_LIVE_COMMANDS=true` and a per-device opt-in) are in place.
