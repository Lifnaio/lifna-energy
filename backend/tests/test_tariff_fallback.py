import unittest
from unittest.mock import Mock,patch
from decimal import Decimal
from app.integrations.octopus_platform.fallback import validate_fallbacks, fallback_rate
from app.integrations.octopus_platform.policy import costs, instant

ROW={'name':'Fictional export','tariff_code':'TEST','direction':'export','start':'2026-03-01','end':'2026-10-31','unit_pence':'15'}
class FallbackTests(unittest.TestCase):
    def test_configuration_persists_and_rejects_other_agreements(self):
        from app.integrations.octopus_platform import service
        store=Mock();store.jobs.return_value=[]
        properties=[{'id':'fictional-home','points':[{'is_export':True,'agreements':[{'tariff_code':'TEST','valid_from':'2026-01-01','valid_to':None}]}]}]
        store.get.side_effect=lambda kind,default=None: properties if kind=='properties' else default
        changes={'property_id':'fictional-home','tariff_fallbacks':[ROW]}
        with patch.object(service,'Store',return_value=store),patch.object(service,'status',return_value={}):
            service.configure.__wrapped__(123,changes)
            self.assertEqual(store.put.call_args_list[0].args[1]['tariff_fallbacks'],[ROW])
            store.put.reset_mock()
            with self.assertRaises(ValueError):service.configure.__wrapped__(123,{**changes,'tariff_fallbacks':[{**ROW,'tariff_code':'OTHER'}]})
            store.put.assert_not_called()

    def test_validate_dates_overlap_and_numbers(self):
        validate_fallbacks([ROW])
        for rows in [[ROW,ROW],[{**ROW,'end':'2026-01-01'}],[{**ROW,'unit_pence':'NaN'}],[{**ROW,'unit_pence':'Infinity'}],[{**ROW,'night_pence':'5','night_start':'00:00','night_end':'00:00'}]]:
            with self.assertRaises(ValueError):validate_fallbacks(rows)

    def test_local_inclusive_dates_and_scope(self):
        config={'tariff_fallbacks':[ROW]}
        self.assertEqual(fallback_rate(config,'TEST','export',instant('2026-10-31T23:30Z'),instant('2026-11-01T00:00Z')),Decimal('15'))
        self.assertIsNone(fallback_rate(config,'TEST','export',instant('2026-11-01T00:00Z')))
        self.assertIsNone(fallback_rate(config,'OTHER','export',instant('2026-10-01')))
        self.assertIsNone(fallback_rate(config,'TEST','import',instant('2026-10-01')))
        self.assertIsNone(fallback_rate(config,'TEST','export',instant('2026-10-01'),standing=True))

    def test_dst_and_cross_band_interval(self):
        config={'tariff_fallbacks':[{**ROW,'night_pence':'5','night_start':'23:30','night_end':'05:30'}]}
        self.assertEqual(fallback_rate(config,'TEST','export',instant('2026-03-29T03:00Z'),instant('2026-03-29T03:30Z')),Decimal('5'))
        self.assertEqual(fallback_rate(config,'TEST','export',instant('2026-03-29T04:30Z'),instant('2026-03-29T05:00Z')),Decimal('15'))
        self.assertIsNone(fallback_rate(config,'TEST','export',instant('2026-03-29T04:15Z'),instant('2026-03-29T04:45Z')))

    def test_supplier_wins_and_missing_price_is_labelled(self):
        point={'mpan':'fictional','is_export':True,'agreements':[{'tariff_code':'TEST','valid_from':'2026-01-01','valid_to':None}]}
        reading={'mpan':'fictional','start':'2026-10-01T00:00Z','end':'2026-10-01T00:30Z','kwh':'2'}
        config={'tariff_fallbacks':[ROW]}
        args=([point],[reading])
        result=costs(*args,[],instant('2026-10-01'),instant('2026-10-02'),config)
        self.assertEqual(result['export_gbp'],'0.30')
        self.assertEqual(result['pricing_source'],'includes_user_tariff')
        self.assertEqual(result['cost_confidence'],'user_tariff_estimate')
        rate={'tariff':'TEST','kind':'standard','inc_vat':'20','valid_from':'2026-01-01','valid_to':None}
        result=costs(*args,[rate],instant('2026-10-01'),instant('2026-10-02'),config)
        self.assertEqual(result['export_gbp'],'0.40')
        self.assertEqual(result['manual_price_count'],0)
        removed=costs(*args,[],instant('2026-10-01'),instant('2026-10-02'),{})
        self.assertIsNone(removed['export_chart'][0]['export_gbp'])
