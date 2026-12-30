"""Daily suggestions for each household, written overnight through the Message Batches API at half price.

Once a day (after 04:30 UK time, when the night's readings are in) one batch is sent with a
request per household. Each request carries that household's figures, gathered with the
assistant's own read-only tools, so the model needs no tools and nothing can be changed.
Batches usually finish within an hour; results are checked every ten minutes and saved
per household. The chat assistant and the Ask panel show the latest suggestions, so many
questions are answered without a live request.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import select

from .db import Account, SessionLocal, SettingRecord

log = logging.getLogger(__name__)
LONDON = ZoneInfo("Europe/London")
RUN_AFTER = time(4, 30)
CHECK_EVERY_S = 600
GIVE_UP_AFTER = timedelta(hours=26)
BATCH_KEY = "assistant_insights_batch"
MAX_CONTEXT_CHARS = 120_000

# Shared by every request in the batch, so it is cached once and read at a tenth of the price after that.
INSIGHTS_PROMPT = """You write the morning energy briefing for one UK household in lifnaEnergy, a home-energy app.
You are given the household's own figures as JSON: today's overview, recent costs and tariff, heating and heat pump performance, what has been learned about each room, hot water and cooling use, the building model, the battery and solar, lifnaEnergy's plan for the next 24 hours (practice mode unless live battery control is on), the weather forecast, their settings and the notes they've told the assistant.

Write a short summary of yesterday and the day ahead, then up to four suggestions, most valuable first. Each suggestion must:
- rest on figures in the data, quoted briefly (temperatures, flow temperature, starts per hour, COP, prices, kWh); never invent figures, and skip areas whose data is missing or stale;
- be something the household can do themselves (in the Comfort page, Settings, the heat pump's own controls, or a habit), because lifnaEnergy's assistant cannot change anything;
- give a rough saving or comfort gain when the data supports one, otherwise say "not estimated".

Heating suggestions follow Heat Geek principles: the lowest flow temperature that keeps rooms comfortable, weather compensation tuned one small step at a time, long steady runs rather than timers and deep setbacks (especially with underfloor heating or a heavy home), fixing short cycling by opening zones and TRVs before anything else. Hot water is sized to the learned daily use and timed in the cheapest hours before the busiest use, keeping the weekly legionella cycle. Cooling follows Heat Geek's radiant cooling advice: don't chase low air temperatures; with underfloor or radiant cooling about 24 to 25 degrees air feels comfortable, so suggest a cooling target around there with a gentle flow of about 18 to 20 degrees kept above the dew point, steady running, pre-cooling in cheap or sunny hours, and shading and night ventilation first. Time the battery, hot water and EV to cheap windows.

Never suggest switching off a heat pump's power, overriding frost protection, legionella cycles, anti-cycling or other manufacturer limits, or overriding an Octopus EV ready-by time. Times in the data are UTC unless labelled; write UK local times. Use plain, friendly British English."""

INSIGHTS_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "Two or three sentences on yesterday and today."},
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "detail": {"type": "string", "description": "Why, with the household's figures, and exactly what to change."},
                    "area": {"type": "string", "enum": ["heating", "hot_water", "cooling", "battery", "ev", "tariff", "usage"]},
                    "estimated_benefit": {"type": "string", "description": "For example 'about £3 a month' or 'not estimated'."},
                },
                "required": ["title", "detail", "area", "estimated_benefit"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "suggestions"],
    "additionalProperties": False,
}


def _get(key: str, sessions=SessionLocal) -> Any:
    with sessions() as db:
        record = db.get(SettingRecord, key)
        if record is None:
            return None
        try:
            return json.loads(record.value)
        except ValueError:
            return None


def _put(key: str, value: Any, sessions=SessionLocal) -> None:
    with sessions() as db:
        record = db.get(SettingRecord, key)
        if value is None:
            if record is not None:
                db.delete(record)
        elif record is None:
            db.add(SettingRecord(key=key, value=json.dumps(value)))
        else:
            record.value = json.dumps(value)
        db.commit()


def latest(household_id: int, sessions=SessionLocal) -> dict | None:
    """The household's newest daily suggestions, or None."""
    return _get(f"assistant_insights:{household_id}", sessions)


def households(sessions=SessionLocal) -> list[int]:
    with sessions() as db:
        # A household that moved to Home Assistant gets its briefing there, not here.
        moved = {key.split(":", 1)[1] for key in db.scalars(select(SettingRecord.key).where(SettingRecord.key.like("home-moved:%")))}
        return sorted(i for i in db.scalars(select(Account.id)).all() if str(i) not in moved)


def request_for(household_id: int, context: dict, model: str, effort: str, today: str) -> dict:
    data = json.dumps(context, default=str, separators=(",", ":"))
    if len(data) > MAX_CONTEXT_CHARS:
        data = data[:MAX_CONTEXT_CHARS] + "…(cut short)"
    return {
        "custom_id": f"household-{household_id}",
        "params": {
            "model": model,
            "max_tokens": 8000,
            "system": [{"type": "text", "text": INSIGHTS_PROMPT, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": f"Briefing for {today}. The household's data:\n{data}"}],
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": INSIGHTS_SCHEMA}},
        },
    }


def submit(client: Any, gather: Callable[[int], dict], config, now: datetime, sessions=SessionLocal) -> str | None:
    """Send today's batch. Returns its id, or None when there was nothing to send."""
    today = now.astimezone(LONDON).date().isoformat()
    requests = []
    for household_id in households(sessions):
        try:
            context = gather(household_id)
        except Exception:  # noqa: BLE001 - one household must not stop the others
            log.exception("daily insights: gathering data failed for a household")
            continue
        if context:
            requests.append(request_for(household_id, context, config.model, config.effort, today))
    if not requests:
        _put(BATCH_KEY, {"date": today, "id": None}, sessions)
        return None
    batch = client.messages.batches.create(requests=requests)
    _put(BATCH_KEY, {"date": today, "id": batch.id, "submitted_at": now.isoformat(), "count": len(requests)}, sessions)
    log.info("daily insights: sent batch %s with %d households", batch.id, len(requests))
    return batch.id


def collect(client: Any, now: datetime, sessions=SessionLocal) -> int | None:
    """Save the results of the pending batch if it has ended. Returns how many households were updated."""
    pending = _get(BATCH_KEY, sessions) or {}
    batch_id = pending.get("id")
    if not batch_id or pending.get("collected"):
        return None
    batch = client.messages.batches.retrieve(batch_id)
    if batch.processing_status != "ended":
        if now - datetime.fromisoformat(pending["submitted_at"]) > GIVE_UP_AFTER:
            log.warning("daily insights: batch %s did not finish; giving up", batch_id)
            _put(BATCH_KEY, {**pending, "collected": True, "abandoned": True}, sessions)
        return None
    saved = 0
    for result in client.messages.batches.results(batch_id):
        try:
            household_id = int(result.custom_id.removeprefix("household-"))
        except ValueError:
            continue
        if result.result.type != "succeeded":
            log.warning("daily insights: request for a household %s", result.result.type)
            continue
        message = result.result.message
        if message.stop_reason in ("refusal", "max_tokens"):
            continue
        text = next((block.text for block in message.content if block.type == "text"), "")
        try:
            body = json.loads(text)
        except ValueError:
            continue
        _put(f"assistant_insights:{household_id}", {
            "date": pending["date"], "generated_at": now.isoformat(timespec="minutes"), "model": message.model,
            "summary": str(body.get("summary", "")), "suggestions": list(body.get("suggestions") or [])[:4]}, sessions)
        saved += 1
    _put(BATCH_KEY, {**pending, "collected": True, "saved": saved}, sessions)
    return saved


def due(now: datetime, sessions=SessionLocal) -> bool:
    local = now.astimezone(LONDON)
    pending = _get(BATCH_KEY, sessions) or {}
    return local.time() >= RUN_AFTER and pending.get("date") != local.date().isoformat()


async def insights_loop(stop: asyncio.Event, gather: Callable[[int], dict], config_for: Callable[[], Any]) -> None:
    """Send the daily batch once a day and collect its results. Does nothing while the assistant is off."""
    def run_once():
        config = config_for()
        if not (config.available and config.daily_insights):
            return
        import anthropic
        client = anthropic.Anthropic(api_key=config.api_key, max_retries=2, timeout=120)
        now = datetime.now(timezone.utc)
        collect(client, now)
        if due(now):
            submit(client, gather, config, now)

    while not stop.is_set():
        try:
            await asyncio.to_thread(run_once)
        except Exception:  # noqa: BLE001 - try again next time
            log.exception("daily insights loop failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=CHECK_EVERY_S)
        except asyncio.TimeoutError:
            pass
