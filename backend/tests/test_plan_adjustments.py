import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import household_profile, optimiser_service
from app import plan_adjustments as pa
from app.db import Base
from app.plugins.store import PluginStore
from lifna_energy.sdk import DeviceReading

NOW = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


class AdjustmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        engine = create_engine(f"sqlite:///{self.temp.name}/p.db")
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, expire_on_commit=False)

    def tearDown(self):
        self.temp.cleanup()

    def test_validates_and_replaces_same_kind(self):
        with self.assertRaises(ValueError):
            pa.add(1, "secondary_heat", {"heat_source": "log burner", "from": "5pm", "to": "11pm"}, sessions=self.sessions)
        with self.assertRaises(ValueError):
            pa.add(1, "switch_off_heat_pump", {}, sessions=self.sessions)
        pa.add(1, "priority_room", {"room": "Bedroom"}, "The bedroom is always cold", sessions=self.sessions)
        pa.add(1, "priority_room", {"room": "bedroom"}, sessions=self.sessions)
        pa.add(1, "thermostats_held_open", {"source": "Meross"}, sessions=self.sessions)
        kinds = [(a["kind"], a["params"], a["status"]) for a in pa.load(1, self.sessions)]
        self.assertEqual(kinds, [("priority_room", {"room": "bedroom"}, "pending"),
                                 ("thermostats_held_open", {"source": "meross"}, "pending")])
        self.assertEqual(pa.active(1, self.sessions), [])
        self.assertEqual(pa.load(2, self.sessions), [])

    def test_only_approved_adjustments_are_active(self):
        first = pa.add(1, "priority_room", {"room": "Bedroom"}, sessions=self.sessions)["adjustment"]
        pa.approve(1, first["id"], sessions=self.sessions)
        self.assertEqual([a["id"] for a in pa.active(1, self.sessions)], [first["id"]])
        # A new suggestion for the same room waits; the approved one stays in force until it is approved.
        second = pa.add(1, "priority_room", {"room": "Main bedroom"}, sessions=self.sessions)["adjustment"]
        self.assertEqual([a["id"] for a in pa.active(1, self.sessions)], [first["id"]])
        self.assertEqual([a["id"] for a in pa.pending(1, self.sessions)], [second["id"]])
        self.assertFalse(pa.add(1, "priority_room", {"room": "Bedroom"}, sessions=self.sessions)["saved"])

    def test_closing_an_approved_adjustment_keeps_it_in_use(self):
        item = pa.add(1, "thermostats_held_open", {"source": "meross"}, sessions=self.sessions)["adjustment"]
        with self.assertRaises(ValueError):
            pa.close(1, item["id"], self.sessions)  # still waiting for approval
        pa.approve(1, item["id"], sessions=self.sessions)
        pa.close(1, item["id"], self.sessions)
        self.assertEqual([a["id"] for a in pa.active(1, self.sessions)], [item["id"]])
        self.assertTrue(pa.view(1, self.sessions)["approved"][0]["closed"])
        pa.remove(1, item["id"], self.sessions)
        self.assertEqual(pa.active(1, self.sessions), [])

    def test_assistant_can_withdraw_only_its_pending_suggestions(self):
        item = pa.add(1, "thermostats_held_open", {"source": "meross"}, sessions=self.sessions)["adjustment"]
        pa.approve(1, item["id"], sessions=self.sessions)
        with self.assertRaises(ValueError):
            pa.withdraw(1, item["id"], self.sessions)
        other = pa.add(1, "priority_room", {"room": "Bedroom"}, sessions=self.sessions)["adjustment"]
        pa.withdraw(1, other["id"], self.sessions)
        self.assertEqual([a["id"] for a in pa.load(1, self.sessions)], [item["id"]])

    def test_adjustments_saved_before_approval_existed_wait_for_approval(self):
        import json
        from app.db import SettingRecord
        with self.sessions() as db:
            db.add(SettingRecord(key="plan_adjustments:1", value=json.dumps([
                {"id": "old1", "kind": "priority_room", "params": {"room": "Bedroom"}, "note": None, "created_at": "x"}])))
            db.commit()
        self.assertEqual(pa.active(1, self.sessions), [])
        self.assertEqual(pa.view(1, self.sessions)["pending"][0]["id"], "old1")

    def test_remove(self):
        item = pa.add(1, "priority_room", {"room": "Bedroom"}, sessions=self.sessions)["adjustment"]
        pa.remove(1, item["id"], self.sessions)
        self.assertEqual(pa.load(1, self.sessions), [])
        with self.assertRaises(ValueError):
            pa.remove(1, "nope", self.sessions)

    def test_secondary_heat_window_wraps_midnight_in_uk_time(self):
        adj = [{"kind": "secondary_heat", "params": {"heat_source": "log burner", "room": None, "from": "18:00", "to": "01:00"}}]
        self.assertTrue(pa.in_secondary_heat(datetime(2026, 12, 18, 19, tzinfo=timezone.utc), adj))
        self.assertTrue(pa.in_secondary_heat(datetime(2026, 12, 19, 0, 30, tzinfo=timezone.utc), adj))
        self.assertFalse(pa.in_secondary_heat(datetime(2026, 12, 18, 12, tzinfo=timezone.utc), adj))
        # In summer UK time is an hour ahead: 17:30 UTC is 18:30 BST.
        self.assertTrue(pa.in_secondary_heat(datetime(2026, 7, 1, 17, 30, tzinfo=timezone.utc), adj))

    def test_priority_room_only_lowers_comfort_temperature(self):
        adj = [{"kind": "priority_room", "params": {"room": "bedroom"}}]
        self.assertEqual(pa.comfort_room_c(20.5, [("Main bedroom", 17.8), ("Lounge", 21.0)], adj)[0], 17.8)
        self.assertEqual(pa.comfort_room_c(20.5, [("Main bedroom", 21.5)], adj), (20.5, None))
        self.assertEqual(pa.comfort_room_c(20.5, [("Lounge", 17.0)], adj), (20.5, None))

    def test_house_state_judges_comfort_by_cold_priority_room(self):
        store = PluginStore(self.sessions)
        live = NOW - timedelta(minutes=5)
        store.save_readings(1, "org.lifnaenergy.vaillant", [DeviceReading("sys:zone:0", "room_temp_c", 21.0, live, "measured")])
        store.save_readings(1, "org.lifnaenergy.meross", [DeviceReading("bed1", "room_temp_c", 17.6, live, "measured"),
                                                         DeviceReading("bed1", "room_setpoint_c", 26.0, live, "measured")])
        store.state(1, "org.lifnaenergy.meross").put("device_labels", {"bed1": "Bedroom"})
        self.assertEqual(optimiser_service.house_state(1, NOW, self.sessions)[0].room_c, 21.0)
        item = pa.add(1, "priority_room", {"room": "bedroom"}, sessions=self.sessions)["adjustment"]
        self.assertEqual(optimiser_service.house_state(1, NOW, self.sessions)[0].room_c, 21.0)  # Not approved yet.
        pa.approve(1, item["id"], sessions=self.sessions)
        state, info = optimiser_service.house_state(1, NOW, self.sessions)
        self.assertEqual(state.room_c, 17.6)
        self.assertIn("Bedroom", info["adjustment_notes"][0])

    def test_profile_ignores_held_open_setpoints(self):
        store = PluginStore(self.sessions)
        store.save_readings(1, "org.lifnaenergy.meross", [
            DeviceReading("bed1", "room_temp_c", 19.0, NOW - timedelta(hours=h), "measured") for h in range(1, 10)]
            + [DeviceReading("bed1", "room_setpoint_c", 26.0, NOW - timedelta(hours=11), "measured")])
        self.assertEqual(household_profile.build(1, None, NOW, self.sessions)["rooms"][0]["share_below_target_pct"], 100)
        item = pa.add(1, "thermostats_held_open", {"source": "meross"}, sessions=self.sessions)["adjustment"]
        pa.approve(1, item["id"], sessions=self.sessions)
        profile = household_profile.build(1, None, NOW, self.sessions)
        self.assertNotIn("share_below_target_pct", profile["rooms"][0])
        self.assertIn("setpoint_ignored", profile["rooms"][0])
        self.assertEqual(profile["plan_adjustments"][0]["kind"], "thermostats_held_open")


if __name__ == "__main__":
    unittest.main()


class PlanNotesTests(unittest.TestCase):
    def test_plan_lists_active_adjustments(self):
        from unittest.mock import patch
        from app import automation_plan
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        engine = create_engine(f"sqlite:///{temp.name}/p.db")
        Base.metadata.create_all(engine)
        sessions = sessionmaker(engine, expire_on_commit=False)
        item = pa.add(1, "secondary_heat", {"heat_source": "log burner", "room": "lounge", "from": "17:00", "to": "23:00"},
                      sessions=sessions)["adjustment"]
        pa.add(1, "priority_room", {"room": "bedroom"}, sessions=sessions)
        pa.approve(1, item["id"], sessions=sessions)
        with patch.object(optimiser_service, "plan", return_value={"available": True, "notes": [], "would_send": []}), \
                patch("app.control.gate", return_value={"open": False, "reason": "practice"}):
            plan = automation_plan.plan_for(1, None, NOW, sessions)
        self.assertEqual([a["kind"] for a in plan["adjustments"]], ["secondary_heat"])
        self.assertEqual([a["kind"] for a in plan["suggested_adjustments"]], ["priority_room"])
        self.assertTrue(plan["notes"][0].startswith("From your notes: A log burner in the lounge heats the home 17:00–23:00"))
        self.assertEqual(plan["control"]["battery"], "practice")
