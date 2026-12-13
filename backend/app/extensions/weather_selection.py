"""Conservative weather-source selection with explicit provenance."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from .contracts import Forecast


@dataclass(frozen=True)
class SelectedForecast:
    forecast: Forecast
    mode: str  # preferred, fallback, or learning
    provenance: tuple[str, ...]


def select_forecasts(candidates: list[Forecast], preferred_source: str | None, now: datetime | None = None) -> list[SelectedForecast]:
    """Select one forecast per metric/time without averaging providers.

    A source must have a forecast issued/available in the current freshness window;
    learned blends are intentionally not produced until a separately implemented,
    held-out accuracy history demonstrates an improvement over this baseline.
    """
    now = now or datetime.now(timezone.utc)
    fresh = [item for item in candidates if item.ends_at >= now - timedelta(hours=1)]
    grouped: dict[tuple[str, datetime], list[Forecast]] = {}
    for item in fresh:
        grouped.setdefault((item.metric, item.starts_at), []).append(item)
    selected = []
    for group in grouped.values():
        preferred = next((item for item in group if item.source == preferred_source), None)
        item = preferred or sorted(group, key=lambda candidate: candidate.source)[0]
        selected.append(SelectedForecast(item, "preferred" if preferred else "fallback", (item.source,)))
    return sorted(selected, key=lambda item: (item.forecast.starts_at, item.forecast.metric))
