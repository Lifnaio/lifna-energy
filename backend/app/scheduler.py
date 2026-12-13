"""Small persistent scheduler for safe, server-side observation work.

It intentionally does not issue equipment commands. Command execution is a later,
explicitly enabled stage after capability and acknowledgement support exists.
"""
import asyncio
import logging
from datetime import datetime, timezone
from sqlalchemy import select
from .db import SessionLocal, SettingRecord


logger = logging.getLogger(__name__)


def record_heartbeat() -> None:
    with SessionLocal() as session:
        record = session.get(SettingRecord, "scheduler_last_heartbeat")
        now = datetime.now(timezone.utc).isoformat()
        if record is None:
            session.add(SettingRecord(key="scheduler_last_heartbeat", value=now, updated_at=datetime.now(timezone.utc)))
        else:
            record.value, record.updated_at = now, datetime.now(timezone.utc)
        session.commit()


async def observation_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            # Off the event loop: the web process serves requests on the same loop.
            await asyncio.to_thread(record_heartbeat)
        except Exception:
            # A database blip must not end the loop for the life of the process.
            logger.exception("Scheduler heartbeat failed; retrying in 60 seconds")
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
        except asyncio.TimeoutError:
            pass
