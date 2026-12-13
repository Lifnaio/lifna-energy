import unittest
from decimal import Decimal
from app.domain.accounting import CostSummary, interval_cost, period_cop


class AccountingTests(unittest.TestCase):
    def test_net_cost_excludes_rewards_and_subtracts_export_once(self):
        cost = CostSummary(Decimal("3.10"), Decimal("0.54"), Decimal("0.80"), Decimal("4"), Decimal("2"))
        self.assertEqual(cost.net_cost, Decimal("2.84"))

    def test_interval_tariff_precision(self):
        self.assertEqual(interval_cost(Decimal("2.5"), Decimal("7.5")), Decimal("0.19"))

    def test_cop_needs_matching_nonzero_energy(self):
        self.assertEqual(period_cop(Decimal("7.6"), Decimal("2")), Decimal("3.80"))
        self.assertIsNone(period_cop(Decimal("7.6"), Decimal("0")))
