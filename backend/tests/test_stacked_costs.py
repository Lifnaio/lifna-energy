import unittest
from decimal import Decimal
from app.integrations.octopus_platform.policy import costs,instant
from app.integrations.octopus_platform.tariff_details import tariff_details

POINT={'mpan':'fictional','is_export':False,'agreements':[{'tariff_code':'TEST','valid_from':'2026-01-01','valid_to':None}]}
CONFIG={'billing_policy':'published-meter','off_peak_start':'23:30','off_peak_end':'05:30','policy_effective_from':'2026-01-01'}
RATES=[{'tariff':'TEST','kind':kind,'inc_vat':value,'valid_from':'2026-01-01','valid_to':None} for kind,value in [('day','30'),('night','10'),('standing','50')]]
class StackedTests(unittest.TestCase):
    def test_export_income_is_deducted_once_for_day_month_and_year(self):
        export={**POINT,'mpan':'export','is_export':True}
        rows=[{'mpan':mpan,'start':'2026-10-01T12:00Z','end':'2026-10-01T12:30Z','kwh':kwh} for mpan,kwh in [('fictional','2'),('export','1')]]
        for start,granularity in [('2026-09-30T23:00Z','hour'),('2026-09-30T23:00Z','day'),('2026-01-01T00:00Z','month')]:
            result=costs([POINT,export],rows,RATES,instant(start),instant('2026-10-01T23:00Z'),CONFIG,chart_granularity=granularity)
            self.assertEqual(Decimal(result['export_gbp']),Decimal('.30'))
            self.assertEqual(Decimal(result['net_gbp']),Decimal(result['import_gbp'])+Decimal(result['standing_gbp'])-Decimal('.30'))

    def test_stacks_conserve_energy_and_cost_without_ev_double_count(self):
        rows=[{'mpan':'fictional','start':f'2026-10-01T{h}:00Z','end':f'2026-10-01T{h}:30Z','kwh':'2'} for h in ('00','12')]
        result=costs([POINT],rows,RATES,instant('2026-09-30T23:00Z'),instant('2026-10-01T23:00Z'),CONFIG,chart_granularity='day')
        parts=result['chart'][0]['segments']
        self.assertEqual(set(parts),{'standard','off_peak','standing'})
        self.assertEqual(sum(Decimal(v['kwh']) for v in parts.values()),Decimal('4'))
        self.assertEqual(sum(Decimal(v['gbp']) for v in parts.values()),Decimal(result['import_gbp'])+Decimal(result['standing_gbp']))
        self.assertIsNone(result['home_ev_split'])

    def test_unpriced_energy_not_lost_or_given_fake_cost(self):
        rows=[{'mpan':'fictional','start':'2026-10-01T00:00Z','end':'2026-10-01T00:30Z','kwh':'2'}]
        result=costs([POINT],rows,[],instant('2026-10-01'),instant('2026-10-02'),{})
        part=result['chart'][0]['segments']['unpriced']
        self.assertEqual(part['kwh'],'2');self.assertIsNone(part['gbp'])

    def test_tariff_schedule_is_today_not_retrospective_and_missing_is_null(self):
        detail=tariff_details([POINT],RATES,CONFIG,instant('2026-10-01T12:00Z'))[0]
        self.assertEqual(detail['current_pence'],'30')
        self.assertEqual(detail['standing_pence'],'50')
        self.assertEqual([s['pence'] for s in detail['schedule']],['10','30','10'])
        unavailable=tariff_details([{**POINT,'is_export':True}],[],{},instant('2026-10-01'))[0]
        self.assertIsNone(unavailable['current_pence'])
        self.assertTrue(all(s['pence'] is None for s in unavailable['schedule']))
