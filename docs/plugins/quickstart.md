# Plugin quickstart

A lifnaEnergy plugin is an ordinary Python package. It subclasses
`lifna_energy.sdk.Plugin`, declares an `ExtensionManifest`, and registers the class
under the `lifna_energy.plugins` entry point. `examples/plugin-example` is a complete,
fictional plugin to copy.

## 1. Write the plugin

```python
from lifna_energy.sdk import (EXTENSION_API_VERSION, DeviceReading, ExtensionManifest,
                              JobResult, Plugin, PollJob, RateLimited)

class MyInverter(Plugin):
    manifest = ExtensionManifest(
        id="org.example.my-inverter", name="My inverter", api_version=EXTENSION_API_VERSION,
        version="0.1.0", trusted=False, capabilities=("readings",),
        secret_fields=("api_key",), required_permissions=("network:api.example.com",),
        configuration_schema={"properties": {"serial": {"type": "string"}}},
        jobs=(PollJob("live", default_seconds=300, minimum_seconds=120),),
    )

    async def run_job(self, job, context):
        ...  # call the vendor with context.secrets["api_key"] and context.config["serial"]
        return JobResult(readings=(DeviceReading("inverter", "solar_power_w", 1234.0, context.now(), "measured"),))
```

- One plugin object serves every household, so keep household data out of `self`.
  Everything for one household arrives in `context`: `config`, decrypted `secrets`
  for that household only, a scoped `state` store, a `logger` and `now()`.
- Use the shared metric names in `lifna_energy.sdk.STANDARD_METRICS`
  (`battery_soc_pct`, `heat_pump_electric_kwh`, …). Vendor-specific values use
  `x-<plugin>-<metric>`. Readings with other names, or without a timezone, are dropped.
- To show readable device names in Settings, store a mapping of device id to name
  under the `device_labels` state key, for example
  `context.state.put("device_labels", {"inv-1": "Garage inverter"})`.
- Raise `RateLimited(retry_after_seconds)` when the vendor refuses for quota reasons,
  and `PluginError("message")` for problems the household should see. Never put
  secrets in either message. Other exceptions are logged on the server only.
- The core scheduler decides when jobs run. It never runs a job more often than
  `minimum_seconds`, even when the household presses refresh, and backs off
  exponentially after failures. Choose a minimum that respects the vendor's limits.

## 2. Register the entry point

The entry point name must equal the manifest id:

```toml
[project.entry-points."lifna_energy.plugins"]
"org.example.my-inverter" = "my_inverter:MyInverter"
```

## 3. Install and enable

1. Install the package into the same environment as lifnaEnergy, for example
   `pip install ./my-inverter`, or add it to `pyproject.toml` on hosted deploys.
2. Add its id to `ENABLED_PLUGINS` (comma-separated; `*` loads every installed
   plugin). Installing a package alone never loads it.
3. Restart. `GET /api/v1/plugins` lists loaded plugins, plus any that failed to load
   and why.
4. Each household then saves credentials with `PUT /api/v1/plugins/{id}/credentials`
   and turns the plugin on with `PUT /api/v1/plugins/{id}` (`{"enabled": true, "config": {...}}`).

## 4. Test it

Write unit tests against fictional fixtures and call `run_job` with a
`PluginContext` you build in the test. `backend/tests/test_plugins.py` shows the
contract the core enforces. Do not claim a device is supported until it has been
verified on real hardware.

Older manifest-only extensions in `extensions/` (see `extensions/example-static`)
are still listed by `/api/v1/extensions`; their code is never run by the server.
