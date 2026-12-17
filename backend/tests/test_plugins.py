import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timezone
from importlib import metadata
from types import SimpleNamespace
from unittest import mock

from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from lifna_energy.sdk import (
    EXTENSION_API_VERSION, ControlSpec, DeviceReading, ExtensionManifest, JobResult, Plugin, PollJob, RateLimited,
    is_valid_metric,
)
from app.config import get_settings
from app.db import Base, PluginCredential
from app.plugins import api
from app.plugins.loader import PluginRegistry
from app.plugins.scheduler import job_interval, plugin_worker, run_one
from app.plugins.store import PluginStore

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def make_manifest(plugin_id="org.example.meter", **overrides):
    values = dict(id=plugin_id, name="Example meter", api_version=EXTENSION_API_VERSION, version="1.0.0",
                  trusted=False, capabilities=("readings",), secret_fields=("api_key",),
                  configuration_schema={"properties": {"site": {"type": "string"}, "inverters": {"type": "integer"}}},
                  jobs=(PollJob("live", 300, 120),))
    values.update(overrides)
    return ExtensionManifest(**values)


class FakePlugin(Plugin):
    manifest = make_manifest()
    calls = []
    behaviour = "ok"

    async def run_job(self, job, context):
        FakePlugin.calls.append((job, context.household_id, dict(context.secrets), dict(context.config)))
        if FakePlugin.behaviour == "rate_limited":
            raise RateLimited(3600)
        if FakePlugin.behaviour == "boom":
            raise RuntimeError("secret-token-in-traceback")
        if FakePlugin.behaviour == "slow":
            await asyncio.sleep(5)
        context.state.put("cursor", {"page": 2})
        return JobResult(readings=(
            DeviceReading("inv-1", "solar_power_w", 1234.0, NOW, "measured"),
            DeviceReading("inv-1", "x-example-mode", "eco", NOW, "measured"),
            DeviceReading("inv-1", "not a metric", 1.0, NOW, "measured"),
        ))


class WrongName(Plugin):
    manifest = make_manifest("org.example.other")


class NotAPlugin:
    pass


def entry_point(name, attr):
    return metadata.EntryPoint(name=name, value=f"{__name__}:{attr}", group="lifna_energy.plugins")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_engine(f"sqlite:///{self.temp.name}/plugins.db")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.store = PluginStore(self.sessions)
        self.env = mock.patch.dict(os.environ, {"CREDENTIALS_KEY": Fernet.generate_key().decode()})
        self.env.start()
        get_settings.cache_clear()
        FakePlugin.calls, FakePlugin.behaviour = [], "ok"
        self.registry = PluginRegistry().load("org.example.meter", [entry_point("org.example.meter", "FakePlugin")])

    def tearDown(self):
        self.env.stop()
        get_settings.cache_clear()
        self.engine.dispose()
        self.temp.cleanup()


class ManifestTests(unittest.TestCase):
    def test_job_intervals_are_bounded(self):
        with self.assertRaises(ValueError):
            PollJob("live", 10, 10)
        with self.assertRaises(ValueError):
            PollJob("live", 60, 120)

    def test_controls_need_the_controls_capability(self):
        with self.assertRaises(ValueError):
            make_manifest(controls=(ControlSpec("battery.reserve_pct", "number", minimum=4, maximum=100),))
        make_manifest(capabilities=("readings", "controls"),
                      controls=(ControlSpec("battery.reserve_pct", "number", minimum=4, maximum=100),))

    def test_manifest_mapping_reads_jobs(self):
        manifest = ExtensionManifest.from_mapping({
            "id": "org.example.meter", "name": "Example", "api_version": EXTENSION_API_VERSION, "version": "1.0.0",
            "capabilities": ["readings"], "jobs": [{"name": "live", "default_seconds": 300, "minimum_seconds": 60}]})
        self.assertEqual(manifest.jobs[0].minimum_seconds, 60)

    def test_metric_vocabulary(self):
        self.assertTrue(is_valid_metric("battery_soc_pct"))
        self.assertTrue(is_valid_metric("x-givenergy-eco_mode"))
        self.assertFalse(is_valid_metric("battery soc"))
        self.assertFalse(is_valid_metric("x-"))


class LoaderTests(unittest.TestCase):
    def test_only_listed_entry_points_are_imported(self):
        point = mock.Mock(spec=metadata.EntryPoint)
        point.name = "org.example.unlisted"
        registry = PluginRegistry().load("org.example.meter", [point])
        point.load.assert_not_called()
        self.assertEqual(registry.all(), [])
        self.assertIn("no installed package", registry.errors[0].reason)
        self.assertTrue(registry.errors[0].missing)

    def test_empty_setting_loads_nothing_and_star_loads_all(self):
        points = [entry_point("org.example.meter", "FakePlugin")]
        empty = PluginRegistry().load("", points)
        self.assertEqual(empty.all(), [])
        self.assertEqual(empty.available, {"org.example.meter"})
        self.assertEqual(len(PluginRegistry().load("*", points).all()), 1)

    def test_invalid_plugins_are_reported_not_loaded(self):
        with self.assertLogs("app.plugins.loader", "ERROR"):
            registry = PluginRegistry().load("*", [entry_point("org.example.meter", "WrongName"),
                                                   entry_point("org.example.junk", "NotAPlugin"),
                                                   entry_point("org.example.missing", "DoesNotExist")])
        self.assertEqual(registry.all(), [])
        self.assertEqual(len(registry.errors), 3)
        self.assertIn("must equal the manifest id", registry.errors[0].reason)

    def test_incompatible_api_version_is_refused(self):
        class Future(Plugin):
            manifest = make_manifest(compatible_api_versions=("lifna.energy/extensions/v2",))
        with mock.patch.object(metadata.EntryPoint, "load", return_value=Future), \
             self.assertLogs("app.plugins.loader", "ERROR"):
            registry = PluginRegistry().load("*", [entry_point("org.example.meter", "FakePlugin")])
        self.assertEqual(registry.all(), [])
        self.assertIn("does not support", registry.errors[0].reason)


class StoreAndSchedulerTests(Fixture):
    def enable(self, household=1, config=None):
        manifest = FakePlugin.manifest
        self.store.save_install(household, manifest, enabled=True, config=config or {"site": "home"})
        self.store.save_secrets(household, manifest, {"api_key": "private-key-123"})
        self.store.ensure_jobs(household, manifest)

    def test_secrets_are_encrypted_and_scoped(self):
        self.enable(1)
        with self.sessions() as db:
            sealed = db.scalars(select(PluginCredential)).one().ciphertext
        self.assertNotIn("private-key-123", sealed)
        self.assertEqual(self.store.secrets(1, FakePlugin.manifest), {"api_key": "private-key-123"})
        self.assertEqual(self.store.secrets(2, FakePlugin.manifest), {})
        self.assertEqual(list(self.store.secret_fields_saved(1, "org.example.meter")), ["api_key"])
        with self.assertRaises(ValueError):
            self.store.save_secrets(1, FakePlugin.manifest, {"password": "x"})

    def test_job_runs_saves_valid_readings_and_schedules_next(self):
        self.enable(1)
        self.assertTrue(asyncio.run(run_one(self.store, self.registry, 1, "org.example.meter", "live")))
        job, household, secrets, config = FakePlugin.calls[0]
        self.assertEqual((job, household, secrets, config), ("live", 1, {"api_key": "private-key-123"}, {"site": "home"}))
        readings = {row["metric"]: row["value"] for row in self.store.latest_readings(1, "org.example.meter")}
        self.assertEqual(readings, {"solar_power_w": 1234.0, "x-example-mode": "eco"})
        self.assertEqual(self.store.state(1, "org.example.meter").get("cursor"), {"page": 2})
        state = self.store.jobs(1, "org.example.meter")[0]
        self.assertEqual(state["failures"], 0)
        self.assertGreater(state["next_run"], state["last_success"] + 290)
        # Not due again yet: a second run is refused by the lease/due check.
        self.assertFalse(asyncio.run(run_one(self.store, self.registry, 1, "org.example.meter", "live")))

    def test_leases_stop_two_workers_running_the_same_job(self):
        self.enable(1)
        first = self.store.claim(1, "org.example.meter", "live")
        self.assertIsNotNone(first)
        self.assertIsNone(self.store.claim(1, "org.example.meter", "live"))

    def test_rate_limit_backs_off_at_least_retry_after(self):
        self.enable(1)
        FakePlugin.behaviour = "rate_limited"
        asyncio.run(run_one(self.store, self.registry, 1, "org.example.meter", "live"))
        state = self.store.jobs(1, "org.example.meter")[0]
        self.assertEqual(state["failures"], 1)
        self.assertGreaterEqual(state["next_run"] - int(datetime.now().timestamp()), 3590)

    def test_unexpected_errors_are_not_shown_to_households(self):
        self.enable(1)
        FakePlugin.behaviour = "boom"
        with self.assertLogs("app.plugins.scheduler", "ERROR"):
            asyncio.run(run_one(self.store, self.registry, 1, "org.example.meter", "live"))
        status = self.store.jobs(1, "org.example.meter")[0]["last_error"]
        self.assertNotIn("secret-token", status)

    def test_slow_jobs_time_out(self):
        self.enable(1)
        FakePlugin.behaviour = "slow"
        asyncio.run(run_one(self.store, self.registry, 1, "org.example.meter", "live", timeout=0.05))
        self.assertIn("did not respond", self.store.jobs(1, "org.example.meter")[0]["last_error"])

    def test_household_interval_cannot_go_below_minimum(self):
        manifest = FakePlugin.manifest
        self.assertEqual(job_interval(manifest, "live", {"job_intervals": {"live": 5}}), 120)
        self.assertEqual(job_interval(manifest, "live", {"job_intervals": {"live": 900}}), 900)
        self.assertEqual(job_interval(manifest, "live", {}), 300)

    def test_refresh_respects_minimum_interval(self):
        self.enable(1)
        asyncio.run(run_one(self.store, self.registry, 1, "org.example.meter", "live"))
        before = self.store.jobs(1, "org.example.meter")[0]
        self.store.request_refresh(1, "org.example.meter", FakePlugin.manifest)
        after = self.store.jobs(1, "org.example.meter")[0]
        self.assertEqual(after["next_run"], before["last_success"] + 120)

    def test_remove_deletes_everything_for_that_household_only(self):
        self.enable(1)
        self.enable(2)
        asyncio.run(run_one(self.store, self.registry, 1, "org.example.meter", "live"))
        self.store.remove(1, "org.example.meter")
        self.assertIsNone(self.store.install(1, "org.example.meter"))
        self.assertEqual(self.store.secrets(1, FakePlugin.manifest), {})
        self.assertEqual(self.store.latest_readings(1, "org.example.meter"), [])
        self.assertEqual(self.store.secrets(2, FakePlugin.manifest), {"api_key": "private-key-123"})

    def test_worker_loop_runs_enabled_installs(self):
        self.enable(1)

        async def scenario():
            stop = asyncio.Event()
            task = asyncio.create_task(plugin_worker(stop, self.registry, self.store))
            for _ in range(200):
                if FakePlugin.calls:
                    break
                await asyncio.sleep(0.01)
            stop.set()
            await asyncio.wait_for(task, 2)
        asyncio.run(scenario())
        self.assertEqual(len(FakePlugin.calls), 1)


class ApiTests(Fixture):
    def setUp(self):
        super().setUp()
        self.patches = [mock.patch.object(api, "store", self.store),
                        mock.patch.object(api, "plugin_registry", return_value=self.registry),
                        mock.patch.object(api, "account_for_session", return_value=SimpleNamespace(id=7))]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        super().tearDown()

    def test_credentials_are_never_returned(self):
        api.save_credentials("org.example.meter", api.SecretValues(values={"api_key": " private-key-123 "}), "s")
        listing = api.list_plugins("s")
        self.assertNotIn("private-key-123", str(listing))
        self.assertEqual(list(listing["plugins"][0]["credentials_saved"]), ["api_key"])
        self.assertEqual(self.store.secrets(7, FakePlugin.manifest), {"api_key": "private-key-123"})

    def test_enable_requires_saved_credentials(self):
        with self.assertRaises(HTTPException) as error:
            asyncio.run(api.change_install("org.example.meter", api.InstallChange(enabled=True), "s"))
        self.assertEqual(error.exception.status_code, 400)
        self.assertIsNone(self.store.install(7, "org.example.meter"))

    def test_enable_and_configure_validates_settings(self):
        api.save_credentials("org.example.meter", api.SecretValues(values={"api_key": "k"}), "s")
        result = asyncio.run(api.change_install("org.example.meter", api.InstallChange(enabled=True, config={"site": "home"}), "s"))
        self.assertTrue(result["enabled"])
        self.assertEqual(result["job_state"][0]["job"], "live")
        for bad in ({"unknown": 1}, {"inverters": "two"}, {"api_key": "x"}, {"job_intervals": {"other": 60}}):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(api.change_install("org.example.meter", api.InstallChange(config=bad), "s"))
            self.assertEqual(error.exception.status_code, 400)

    def test_readings_carry_device_names(self):
        self.store.save_install(7, FakePlugin.manifest, enabled=True)
        self.store.save_readings(7, "org.example.meter", [DeviceReading("inv-1", "solar_power_w", 5.0, NOW, "measured"),
                                                        DeviceReading("inv-2", "solar_power_w", 6.0, NOW, "measured")])
        self.store.state(7, "org.example.meter").put("device_labels", {"inv-1": "Garage inverter"})
        rows = {row["device_id"]: row["device_name"] for row in api.readings("org.example.meter", "s")["readings"]}
        self.assertEqual(rows, {"inv-1": "Garage inverter", "inv-2": None})

    def test_unknown_plugin_and_signed_out_are_refused(self):
        with self.assertRaises(HTTPException) as error:
            api.refresh("org.example.nope", "s")
        self.assertEqual(error.exception.status_code, 404)
        with mock.patch.object(api, "account_for_session", return_value=None):
            with self.assertRaises(HTTPException) as error:
                api.list_plugins(None)
        self.assertEqual(error.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
