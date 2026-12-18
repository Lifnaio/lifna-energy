import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import household_profile as hp
from app.db import Base
from app.plugins.store import PluginStore
from lifna_energy.sdk import DeviceReading

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)  # 09:00 in London in winter


def hours_back(n):
    return NOW - timedelta(hours=n)


class ScheduleTests(unittest.TestCase):
    def test_joins_hours_and_wraps_overnight(self):
        profile = [18.0] * 6 + [20.5] * 16 + [18.0] * 2
        self.assertEqual(hp.schedule(profile), [{"from": "22:00", "to": "06:00", "c": 18.0},
                                                {"from": "06:00", "to": "22:00", "c": 20.5}])

    def test_missing_hours_are_left_out(self):
        self.assertEqual(hp.schedule([None] * 23 + [19.0]), [{"from": "23:00", "to": "00:00", "c": 19.0}])


class RoomTests(unittest.TestCase):
    def test_learns_schedule_and_time_below_target(self):
        temps, targets = [], []
        for day in range(3):
            for hour in range(24):
                when = datetime(2026, 12, 15 + day, hour, 0, tzinfo=timezone.utc)
                target = 20.5 if 7 <= hour < 22 else 17.0
                targets.append((when, target))
                temps.append((when, target - (1.0 if hour == 7 else 0.0)))
        room = hp.room_summary("Lounge", "meross", temps, targets, cooling_target_c=23.0)
        self.assertEqual(room["learned_target_schedule"], [{"from": "22:00", "to": "07:00", "c": 17.0},
                                                           {"from": "07:00", "to": "22:00", "c": 20.5}])
        self.assertEqual(room["share_below_target_pct"], 4)  # one cold hour in 24
        self.assertEqual(room["share_above_cooling_target_pct"], 0)
        self.assertEqual(room["coldest_hour"], "00:00")


class HotWaterTests(unittest.TestCase):
    def test_finds_morning_showers_outside_reheats(self):
        dhw, energy = [], []
        for day in range(3):
            base = datetime(2026, 12, 15 + day, tzinfo=timezone.utc)
            # Reheat 02:00-03:00 to 50°, showers at 07:00 drop it 8°, steady otherwise.
            for minute in range(0, 24 * 60, 15):
                when = base + timedelta(minutes=minute)
                temp = 42.0 if minute < 120 else 50.0 if minute < 7 * 60 else 42.0
                dhw.append((when, temp))
            energy.append((base + timedelta(hours=3), 1.2, "heat_pump_electric_kwh"))
            energy.append((base + timedelta(hours=3), 3.6, "heat_pump_heat_kwh"))
        summary = hp.hot_water_summary(dhw, energy, days=3, configured_kwh=2.5)
        self.assertEqual(summary["busiest_use_times"][0], {"hour": "07:00", "uses": 3})
        self.assertEqual(summary["uses_per_day"], 1.0)
        self.assertEqual(summary["daily_heat_kwh"], 3.6)
        self.assertEqual(summary["daily_electric_kwh"], 1.2)
        self.assertEqual(summary["reheat_times"][0]["hour"], "02:00")


class CoolingTests(unittest.TestCase):
    def test_counts_warm_days_and_hot_rooms(self):
        outdoor = [(datetime(2026, 7, d, 15, tzinfo=timezone.utc), 26.0 if d < 4 else 19.0) for d in range(1, 8)]
        energy = [(datetime(2026, 7, 2, 15, tzinfo=timezone.utc), 0.8)]
        rooms = [{"room": "Loft", "share_above_cooling_target_pct": 30}, {"room": "Hall", "share_above_cooling_target_pct": 2}]
        summary = hp.cooling_summary(energy, outdoor, rooms, {"season": "auto", "cooling_enabled": True, "cooling_target_c": 23}, 30)
        self.assertEqual(summary["days_above_24c_outdoors"], 3)
        self.assertEqual(summary["days_cooling_ran"], 1)
        self.assertEqual(summary["room_most_often_over_cooling_target"], {"room": "Loft", "share_pct": 30})


class StoredDataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        engine = create_engine(f"sqlite:///{self.temp.name}/p.db")
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, expire_on_commit=False)

    def tearDown(self):
        self.temp.cleanup()

    def test_notes_add_dedupe_and_remove(self):
        self.assertTrue(hp.add_note(1, "  Out at work  weekdays 8 to 5 ", NOW, self.sessions)["saved"])
        self.assertFalse(hp.add_note(1, "Out at work weekdays 8 to 5", NOW, self.sessions)["saved"])
        hp.add_note(1, "Two showers each morning", NOW, self.sessions)
        self.assertEqual([n["text"] for n in hp.notes(1, self.sessions)], ["Out at work weekdays 8 to 5", "Two showers each morning"])
        self.assertEqual(hp.notes(2, self.sessions), [])
        hp.remove_note(1, 1, self.sessions)
        self.assertEqual([n["text"] for n in hp.notes(1, self.sessions)], ["Two showers each morning"])
        with self.assertRaises(ValueError):
            hp.remove_note(1, 5, self.sessions)
        with self.assertRaises(ValueError):
            hp.add_note(1, "   ", NOW, self.sessions)

    def test_setup_answers_become_notes_and_replace_earlier_ones(self):
        hp.add_note(1, "Two showers each morning", NOW, self.sessions)
        answers = {"home_daytime": "out_weekdays", "out_from": "08:30", "out_to": "17:30", "secondary_heat": "log_burner",
                   "secondary_heat_room": "living room", "secondary_heat_from": "18:00", "secondary_heat_to": "22:00",
                   "cold_rooms": "Back bedroom", "showers_per_day": 2, "hot_water_busy": "morning",
                   "thermostats": ["vaillant", "meross"], "thermostats_held_open": True, "cooling": "none"}
        result = hp.save_setup_answers(1, answers, NOW, self.sessions)
        texts = [n["text"] for n in hp.notes(1, self.sessions)]
        self.assertIn("The home is usually empty on weekdays from 08:30 to 17:30.", texts)
        self.assertIn("The home has a log burner in the living room, usually lit from 18:00 to 22:00.", texts)
        self.assertIn("Rooms that run cold: Back bedroom.", texts)
        self.assertIn("Hot water use: about 2 showers a day, mostly in the morning.", texts)
        self.assertIn("Thermostats and controls in the home: Vaillant heat pump controls and Meross smart thermostats.", texts)
        self.assertIn("Some thermostats are left at a high setpoint so their valves stay open.", texts)
        self.assertEqual(texts[-1], "Two showers each morning")  # chat notes are kept
        self.assertEqual(result["saved"], len(texts) - 1)
        self.assertTrue(all(n["source"] == "setup" for n in hp.notes(1, self.sessions)[:-1]))
        self.assertEqual(hp.setup_answers(1, self.sessions), answers)
        # Answering again replaces the earlier setup notes rather than piling up.
        hp.save_setup_answers(1, {"feels": "cold"}, NOW, self.sessions)
        self.assertEqual([n["text"] for n in hp.notes(1, self.sessions)],
                         ["Someone in the home feels the cold.", "Two showers each morning"])
        hp.save_setup_answers(1, {}, NOW, self.sessions)
        self.assertEqual([n["text"] for n in hp.notes(1, self.sessions)], ["Two showers each morning"])

    def test_setup_answers_never_create_plan_adjustments(self):
        from app import plan_adjustments
        hp.save_setup_answers(1, {"secondary_heat": "log_burner", "cold_rooms": "Bedroom 2", "thermostats_held_open": True},
                              NOW, self.sessions)
        self.assertEqual(plan_adjustments.load(1, self.sessions), [])

    def test_profile_uses_every_thermostat(self):
        store = PluginStore(self.sessions)
        store.save_readings(1, "org.lifnaenergy.vaillant", [
            DeviceReading("sys:zone:0", "room_temp_c", 20.0 + (h % 2) * 0.2, hours_back(h), "measured") for h in range(1, 30)])
        store.save_readings(1, "org.lifnaenergy.meross", [
            DeviceReading("bedroom", "room_temp_c", 18.0, hours_back(h), "measured") for h in range(1, 30)]
            + [DeviceReading("bedroom", "room_setpoint_c", 18.5, hours_back(30), "measured")])
        hp.add_note(1, "Bedroom only used at night", NOW, self.sessions)
        profile = hp.build(1, None, NOW, self.sessions)
        self.assertEqual({r["source"] for r in profile["rooms"]}, {"vaillant", "meross"})
        bedroom = next(r for r in profile["rooms"] if r["source"] == "meross")
        self.assertEqual(bedroom["share_below_target_pct"], 0)
        self.assertEqual(profile["household_notes"][0]["text"], "Bedroom only used at night")
        self.assertIn("hot_water", profile)
        self.assertIn("cooling", profile)


if __name__ == "__main__":
    unittest.main()
