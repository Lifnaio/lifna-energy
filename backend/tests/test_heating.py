import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.heating import costs_between, seasonal, summary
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

    def test_seasonal_cop_builds_up_and_splits_by_mode(self):
        result = summary(1, NOW, store=self.store, pricer=FlatPricer())["seasonal"]
        # 1.83 kWh electricity, 6.02 kWh heat; hot water used too little to rate.
        self.assertEqual(result["scop"], round(6.02 / 1.83, 2))
        self.assertFalse(result["complete"])
        self.assertEqual(result["days"], 1)
        self.assertEqual([m["mode"] for m in result["modes"]], ["Heating", "Hot water"])
        self.assertIsNone(result["modes"][1]["scop"])

    def test_seasonal_cop_uses_only_the_last_twelve_months(self):
        old = NOW - timedelta(days=400)
        year_ago = NOW - timedelta(days=364)
        self.store.save_readings(1, P, [
            DeviceReading("hp:heating", "heat_pump_electric_kwh", 100.0, old, "measured"),
            DeviceReading("hp:heating", "heat_pump_heat_kwh", 100.0, old, "measured"),
            DeviceReading("hp:heating", "heat_pump_electric_kwh", 10.0, year_ago, "measured"),
            DeviceReading("hp:heating", "heat_pump_heat_kwh", 40.0, year_ago, "measured"),
        ])
        result = seasonal(1, NOW, self.store)
        self.assertEqual(result["electric_kwh"], 11.8)
        self.assertEqual(result["heat_kwh"], 46.0)
        self.assertEqual(result["days"], 364)
        self.assertFalse(result["complete"])
        self.assertIsNone(seasonal(2, NOW, self.store))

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

    def octopus(self, rates, config=None, valid_to=None):
        """OctopusPricer over a fictional property with one import meter."""
        from unittest import mock
        from app.heating import OctopusPricer
        properties = [{"id": "p1", "moved_in_at": None, "moved_out_at": None, "points": [
            {"mpan": "fictional", "is_export": False, "meters": [],
             "agreements": [{"tariff_code": "TEST", "valid_from": "2026-01-01T00:00:00Z", "valid_to": valid_to}]}]}]
        values = {"config": {"property_id": "p1", **(config or {})}, "properties": properties}
        with mock.patch("app.integrations.octopus_platform.store.Store") as store:
            store.return_value.get.side_effect = lambda kind, default=None: values.get(kind, default)
            store.return_value.rows.return_value = rates
            return OctopusPricer(1)

    def test_octopus_day_night_rates_price_each_half_hour(self):
        from app.heating import _hour_cost
        rates = [{"tariff": "TEST", "kind": kind, "inc_vat": value, "valid_from": "2026-01-01T00:00:00Z", "valid_to": None}
                 for kind, value in [("day", "30"), ("night", "10"), ("standing", "50")]]
        pricer = self.octopus(rates, {"billing_policy": "published-meter", "off_peak_start": "23:30",
                                      "off_peak_end": "05:30", "policy_effective_from": "2026-01-01"})
        self.assertEqual(_hour_cost(pricer, NOW.replace(hour=14, minute=0), 1.0), Decimal("0.30"))
        self.assertEqual(_hour_cost(pricer, NOW.replace(hour=3, minute=0), 1.0), Decimal("0.10"))
        # 05:00-06:00 straddles the 05:30 switch: half at 10p, half at 30p.
        self.assertEqual(_hour_cost(pricer, NOW.replace(hour=6, minute=0), 1.0), Decimal("0.20"))

    def test_time_windowed_rates_and_payment_method_like_intelligent_octopus(self):
        from app.heating import _hour_cost
        day = "2026-12-17T"
        rates = [{"tariff": "TEST", "kind": "standard", "inc_vat": value, "valid_from": day + begin, "valid_to": day + finish,
                  "payment_method": payment}
                 for payment in ("DIRECT_DEBIT", "NON_DIRECT_DEBIT")
                 for begin, finish, value in [("05:30:00Z", "23:30:00Z", "25" if payment == "DIRECT_DEBIT" else "27"),
                                              ("00:00:00Z", "05:30:00Z", "7")]]
        pricer = self.octopus(rates, {"payment_method": "DIRECT_DEBIT"})
        self.assertEqual(_hour_cost(pricer, NOW.replace(hour=14, minute=0), 1.0), Decimal("0.25"))
        self.assertEqual(_hour_cost(pricer, NOW.replace(hour=3, minute=0), 1.0), Decimal("0.07"))
        # Rates downloaded so far end at 23:30 today; tomorrow's hours stay unpriced and say why.
        self.assertIsNone(_hour_cost(pricer, NOW.replace(hour=14) + timedelta(days=1), 1.0))
        explained = pricer.explain()
        self.assertEqual(explained["reason"], "missing_rates")
        self.assertEqual(explained["rates_through"], "2026-12-17T23:30:00+00:00")
        self.assertIn("17 Dec 23:30", explained["message"])

    def test_payment_method_that_matches_no_rate_is_explained(self):
        rates = [{"tariff": "TEST", "kind": "standard", "inc_vat": "25", "valid_from": "2026-01-01T00:00:00Z",
                  "valid_to": None, "payment_method": "DIRECT_DEBIT"}]
        pricer = self.octopus(rates, {"payment_method": "unknown"})
        self.assertIsNone(pricer.pence(NOW - timedelta(minutes=30), NOW))
        self.assertEqual(pricer.explain()["reason"], "payment_method")

    def test_entered_tariff_price_is_used_when_octopus_has_no_rate(self):
        from app.heating import _hour_cost
        fallback = {"tariff_fallbacks": [{"direction": "import", "tariff_code": "TEST", "name": "My tariff",
                                          "start": "2026-12-01", "end": "2026-12-31", "unit_pence": "20"}]}
        pricer = self.octopus([], fallback)
        self.assertEqual(_hour_cost(pricer, NOW.replace(hour=14, minute=0), 1.0), Decimal("0.20"))

    def test_other_meters_account_rates_are_ignored(self):
        from app.heating import _hour_cost
        rates = [{"tariff": "TEST", "kind": "standard", "inc_vat": "25", "valid_from": "2026-01-01T00:00:00Z", "valid_to": None},
                 {"tariff": "TEST", "kind": "standard", "inc_vat": "5", "valid_from": "2026-01-01T00:00:00Z", "valid_to": None,
                  "mpan": "another-meter"}]
        self.assertEqual(_hour_cost(self.octopus(rates), NOW.replace(hour=14, minute=0), 1.0), Decimal("0.25"))

    def test_summary_explains_unpriced_hours(self):
        pricer = self.octopus([])
        result = summary(1, NOW, store=self.store, pricer=pricer)
        self.assertEqual(result["pricing"]["reason"], "no_rates")
        self.assertIsNone(summary(1, NOW, store=self.store, pricer=FlatPricer())["pricing"])

    def test_no_heat_pump_data(self):
        self.assertEqual(summary(2, NOW, store=self.store, pricer=FlatPricer()), {"connected": False})


class TemperatureSeriesTests(unittest.TestCase):
    def test_averages_rooms_into_quarter_hours(self):
        from datetime import datetime, timezone
        from app.heating import temperatures

        class FakeStore:
            def readings_between(self, household_id, metrics, start, end):
                at = datetime(2026, 12, 17, 15, 7, tzinfo=timezone.utc)
                return [{"metric": "room_temp_c", "value": 20.0, "observed_at": at},
                        {"metric": "room_temp_c", "value": 21.0, "observed_at": at},
                        {"metric": "room_setpoint_c", "value": 21.0, "observed_at": at},
                        {"metric": "outdoor_temp_c", "value": 4.5, "observed_at": at}]
        result = temperatures(1, datetime(2026, 12, 17, 16, tzinfo=timezone.utc), FakeStore())
        self.assertEqual(result["points"], [{"at": "2026-12-17T15:00:00+00:00", "inside": 20.5, "target": 21.0, "outdoor": 4.5}])
