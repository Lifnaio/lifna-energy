from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum


class AutomationMode(str, Enum):
    OBSERVE = "observe"
    SIMULATE = "simulate"
    AUTO = "auto"


@dataclass(frozen=True)
class Command:
    device_id: str
    action: str
    value: float
    idempotency_key: str


def validate_command(command: Command, *, mode: AutomationMode, telemetry_fresh: bool, supported: bool, enabled: bool) -> str:
    """Returns a safe execution state; callers must never bypass this gate."""
    if mode != AutomationMode.AUTO:
        return "simulated" if mode == AutomationMode.SIMULATE else "observed"
    if not enabled or not supported or not telemetry_fresh:
        return "blocked"
    if not command.device_id or not command.idempotency_key:
        return "blocked"
    return "planned"


def is_expired(until: datetime | None, now: datetime | None = None) -> bool:
    if until is None:
        return False
    return until <= (now or datetime.now(timezone.utc))
