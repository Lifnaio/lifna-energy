import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.heating import costs_between, summary
from app.plugins.store import PluginStore
from lifna_energy.sdk import DeviceReading

NOW = datetime(2026, 12, 17, 15, 40, tzinfo=timezone.utc)
P = "org.lifnaenergy.vaillant"


class FlatPricer:
    def __init__(self, pence=Decimal("25"), missing_before=None):
        self.value, self.missing_before = pence, missing_before

    def pence(self, start, end):
        return None if self.missing_before and start < self.missing_before else self.value


class HeatingSummaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        engine = create_engine(f"sqlite:///{self.temp.name}/h.db")
        Base.metadata.create_all(engine)
        self.engine = engine
        self.store = PluginStore(sessionmaker(engine, expire_on_commit=False))
        live = NOW - timedelta(minutes=5)
        self.store.save_readings(1, P, [
            DeviceReading("sys", "outdoor_temp_c", 7.9, live, "measured"),
            DeviceReading("sys:zone:0", "room_temp_c", 20.5, live, "measured"),
            DeviceReading("sys:zone:0", "room_setpoint_c", 20.0, live, "measured"),
            DeviceReading("sys:dhw:255", "dhw_temp_c", 32.5, live, "measured"),
            DeviceReading("sys:dhw:255", "dhw_setpoint_c", 50.0, live, "measured"),
            DeviceReading("hp", "heat_pump_electric_power_w", 43, live, "measured"),
            # Today (London = UTC in December): two hours of heating, one of hot water.
            DeviceReading("hp:heating", "heat_pump_electric_kwh", 0.33, NOW.replace(hour=15, minute=0), "measured"),
            DeviceReading("hp:heating", "heat_pump_heat_kwh", 1.22, NOW.replace(hour=15, minute=0), "measured"),
            DeviceReading("hp:heating", "heat_pump_electric_kwh", 0.5, NOW.replace(hour=14, minute=0), "measured"),
            DeviceReading("hp:heating", "heat_pump_heat_kwh", 1.8, NOW.replace(hour=14, minute=0), "measured"),
            DeviceReading("hp:domestic_hot_water", "heat_pump_electric_kwh", 0.0, NOW.replace(hour=15, minute=0), "measured"),
            # Ends at midnight: belongs to yesterday.
            DeviceReading("hp:heating", "heat_pump_electric_kwh", 1.0, NOW.replace(hour=0, minute=0), "measured"),
            DeviceReading("hp:heating", "heat_pump_heat_kwh", 3.0, NOW.replace(hour=0, minute=0), "measured"),
        ])
        self.store.state(1, P).put("device_labels", {"sys:zone:0": "Living room"})

    def tearDown(self):
        self.engine.dispose()
        self.temp.cleanup()

    def test_live_values_and_today_totals_with_cop_and_cost(self):
        result = summary(1, NOW, store=self.store, pricer=FlatPricer())
        self.assertTrue(result["connected"])
        self.assertEqual(result["zones"], [{"name": "Living room", "observed_at": (NOW - timedelta(minutes=5)).isoformat(),
                                            "stale": False, "temperature_c": 20.5, "target_c": 20.0}])
        self.assertEqual(result["outdoor"]["value"], 7.9)
        self.assertEqual(result["hot_water"]["target"]["value"], 50.0)
        self.assertEqual(result["power_w"], 43)
        today, yesterday = result["days"][0], result["days"][1]
        self.assertEqual(today["date"], "2026-12-17")
        self.assertEqual(today["electric_kwh"], 0.83)
        self.assertEqual(today["heat_kwh"], 3.02)
        self.assertEqual(today["cop"], 3.64)
        self.assertEqual(today["cost_gbp"], 0.21)  # 0.83 kWh x 25p
        self.assertEqual([m["mode"] for m in today["modes"]], ["Heating"])
        self.assertEqual((yesterday["electric_kwh"], yesterday["cop"], yesterday["cost_gbp"]), (1.0, 3.0, 0.25))
        self.assertIsNone(result["days"][2]["electric_kwh"])

    def test_hours_without_rates_are_unpriced_not_zero(self):
        result = summary(1, NOW, store=self.store, pricer=FlatPricer(missing_before=NOW.replace(hour=14, minute=0)))
        today = result["days"][0]
        self.assertEqual(today["unpriced_kwh"], 0.5)
        self.assertEqual(today["cost_gbp"], 0.08)  # only the 15:00 hour is priced
        self.assertIsNone(result["days"][1]["cost_gbp"])

    def test_stale_live_values_are_flagged_and_power_dropped(self):
        result = summary(1, NOW + timedelta(hours=2), store=self.store, pricer=FlatPricer())
        self.assertTrue(result["outdoor"]["stale"])
        self.assertIsNone(result["power_w"])

    def test_period_costs_for_costs_page(self):
        start = NOW.replace(hour=0, minute=0)
        result = costs_between(1, start, NOW, store=self.store, pricer=FlatPricer())
        self.assertEqual((result["electric_kwh"], result["heat_kwh"], result["cop"], result["cost_gbp"]), (0.83, 3.02, 3.64, 0.21))
        self.assertEqual(result["average_pence"], 25.0)
        self.assertEqual(result["modes"][0]["mode"], "Heating")
        week = costs_between(1, start - timedelta(days=6), NOW, store=self.store, pricer=FlatPricer())
        self.assertEqual(week["electric_kwh"], 1.83)
        self.assertFalse(costs_between(2, start, NOW, store=self.store, pricer=FlatPricer())["connected"])

    def test_real_octopus_pricer_without_octopus_is_unpriced(self):
        from unittest import mock
        from app.heating import OctopusPricer
        with mock.patch("app.integrations.octopus_platform.store.Store") as store:
            store.return_value.get.return_value = None
            store.return_value.rows.return_value = []
            pricer = OctopusPricer(1)
        self.assertIsNone(pricer.pence(NOW - timedelta(minutes=30), NOW))
        result = costs_between(1, NOW.replace(hour=0, minute=0), NOW, store=self.store, pricer=pricer)
        self.assertIsNone(result["cost_gbp"])
        self.assertEqual(result["unpriced_kwh"], 0.83)

    def test_octopus_day_night_rates_price_each_half_hour(self):
        from unittest import mock
        from app.heating import OctopusPricer, _hour_cost
        from app.integrations.octopus_platform.policy import RateIndex
        point = {"mpan": "fictional", "is_export": False, "agreements": [{"tariff_code": "TEST", "valid_from": "2026-01-01", "valid_to": None}]}
        rates = [{"tariff": "TEST", "kind": kind, "inc_vat": value, "valid_from": "2026-01-01", "valid_to": None}
                 for kind, value in [("day", "30"), ("night", "10"), ("standing", "50")]]
        with mock.patch("app.integrations.octopus_platform.store.Store") as store:
            store.return_value.get.return_value = None
            store.return_value.rows.return_value = []
            pricer = OctopusPricer(1)
        pricer.points, pricer.rates = [point], RateIndex(rates)
        pricer.config = {"billing_policy": "published-meter", "off_peak_start": "23:30", "off_peak_end": "05:30",
                         "policy_effective_from": "2026-01-01"}
        self.assertEqual(_hour_cost(pricer, NOW.replace(hour=14, minute=0), 1.0), Decimal("0.30"))
        self.assertEqual(_hour_cost(pricer, NOW.replace(hour=3, minute=0), 1.0), Decimal("0.10"))
        # 05:00-06:00 straddles the 05:30 switch: half at 10p, half at 30p.
        self.assertEqual(_hour_cost(pricer, NOW.replace(hour=6, minute=0), 1.0), Decimal("0.20"))

    def test_no_heat_pump_data(self):
        self.assertEqual(summary(2, NOW, store=self.store, pricer=FlatPricer()), {"connected": False})
