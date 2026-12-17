import base64
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from lifna_energy.sdk import DeviceReading

from app import home_sync
from app.db import Base
from app.plugins.store import PluginStore

GIV = "org.lifnaenergy.givenergy"


def database():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


class HomeSyncTests(unittest.TestCase):
    """One database plays the home install, another the cloud install."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original = (home_sync.SessionLocal, home_sync.store)
        self.settings = mock.Mock(home_assistant_auth=False, credentials_key=None,
                                  credentials_key_path=Path(self.tmp.name) / "key")
        self.home, self.cloud = database(), database()
        mock.patch.object(home_sync, "get_settings", return_value=self.settings).start()
        mock.patch("app.local_secrets.get_settings", return_value=self.settings).start()
        self.use(self.cloud)

    def tearDown(self):
        mock.patch.stopall()
        home_sync.SessionLocal, home_sync.store = self.original
        self.tmp.cleanup()

    def use(self, sessions):
        home_sync.SessionLocal = sessions
        home_sync.store = PluginStore(sessions)

    def cloud_post(self, url, token, payload, timeout=20):
        """Stand-in for HTTPS: run the cloud endpoint against the cloud database."""
        current = home_sync.SessionLocal
        self.use(self.cloud)
        try:
            if url.endswith("/check"):
                return home_sync.check(f"Bearer {token}")
            return home_sync.readings(home_sync.ReadingsIn.model_validate(payload), f"Bearer {token}")
        except HTTPException as error:
            if error.status_code == 401:
                raise ConnectionError("The cloud app did not accept the pairing code. Create a new one there.") from None
            raise
        finally:
            self.use(current)

    def test_pair_and_copy_readings(self):
        code = home_sync.create_pairing(7)
        self.assertTrue(home_sync.pairing_status(7)["paired"])
        home_sync.check(f"Bearer {code}")
        self.assertIsNone(home_sync.pairing_status(7)["last_seen"])  # A check is not a reading.

        self.use(self.home)
        now = datetime.now(timezone.utc).replace(microsecond=0)
        home_sync.store.save_readings(1, GIV, [DeviceReading("inverter:SA123", "battery_soc_pct", 64.0, now, "measured")])
        home_sync.store.save_readings(1, "org.lifnaenergy.vaillant", [DeviceReading("hp", "flow_temp_c", 35.0, now)])
        home_sync.store.state(1, GIV).put("device_labels", {"inverter:SA123": "GivEnergy inverter"})
        home_sync.save_upload(1, "https://cloud.example.com/", code, post=self.cloud_post)
        self.assertEqual(home_sync.push_once(1, post=self.cloud_post), 1)  # Vaillant stays at home.
        self.assertEqual(home_sync.push_once(1, post=self.cloud_post), 0)  # Nothing new.
        self.assertIsNone(home_sync.upload_status(1)["last_error"])
        self.assertIsNotNone(home_sync.upload_status(1)["last_sent"])

        self.use(self.cloud)
        rows = home_sync.store.latest_readings(7, GIV)
        self.assertEqual([(r["device_id"], r["metric"], r["value"]) for r in rows], [("inverter:SA123", "battery_soc_pct", 64.0)])
        self.assertEqual(home_sync.store.latest_readings(7, "org.lifnaenergy.vaillant"), [])
        self.assertEqual(home_sync.store.state(7, GIV).get("device_labels"), {"inverter:SA123": "GivEnergy inverter"})
        self.assertIsNotNone(home_sync.store.state(7, GIV).get("home_sync")["last_seen"])

    def test_new_code_or_unpair_revokes_the_old_one(self):
        first = home_sync.create_pairing(7)
        second = home_sync.create_pairing(7)
        with self.assertRaises(HTTPException):
            home_sync.household_for_token(f"Bearer {first}")
        self.assertEqual(home_sync.household_for_token(f"Bearer {second}"), 7)
        home_sync.remove_pairing(7)
        with self.assertRaises(HTTPException):
            home_sync.household_for_token(f"Bearer {second}")
        for bad in (None, "", "Basic abc", "Bearer short"):
            with self.assertRaises(HTTPException):
                home_sync.household_for_token(bad)

    def test_failed_push_is_kept_for_retry(self):
        code = home_sync.create_pairing(7)
        self.use(self.home)
        home_sync.store.save_readings(1, GIV, [DeviceReading("inverter:SA1", "solar_power_w", 900.0, datetime.now(timezone.utc))])
        home_sync.save_upload(1, "https://cloud.example.com", code, post=self.cloud_post)

        def offline(*_args, **_kwargs):
            raise ConnectionError("Could not reach the cloud app: offline.")
        self.assertEqual(home_sync.push_once(1, post=offline), 0)
        self.assertIn("offline", home_sync.upload_status(1)["last_error"])
        self.assertEqual(home_sync.push_once(1, post=self.cloud_post), 1)

    def test_wrong_code_is_refused_when_connecting(self):
        home_sync.create_pairing(7)
        self.use(self.home)
        with self.assertRaises(ConnectionError):
            home_sync.save_upload(1, "https://cloud.example.com", "x" * 43, post=self.cloud_post)
        self.assertFalse(home_sync.upload_status(1)["connected"])

    def test_cloud_refuses_other_plugins_bad_metrics_and_floods(self):
        batch = home_sync.PluginBatch(plugin_id="org.lifnaenergy.vaillant", readings=[])
        with self.assertRaises(HTTPException):
            home_sync.receive(7, [batch])
        now = datetime.now(timezone.utc).isoformat()
        future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
        readings = [home_sync.ReadingIn(device_id="d", metric="not a metric!", value=1, observed_at=now),
                    home_sync.ReadingIn(device_id="d", metric="solar_power_w", value=1, observed_at=future),
                    home_sync.ReadingIn(device_id="d", metric="solar_power_w", value=1, observed_at="2026-01-01T00:00:00"),
                    home_sync.ReadingIn(device_id="d", metric="solar_power_w", value=5, observed_at=now)]
        self.assertEqual(home_sync.receive(7, [home_sync.PluginBatch(plugin_id=GIV, readings=readings)]), 1)
        too_many = [readings[-1]] * (home_sync.MAX_READINGS + 1)
        with self.assertRaises(Exception):
            home_sync.receive(7, [home_sync.PluginBatch(plugin_id=GIV, readings=too_many)])

    def test_one_combined_code_carries_the_address(self):
        token = home_sync.create_pairing(7)
        address = base64.urlsafe_b64encode(b"https://cloud.example.com").decode().rstrip("=")
        self.use(self.home)
        home_sync.save_upload(1, "", f"lifna1.{address}.{token}", post=self.cloud_post)
        self.assertEqual(home_sync.upload_status(1)["url"], "https://cloud.example.com")
        with self.assertRaises(ValueError):
            home_sync.split_code("lifna1.!!!.abc")
        with self.assertRaises(ValueError):
            home_sync.split_code(token)  # A bare token needs the address.

    def test_pairing_code_reads_the_paired_account_only(self):
        from app import auth
        code = home_sync.create_pairing(7)
        with mock.patch.object(auth, "SessionLocal", self.cloud):
            raw = home_sync.view_session(f"Bearer {code}")
            self.assertEqual(auth.account_for_session(raw), None)  # No account row 7 in this test database.
        self.assertIsNone(home_sync.view_session("Bearer " + "x" * 43))
        home_sync.remove_pairing(7)
        home_sync._view_sessions.clear()
        self.assertIsNone(home_sync.view_session(f"Bearer {code}"))

    def test_only_first_run_pairing_shows_the_cloud_account(self):
        code = home_sync.create_pairing(7)
        self.use(self.home)
        home_sync.save_upload(1, "https://cloud.example.com", code, post=self.cloud_post)
        self.assertIsNone(home_sync.cloud_view(1))
        home_sync.save_upload(1, "https://cloud.example.com", code, post=self.cloud_post, view_cloud=True)
        self.assertEqual(home_sync.cloud_view(1), ("https://cloud.example.com", code))

    def test_paused_sending_keeps_readings_for_later(self):
        code = home_sync.create_pairing(7)
        self.use(self.home)
        home_sync.store.save_readings(1, GIV, [DeviceReading("inverter:SA1", "solar_power_w", 900.0, datetime.now(timezone.utc))])
        home_sync.save_upload(1, "https://cloud.example.com", code, post=self.cloud_post)
        with home_sync.SessionLocal() as db:
            record = home_sync._get(db, "home-sync-upload:1"); record["paused"] = True
            home_sync._put(db, "home-sync-upload:1", record); db.commit()
        self.assertEqual(home_sync.push_once(1, post=self.cloud_post), 0)
        self.assertFalse(home_sync.upload_status(1)["sending"])
        with home_sync.SessionLocal() as db:
            record = home_sync._get(db, "home-sync-upload:1"); record["paused"] = False
            home_sync._put(db, "home-sync-upload:1", record); db.commit()
        self.assertEqual(home_sync.push_once(1, post=self.cloud_post), 1)

    def test_cloud_address_must_be_https(self):
        self.assertEqual(home_sync.check_cloud_url(" https://lifna.example.com/ "), "https://lifna.example.com")
        self.assertEqual(home_sync.check_cloud_url("http://localhost:8000"), "http://localhost:8000")
        for bad in ("http://lifna.example.com", "ftp://x", "https://user:pw@x.com", "https://x.com/?a=1", "lifna.example.com"):
            with self.assertRaises(ValueError):
                home_sync.check_cloud_url(bad)


if __name__ == "__main__":
    unittest.main()


class EnsureGivEnergyTests(unittest.TestCase):
    def setUp(self):
        self.original = (home_sync.SessionLocal, home_sync.store)
        sessions = database()
        home_sync.SessionLocal, home_sync.store = sessions, PluginStore(sessions)

    def tearDown(self):
        home_sync.SessionLocal, home_sync.store = self.original

    def test_paired_home_install_turns_givenergy_on_once(self):
        from app.plugins.loader import PluginRegistry
        registry = PluginRegistry().load(GIV)
        mock.patch("app.plugins.runtime.plugin_registry", return_value=registry).start()
        self.addCleanup(mock.patch.stopall)
        with mock.patch.object(home_sync, "is_home_install", return_value=False):
            self.assertFalse(home_sync.ensure_givenergy(1))  # The cloud never reads GivTCP.
        with mock.patch.object(home_sync, "is_home_install", return_value=True):
            self.assertTrue(home_sync.ensure_givenergy(1))
            install = home_sync.store.install(1, GIV)
            self.assertTrue(install.enabled)
            self.assertEqual([job["job"] for job in home_sync.store.jobs(1, GIV)], ["live"])
            # Switched off by the user: left off.
            home_sync.store.save_install(1, registry.get(GIV).manifest, enabled=False)
            self.assertFalse(home_sync.ensure_givenergy(1))
            self.assertFalse(home_sync.store.install(1, GIV).enabled)
