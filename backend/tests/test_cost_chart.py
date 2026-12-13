import unittest
from app.integrations.octopus_platform.policy import costs, instant

class CostChartTests(unittest.TestCase):
    def test_week_includes_full_calendar_week_but_not_future_readings(self):
        from app.integrations.octopus_platform.policy import bounds
        start,end=bounds('week','2026-10-08',instant('2026-10-15T18:00Z'))
        self.assertEqual(start,instant('2026-10-04T23:00Z'))
        self.assertEqual(end,instant('2026-10-11T23:00Z'))
        start,end=bounds('week','2026-10-15',instant('2026-10-15T18:00Z'))
        self.assertEqual(end,instant('2026-10-15T18:00Z'))

    def test_export_kept_separate_and_unpriced_income_unavailable(self):
        points=[{'mpan':'fictional-export','is_export':True,'agreements':[{'tariff_code':'EXPORT','valid_from':'2026-01-01','valid_to':None}]}]
        rows=[{'mpan':'fictional-export','start':'2026-01-02T00:00:00Z','end':'2026-01-02T00:30:00Z','kwh':'2'}]
        args=(points,rows,[],instant('2026-01-02'),instant('2026-01-02T01:00Z'),{})
        result=costs(*args)
        self.assertEqual(result['chart'],[])
        self.assertEqual(result['export_chart'][0]['export_kwh'],'2')
        self.assertIsNone(result['export_chart'][0]['export_gbp'])
        rate={'tariff':'EXPORT','kind':'standard','inc_vat':'15','valid_from':'2026-01-01','valid_to':None}
        priced=costs(points,rows,[rate],*args[3:])
        self.assertEqual(priced['export_chart'][0]['export_gbp'],'0.30')
        self.assertEqual(priced['standing_gbp'],'0.00')

    def test_dst_slots_and_custom_previous_period(self):
        from app.integrations.octopus_platform.policy import previous_bounds
        points=[{'mpan':'fictional','is_export':False,'agreements':[{'tariff_code':'TEST','valid_from':'2026-01-01','valid_to':None}]}]
        result=costs(points,[],[],instant('2026-10-24T23:00Z'),instant('2026-10-26T00:00Z'),{})
        slots=[b['slot'] for b in result['chart']]
        self.assertEqual(len(slots),25)
        self.assertEqual(len(set(slots)),25)
        start,end=previous_bounds(instant('2026-10-11T23:00Z'),instant('2026-10-15T12:00Z'),'custom')
        self.assertEqual(start,instant('2026-10-07T23:00Z'))
        self.assertEqual(end,instant('2026-10-11T12:00Z'))

    def test_missing_unpriced_and_future_are_not_zero(self):
        points=[{'mpan':'fictional','is_export':False,'agreements':[{'tariff_code':'TEST','valid_from':'2026-01-01','valid_to':None}]}]
        rows=[{'mpan':'fictional','start':'2026-01-02T00:00:00Z','end':'2026-01-02T00:30:00Z','kwh':'2'}]
        result=costs(points,rows,[],instant('2026-01-02'),instant('2026-01-02T02:00:00Z'),{})
        self.assertEqual(len(result['chart']),2)
        self.assertEqual(result['chart'][0]['import_kwh'],'2')
        self.assertIsNone(result['chart'][0]['import_gbp'])
        self.assertIsNone(result['chart'][1]['import_kwh'])
        self.assertEqual(result['chart'][0]['expected'],2)

    def test_negative_rate_and_no_standing_in_chart(self):
        points=[{'mpan':'fictional','is_export':False,'agreements':[{'tariff_code':'TEST','valid_from':'2026-01-01','valid_to':None}]}]
        rows=[{'mpan':'fictional','start':'2026-01-02T00:00:00Z','end':'2026-01-02T00:30:00Z','kwh':'2'}]
        rates=[{'tariff':'TEST','kind':k,'inc_vat':v,'valid_from':'2026-01-01','valid_to':None} for k,v in [('standard','-10'),('standing','50')]]
        result=costs(points,rows,rates,instant('2026-01-02'),instant('2026-01-02T01:00:00Z'),{})
        self.assertEqual(result['chart'][0]['import_gbp'],'-0.20')
        self.assertEqual(result['chart'][0]['priced'],1)
