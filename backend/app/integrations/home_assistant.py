from __future__ import annotations

from datetime import datetime, timezone
from .base import ReadOnlyIntegration
from ..extensions.contracts import EXTENSION_API_VERSION, ExtensionManifest, HealthStatus


class HomeAssistantIntegration(ReadOnlyIntegration):
    """Bundled adapter behind the provider-neutral extension API.

    The legacy ReadOnlyIntegration inheritance remains during migration.  This is
    not a claim of a completed Home Assistant REST/WebSocket implementation.
    """
    name = "Home Assistant"
    manifest = ExtensionManifest(
        id="org.lifnaenergy.home-assistant", name="Home Assistant", api_version=EXTENSION_API_VERSION,
        version="0.1.0", trusted=True, capabilities=("readings",),
        supported_devices=("Mapped Home Assistant entities",),
        configuration_schema={"type": "object", "properties": {"base_url": {"type": "string"}}},
        required_permissions=("network:configured-home-assistant",),
    )

    def __init__(self, base_url: str | None = None):
        self.base_url = base_url

    async def health(self) -> HealthStatus:
        return HealthStatus(
            state="not_configured" if not self.base_url else "degraded",
            checked_at=datetime.now(timezone.utc), last_successful_update=None,
            data_freshness_seconds=None, rate_limit_remaining=None,
            diagnostics="Authentication and entity polling are not implemented yet.",
        )

    async def readings(self) -> list:
        return []

    async def tariffs(self) -> list:
        return []

    async def events(self) -> list:
        return []

    async def forecasts(self) -> list:
        return []

    async def control(self, _request) -> str:
        return "blocked"
