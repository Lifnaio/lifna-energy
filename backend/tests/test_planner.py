import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from app.domain.planner import SLOT, ComfortSettings, HouseModel, PlanInputs, SlotInput, build_plan, classify

NOW = datetime(2026, 12, 17, 20, 40, tzinfo=timezone.utc)
START = datetime(2026, 12, 17, 20, 30, tzinfo=timezone.utc)


def iog(start: datetime) -> float:
    """Intelligent Octopus Go: 6.6p from 23:30 to 05:30 (UK winter time is UTC), 35.85p otherwise."""
    minutes = start.hour * 60 + start.minute
    return 6.6 if minutes >= 23 * 60 + 30 or minutes < 5 * 60 + 30 else 35.85


def slots(outdoor=3.0, solar=lambda at: 0.0, price=iog, **extra):
    return [SlotInput(start=START + SLOT * i, import_pence=price(START + SLOT * i), export_pence=15.0,
                      outdoor_c=outdoor, solar_kwh=solar(START + SLOT * i), base_kwh=0.2, **extra) for i in range(48)]


def inputs(**changes):
    base = PlanInputs(now=NOW, slots=slots(), settings=ComfortSettings(target_c=20.5, band_c=0.5), room_c=20.3,
                      battery_soc_pct=40, house=HouseModel(kwh_per_degree_day=2.5, source="measured", days_used=30),
                      hot_water_connected=True)
    return replace(base, **changes)


def at(plan, hh_mm, day=18):
    hour, minute = map(int, hh_mm.split(":"))
    stamp = datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc).isoformat()
    return next(slot for slot in plan["slots"] if slot["start"] == stamp)


class ClassifyTests(unittest.TestCase):
    def test_intelligent_go_day_is_standard_not_peak(self):
        levels, prices = classify([6.6] * 12 + [35.85] * 36)
        self.assertEqual(levels[:12], ["cheap"] * 12)
        self.assertEqual(set(levels[12:]), {"standard"})
        self.assertFalse(prices["flat"])

    def test_short_expensive_run_is_a_peak(self):
        levels, _ = classify([15.0] * 32 + [30.0] * 6 + [15.0] * 4 + [7.0] * 6)
        self.assertEqual(levels[32:38], ["peak"] * 6)
        self.assertEqual(levels[-1], "cheap")

    def test_flat_prices(self):
        levels, prices = classify([24.5] * 48)
        self.assertTrue(prices["flat"])
        self.assertEqual(set(levels), {"standard"})


class WinterPlanTests(unittest.TestCase):
    def setUp(self):
        self.plan = build_plan(inputs())

    def test_practice_mode_sends_nothing(self):
        self.assertTrue(self.plan["available"])
        self.assertEqual(self.plan["mode"], "practice")
        self.assertIn("Nothing is sent", self.plan["message"])
        self.assertTrue(self.plan["would_send"])
        self.assertEqual({c["state"] for c in self.plan["would_send"]}, {"simulated"})

    def test_battery_charges_in_the_cheap_slot_and_covers_the_day(self):
        night, day = at(self.plan, "02:00"), at(self.plan, "12:00")
        self.assertEqual(night["battery"]["mode"], "charge")
        self.assertGreater(night["battery"]["target_pct"], 40)
        self.assertLessEqual(night["battery"]["target_pct"], 100)
        self.assertEqual(day["battery"]["mode"], "cover")
        self.assertEqual(at(self.plan, "21:00", day=17)["battery"]["mode"], "cover")
        charge = next(a for a in self.plan["actions"] if a["kind"] == "battery" and a["mode"] == "charge")
        self.assertEqual(charge["when"], "23:30–05:30")
        self.assertIn("6.6p", charge["reason"])

    def test_preheats_overnight_and_coasts_after(self):
        self.assertEqual(self.plan["season"], "heating")
        self.assertEqual(at(self.plan, "03:00")["heating"], {"action": "preheat", "setpoint_c": 21.0})
        self.assertEqual(at(self.plan, "06:00")["heating"], {"action": "coast", "setpoint_c": 20.0})
        self.assertEqual(at(self.plan, "15:00")["heating"], {"action": "hold", "setpoint_c": 20.5})

    def test_hot_water_in_the_cheap_slot(self):
        hot = [s for s in self.plan["slots"] if s["hot_water"]]
        self.assertEqual(len(hot), 2)
        self.assertEqual(hot[0]["import_pence"], 6.6)

    def test_plan_beats_the_baseline(self):
        summary = self.plan["summary"]
        self.assertGreater(summary["saving_gbp"], 0.5)
        self.assertLess(summary["cost_gbp"], summary["baseline_gbp"])

    def test_every_slot_has_reasons(self):
        for slot in self.plan["slots"]:
            self.assertGreaterEqual(len(slot["reasons"]), 2)

    def test_comfort_against_lifna_target(self):
        self.assertEqual(self.plan["comfort"]["state"], "comfortable")
        self.assertEqual(self.plan["comfort"]["target_c"], 20.5)


class EventTests(unittest.TestCase):
    def test_saving_session_exports_and_coasts(self):
        event = {"kind": "saving_session", "start": "2026-12-18T17:00:00+00:00", "end": "2026-12-18T18:00:00+00:00"}
        plan = build_plan(inputs(settings=ComfortSettings(events=(event,))))
        slot = at(plan, "17:00")
        self.assertEqual(slot["event"], "saving_session")
        self.assertEqual(slot["battery"]["mode"], "export")
        self.assertEqual(slot["heating"]["action"], "coast")
        self.assertEqual(at(plan, "16:30")["heating"]["action"], "preheat")
        self.assertEqual(at(plan, "02:00")["battery"]["target_pct"], 100)
        self.assertTrue(any(c["action"] == "force_export" for c in plan["would_send"]))

    def test_happy_hour_is_free_and_charges(self):
        event = {"kind": "happy_hour", "start": "2026-12-18T13:00:00+00:00", "end": "2026-12-18T14:00:00+00:00"}
        plan = build_plan(inputs(settings=ComfortSettings(events=(event,))))
        slot = at(plan, "13:00")
        self.assertEqual(slot["import_pence"], 0.0)
        self.assertEqual(slot["battery"]["mode"], "charge")
        self.assertEqual(slot["heating"]["action"], "preheat")
        self.assertTrue(at(plan, "13:00")["hot_water"])

    def test_ev_dispatch_slot_counts_as_cheap(self):
        base = slots()
        base[30] = replace(base[30], ev_dispatch=True)  # 11:30 on the 18th
        plan = build_plan(inputs(slots=base))
        self.assertEqual(plan["slots"][30]["level"], "cheap")
        self.assertEqual(plan["slots"][30]["battery"]["mode"], "charge")
        self.assertIn("smart-charge", plan["slots"][30]["reasons"][1])


class SeasonTests(unittest.TestCase):
    def test_summer_precools_on_solar(self):
        def sun(when):
            return 1.5 if 10 <= when.hour < 16 else 0.0
        plan = build_plan(inputs(slots=slots(outdoor=27.0, solar=sun), room_c=24.2))
        self.assertEqual(plan["season"], "cooling")
        self.assertEqual(at(plan, "12:00")["heating"], {"action": "precool", "setpoint_c": 22.5})
        self.assertGreater(at(plan, "12:00")["grid_export_kwh"] + at(plan, "12:00")["battery"]["soc_pct"], 0)

    def test_mild_weather_needs_nothing(self):
        plan = build_plan(inputs(slots=slots(outdoor=17.0), room_c=20.6))
        self.assertEqual(plan["season"], "off")
        self.assertFalse(any(a["kind"] == "heating" for a in plan["actions"]))

    def test_cooling_turned_off(self):
        plan = build_plan(inputs(slots=slots(outdoor=27.0), room_c=24.2,
                                 settings=ComfortSettings(season="cooling", cooling_enabled=False)))
        self.assertEqual(plan["season"], "off")

    def test_night_setback(self):
        settings = ComfortSettings(setback_enabled=True, setback_start="22:30", setback_end="06:30", setback_c=18.0)
        plan = build_plan(inputs(settings=settings))
        self.assertEqual(at(plan, "23:00", day=17)["heating"], {"action": "setback", "setpoint_c": 18.0})
        # Warm back up at the cheap rate in the last two hours before the setback ends.
        self.assertEqual(at(plan, "05:00")["heating"]["action"], "preheat")


class MissingDataTests(unittest.TestCase):
    def test_no_prices(self):
        plan = build_plan(inputs(slots=slots(price=lambda at: None)))
        self.assertFalse(plan["available"])
        self.assertIn("Octopus", plan["message"])

    def test_no_battery(self):
        plan = build_plan(inputs(battery_soc_pct=None))
        self.assertTrue(plan["available"])
        self.assertEqual({s["battery"]["mode"] for s in plan["slots"]}, {"none"})
        self.assertFalse(any(c["device"].startswith("givenergy") for c in plan["would_send"]))
        self.assertIn("No battery reading", " ".join(plan["notes"]))

    def test_assumed_house_model_is_labelled(self):
        plan = build_plan(inputs(house=HouseModel()))
        self.assertIn("typical figure", " ".join(plan["notes"]))


if __name__ == "__main__":
    unittest.main()
