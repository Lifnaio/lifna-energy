import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.plugins.store import PluginStore
from app.solar import day_series, grid_halfhours, local_midnight, solar_between
from lifna_energy.sdk import DeviceReading

G = "org.lifnaenergy.givenergy"
DEVICE = "inverter:fa2317g419"


class FlatPricer:
    def __init__(self, pence=Decimal("30"), missing_before=None):
        self.value, self.missing_before = pence, missing_before

    def pence(self, start, end):
        return None if self.missing_before and start < self.missing_before else self.value


class SolarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        engine = create_engine(f"sqlite:///{self.temp.name}/s.db")
        Base.metadata.create_all(engine)
        self.engine = engine
        self.store = PluginStore(sessionmaker(engine, expire_on_commit=False))
        self.noon = local_midnight(date(2026, 12, 17)) + timedelta(hours=12)

    def tearDown(self):
        self.engine.dispose()
        self.temp.cleanup()

    def save(self, at, **values):
        self.store.save_readings(1, G, [DeviceReading(DEVICE, metric, value, at, "measured") for metric, value in values.items()])

    def test_one_hour_of_solar_split_between_home_and_export(self):
        # 2 kW of solar for an hour, 500 W of it exported, readings each minute.
        for minute in range(61):
            self.save(self.noon + timedelta(minutes=minute), solar_power_w=2000.0, grid_power_w=-500.0, battery_power_w=-300.0)
        result = solar_between(1, self.noon - timedelta(hours=1), self.noon + timedelta(hours=2), self.store, FlatPricer())
        self.assertEqual(result["generated_kwh"], 2.0)
        self.assertEqual(result["exported_kwh"], 0.5)
        self.assertEqual(result["self_used_kwh"], 1.5)
        self.assertEqual(result["self_use_pct"], 75)
        self.assertEqual(result["battery_charged_kwh"], 0.3)
        self.assertEqual(result["avoided_gbp"], 0.45)  # 1.5 kWh at 30p

    def test_gaps_are_not_filled_and_unpriced_hours_are_reported(self):
        self.save(self.noon, solar_power_w=1000.0, grid_power_w=0.0)
        self.save(self.noon + timedelta(hours=3), solar_power_w=1000.0, grid_power_w=0.0)  # 3 h gap: not counted
        self.save(self.noon + timedelta(hours=3, minutes=30), solar_power_w=0.0, grid_power_w=0.0)
        pricer = FlatPricer(missing_before=self.noon + timedelta(hours=4))
        result = solar_between(1, self.noon - timedelta(hours=1), self.noon + timedelta(hours=5), self.store, pricer)
        self.assertEqual(result["generated_kwh"], 0.0)  # Only the 3 h gap and a 30 min gap: neither counted.
        self.save(self.noon + timedelta(hours=3, minutes=5), solar_power_w=0.0)
        result = solar_between(1, self.noon - timedelta(hours=1), self.noon + timedelta(hours=5), self.store, pricer)
        self.assertAlmostEqual(result["generated_kwh"], 0.08, places=2)  # 1 kW for 5 minutes
        self.assertIsNone(result["avoided_gbp"])
        self.assertGreater(result["unpriced_kwh"], 0)

    def test_without_givenergy_nothing_is_claimed(self):
        self.assertFalse(solar_between(1, self.noon, self.noon + timedelta(hours=1), self.store, FlatPricer())["connected"])

    def test_day_series_averages_five_minute_buckets_and_keeps_totals(self):
        self.save(self.noon, solar_power_w=1000.0, battery_soc_pct=50.0, **{"x-givenergy-solar_today_kwh": 1.0})
        self.save(self.noon + timedelta(minutes=2), solar_power_w=2000.0, **{"x-givenergy-solar_today_kwh": 1.1})
        self.save(self.noon + timedelta(minutes=6), solar_power_w=500.0)
        self.save(self.noon - timedelta(days=1), solar_power_w=10.0)  # yesterday: not in today's graph
        result = day_series(1, date(2026, 12, 17), self.store)
        self.assertTrue(result["available"])
        self.assertEqual([p["solar_power_w"] for p in result["points"]], [1500.0, 500.0])
        self.assertEqual(result["points"][0]["battery_soc_pct"], 50.0)
        self.assertEqual(result["totals"], {"solar_today_kwh": 1.1})
        self.assertEqual(result["first_date"], "2026-12-16")
        self.assertFalse(day_series(1, date(2026, 12, 10), self.store)["available"])

    def test_grid_power_integrates_into_half_hour_import_and_export(self):
        midnight = local_midnight(date(2026, 12, 17))
        for minute in range(0, 61, 5):
            self.save(self.noon + timedelta(minutes=minute, seconds=1), grid_power_w=2000.0 if minute < 30 else -1200.0)
        slots = grid_halfhours(1, midnight, self.noon + timedelta(hours=2), store=self.store)
        first, second = slots[self.noon], slots[self.noon + timedelta(minutes=30)]
        self.assertAlmostEqual(first["import_kwh"], 1.0, places=3)
        self.assertAlmostEqual(first["export_kwh"], 0.0, places=3)
        self.assertAlmostEqual(second["export_kwh"], 0.6, places=3)
