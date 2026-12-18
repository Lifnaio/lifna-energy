"""Run an assistant answer in the background, so a slow answer can't time out the web request.

An answer can take a few minutes: the model thinks, and may look up several pages of data
one after another. Hosting platforms close an HTTP request long before that (often after
60 to 100 seconds), and the browser then gets an error page instead of an answer. So the
chat endpoint starts the answer here and waits only briefly. If the answer isn't ready, the
browser asks again with the job id until it is.

Job state is kept in the database, one job per household, so whichever web process the
browser reaches next can report it.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import uuid4

from .db import SessionLocal, SettingRecord

log = logging.getLogger(__name__)

# A job still "running" after this long died with its process (a deploy or restart).
STALE_AFTER = timedelta(minutes=6)
_events: dict[str, threading.Event] = {}
_events_lock = threading.Lock()


class Failed(Exception):
    """An error the household can read, with the HTTP status the endpoint should give it."""

    def __init__(self, message: str, status: int = 503):
        super().__init__(message)
        self.status = status


def _key(household_id: int) -> str:
    return f"assistant_job:{household_id}"


def _load(household_id: int, sessions=None) -> dict | None:
    with (sessions or SessionLocal)() as db:
        record = db.get(SettingRecord, _key(household_id))
        try:
            value = json.loads(record.value) if record else None
        except ValueError:
            value = None
    return value if isinstance(value, dict) else None


def _save(household_id: int, value: dict, sessions=None) -> None:
    with (sessions or SessionLocal)() as db:
        record = db.get(SettingRecord, _key(household_id))
        if record is None:
            db.add(SettingRecord(key=_key(household_id), value=json.dumps(value)))
        else:
            record.value = json.dumps(value)
        db.commit()


def start(household_id: int, work: Callable[[], dict], errors: dict[type, int] | None = None,
          now: datetime | None = None, sessions=None) -> str:
    """Start `work` in a background thread and return the job id.

    `errors` maps exception types whose message is safe to show to the HTTP status to report.
    Any other exception is logged with its traceback and shown as a general failure.
    """
    job_id = uuid4().hex
    started = (now or datetime.now(timezone.utc)).isoformat()
    _save(household_id, {"id": job_id, "status": "running", "started": started}, sessions)
    event = threading.Event()
    with _events_lock:
        _events[job_id] = event

    def run() -> None:
        record: dict[str, Any] = {"id": job_id, "started": started}
        try:
            record.update(status="done", result=work())
        except Exception as error:  # noqa: BLE001 - every failure must reach the household as a readable message
            status = next((code for kind, code in (errors or {}).items() if isinstance(error, kind)), None)
            if status is None:
                log.exception("assistant: answer failed")
                record.update(status="failed", code=500,
                              error="Something went wrong while answering. Please try again.")
            else:
                log.warning("assistant: answer failed (%s): %s", type(error).__name__, error)
                record.update(status="failed", code=status, error=str(error))
        try:
            _save(household_id, record, sessions)
        except Exception:  # noqa: BLE001
            log.exception("assistant: could not save the answer")
        finally:
            event.set()
            with _events_lock:
                _events.pop(job_id, None)

    threading.Thread(target=run, name=f"assistant-{job_id[:8]}", daemon=True).start()
    return job_id


def wait(job_id: str, seconds: float) -> None:
    """Wait up to `seconds` for a job started by this process to finish."""
    with _events_lock:
        event = _events.get(str(job_id))
    if event is not None:
        event.wait(seconds)


def result(household_id: int, job_id: str, now: datetime | None = None, sessions=None) -> dict | None:
    """The job's answer, or {"status": "running"}. Raises Failed with a readable message. None if unknown."""
    job = _load(household_id, sessions)
    if not job or job.get("id") != job_id:
        return None
    if job.get("status") == "done":
        return job.get("result") or {}
    if job.get("status") == "failed":
        raise Failed(str(job.get("error") or "The assistant couldn't answer just now."), int(job.get("code") or 503))
    try:
        started = datetime.fromisoformat(job["started"])
    except (KeyError, TypeError, ValueError):
        started = None
    if started is None or (now or datetime.now(timezone.utc)) - started > STALE_AFTER:
        raise Failed("That answer was interrupted. Please ask again.", 503)
    return {"status": "running"}
