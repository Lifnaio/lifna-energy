import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import control
from app.db import Base
from app.givtcp_control import CommandError, GivTcpController, current_settings, execute
from app.plugins.store import PluginStore
from lifna_energy.sdk import DeviceReading

NOW = datetime(2026, 12, 17, 21, 0, tzinfo=timezone.utc)


def plan(target=90, export=False):
    actions = [
        {"kind": "battery", "mode": "cover", "start": "2026-12-17T21:00:00+00:00", "end": "2026-12-17T23:30:00+00:00",
         "reason": "Run the house."},
        {"kind": "battery", "mode": "charge", "target_pct": target, "start": "2026-12-17T23:30:00+00:00",
         "end": "2026-12-18T05:30:00+00:00", "reason": "Charge at 6.6p."},
    ]
    if export:
        actions.append({"kind": "battery", "mode": "export", "target_pct": None, "start": "2026-12-18T17:00:00+00:00",
                        "end": "2026-12-18T18:00:00+00:00", "reason": "Saving Session."})
    return {"available": True, "actions": actions}


class GateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_engine(f"sqlite:///{self.temp.name}/c.db")
        Base.metadata.create_all(self.engine)
        self.s = sessionmaker(self.engine, expire_on_commit=False)
        PluginStore(self.s).save_readings(1, "org.lifnaenergy.givenergy", [
            DeviceReading("inv", "battery_soc_pct", 50.0, NOW - timedelta(minutes=1), "measured")])
        self.settings = patch.object(control, "get_settings", lambda: SimpleNamespace(allow_live_commands=True))
        self.agent = patch.object(control, "_agent_seen", lambda h, sessions=None: NOW - timedelta(minutes=1))
        self.settings.start()
        self.agent.start()

    def tearDown(self):
        self.settings.stop()
        self.agent.stop()
        self.engine.dispose()
        self.temp.cleanup()

    def enable(self):
        control.set_enabled(1, True, self.s)

    def test_closed_until_every_check_passes(self):
        self.assertEqual(control.gate(1, NOW, self.s)["blocked_by"], "enabled")
        self.assertEqual(control.sync_battery(1, plan(), NOW, self.s), [])
        self.enable()
        self.assertTrue(control.gate(1, NOW, self.s)["open"])
        with patch.object(control, "get_settings", lambda: SimpleNamespace(allow_live_commands=False)):
            gate = control.gate(1, NOW, self.s)
            self.assertEqual(gate["blocked_by"], "server")
            self.assertIn("ALLOW_LIVE_COMMANDS", gate["reason"])
        with patch.object(control, "_agent_seen", lambda h, sessions=None: NOW - timedelta(minutes=20)):
            self.assertEqual(control.gate(1, NOW, self.s)["blocked_by"], "agent")
        self.assertEqual(control.gate(1, NOW + timedelta(minutes=30), self.s)["blocked_by"], "agent")
        control.set_paused(1, True, self.s)
        self.assertEqual(control.gate(1, NOW, self.s)["blocked_by"], "not_paused")

    def test_queues_the_next_charge_window_once(self):
        self.enable()
        created = control.sync_battery(1, plan(), NOW, self.s)
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0]["params"], {"start": "23:30", "finish": "05:30", "target_pct": 90})
        self.assertEqual(control.sync_battery(1, plan(), NOW + timedelta(minutes=3), self.s), [])
        # A different target replaces the one not yet sent.
        newer = control.sync_battery(1, plan(target=100), NOW + timedelta(minutes=3), self.s)
        self.assertEqual(newer[0]["params"]["target_pct"], 100)
        states = sorted(c["state"] for c in control.commands(1, self.s))
        self.assertEqual(states, ["queued", "superseded"])

    def test_running_window_is_left_alone(self):
        self.enable()
        self.assertEqual(control.sync_battery(1, plan(), datetime(2026, 12, 18, 1, 0, tzinfo=timezone.utc), self.s), [])

    def test_saving_session_export_waits_for_its_start(self):
        self.enable()
        control.sync_battery(1, plan(export=True), NOW, self.s)
        due = control.due(1, NOW, self.s)
        self.assertEqual([c["action"] for c in due], ["set_charge_slot"])
        later = control.due(1, datetime(2026, 12, 18, 17, 0, tzinfo=timezone.utc), self.s)
        self.assertEqual(later, [])  # The gate needs a fresh agent and battery reading at that time.
        with patch.object(control, "_agent_seen", lambda h, sessions=None: datetime(2026, 12, 18, 16, 59, tzinfo=timezone.utc)), \
                patch.object(control, "_battery_seen", lambda h, sessions=None: datetime(2026, 12, 18, 16, 59, tzinfo=timezone.utc)):
            later = control.due(1, datetime(2026, 12, 18, 17, 0, tzinfo=timezone.utc), self.s)
        self.assertEqual(later[0]["action"], "force_export")
        self.assertEqual(later[0]["params"], {"minutes": 60})

    def test_results_snapshot_and_manual_change(self):
        self.enable()
        control.sync_battery(1, plan(), NOW, self.s)
        sent = control.due(1, NOW, self.s)[0]
        self.assertEqual(control.due(1, NOW, self.s), [])  # Sent once.
        snapshot = {"start": "00:30", "finish": "04:30", "target_pct": 100, "schedule_enabled": True}
        control.record_result(1, sent["id"], "acknowledged", "Read back.", {"target_pct": 90}, snapshot, NOW, self.s)
        state = control.load(1, self.s)
        self.assertEqual(state["snapshot"]["settings"], snapshot)
        later = NOW + timedelta(hours=12)
        self.assertEqual(control.due(1, later, self.s), [])  # Agent and battery readings would be 12 hours old.
        with patch.object(control, "_battery_seen", lambda h, sessions=None: later), \
                patch.object(control, "_agent_seen", lambda h, sessions=None: later):
            # The next night's command expects what lifnaEnergy last set.
            nxt = control.sync_battery(1, {**plan(target=80), "actions": [dict(plan(target=80)["actions"][1],
                                       start="2026-12-18T23:30:00+00:00", end="2026-12-19T05:30:00+00:00")]}, later, self.s)
            self.assertEqual(nxt[0]["params"]["expect_current"], {"start": "23:30", "finish": "05:30", "target_pct": 90})
            sent = control.due(1, later, self.s)[0]
        control.record_result(1, sent["id"], "manual_change", "Changed in the GivEnergy app.", None, None, NOW, self.s)
        state = control.load(1, self.s)
        self.assertTrue(state["paused"])
        self.assertIn("changed outside lifnaEnergy", state["pause_reason"])

    def test_restore_and_turn_off(self):
        self.enable()
        self.assertIsNone(control.request_restore(1, self.s))
        control.save(1, {**control.load(1, self.s), "snapshot": {"taken_at": NOW.isoformat(), "settings": {"start": "00:30"}}}, self.s)
        control.set_enabled(1, False, self.s)
        restore = control.request_restore(1, self.s)
        self.assertEqual(restore["action"], "restore_snapshot")
        # A restore goes out even with battery control off, as long as the server allows control.
        self.assertEqual([c["action"] for c in control.due(1, datetime.now(timezone.utc), self.s)], ["restore_snapshot"])

    def test_sent_without_a_result_fails_after_ten_minutes(self):
        self.enable()
        control.sync_battery(1, plan(), NOW, self.s)
        control.due(1, NOW, self.s)
        control.due(1, NOW + timedelta(minutes=11), self.s)
        command = control.commands(1, self.s)[0]
        self.assertEqual(command["state"], "failed")
        self.assertIn("did not report", command["detail"])

    def test_turning_off_cancels_queued(self):
        self.enable()
        control.sync_battery(1, plan(), NOW, self.s)
        control.set_enabled(1, False, self.s)
        self.assertEqual([c["state"] for c in control.commands(1, self.s)], ["cancelled"])
        self.assertEqual(control.due(1, NOW, self.s), [])


CACHE = {"Control": {"Target_SOC": 100, "Enable_Charge_Schedule": "enable", "Battery_Power_Reserve": 4, "Mode": "Eco"},
         "Timeslots": {"Charge_start_time_slot_1": "23:30:00", "Charge_end_time_slot_1": "05:30:00"}}


class FakeGivTcp:
    def __init__(self, cache=None, answer=None):
        self.cache = json.loads(json.dumps(cache or CACHE))
        self.calls, self.answer = [], answer

    def post(self, url, payload, key):
        command = url.rsplit("/", 1)[1]
        self.calls.append((command, payload, key))
        if command == "setChargeSlot1":
            self.cache["Timeslots"].update(Charge_start_time_slot_1=payload["start"] + ":00", Charge_end_time_slot_1=payload["finish"] + ":00")
        if command == "setChargeTarget":
            self.cache["Control"]["Target_SOC"] = int(payload["chargeToPercent"])
        return self.answer or {"result": f"{command} was a success"}

    def get(self, url, key):
        return self.cache


class GivTcpTests(unittest.TestCase):
    def controller(self, fake):
        return GivTcpController("http://192.168.1.20:6345", "k" * 20, post=fake.post, get=fake.get, settle_seconds=0)

    def test_reads_current_settings(self):
        self.assertEqual(current_settings(CACHE), {"start": "23:30", "finish": "05:30", "target_pct": 100,
                                                   "schedule_enabled": True, "reserve_pct": 4, "mode": "Eco"})

    def test_sets_charge_slot_and_reads_back(self):
        fake = FakeGivTcp()
        result = execute(self.controller(fake), {"action": "set_charge_slot", "params": {"start": "23:30", "finish": "05:00", "target_pct": 80}}, False)
        self.assertEqual(result["state"], "acknowledged")
        self.assertEqual(result["snapshot"]["finish"], "05:30")  # Saved before the first write.
        self.assertEqual([c[0] for c in fake.calls], ["enableChargeSchedule", "setChargeSlot1", "enableChargeTarget", "setChargeTarget"])
        self.assertEqual(fake.calls[1][1], {"start": "23:30", "finish": "05:00", "chargeToPercent": "80"})
        self.assertEqual(fake.calls[0][2], "k" * 20)
        self.assertEqual(result["readback"]["target_pct"], 80)

    def test_manual_change_is_left_alone(self):
        fake = FakeGivTcp()
        command = {"action": "set_charge_slot", "params": {"start": "23:30", "finish": "05:30", "target_pct": 80,
                                                          "expect_current": {"start": "23:30", "finish": "05:30", "target_pct": 90}}}
        result = execute(self.controller(fake), command, True)
        self.assertEqual(result["state"], "manual_change")
        self.assertEqual(fake.calls, [])

    def test_refuses_values_outside_bounds(self):
        fake = FakeGivTcp()
        result = execute(self.controller(fake), {"action": "set_charge_slot", "params": {"start": "23:15", "finish": "05:30", "target_pct": 80}}, True)
        self.assertEqual(result["state"], "failed")
        result = execute(self.controller(fake), {"action": "force_export", "params": {"minutes": 900}}, True)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(fake.calls, [])

    def test_givtcp_refusal_fails_the_command(self):
        fake = FakeGivTcp(answer={"result": "Command not sent: inverter paused"})
        result = execute(self.controller(fake), {"action": "force_export", "params": {"minutes": 60}}, True)
        self.assertEqual(result["state"], "failed")
        self.assertIn("did not accept", result["detail"])

    def test_restore(self):
        fake = FakeGivTcp()
        result = execute(self.controller(fake), {"action": "restore_snapshot", "params": {"settings": {
            "start": "00:30", "finish": "04:30", "target_pct": 100, "schedule_enabled": True}}}, True)
        self.assertEqual(result["state"], "acknowledged")
        self.assertEqual(fake.cache["Timeslots"]["Charge_start_time_slot_1"], "00:30:00")

    def test_only_local_addresses(self):
        with self.assertRaises(Exception):
            GivTcpController("http://8.8.8.8:6345")


class AgentTests(unittest.TestCase):
    def test_run_commands_reports_each_result(self):
        from app import home_sync
        posts = []

        def post(url, token, payload):
            posts.append((url.rsplit("/api/v1/home-sync/", 1)[1], payload))
            if url.endswith("/commands/next"):
                return {"commands": [{"id": "abc", "action": "force_export", "params": {"minutes": 30}}], "snapshot_saved": True}
            return {"state": payload["state"]}
        fake = FakeGivTcp()
        record = {"url": "https://cloud.example", "token": "x"}
        with patch.object(home_sync, "_get", lambda db, key: record), patch.object(home_sync, "decrypt", lambda *a: "t" * 30):
            ran = home_sync.run_commands(1, post=post, controller_for=lambda h: GivTcpController(
                "http://192.168.1.20:6345", post=fake.post, get=fake.get, settle_seconds=0))
        self.assertEqual(ran, 1)
        self.assertEqual(posts[1][0], "commands/abc/result")
        self.assertEqual(posts[1][1]["state"], "acknowledged")
        self.assertEqual(fake.calls[0][:2], ("forceExport", {"duration": "30"}))

    def test_unknown_givtcp_address_fails_cleanly(self):
        from app import home_sync
        posts = []

        def post(url, token, payload):
            posts.append(payload)
            return {"commands": [{"id": "abc", "action": "force_export", "params": {"minutes": 30}}]} if url.endswith("/next") else {}
        with patch.object(home_sync, "_get", lambda db, key: {"url": "https://c.example", "token": "x"}), \
                patch.object(home_sync, "decrypt", lambda *a: "t" * 30):
            home_sync.run_commands(1, post=post, controller_for=lambda h: None)
        self.assertEqual(posts[1]["state"], "failed")
        self.assertIn("GivTCP", posts[1]["detail"])


if __name__ == "__main__":
    unittest.main()
