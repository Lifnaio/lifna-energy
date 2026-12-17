"""Household-scoped persistence for plugins: installs, secrets, state, jobs, readings."""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy import and_, delete, func, select, update

from lifna_energy.sdk import DeviceReading, ExtensionManifest, is_valid_metric

from ..config import get_settings
from ..db import PluginCredential, PluginInstall, PluginJob, PluginStateRecord, ReadingRecord, SessionLocal
from ..local_secrets import decrypt, encrypt

LEASE_SECONDS = 300
MAX_BACKOFF_SECONDS = 6 * 3600


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ScopedState:
    """The PluginState handed to a plugin: one household, one plugin, JSON values."""

    def __init__(self, store: "PluginStore", household_id: int, plugin_id: str):
        self._store, self._household, self._plugin = store, household_id, plugin_id

    def get(self, key: str, default: Any = None) -> Any:
        with self._store.sessions() as db:
            row = db.get(PluginStateRecord, (self._household, self._plugin, key))
            return json.loads(row.value) if row else default

    def put(self, key: str, value: Any) -> None:
        if not key or len(key) > 200:
            raise ValueError("State key must be 1-200 characters")
        payload = json.dumps(value, default=str)
        with self._store.sessions() as db:
            row = db.get(PluginStateRecord, (self._household, self._plugin, key))
            if row:
                row.value = payload
            else:
                db.add(PluginStateRecord(household_id=self._household, plugin_id=self._plugin, key=key, value=payload))
            db.commit()


class PluginStore:
    def __init__(self, sessions=SessionLocal):
        self.sessions = sessions

    # Installs -----------------------------------------------------------------
    def install(self, household_id: int, plugin_id: str) -> PluginInstall | None:
        with self.sessions() as db:
            return db.get(PluginInstall, (household_id, plugin_id))

    def save_install(self, household_id: int, manifest: ExtensionManifest, *, enabled: bool | None = None,
                     config: dict | None = None) -> None:
        with self.sessions() as db:
            row = db.get(PluginInstall, (household_id, manifest.id))
            if row is None:
                row = PluginInstall(household_id=household_id, plugin_id=manifest.id, enabled=False, config="{}",
                                    plugin_version=manifest.version, status="{}", updated_at=_now())
                db.add(row)
            if enabled is not None:
                row.enabled = enabled
            if config is not None:
                row.config = json.dumps(config)
            row.plugin_version, row.updated_at = manifest.version, _now()
            db.commit()

    def set_status(self, household_id: int, plugin_id: str, status: dict) -> None:
        with self.sessions() as db:
            row = db.get(PluginInstall, (household_id, plugin_id))
            if row:
                row.status = json.dumps(status, default=str)
                db.commit()

    def enabled_installs(self) -> list[tuple[int, str]]:
        with self.sessions() as db:
            rows = db.scalars(select(PluginInstall).where(PluginInstall.enabled.is_(True)))
            return [(row.household_id, row.plugin_id) for row in rows]

    def remove(self, household_id: int, plugin_id: str) -> None:
        """Forget everything about a plugin for one household, secrets included."""
        with self.sessions() as db:
            for table in (PluginCredential, PluginStateRecord, PluginJob, ReadingRecord, PluginInstall):
                db.execute(delete(table).where(table.household_id == household_id, table.plugin_id == plugin_id))
            db.commit()

    # Credentials --------------------------------------------------------------
    def save_secrets(self, household_id: int, manifest: ExtensionManifest, values: dict[str, str]) -> None:
        unknown = set(values) - set(manifest.secret_fields)
        if unknown:
            raise ValueError(f"Unknown credential field: {sorted(unknown)[0]}")
        key_path = get_settings().credentials_key_path
        with self.sessions() as db:
            for field, value in values.items():
                row = db.get(PluginCredential, (household_id, manifest.id, field))
                if not value:
                    if row:
                        db.delete(row)
                    continue
                sealed = encrypt(value, key_path)
                if row:
                    row.ciphertext, row.updated_at = sealed, _now()
                else:
                    db.add(PluginCredential(household_id=household_id, plugin_id=manifest.id, field=field,
                                            ciphertext=sealed, updated_at=_now()))
            db.commit()

    def clear_secrets(self, household_id: int, plugin_id: str) -> None:
        with self.sessions() as db:
            db.execute(delete(PluginCredential).where(PluginCredential.household_id == household_id,
                                                      PluginCredential.plugin_id == plugin_id))
            db.commit()

    def secret_fields_saved(self, household_id: int, plugin_id: str) -> dict[str, str]:
        """Field name -> last update time. Never the values."""
        with self.sessions() as db:
            rows = db.scalars(select(PluginCredential).where(PluginCredential.household_id == household_id,
                                                             PluginCredential.plugin_id == plugin_id))
            return {row.field: row.updated_at.isoformat() for row in rows}

    def secrets(self, household_id: int, manifest: ExtensionManifest) -> dict[str, str]:
        """Decrypted secrets for one household; only for handing to that plugin's context."""
        key_path = get_settings().credentials_key_path
        with self.sessions() as db:
            rows = list(db.scalars(select(PluginCredential).where(PluginCredential.household_id == household_id,
                                                                  PluginCredential.plugin_id == manifest.id)))
        result = {}
        for row in rows:
            if row.field in manifest.secret_fields:
                value = decrypt(row.ciphertext, key_path)
                if value is not None:
                    result[row.field] = value
        return result

    def state(self, household_id: int, plugin_id: str) -> ScopedState:
        return ScopedState(self, household_id, plugin_id)

    # Jobs ---------------------------------------------------------------------
    def ensure_jobs(self, household_id: int, manifest: ExtensionManifest) -> None:
        with self.sessions() as db:
            for job in manifest.jobs:
                if db.get(PluginJob, (household_id, manifest.id, job.name)) is None:
                    db.add(PluginJob(household_id=household_id, plugin_id=manifest.id, job=job.name, due=0,
                                     lease_until=0, owner="", failures=0, last_success=0))
            db.commit()

    def claim(self, household_id: int, plugin_id: str, job: str, now: float | None = None) -> str | None:
        now = int(time.time() if now is None else now)
        owner = uuid.uuid4().hex
        with self.sessions() as db:
            result = db.execute(update(PluginJob).where(
                PluginJob.household_id == household_id, PluginJob.plugin_id == plugin_id, PluginJob.job == job,
                PluginJob.due <= now, PluginJob.lease_until <= now,
            ).values(owner=owner, lease_until=now + LEASE_SECONDS))
            db.commit()
            return owner if result.rowcount else None

    def finish(self, household_id: int, plugin_id: str, job: str, owner: str, delay: int, *,
               error: str | None = None, now: float | None = None) -> None:
        now = int(time.time() if now is None else now)
        with self.sessions() as db:
            row = db.get(PluginJob, (household_id, plugin_id, job))
            if row is None or row.owner != owner:
                return
            row.due, row.lease_until, row.owner = now + delay, 0, ""
            if error is None:
                row.failures, row.last_success, row.last_error = 0, now, None
            else:
                row.failures, row.last_error = row.failures + 1, error[:500]
            db.commit()

    def request_refresh(self, household_id: int, plugin_id: str, manifest: ExtensionManifest,
                        now: float | None = None) -> None:
        """Bring jobs forward, but never sooner than their minimum interval or during backoff."""
        now = int(time.time() if now is None else now)
        minimum = {job.name: job.minimum_seconds for job in manifest.jobs}
        with self.sessions() as db:
            for row in db.scalars(select(PluginJob).where(PluginJob.household_id == household_id,
                                                          PluginJob.plugin_id == plugin_id)):
                if row.failures or row.job not in minimum:
                    continue
                row.due = min(row.due, max(now, row.last_success + minimum[row.job]))
            db.commit()

    def jobs(self, household_id: int, plugin_id: str) -> list[dict]:
        with self.sessions() as db:
            rows = db.scalars(select(PluginJob).where(PluginJob.household_id == household_id,
                                                      PluginJob.plugin_id == plugin_id))
            return [{"job": row.job, "next_run": row.due, "running": row.lease_until > time.time(),
                     "failures": row.failures, "last_success": row.last_success or None, "last_error": row.last_error}
                    for row in rows]

    # Readings -----------------------------------------------------------------
    def save_readings(self, household_id: int, plugin_id: str, readings: Iterable[DeviceReading]) -> int:
        saved = 0
        with self.sessions() as db:
            for reading in readings:
                if not is_valid_metric(reading.metric) or reading.observed_at.tzinfo is None:
                    continue
                numeric = isinstance(reading.value, (int, float))
                key = (household_id, plugin_id, reading.device_id[:200], reading.metric, reading.observed_at)
                row = db.get(ReadingRecord, key)
                if row is None:
                    row = ReadingRecord(household_id=household_id, plugin_id=plugin_id, device_id=key[2],
                                        metric=reading.metric, observed_at=reading.observed_at)
                    db.add(row)
                row.value = float(reading.value) if numeric else None
                row.text_value = None if numeric else str(reading.value)
                row.quality = reading.quality
                saved += 1
            db.commit()
        return saved

    def latest_readings(self, household_id: int, plugin_id: str) -> list[dict]:
        """The newest reading of each device and metric."""
        scope = (ReadingRecord.household_id == household_id, ReadingRecord.plugin_id == plugin_id)
        newest = (select(ReadingRecord.device_id, ReadingRecord.metric, func.max(ReadingRecord.observed_at).label("at"))
                  .where(*scope).group_by(ReadingRecord.device_id, ReadingRecord.metric).subquery())
        query = select(ReadingRecord).join(newest, and_(
            ReadingRecord.device_id == newest.c.device_id, ReadingRecord.metric == newest.c.metric,
            ReadingRecord.observed_at == newest.c.at)).where(*scope).order_by(ReadingRecord.device_id, ReadingRecord.metric)
        with self.sessions() as db:
            return [{"device_id": row.device_id, "metric": row.metric,
                     "value": row.value if row.value is not None else row.text_value,
                     "observed_at": row.observed_at.isoformat(), "quality": row.quality}
                    for row in db.scalars(query)]

    def readings_between(self, household_id: int, metrics: Iterable[str], start: datetime, end: datetime) -> list[dict]:
        """Readings of the given metrics from every plugin, with start < observed_at <= end."""
        query = (select(ReadingRecord).where(ReadingRecord.household_id == household_id,
                                             ReadingRecord.metric.in_(list(metrics)),
                                             ReadingRecord.observed_at > start, ReadingRecord.observed_at <= end)
                 .order_by(ReadingRecord.observed_at))
        with self.sessions() as db:
            return [{"plugin_id": row.plugin_id, "device_id": row.device_id, "metric": row.metric, "value": row.value,
                     "observed_at": _aware(row.observed_at)} for row in db.scalars(query) if row.value is not None]

    def first_reading_at(self, household_id: int, metrics: Iterable[str]) -> datetime | None:
        """When the earliest stored reading of any of these metrics was observed."""
        query = select(func.min(ReadingRecord.observed_at)).where(
            ReadingRecord.household_id == household_id, ReadingRecord.metric.in_(list(metrics)))
        with self.sessions() as db:
            first = db.scalar(query)
        return _aware(first) if first else None

    def latest_for_household(self, household_id: int) -> list[dict]:
        """The newest reading of each device and metric across every plugin."""
        newest = (select(ReadingRecord.plugin_id, ReadingRecord.device_id, ReadingRecord.metric,
                         func.max(ReadingRecord.observed_at).label("at"))
                  .where(ReadingRecord.household_id == household_id)
                  .group_by(ReadingRecord.plugin_id, ReadingRecord.device_id, ReadingRecord.metric).subquery())
        query = select(ReadingRecord).join(newest, and_(
            ReadingRecord.plugin_id == newest.c.plugin_id, ReadingRecord.device_id == newest.c.device_id,
            ReadingRecord.metric == newest.c.metric, ReadingRecord.observed_at == newest.c.at)
        ).where(ReadingRecord.household_id == household_id)
        with self.sessions() as db:
            return [{"plugin_id": row.plugin_id, "device_id": row.device_id, "metric": row.metric,
                     "value": row.value if row.value is not None else row.text_value,
                     "observed_at": _aware(row.observed_at)} for row in db.scalars(query)]


def _aware(value: datetime) -> datetime:
    # SQLite returns naive datetimes; every stored reading is UTC.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
