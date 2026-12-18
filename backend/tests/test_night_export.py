"""Night export check: exporting the battery overnight and refilling from cheap power either side."""
import unittest
from dataclasses import replace
from datetime import time

from app.domain.optimiser.arbitrage import ExportHours, night_export_check
from app.domain.optimiser.engine import optimise
from tests.test_optimiser import engine_inputs, intervals


def with_export(price):
    return [replace(iv, export_pence=price) for iv in intervals()]


class NightExportTests(unittest.TestCase):
    def check(self, export_pence, **changes):
        plan = optimise(engine_inputs(intervals=with_export(export_pence), **changes))
        self.assertTrue(plan["available"])
        return plan["night_export"]

    def test_pays_when_export_beats_refill_after_losses_and_wear(self):
        # Intelligent Octopus Go at 7p: break-even is about 7 / 0.9 + 2 = 9.8p.
        result = self.check(15.0)
        self.assertTrue(result["available"])
        self.assertTrue(result["pays"])
        self.assertGreater(result["gain_gbp"], 0.05)
        self.assertAlmostEqual(result["break_even_export_pence"], 7 / 0.9025 + 2, places=1)
        self.assertGreater(result["exported_kwh"], 2)
        self.assertIn("earns about", result["verdict"])

    def test_loses_when_export_is_below_break_even(self):
        result = self.check(4.1)
        self.assertFalse(result["pays"])
        self.assertLess(result["gain_gbp"], 0)
        self.assertIn("cost about", result["verdict"])

    def test_household_export_hours(self):
        plan = optimise(engine_inputs(intervals=with_export(15.0), night_export_hours=ExportHours(time(2, 0), time(3, 0))))
        result = plan["night_export"]
        self.assertTrue(result["export_from"].startswith("2026-12-18T02:00"))
        self.assertTrue(result["export_to"].startswith("2026-12-18T03:00"))

    def test_charges_either_side_of_a_dear_gap(self):
        # Two cheap windows with dearer hours between: export in the gap.
        def two_windows(t):
            m = t.hour * 60 + t.minute
            return 12.0 if 22 * 60 <= m or m < 60 or 4 * 60 <= m < 7 * 60 else 26.0
        ivs = [replace(iv, import_pence=two_windows(iv.start), export_pence=15.0) for iv in intervals(start=intervals()[0].start.replace(hour=20))]
        result = optimise(engine_inputs(intervals=ivs))["night_export"]
        self.assertTrue(result["export_from"].endswith("01:00:00+00:00"))
        self.assertTrue(result["export_to"].startswith("2026-12-18T04:00"))
        self.assertFalse(result["pays"])  # 15p export can't beat a 12p refill after losses, and the house runs on 26p meanwhile

    def test_needs_an_export_price(self):
        result = optimise(engine_inputs(intervals=with_export(None)))["night_export"]
        self.assertFalse(result["available"])
        self.assertIn("export price", result["reason"])

    def test_no_battery_no_check(self):
        plan = optimise(engine_inputs(battery=None))
        self.assertIsNone(plan["night_export"])

    def test_plan_itself_is_unchanged(self):
        inputs = engine_inputs(intervals=with_export(15.0))
        plan = optimise(inputs)
        self.assertNotIn("export", [s["battery"]["mode"] for s in plan["slots"]])
        self.assertIn("evaluation only", plan["night_export"]["note"])


if __name__ == "__main__":
    unittest.main()
