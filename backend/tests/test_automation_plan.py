import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import automation_plan
from app.db import Base
from app.domain.planner import ComfortSettings
from app.integrations.octopus_platform.store import Store
from app.plugins.store import PluginStore
from lifna_energy.sdk import DeviceReading

NOW = datetime(2026, 12, 17, 20, 40, tzinfo=timezone.utc)


class IogPricer:
    def __init__(self, household_id, direction="import"):
        self.direction = direction

    def pence(self, start, end):
        if self.direction == "export":
            return Decimal("15")
        minutes = start.hour * 60 + start.minute
        return Decimal("6.6") if minutes >= 23 * 60 + 30 or minutes < 330 else Decimal("35.85")


class Weather:
    def current(self):
        hours = [(datetime(2026, 12, 17) + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(48)]
        return {"connected": True, "temperature_c": 4.0,
                "hourly": {"time": hours, "temperature_2m": [3.0] * 48,
                           "shortwave_radiation": [300 if 10 <= h % 24 < 14 else 0 for h in range(48)]}}

    def daily_forecast(self):
        return {"available": True, "days": [{"date": "2026-12-18", "mean_c": 3.0, "min_c": 0.0, "max_c": 6.0}]}


class PlanInputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_engine(f"sqlite:///{self.temp.name}/p.db")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        store = PluginStore(self.sessions)
        live = NOW - timedelta(minutes=5)
        store.save_readings(1, "org.lifnaenergy.vaillant", [
            DeviceReading("sys:zone:0", "room_temp_c", 20.0, live, "measured"),
            DeviceReading("sys:zone:1", "room_temp_c", 20.6, live, "measured"),
            DeviceReading("sys:dhw:255", "dhw_temp_c", 45.0, live, "measured"),
        ])
        home = []
        for minutes in range(0, 3 * 24 * 60, 10):
            at = NOW - timedelta(minutes=minutes)
            home.append(DeviceReading("inv", "home_power_w", 400.0, at, "measured"))
            home.append(DeviceReading("inv", "solar_power_w", 3000.0 if at.hour == 12 else 0.0, at, "measured"))
        home.append(DeviceReading("inv", "battery_soc_pct", 55.0, live, "measured"))
        store.save_readings(1, "org.lifnaenergy.givenergy", home)
        Store(1, self.sessions).put("dispatch", {"slots": [{"start": "2026-12-18T11:00:00Z", "end": "2026-12-18T12:00:00Z"}]})

    def tearDown(self):
        self.engine.dispose()
        self.temp.cleanup()

    def test_settings_round_trip(self):
        settings, saved = automation_plan.load_settings(1, self.sessions)
        self.assertFalse(saved)
        self.assertEqual(settings.target_c, 20.5)
        event = {"kind": "happy_hour", "start": "2026-12-19T13:00:00+00:00", "end": "2026-12-19T14:00:00+00:00"}
        automation_plan.save_settings(1, ComfortSettings(target_c=21.0, events=(event,)), self.sessions)
        settings, saved = automation_plan.load_settings(1, self.sessions)
        self.assertTrue(saved)
        self.assertEqual(settings.target_c, 21.0)
        view = automation_plan.settings_view(settings, saved, NOW)
        self.assertEqual(view["events"], [event])
        self.assertEqual(automation_plan.settings_view(settings, saved, NOW + timedelta(days=3))["events"], [])
        self.assertEqual(automation_plan.households_with_settings(self.sessions), [1])

    def test_gathers_readings_prices_and_weather(self):
        with patch("app.heating.OctopusPricer", IogPricer):
            inputs = automation_plan.gather(1, Weather(), NOW, self.sessions)
        self.assertEqual(len(inputs.slots), 48)
        self.assertEqual(inputs.slots[0].start, datetime(2026, 12, 17, 20, 30, tzinfo=timezone.utc))
        self.assertEqual(inputs.room_c, 20.3)
        self.assertEqual(inputs.battery_soc_pct, 55.0)
        self.assertTrue(inputs.hot_water_connected)
        self.assertEqual(inputs.slots[0].import_pence, 35.85)
        self.assertEqual(inputs.slots[0].outdoor_c, 3.0)
        self.assertAlmostEqual(inputs.slots[0].base_kwh, 0.2)  # 400 W for half an hour.
        dispatch = [s for s in inputs.slots if s.ev_dispatch]
        self.assertEqual(len(dispatch), 2)
        noon = next(s for s in inputs.slots if s.start == datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc))
        self.assertGreater(noon.solar_kwh, 0)
        self.assertEqual(inputs.house.source, "assumed")
        self.assertTrue(any("highest output" in note for note in inputs.notes))

    def test_plan_is_logged_and_pruned(self):
        with patch("app.heating.OctopusPricer", IogPricer):
            plan = automation_plan.build_plan(automation_plan.gather(1, Weather(), NOW, self.sessions))
        self.assertTrue(plan["available"])
        automation_plan.log_plan(1, plan, self.sessions)
        rows = Store(1, self.sessions).rows("planner_log")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["slot"], "2026-12-17T20:30:00+00:00")
        automation_plan.prune_log(1, NOW + timedelta(days=31), self.sessions)
        self.assertEqual(Store(1, self.sessions).rows("planner_log"), [])


class SettingsRouteTests(unittest.TestCase):
    @patch("app.main.require_account")
    def test_cooling_target_must_sit_above_heating(self, account):
        from app.main import ComfortSettingsBody, save_comfort_settings
        account.return_value = Mock(id=1)
        with self.assertRaises(HTTPException) as raised:
            save_comfort_settings(ComfortSettingsBody(target_c=22.5, cooling_target_c=23.0), "session")
        self.assertIn("cooling target", raised.exception.detail)

    @patch("app.main.require_account")
    def test_events_are_limited_to_six_hours(self, account):
        from app.main import ComfortSettingsBody, save_comfort_settings
        account.return_value = Mock(id=1)
        body = ComfortSettingsBody(target_c=20.5, events=[{"kind": "saving_session", "start": "2026-12-18T17:00:00Z",
                                                            "end": "2026-12-19T17:00:00Z"}])
        with self.assertRaises(HTTPException):
            save_comfort_settings(body, "session")


if __name__ == "__main__":
    unittest.main()
