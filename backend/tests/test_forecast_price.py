import unittest
from app.integrations.octopus_platform.forecast_price import forecast_price

POINT={'is_export':False,'agreements':[{'tariff_code':'TEST','valid_from':'2026-01-01'}]}
RATES=[{'tariff':'TEST','kind':kind,'inc_vat':price,'valid_from':'2026-01-01'} for kind,price in [('standard','20'),('standing','50')]]
ANALYSIS={'available':True,'target_date':'2026-10-16','forecast_kwh':'10','range_kwh':['5','15']}
class ForecastPriceTests(unittest.TestCase):
    def test_flat_rate_includes_standing_and_does_not_subtract_export(self):
        result=forecast_price(ANALYSIS,[POINT,{**POINT,'is_export':True}],RATES,{})
        self.assertEqual(result['estimate_gbp'],'2.50')
        self.assertEqual(result['range_gbp'],['1.50','3.50'])
        self.assertFalse(result['entered_tariff'])

    def test_missing_future_rate_or_standing_is_not_zero(self):
        for rates in [RATES[:1],[{**r,'valid_to':'2026-10-16T12:00Z'} for r in RATES],[]]:
            self.assertFalse(forecast_price(ANALYSIS,[POINT],rates,{})['available'])

    def test_dst_days_and_negative_prices(self):
        for day in ['2026-03-29','2026-10-25']:
            rates=[{**RATES[0],'inc_vat':'-10'},RATES[1]]
            result=forecast_price({**ANALYSIS,'target_date':day},[POINT],rates,{})
            self.assertEqual(result['estimate_gbp'],'-0.50')
            self.assertEqual(result['range_gbp'],['-1.00','0.00'])

    def test_insufficient_history_and_multiple_meters(self):
        self.assertFalse(forecast_price({**ANALYSIS,'available':False},[POINT],RATES,{})['available'])
        self.assertFalse(forecast_price(ANALYSIS,[POINT,POINT],RATES,{})['available'])
