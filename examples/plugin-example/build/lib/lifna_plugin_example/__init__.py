"""A fictional meter: the smallest complete lifnaEnergy plugin.

Install it next to lifnaEnergy (`pip install ./examples/plugin-example`), add
`org.example.fictional-meter` to ENABLED_PLUGINS, restart, then enable it in
Settings or with `PUT /api/v1/plugins/org.example.fictional-meter`.
"""
import math

from lifna_energy.sdk import (
    EXTENSION_API_VERSION, DeviceReading, ExtensionManifest, JobResult, Plugin, PluginContext, PluginError, PollJob,
)


class FictionalMeter(Plugin):
    manifest = ExtensionManifest(
        id="org.example.fictional-meter",
        name="Fictional meter (example)",
        api_version=EXTENSION_API_VERSION,
        version="0.1.0",
        trusted=False,
        capabilities=("readings",),
        supported_devices=("Invented solar inverter",),
        execution_location="either",
        configuration_schema={"properties": {"peak_watts": {"type": "integer"}}},
        secret_fields=("api_key",),
        required_permissions=(),  # A real plugin lists hosts, for example "network:api.example.com".
        license="Apache-2.0",
        jobs=(PollJob("live", default_seconds=300, minimum_seconds=60),),
    )

    async def validate(self, context: PluginContext) -> list[str]:
        problems = await super().validate(context)
        if context.config.get("peak_watts", 4000) <= 0:
            problems.append("peak_watts must be positive.")
        return problems

    async def run_job(self, job: str, context: PluginContext) -> JobResult:
        if not context.secrets.get("api_key"):
            raise PluginError("Add an API key to start readings.")
        now = context.now()
        hour = now.hour + now.minute / 60
        daylight = max(0.0, math.sin((hour - 6) / 12 * math.pi))
        power = round(context.config.get("peak_watts", 4000) * daylight, 1)
        polls = context.state.get("polls", 0) + 1
        context.state.put("polls", polls)
        return JobResult(readings=(
            DeviceReading("fictional-inverter", "solar_power_w", power, now, "estimated"),
            DeviceReading("fictional-inverter", "x-example-polls", polls, now, "measured"),
        ))
