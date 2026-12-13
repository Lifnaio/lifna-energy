"""Run declared plugin jobs for every household from the single background worker.

Jobs are claimed with database leases, so a web process and a dedicated worker can
both run this loop without double-polling a vendor. Each run has a timeout, failures
back off exponentially, and a plugin's rate-limit signal is honoured.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time

from lifna_energy.sdk import JobResult, PluginContext, PluginError, RateLimited

from ..config import get_settings
from .loader import PluginRegistry
from .store import MAX_BACKOFF_SECONDS, PluginStore

logger = logging.getLogger(__name__)
TICK_SECONDS = 15
JOB_TIMEOUT_SECONDS = 120


def job_interval(manifest, job_name: str, config: dict) -> int:
    job = next(job for job in manifest.jobs if job.name == job_name)
    requested = (config.get("job_intervals") or {}).get(job_name, job.default_seconds)
    try:
        requested = int(requested)
    except (TypeError, ValueError):
        requested = job.default_seconds
    return max(job.minimum_seconds, requested)


def backoff_seconds(failures: int, interval: int) -> int:
    return min(MAX_BACKOFF_SECONDS, interval * (2 ** min(failures, 8))) + random.randint(0, 30)


def build_context(store: PluginStore, household_id: int, loaded) -> PluginContext:
    manifest = loaded.manifest
    install = store.install(household_id, manifest.id)
    config = json.loads(install.config) if install else {}
    return PluginContext(
        household_id=household_id, plugin_id=manifest.id, config=config,
        secrets=store.secrets(household_id, manifest), state=store.state(household_id, manifest.id),
        logger=logging.getLogger(f"lifna_energy.plugins.{manifest.id}"),
    )


async def run_one(store: PluginStore, registry: PluginRegistry, household_id: int, plugin_id: str, job: str,
                  timeout: float = JOB_TIMEOUT_SECONDS) -> bool:
    """Claim and run one job. Returns False when it was not due or another worker holds it."""
    loaded = registry.get(plugin_id)
    if loaded is None:
        return False
    owner = await asyncio.to_thread(store.claim, household_id, plugin_id, job)
    if owner is None:
        return False
    context = await asyncio.to_thread(build_context, store, household_id, loaded)
    interval = job_interval(loaded.manifest, job, dict(context.config))
    try:
        result = await asyncio.wait_for(loaded.plugin.run_job(job, context), timeout)
        if not isinstance(result, JobResult):
            raise TypeError("run_job must return a JobResult")
        saved = await asyncio.to_thread(store.save_readings, household_id, plugin_id, result.readings)
        minimum = next(spec.minimum_seconds for spec in loaded.manifest.jobs if spec.name == job)
        delay = interval if result.next_run_seconds is None else max(minimum, result.next_run_seconds)
        await asyncio.to_thread(store.finish, household_id, plugin_id, job, owner, delay)
        await asyncio.to_thread(store.set_status, household_id, plugin_id,
                                {"state": "healthy", "message": result.message, "last_job": job, "saved": saved,
                                 "at": int(time.time())})
        return True
    except RateLimited as limited:
        failures = _failures(store, household_id, plugin_id, job)
        delay = max(limited.retry_after_seconds or 0, backoff_seconds(failures, interval))
        message = "The provider is rate limiting requests; retrying later."
    except PluginError as error:
        failures = _failures(store, household_id, plugin_id, job)
        delay, message = backoff_seconds(failures, interval), str(error)
    except asyncio.TimeoutError:
        failures = _failures(store, household_id, plugin_id, job)
        delay, message = backoff_seconds(failures, interval), "The provider did not respond in time."
    except Exception:
        # Details go to server logs only; plugin exceptions can contain request data.
        logger.exception("Plugin %s job %s failed for household %s", plugin_id, job, household_id)
        failures = _failures(store, household_id, plugin_id, job)
        delay, message = backoff_seconds(failures, interval), "The plugin failed unexpectedly; see server logs."
    await asyncio.to_thread(store.finish, household_id, plugin_id, job, owner, delay, error=message)
    await asyncio.to_thread(store.set_status, household_id, plugin_id,
                            {"state": "degraded", "message": message, "last_job": job, "at": int(time.time())})
    return True


def _failures(store: PluginStore, household_id: int, plugin_id: str, job: str) -> int:
    return next((row["failures"] for row in store.jobs(household_id, plugin_id) if row["job"] == job), 0)


def due_work(store: PluginStore, registry: PluginRegistry) -> list[tuple[int, str, str]]:
    work = []
    for household_id, plugin_id in store.enabled_installs():
        loaded = registry.get(plugin_id)
        if loaded is None:
            continue
        store.ensure_jobs(household_id, loaded.manifest)
        work.extend((household_id, plugin_id, job.name) for job in loaded.manifest.jobs)
    return work


async def plugin_worker(stop: asyncio.Event, registry: PluginRegistry, store: PluginStore | None = None) -> None:
    store = store or PluginStore()
    limit = asyncio.Semaphore(max(1, get_settings().plugin_concurrency))

    async def guarded(item):
        async with limit:
            try:
                await run_one(store, registry, *item)
            except Exception:
                logger.exception("Plugin job %s crashed the runner", item)

    while not stop.is_set():
        if registry.all():
            try:
                work = await asyncio.to_thread(due_work, store, registry)
                await asyncio.gather(*(guarded(item) for item in work))
            except Exception:
                # A database blip must not end the loop for the life of the process.
                logger.exception("Plugin worker iteration failed; retrying")
        try:
            await asyncio.wait_for(stop.wait(), timeout=TICK_SECONDS)
        except asyncio.TimeoutError:
            pass
