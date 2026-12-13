"""The base class and per-call context every plugin works with.

A plugin object is shared by all households on an instance, so it must keep no
household data on ``self``. Everything household-specific arrives in the
:class:`PluginContext` passed to each call: configuration, decrypted credentials
for that household only, and a small scoped key-value store.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, ClassVar, Mapping, Protocol

from .contracts import ControlRequest, DeviceReading, ExtensionManifest


class PluginState(Protocol):
    """Scoped storage for one plugin and one household (tokens, cursors, discovered ids)."""

    def get(self, key: str, default: Any = None) -> Any: ...
    def put(self, key: str, value: Any) -> None: ...


class RateLimited(Exception):
    """Raise when the vendor refuses because of a rate limit or quota."""

    def __init__(self, retry_after_seconds: int | None = None, message: str = "Rate limited by provider"):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class PluginError(Exception):
    """Raise for a failure that the household should see, such as rejected credentials.

    The message is shown in the UI, so it must never contain secrets.
    """


@dataclass(frozen=True)
class PluginContext:
    household_id: int
    plugin_id: str
    config: Mapping[str, Any]
    secrets: Mapping[str, str]
    state: PluginState
    logger: logging.Logger
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(timezone.utc))

    def now(self) -> datetime:
        return self.clock()


@dataclass(frozen=True)
class JobResult:
    readings: tuple[DeviceReading, ...] = ()
    # Ask for the next run sooner or later than the configured interval; the
    # scheduler still enforces the job's minimum interval.
    next_run_seconds: int | None = None
    message: str | None = None


class Plugin:
    """Subclass this and register it under the ``lifna_energy.plugins`` entry point."""

    manifest: ClassVar[ExtensionManifest]

    async def validate(self, context: PluginContext) -> list[str]:
        """Check configuration and credentials; return human-readable problems, empty if fine."""
        missing = [name for name in self.manifest.secret_fields if not context.secrets.get(name)]
        return [f"{name} is required." for name in missing]

    async def run_job(self, job: str, context: PluginContext) -> JobResult:
        """Run one declared poll job and return readings. Called by the core scheduler only."""
        raise NotImplementedError

    async def control(self, request: ControlRequest, context: PluginContext) -> str:
        """Apply a declared control. Return "acknowledged" only after reading the value back."""
        return "unsupported"
