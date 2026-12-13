"""Public SDK for lifnaEnergy plugins.

Plugins depend only on this package. Register a :class:`Plugin` subclass in your
package's ``pyproject.toml``::

    [project.entry-points."lifna_energy.plugins"]
    example = "lifna_example:ExamplePlugin"

See ``docs/plugins/quickstart.md``.
"""
from .contracts import (
    EXTENSION_API_VERSION, ControlRequest, ControlSpec, DeviceReading, EnergyEvent, ExtensionManifest, Forecast,
    HealthStatus, PollJob, TariffInterval,
)
from .metrics import STANDARD_METRICS, is_valid_metric
from .plugin import JobResult, Plugin, PluginContext, PluginError, PluginState, RateLimited

ENTRY_POINT_GROUP = "lifna_energy.plugins"
SDK_VERSION = "1.0.0"

__all__ = [
    "ENTRY_POINT_GROUP", "SDK_VERSION", "EXTENSION_API_VERSION", "ControlRequest", "ControlSpec", "DeviceReading",
    "EnergyEvent", "ExtensionManifest", "Forecast", "HealthStatus", "JobResult", "Plugin", "PluginContext",
    "PluginError", "PluginState", "PollJob", "RateLimited", "STANDARD_METRICS", "TariffInterval", "is_valid_metric",
]
