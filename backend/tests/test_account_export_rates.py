import unittest
from copy import deepcopy
from unittest.mock import Mock
from app.integrations.octopus_platform.account_rates import export_rate_records,sync_export_rates
from app.integrations.octopus_platform.policy import instant,costs
from app.integrations.octopus_platform.tariff_details import tariff_details
from app.integrations.octopus_platform.transport import ProviderError

POINT={'mpan':'export','is_export':True,'agreements':[{'tariff_code':'EXACT','valid_from':'2026-10-01'}]}
NOW=instant('2026-10-15T19:00Z')
DATA={'account':{'properties':[{'electricityMeterPoints':[{'mpan':'export','agreements':[{'validFrom':'2026-10-01','validTo':None,'tariff':{'__typename':'HalfHourlyTariff','tariffCode':'EXACT','isExport':True,'standingCharge':0,'unitRates':[{'validFrom':'2026-10-15T00:00Z','validTo':'2026-10-16T00:00Z','value':'20','rateType':'STANDARD'}]}}]}]}]}}
class ExportAccountRatesTests(unittest.TestCase):
    def test_exact_export_prices_flow_to_income_and_tariff_card(self):
        rows=[v for _,v in export_rate_records(DATA,[POINT],NOW)]
        card=tariff_details([POINT],rows,{},NOW)[0]
        self.assertEqual(card['current_pence'],'20')
        self.assertEqual(card['standing_pence'],'0')
        reading={'mpan':'export','start':'2026-10-15T12:00Z','end':'2026-10-15T12:30Z','kwh':'2'}
        total=costs([POINT],[reading],rows,instant('2026-10-15'),instant('2026-10-16'),{})
        self.assertEqual(total['export_gbp'],'0.40')
        self.assertEqual(total['net_gbp'],'-0.40')
        self.assertIsNone(tariff_details([POINT],rows,{},instant('2026-10-10T12:00Z'))[0]['current_pence'])

    def test_wrong_meter_tariff_direction_and_unbounded_rates_rejected(self):
        self.assertEqual(export_rate_records(DATA,[{**POINT,'mpan':'other'}],NOW),[])
        for field,value in [('tariffCode','OTHER'),('isExport',False)]:
            data=deepcopy(DATA);data['account']['properties'][0]['electricityMeterPoints'][0]['agreements'][0]['tariff'][field]=value
            self.assertEqual(export_rate_records(data,[POINT],NOW),[])
        data=deepcopy(DATA);tariff=data['account']['properties'][0]['electricityMeterPoints'][0]['agreements'][0]['tariff']
        tariff['unitRates'][0]['validTo']=None
        self.assertEqual([v['kind'] for _,v in export_rate_records(data,[POINT],NOW)],['standing'])

    def test_retries_upsert_identical_rate_keys_and_errors_do_not_write(self):
        self.assertEqual(export_rate_records(DATA,[POINT],NOW),export_rate_records(DATA,[POINT],NOW))
        store=Mock();gql=Mock();gql.query.return_value=(DATA,['error'])
        with self.assertRaises(ProviderError):sync_export_rates(store,gql,'fictional', [POINT],NOW)
        store.put_many.assert_not_called()
