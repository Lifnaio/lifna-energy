from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class IntegrationStatus:
    name: str
    connected: bool
    read: bool
    write: bool
    last_successful_update: datetime | None
    data_quality: str
    error: str | None = None


class ReadOnlyIntegration:
    """Base for discovery/telemetry adapters. Live device writes are deliberately absent."""
    name = "unnamed"

    async def discover(self) -> list[dict]:
        return []

    async def status(self) -> IntegrationStatus:
        return IntegrationStatus(self.name, False, True, False, None, "not configured", "Not connected")
