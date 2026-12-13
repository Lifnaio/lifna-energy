"""Fictional readings with public tariff identifiers; no account data."""
import unittest
from decimal import Decimal
from app.integrations.octopus_platform.policy import meter_rate, instant
from app.integrations.octopus_platform.schedules import supplier_schedule

TARIFF='E-1R-IOG-SMB-TOU-25-12-12-A'

def rates(tariff=TARIFF):
    return [{'tariff':tariff,'kind':kind,'inc_vat':value,'valid_from':'2025-01-01','valid_to':None,'payment_method':None} for kind,value in [('day','30'),('night','10')]]

class ScheduleTests(unittest.TestCase):
    def price(self,start,end,config=None,rows=None):
        return meter_rate(rows or rates(),TARIFF,instant(start),instant(end),config or {'billing_policy':'unknown'})

    def test_automatic_day_night_and_exclusive_end(self):
        self.assertEqual(self.price('2026-10-14T22:30Z','2026-10-14T23:00Z'),Decimal('10'))
        self.assertEqual(self.price('2026-10-15T04:30Z','2026-10-15T05:00Z'),Decimal('30'))
        self.assertIsNone(self.price('2026-10-14T22:15Z','2026-10-14T22:45Z'))

    def test_dst_uses_london_clock(self):
        for start,end in [('2026-03-29T00:30Z','2026-03-29T01:00Z'),('2026-10-25T00:30Z','2026-10-25T01:00Z'),('2026-10-25T01:30Z','2026-10-25T02:00Z')]:
            self.assertEqual(self.price(start,end),Decimal('10'))

    def test_no_historical_extrapolation_or_flux_economy7_guess(self):
        self.assertIsNone(self.price('2026-02-15T00:00Z','2026-02-15T00:30Z'))
        for tariff in ['E-1R-INTELLI-FLUX-23-07-14-A','E-2R-IOG-26-01-01-A','E-1R-UNKNOWN-26-01-01-A']:
            self.assertIsNone(supplier_schedule(tariff,'2026-10-15'))
        self.assertEqual(supplier_schedule('E-1R-GO-25-04-10-A','2026-10-15')['start'],'00:30')

    def test_timestamped_rate_wins_and_manual_preserved(self):
        rows=rates()+[{**rates()[0],'kind':'standard','inc_vat':'17'}]
        self.assertEqual(self.price('2026-10-15T00:00Z','2026-10-15T00:30Z',rows=rows),Decimal('17'))
        config={'billing_policy':'published-meter','off_peak_start':'02:00','off_peak_end':'04:00','policy_effective_from':'2026-01-01'}
        self.assertEqual(self.price('2026-10-15T00:00Z','2026-10-15T00:30Z',config),Decimal('30'))
