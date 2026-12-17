import unittest
from datetime import datetime, timedelta, timezone

from app.advice import build, price_windows

NOW = datetime(2026, 12, 17, 19, 0, tzinfo=timezone.utc)


def iog_schedule():
    """Intelligent Octopus Go: 7p from 00:00–05:30 and 23:30–24:00, 27p otherwise."""
    start = datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc)
    def slot(a, b, pence):
        return {"start": (start + timedelta(minutes=a)).isoformat(), "end": (start + timedelta(minutes=b)).isoformat(),
                "pence": pence, "source": "supplier"}
    return [slot(0, 330, "7.00"), slot(330, 1410, "27.00"), slot(1410, 1440, "7.00")]


def overview(current="27.00"):
    return {"costs": {"available": True, "net_gbp": "3.21", "import_gbp": "2.80", "standing_gbp": "0.51",
                      "export_gbp": "0.10", "import_kwh": "15.8", "complete": False, "to": NOW.isoformat()},
            "tariff_details": [{"direction": "import", "current_pence": current, "schedule": iog_schedule()}]}


def heating(temp=20.0, target=20.5):
    return {"connected": True, "zones": [{"name": "Home", "temperature_c": temp, "target_c": target, "stale": False}],
            "outdoor": {"value": 4.0}, "hot_water": {"temperature": {"value": 48}}, "days": [{"modes": []}]}


def battery(soc=46, discharge=9.9):
    return {"connected": True, "values": {"battery_soc_pct": soc, "battery_discharge_today_kwh": discharge}}


def daily(min_c=1.0, max_c=7.0, sunshine=1.0):
    return {"available": True, "days": [{"date": "2026-12-18", "min_c": min_c, "max_c": max_c, "sunshine_hours": sunshine}]}


class PriceWindowTests(unittest.TestCase):
    def test_joins_overnight_slot(self):
        windows = price_windows(iog_schedule())
        self.assertEqual(windows["cheap_label"], "23:30–05:30")
        self.assertEqual(windows["cheap_pence"], 7.0)
        self.assertEqual(windows["high_pence"], 27.0)

    def test_all_day_peak_is_not_named(self):
        self.assertIsNone(price_windows(iog_schedule())["peak_label"])

    def test_short_evening_peak_is_named(self):
        start = datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc)
        def slot(a, b, pence):
            return {"start": (start + timedelta(hours=a)).isoformat(), "end": (start + timedelta(hours=b)).isoformat(), "pence": pence}
        windows = price_windows([slot(0, 2, "12"), slot(2, 5, "6"), slot(5, 16, "20"), slot(16, 19, "38"), slot(19, 24, "20")])
        self.assertEqual(windows["peak_label"], "16:00–19:00")
        self.assertEqual(windows["cheap_label"], "02:00–05:00")

    def test_flat_tariff_has_no_cheap_window(self):
        flat = [{"start": s["start"], "end": s["end"], "pence": "24.5"} for s in iog_schedule()]
        self.assertTrue(price_windows(flat)["flat"])


class AdviceTests(unittest.TestCase):
    def test_comfort_cost_and_price(self):
        result = build(heating=heating(), battery=battery(), overview=overview(), weather={}, daily=daily(), now=NOW)
        self.assertEqual(result["comfort"]["state"], "comfortable")
        self.assertEqual(result["comfort"]["season"], "heating")
        self.assertEqual(result["cost"]["net_gbp"], 3.21)
        self.assertEqual(result["price"]["level"], "peak")
        self.assertEqual(result["price"]["cheap_label"], "23:30–05:30")

    def test_suggestions_from_real_data(self):
        ids = [s["id"] for s in build(heating=heating(), battery=battery(), overview=overview(), weather={},
                                       daily=daily(), now=NOW)["suggestions"]]
        self.assertIn("battery-cheap-slot", ids)
        self.assertIn("hot-water-cheap-slot", ids)
        self.assertIn("pre-heat", ids)
        self.assertIn("octopus-events", ids)
        self.assertNotIn("sunny-loads", ids)

    def test_battery_saving_uses_todays_discharge(self):
        first = build(heating=heating(), battery=battery(discharge=5.0), overview=overview(), weather={}, daily=daily(), now=NOW)
        tip = next(s for s in first["suggestions"] if s["id"] == "battery-cheap-slot")
        self.assertEqual(tip["saving_gbp"], 1.0)  # 5 kWh × (27p − 7p)
        self.assertIn("100%", tip["title"])

    def test_sunny_tomorrow_leaves_room_for_solar(self):
        result = build(heating=heating(), battery=battery(), overview=overview(), weather={}, daily=daily(sunshine=6), now=NOW)
        tip = next(s for s in result["suggestions"] if s["id"] == "battery-cheap-slot")
        self.assertIn("80%", tip["title"])
        self.assertIn("sunny-loads", [s["id"] for s in result["suggestions"]])

    def test_empty_battery_at_peak_comes_first(self):
        result = build(heating=heating(), battery=battery(soc=8), overview=overview(), weather={}, daily=daily(), now=NOW)
        self.assertEqual(result["suggestions"][0]["id"], "battery-empty-at-peak")

    def test_lifna_target_replaces_the_heat_pump_target(self):
        # Vaillant zones are set high so the floor loops stay open; the target set in lifnaEnergy counts.
        settings = {"target_c": 20.5, "band_c": 0.5, "cooling_enabled": True, "cooling_target_c": 23.0}
        result = build(heating=heating(temp=20.3, target=26.0), battery=battery(), overview=overview(), weather={},
                       daily=daily(), now=NOW, settings=settings)
        self.assertEqual(result["comfort"]["state"], "comfortable")
        self.assertEqual(result["comfort"]["target_c"], 20.5)
        self.assertEqual(result["comfort"]["target_source"], "lifna")

    def test_too_warm_and_too_cool(self):
        warm = build(heating=heating(temp=22.0), battery={}, overview={}, weather={}, daily={}, now=NOW)
        self.assertEqual(warm["comfort"]["state"], "warm")
        self.assertIn("too-warm", [s["id"] for s in warm["suggestions"]])
        cool = build(heating=heating(temp=18.5), battery={}, overview={}, weather={}, daily={}, now=NOW)
        self.assertEqual(cool["suggestions"][0]["id"], "too-cool")

    def test_cooling_in_summer(self):
        hot = heating(temp=24.0, target=23.0)
        hot["outdoor"] = {"value": 27.0}
        summer = NOW.replace(month=7)
        result = build(heating=hot, battery={}, overview={}, weather={},
                       daily={"available": True, "days": [{"date": "2026-07-18", "min_c": 16, "max_c": 29, "sunshine_hours": 9}]},
                       now=summer)
        self.assertEqual(result["comfort"]["season"], "cooling")
        ids = [s["id"] for s in result["suggestions"]]
        self.assertIn("pre-cool", ids)
        self.assertNotIn("too-warm", ids)

    def test_nothing_connected(self):
        result = build(heating={"connected": False}, battery={"connected": False}, overview={}, weather={}, daily={}, now=NOW)
        self.assertEqual(result["comfort"]["state"], "unknown")
        self.assertFalse(result["cost"]["available"])
        self.assertIsNone(result["price"])
        self.assertEqual(result["suggestions"], [])


if __name__ == "__main__":
    unittest.main()
