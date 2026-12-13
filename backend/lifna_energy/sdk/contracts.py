"""Stable v1 contracts shared by plugins, local and hosted deployments.

These types intentionally describe capabilities rather than vendor products.  An
extension must advertise every write capability; a reading never implies control.
Minor SDK releases only add optional fields with defaults; a breaking change gets a
new ``api_version``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

EXTENSION_API_VERSION = "lifna.energy/extensions/v1"
Capability = Literal["readings", "controls", "tariffs", "events", "forecasts"]
ExecutionLocation = Literal["local_agent", "server", "either"]
ControlValueType = Literal["number", "boolean", "string"]


@dataclass(frozen=True)
class PollJob:
    """A periodic job the core scheduler runs for each household using the plugin.

    The household may lengthen ``default_seconds``; the scheduler never runs a job
    more often than ``minimum_seconds``, which protects vendor quotas.
    """
    name: str
    default_seconds: int
    minimum_seconds: int

    def __post_init__(self):
        if not self.name or not self.name.replace("_", "").replace("-", "").isalnum():
            raise ValueError("Job name must be a short identifier")
        if self.minimum_seconds < 30 or self.default_seconds < self.minimum_seconds:
            raise ValueError("Job intervals must be at least 30 seconds and default >= minimum")


@dataclass(frozen=True)
class ControlSpec:
    """A write the plugin can perform. Undeclared controls are never issued."""
    action: str
    value_type: ControlValueType
    description: str = ""
    minimum: float | None = None
    maximum: float | None = None
    requires_confirmation: bool = True


@dataclass(frozen=True)
class ExtensionManifest:
    id: str
    name: str
    api_version: str
    version: str
    trusted: bool
    capabilities: tuple[Capability, ...]
    compatible_api_versions: tuple[str, ...] = (EXTENSION_API_VERSION,)
    execution_location: ExecutionLocation = "either"
    supported_devices: tuple[str, ...] = ()
    configuration_schema: dict[str, Any] = field(default_factory=dict)
    required_permissions: tuple[str, ...] = ()
    secret_fields: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    license: str | None = None
    documentation: str | None = None
    entrypoint: str | None = None
    jobs: tuple[PollJob, ...] = ()
    controls: tuple[ControlSpec, ...] = ()

    def __post_init__(self):
        if self.controls and "controls" not in self.capabilities:
            raise ValueError("Manifest declares controls without the controls capability")
        names = [job.name for job in self.jobs]
        if len(names) != len(set(names)):
            raise ValueError("Manifest declares duplicate job names")

    def supports(self, api_version: str) -> bool:
        return api_version in self.compatible_api_versions

    @classmethod
    def from_mapping(cls, value: dict[str, Any], *, trusted: bool = False) -> "ExtensionManifest":
        if value.get("api_version") != EXTENSION_API_VERSION:
            raise ValueError(f"Unsupported extension API: {value.get('api_version')!r}")
        extension_id = value.get("id", "")
        if not extension_id or not all(part.replace("-", "").isalnum() for part in extension_id.split(".")):
            raise ValueError("Extension id must be a non-empty dotted identifier")
        capabilities = tuple(value.get("capabilities", ()))
        permitted = {"readings", "controls", "tariffs", "events", "forecasts"}
        if not set(capabilities).issubset(permitted):
            raise ValueError("Manifest declares an unknown capability")
        location = value.get("execution_location", "either")
        if location not in {"local_agent", "server", "either"}:
            raise ValueError("Manifest declares an invalid execution location")
        return cls(
            id=extension_id, name=value["name"], api_version=value["api_version"], version=value["version"],
            trusted=trusted, capabilities=capabilities,
            supported_devices=tuple(value.get("supported_devices", ())),
            configuration_schema=value.get("configuration_schema", {}),
            compatible_api_versions=tuple(value.get("compatible_api_versions", (EXTENSION_API_VERSION,))),
            execution_location=location, secret_fields=tuple(value.get("secret_fields", ())),
            required_permissions=tuple(value.get("required_permissions", ())), dependencies=tuple(value.get("dependencies", ())),
            license=value.get("license"), documentation=value.get("documentation"), entrypoint=value.get("entrypoint"),
            jobs=tuple(PollJob(**job) for job in value.get("jobs", ())),
            controls=tuple(ControlSpec(**control) for control in value.get("controls", ())),
        )


@dataclass(frozen=True)
class HealthStatus:
    state: Literal["healthy", "degraded", "offline", "not_configured"]
    checked_at: datetime
    last_successful_update: datetime | None
    data_freshness_seconds: int | None
    rate_limit_remaining: int | None
    diagnostics: str | None = None


@dataclass(frozen=True)
class DeviceReading:
    device_id: str
    metric: str
    value: float | str | bool
    observed_at: datetime
    quality: Literal["measured", "estimated", "forecast", "unknown"] = "unknown"


@dataclass(frozen=True)
class ControlRequest:
    command_id: str
    device_id: str
    action: str
    value: float | str | bool
    expires_at: datetime
    idempotency_key: str


@dataclass(frozen=True)
class TariffInterval:
    starts_at: datetime
    ends_at: datetime
    import_rate: float | None
    export_rate: float | None
    currency: str = "GBP"


@dataclass(frozen=True)
class EnergyEvent:
    event_id: str
    kind: str
    starts_at: datetime
    ends_at: datetime | None
    detail: str | None = None


@dataclass(frozen=True)
class Forecast:
    metric: str
    starts_at: datetime
    ends_at: datetime
    value: float
    source: str


class ProviderExtension(Protocol):
    """The common local/cloud contract; implementations are independently testable."""
    manifest: ExtensionManifest

    async def health(self) -> HealthStatus: ...
    async def configure(self, configuration: dict[str, Any]) -> None: ...
    async def validate(self) -> list[str]: ...
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def upgrade_configuration(self, from_version: str, configuration: dict[str, Any]) -> dict[str, Any]: ...
    async def uninstall(self) -> None: ...
    async def readings(self) -> list[DeviceReading]: ...
    async def tariffs(self) -> list[TariffInterval]: ...
    async def events(self) -> list[EnergyEvent]: ...
    async def forecasts(self) -> list[Forecast]: ...
    async def control(self, request: ControlRequest) -> str: ...


__all__ = [
    "EXTENSION_API_VERSION", "Capability", "ExecutionLocation", "ControlValueType", "PollJob", "ControlSpec",
    "ExtensionManifest", "HealthStatus", "DeviceReading", "ControlRequest", "TariffInterval", "EnergyEvent",
    "Forecast", "ProviderExtension",
]
