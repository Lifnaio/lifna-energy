import unittest
from app.integrations.octopus_platform.policy import costs, instant

POINTS=[{'mpan':'fictional','is_export':False,'agreements':[{'tariff_code':'TEST','valid_from':'2026-01-01','valid_to':None}]}]
ROWS=[{'mpan':'fictional','start':'2026-01-02T00:00:00Z','end':'2026-01-02T00:30:00Z','kwh':'2'}]
RATES=[{'tariff':'TEST','kind':kind,'inc_vat':value,'valid_from':'2026-01-01','valid_to':None,'payment_method':method}
       for kind,prices in (('standard',('20','21')),('standing',('50','52'))) for value,method in zip(prices,('DIRECT_DEBIT','NON_DIRECT_DEBIT'))]


class PaymentMethodTests(unittest.TestCase):
    def window(self, config):
        return costs(POINTS,ROWS,RATES,instant('2026-01-02'),instant('2026-01-02T01:00Z'),config)

    def test_unconfirmed_payment_method_is_reported(self):
        result=self.window({'payment_method':'unknown'})
        self.assertTrue(result['payment_method_needed'])
        self.assertEqual(result['priced_intervals'],0)
        self.assertTrue(any('payment method' in gap for gap in result['gaps']))

    def test_confirmed_payment_method_prices_usage(self):
        result=self.window({'payment_method':'DIRECT_DEBIT'})
        self.assertFalse(result['payment_method_needed'])
        self.assertEqual(result['import_gbp'],'0.40')
        self.assertEqual(result['standing_gbp'],'0.50')

    def test_single_price_tariffs_need_no_payment_method(self):
        rates=[{**r,'payment_method':None} for r in RATES if r['payment_method']=='DIRECT_DEBIT']
        result=costs(POINTS,ROWS,rates,instant('2026-01-02'),instant('2026-01-02T01:00Z'),{'payment_method':'unknown'})
        self.assertFalse(result['payment_method_needed'])


if __name__ == "__main__":
    unittest.main()
