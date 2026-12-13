import unittest
from unittest.mock import Mock
from app.integrations.octopus_platform.historical_rates import fetch_rates, sync_missing_export
from app.integrations.octopus_platform.policy import instant, costs
from app.integrations.octopus_platform.transport import ProviderError

START=instant('2026-10-01T00:00Z')
END=instant('2026-10-01T00:30Z')
POINT={'mpan':'fictional-export','is_export':True,'agreements':[{'tariff_code':'EXACT','valid_from':'2026-01-01'}]}
NODE={'value':'20.91420','validFrom':'2026-10-01T01:00:00+01:00','validTo':'2026-10-01T01:30:00+01:00'}
READING={'mpan':'fictional-export','start':'2026-10-01T00:00Z','end':'2026-10-01T00:30Z','kwh':'1.234'}
def page(nodes, more=False, cursor=None, count=None):
    return ({'applicableRates':{'totalCount':len(nodes) if count is None else count,'edges':[{'node':n} for n in nodes],'pageInfo':{'hasNextPage':more,'endCursor':cursor}}},[])
class Memory:
    def __init__(self):self.data={'reading':{'one':READING},'rate':{}}
    def rows(self,kind):return list(self.data[kind].values())
    def get(self,kind,key):return self.data[kind].get(key)
    def put_many(self,kind,rows):self.data[kind].update(rows)
class HistoricalExportTests(unittest.TestCase):
    def test_cursor_pagination_and_count_validation(self):
        gql=Mock();gql.query.side_effect=[page([NODE],True,'next',2),page([NODE],False,None,2)]
        self.assertEqual(len(fetch_rates(gql,'fictional',POINT,START,END)),2)
        self.assertEqual(gql.query.call_args.args[1]['after'],'next')
        gql.query.side_effect=None;gql.query.return_value=page([NODE],False,None,2)
        with self.assertRaises(ProviderError):fetch_rates(gql,'fictional',POINT,START,END)
    def test_failed_second_page_writes_nothing(self):
        store=Memory();gql=Mock();gql.query.side_effect=[page([NODE],True,'next',2),({},['denied'])]
        with self.assertRaises(ProviderError):sync_missing_export(store,gql,'fictional',[POINT],START,END,END)
        self.assertEqual(store.rows('rate'),[])
    def test_verified_source_timezone_decimal_and_idempotence(self):
        store=Memory();gql=Mock();gql.query.return_value=page([NODE])
        self.assertEqual(sync_missing_export(store,gql,'fictional',[POINT],START,END,END)['stored_rates'],1)
        rate=store.rows('rate')[0]
        self.assertEqual(rate['source_start'],NODE['validFrom'])
        self.assertEqual(rate['source'],'octopus-graphql-applicableRates')
        result=costs([POINT],store.rows('reading'),store.rows('rate'),START,END,{})
        self.assertEqual(result['export_gbp'],'0.26')
        self.assertEqual(result['export_pricing']['priced_kwh'],'1.234')
        self.assertEqual(sync_missing_export(store,gql,'fictional',[POINT],START,END,END)['stored_rates'],0)
        self.assertEqual(gql.query.call_count,1)
        self.assertEqual(store.rows('reading'),[READING])
    def test_unpriced_energy_not_zero_income(self):
        result=costs([POINT],[READING],[],START,END,{})
        self.assertIsNone(result['export_pricing']['income_gbp'])
        self.assertEqual(result['export_pricing']['unpriced_kwh'],'1.234')
    def test_other_mpan_price_cannot_price_reading(self):
        store=Memory();gql=Mock();gql.query.return_value=page([NODE])
        sync_missing_export(store,gql,'fictional',[POINT],START,END,END)
        rate={**store.rows('rate')[0],'mpan':'another'}
        result=costs([POINT],[READING],[rate],START,END,{})
        self.assertIsNone(result['export_pricing']['income_gbp'])
    def test_import_point_never_queries_export_adapter(self):
        gql=Mock();store=Memory()
        sync_missing_export(store,gql,'fictional',[{**POINT,'is_export':False}],START,END,END)
        gql.query.assert_not_called()
    def test_tariff_change_splits_evidence_without_overwriting_existing(self):
        store=Memory();store.data['rate']['verified']={'tariff':'OLD','kind':'standard','valid_from':'2025-01-01T00:00Z','valid_to':'2025-01-02T00:00Z','inc_vat':'10'}
        before=dict(store.data['rate']['verified'])
        point={**POINT,'agreements':[{'tariff_code':'OLD','valid_from':'2026-01-01','valid_to':'2026-10-01T00:15Z'},{'tariff_code':'NEW','valid_from':'2026-10-01T00:15Z'}]}
        # An interval crossing a tariff boundary cannot be safely allocated.
        gql=Mock();gql.query.return_value=page([NODE])
        sync_missing_export(store,gql,'fictional',[point],START,END,END)
        self.assertEqual(store.data['rate']['verified'],before)
        result=costs([point],[READING],store.rows('rate'),START,END,{})
        self.assertEqual(result['export_gbp'],'0.00')
    def test_cursor_loop_fails(self):
        gql=Mock();gql.query.return_value=page([NODE],True,'same',3)
        with self.assertRaises(ProviderError):fetch_rates(gql,'fictional',POINT,START,END)
    def test_dst_repeated_hour_has_distinct_instants(self):
        a=instant('2026-10-25T01:00:00+01:00');b=instant('2026-10-25T01:00:00Z')
        self.assertEqual((b-a).total_seconds(),3600)
