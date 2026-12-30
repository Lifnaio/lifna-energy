import gzip
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from lifna_energy.sdk import DeviceReading

from app import control, home_move, home_sync
from app.db import Base, PluginCredential, PluginInstall, PluginStateRecord, ProviderRecord, ReadingRecord, SettingRecord
from app.local_secrets import decrypt, encrypt
from app.plugins.store import PluginStore

GIV, VAILLANT = "org.lifnaenergy.givenergy", "org.lifnaenergy.vaillant"
URL = "https://cloud.example.com"
START = datetime(2026, 12, 1, tzinfo=timezone.utc)
CLOUD, HOME = 7, 1


def database():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


class TwoInstalls(unittest.TestCase):
    """One database plays the home install, another the cloud, each with its own encryption key."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original = (home_sync.SessionLocal, home_sync.store)
        self.home, self.cloud = database(), database()
        self.keys = {id(s): Fernet.generate_key().decode() for s in (self.home, self.cloud)}
        self.settings = mock.Mock(credentials_key_path=Path(self.tmp.name) / "key", allow_live_commands=True)
        for target in ("app.home_sync.get_settings", "app.home_move.get_settings", "app.local_secrets.get_settings",
                       "app.control.get_settings"):
            mock.patch(target, return_value=self.settings).start()
        mock.patch("app.home_move.time.sleep").start()
        mock.patch.object(home_move, "PAGE", 10).start()
        mock.patch.object(home_move.export_rows, "__defaults__", (10,)).start()
        self.fill_cloud()
        self.fill_home()

    def tearDown(self):
        mock.patch.stopall()
        home_sync.SessionLocal, home_sync.store = self.original
        self.tmp.cleanup()

    def use(self, sessions):
        home_sync.SessionLocal, home_sync.store = sessions, PluginStore(sessions)
        self.settings.credentials_key = self.keys[id(sessions)]
        self.settings.home_assistant_auth = sessions is self.home

    def setting(self, sessions, key):
        with sessions() as db:
            row = db.get(SettingRecord, key)
            return row.value if row else None

    def fill_cloud(self):
        self.use(self.cloud)
        path = self.settings.credentials_key_path
        home_sync.store.save_readings(CLOUD, VAILLANT, [
            DeviceReading("hp", "flow_temp_c", 30.0 + n, START + timedelta(minutes=n)) for n in range(25)])
        home_sync.store.save_readings(CLOUD, GIV, [DeviceReading("inv", "battery_soc_pct", 50.0, START, "measured")])
        home_sync.store.save_readings(99, VAILLANT, [DeviceReading("hp", "flow_temp_c", 1.0, START)])  # Someone else's.
        with self.cloud() as db:
            db.add_all([SettingRecord(key=f"onboarding:{CLOUD}", value='{"location": {"latitude": 54.6, "longitude": -2.7}}'),
                        SettingRecord(key=f"comfort:{CLOUD}", value='{"target": 20}'),
                        SettingRecord(key="comfort:99", value='{"target": 9}'),
                        SettingRecord(key=f"octopus_credentials:{CLOUD}", value=encrypt('{"api_key": "octo"}', path)),
                        SettingRecord(key=f"met-office:{CLOUD}", value=json.dumps({"api_key": encrypt("met", path), "state": "ok"})),
                        PluginInstall(household_id=CLOUD, plugin_id=VAILLANT, enabled=True, config='{"country": "gb"}', plugin_version="1", status="{}"),
                        PluginCredential(household_id=CLOUD, plugin_id=VAILLANT, field="password", ciphertext=encrypt("hunter2", path)),
                        PluginStateRecord(household_id=CLOUD, plugin_id=VAILLANT, key="energy_cursor", value='"then"'),
                        *[ProviderRecord(household_id=CLOUD, kind="reading", key=f"k{n:03}", value=json.dumps({"n": n})) for n in range(23)],
                        ProviderRecord(household_id=CLOUD, kind="connection_identity", key="current", value='"me"')])
            db.commit()
        control.save(CLOUD, {"battery_enabled": True, "snapshot": {"settings": {"start": "00:30"}}, "current_plan_id": "p"}, self.cloud)
        control._put_command(CLOUD, {"id": "a", "key": "a", "state": "queued", "action": "set_charge_slot", "created_at": START.isoformat()}, self.cloud)
        control._put_command(CLOUD, {"id": "b", "key": "b", "state": "acknowledged", "action": "set_charge_slot", "created_at": START.isoformat()}, self.cloud)
        self.pairing = home_sync.create_pairing(CLOUD)
        self.token = home_move.create_code(CLOUD)

    def fill_home(self):
        self.use(self.home)
        path = self.settings.credentials_key_path
        home_sync.store.save_readings(HOME, GIV, [DeviceReading("inv", "battery_soc_pct", 51.0, START, "measured"),
                                                  DeviceReading("inv", "battery_soc_pct", 52.0, START + timedelta(minutes=1), "measured")])
        home_sync.store.state(HOME, GIV).put("givtcp_url_found", "http://192.168.1.20:6345")
        with self.home() as db:
            home_sync._put(db, f"home-sync-upload:{HOME}", {"url": URL, "token": encrypt(self.pairing, path), "view_cloud": True})
            db.add(PluginInstall(household_id=HOME, plugin_id=GIV, enabled=True, config='{"source": "homeassistant"}', plugin_version="1", status="{}"))
            db.commit()

    def post(self, url, token, payload, timeout=60):
        """Stand-in for HTTPS: run the cloud endpoint against the cloud database."""
        self.use(self.cloud)
        try:
            path, auth = url.rsplit("/", 1)[1], f"Bearer {token}"
            if path == "finish":
                return home_move.finish(auth)
            answer = home_move.read_account(auth) if path == "account" else home_move.read_rows(home_move.RowsIn(**payload), auth)
            return json.loads(gzip.decompress(answer.body))
        except HTTPException as error:
            raise home_move.MoveRefused(str(error.detail)) from None
        finally:
            self.use(self.home)


class HomeMoveTests(TwoInstalls):
    def test_moves_everything_and_switches_controller(self):
        result = home_move.move(HOME, URL, self.token, self.post)
        self.assertEqual(result, {"readings": 26, "note": None})
        with self.home() as db:
            readings = list(db.scalars(select(ReadingRecord)))
            self.assertEqual({r.household_id for r in readings}, {HOME})
            self.assertEqual(len([r for r in readings if r.plugin_id == VAILLANT]), 25)
            soc = {r.observed_at.minute: r.value for r in readings if r.plugin_id == GIV}
            self.assertEqual(soc, {0: 51.0, 1: 52.0})  # What was read here is kept.
            self.assertEqual(len([r for r in db.scalars(select(ProviderRecord)) if r.kind == "reading"]), 23)
            path = self.settings.credentials_key_path
            self.assertEqual(decrypt(db.get(PluginCredential, (HOME, VAILLANT, "password")).ciphertext, path), "hunter2")
            self.assertTrue(db.get(PluginInstall, (HOME, VAILLANT)).enabled)
            self.assertEqual(db.get(PluginStateRecord, (HOME, VAILLANT, "energy_cursor")).value, '"then"')
        self.assertEqual(decrypt(self.setting(self.home, f"octopus_credentials:{HOME}"), path), '{"api_key": "octo"}')
        self.assertEqual(decrypt(json.loads(self.setting(self.home, f"met-office:{HOME}"))["api_key"], path), "met")
        self.assertEqual(self.setting(self.home, f"comfort:{HOME}"), '{"target": 20}')
        self.assertIsNone(self.setting(self.home, "comfort:99"))
        self.assertIsNone(home_sync.cloud_view(HOME))  # Shows its own data from now on.

        # One controller: off here until chosen, and off in the cloud with its pairing gone.
        here = control.load(HOME, self.home)
        self.assertFalse(here["battery_enabled"])
        self.assertEqual(here["snapshot"], {"settings": {"start": "00:30"}})
        self.assertEqual({c["id"]: c["state"] for c in control.commands(HOME, self.home)}, {"a": "cancelled", "b": "acknowledged"})
        self.assertFalse(control.load(CLOUD, self.cloud)["battery_enabled"])
        self.assertEqual(home_move.status_here(HOME)["state"], "done")
        self.use(self.cloud)
        self.assertFalse(home_sync.pairing_status(CLOUD)["paired"])
        self.assertFalse(home_sync.store.install(CLOUD, VAILLANT).enabled)
        self.assertIsNotNone(home_move.moved_at(CLOUD))
        with self.assertRaises(HTTPException):
            home_move.household_for_code(f"Bearer {self.token}")  # Used up.
        with self.cloud() as db:
            self.assertEqual(len(list(db.scalars(select(ReadingRecord)))), 27)  # Nothing deleted.

    def test_interrupted_move_changes_nothing_and_can_be_repeated(self):
        calls = []

        def drops(url, token, payload, timeout=60):
            calls.append(url)
            if len(calls) > 3:
                raise ConnectionError("Could not reach the cloud app: offline.")
            return self.post(url, token, payload)
        with self.assertRaises(ConnectionError):
            home_move.move(HOME, URL, self.token, drops)
        self.assertIsNotNone(home_sync.cloud_view(HOME))
        self.assertIsNone(self.setting(self.home, f"octopus_credentials:{HOME}"))
        self.assertTrue(control.load(CLOUD, self.cloud)["battery_enabled"])
        self.assertEqual(home_move.move(HOME, URL, self.token, self.post)["readings"], 26)

    def test_failed_switch_rolls_back(self):
        def bad_login(url, token, payload, timeout=60):
            answer = self.post(url, token, payload)
            if url.endswith("/account"):
                answer["logins"]["plugins"][0][2] = "damaged"
            return answer
        with self.assertRaises(Exception):
            home_move.move(HOME, URL, self.token, bad_login)
        self.assertIsNotNone(home_sync.cloud_view(HOME))
        self.assertIsNone(self.setting(self.home, f"comfort:{HOME}"))

    def test_takes_over_even_if_the_cloud_cannot_be_told(self):
        def no_finish(url, token, payload, timeout=60):
            if url.endswith("/finish"):
                raise ConnectionError("Could not reach the cloud app.")
            return self.post(url, token, payload)
        self.assertIsNotNone(home_move.move(HOME, URL, self.token, no_finish)["note"])
        self.assertIsNone(home_sync.cloud_view(HOME))
        self.assertIn("could not be told", home_move.status_here(HOME)["note"])

    def test_refuses_to_mix_octopus_accounts(self):
        with self.home() as db:
            db.add(ProviderRecord(household_id=HOME, kind="connection_identity", key="current", value='"other"'))
            db.commit()
        with self.assertRaisesRegex(ValueError, "different Octopus account"):
            home_move.move(HOME, URL, self.token, self.post)

    def test_codes(self):
        self.use(self.cloud)
        for bad in (self.pairing, "x" * 43, ""):  # A pairing code can never read logins.
            with self.assertRaises(HTTPException):
                home_move.household_for_code(f"Bearer {bad}")
        with self.assertRaises(HTTPException):
            home_sync.household_for_token(f"Bearer {self.token}")
        newer = home_move.create_code(CLOUD)
        with self.assertRaises(HTTPException):
            home_move.household_for_code(f"Bearer {self.token}")
        with mock.patch.object(home_move, "_now", return_value=datetime.now(timezone.utc) + timedelta(hours=3)):
            with self.assertRaises(HTTPException):
                home_move.household_for_code(f"Bearer {newer}")
        self.assertNotIn("hunter2", json.dumps(home_move.export_account(CLOUD, newer)))
        with self.assertRaisesRegex(ValueError, "pairing code"):
            home_move.split_code("lifna1.abc.def")
        self.assertEqual(home_move.split_code("lifnamove1.aHR0cHM6Ly9jbG91ZC5leGFtcGxlLmNvbQ." + newer), (URL, newer))


class LocalControlTests(TwoInstalls):
    """Battery control by a Home Assistant copy with no cloud."""

    def queue(self):
        now = datetime.now(timezone.utc)
        PluginStore(self.home).save_readings(HOME, GIV, [DeviceReading("inv", "battery_soc_pct", 50.0, now, "measured")])
        control.set_enabled(HOME, True, self.home)
        control.queue(HOME, "set_charge_slot", {"start": "23:30", "finish": "05:30", "target_pct": 90}, key="k",
                      expires_at=(now + timedelta(hours=1)).isoformat(), sessions=self.home)

    def run_with(self, controller):
        with mock.patch("app.givtcp_control.execute", side_effect=controller) as execute:
            return home_sync.run_local_commands(HOME, controller_for=lambda _h: object()), execute.call_count

    @staticmethod
    def worked(_controller, _command, _snapshot):
        return {"state": "acknowledged", "detail": "ok", "readback": {}, "snapshot": {"start": "00:30"}}

    def test_never_controls_while_paired(self):
        self.queue()
        self.assertEqual(self.run_with(self.worked), (0, 0))
        gate = control.gate(HOME, sessions=self.home)
        self.assertEqual(gate["blocked_by"], "agent")
        self.assertIn("paired with a cloud account", gate["reason"])

    def test_controls_directly_once_unpaired(self):
        home_sync.remove_upload(HOME)
        self.queue()
        self.assertTrue(control.gate(HOME, sessions=self.home)["open"])
        self.assertEqual(self.run_with(self.worked), (1, 1))
        self.assertEqual(control.commands(HOME, self.home)[0]["state"], "acknowledged")
        self.assertEqual(control.load(HOME, self.home)["snapshot"]["settings"], {"start": "00:30"})
        self.assertEqual(self.run_with(self.worked), (0, 0))

    def test_closed_when_not_allowed_or_givtcp_unknown(self):
        home_sync.remove_upload(HOME)
        self.queue()
        self.settings.allow_live_commands = False
        self.assertEqual(self.run_with(self.worked), (0, 0))
        self.assertIn("Configuration tab", control.gate(HOME, sessions=self.home)["reason"])
        self.settings.allow_live_commands = True
        home_sync.store.state(HOME, GIV).put("givtcp_url_found", None)
        self.assertIn("GivTCP's REST address", control.gate(HOME, sessions=self.home)["reason"])


if __name__ == "__main__":
    unittest.main()
