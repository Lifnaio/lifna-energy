import unittest
from decimal import Decimal
from unittest.mock import Mock,patch
from app.integrations.octopus_platform.telemetry import normalize,flow,snapshot,discover_device,sync
from app.integrations.octopus_platform.policy import instant
from app.integrations.octopus_platform.transport import ProviderError
from app.integrations.octopus_platform import service
NOW=instant('2026-10-15T12:01:00Z')
def sample(at='2026-10-15T12:01:00Z',consumption='100100',export='50000'):
    return normalize({'readAt':at,'consumption':consumption,'export':export,'demand':'424'},NOW)
class TelemetryTests(unittest.TestCase):
    def test_wh_and_w_to_kwh_and_kw(self):
        row=sample();self.assertEqual(row['import_counter_kwh'],'100.1');self.assertEqual(row['demand_kw'],'0.424')
    def test_counter_delta_is_interval_average_not_cumulative_power(self):
        previous=sample('2026-10-15T12:00:00Z','100000','49950')
        result=flow(previous,sample())
        self.assertEqual(Decimal(result['import_kw']),Decimal('6'));self.assertEqual(Decimal(result['export_kw']),Decimal('3'))
    def test_missing_export_is_not_zero(self):
        result=flow(sample('2026-10-15T12:00:00Z'),sample(export=None))
        self.assertIsNone(result['export_kw'])
    def test_resets_large_gaps_and_invalid_values(self):
        self.assertIsNone(flow(sample('2026-10-15T12:00:00Z','200000'),sample())['import_kw'])
        self.assertIsNone(flow(sample('2026-10-15T11:00:00Z'),sample())['import_kw'])
        self.assertIsNone(sample(consumption='NaN')['import_counter_kwh'])
        self.assertIsNone(normalize({'readAt':'2026-10-16T00:00Z'},NOW))
    def test_stale_and_disconnected_never_expose_current_power(self):
        value={'property_id':'home','samples':[sample('2026-10-15T12:00:00Z','100000'),sample()]}
        store=Mock();store.get.side_effect=lambda kind,default=None:value if kind=='telemetry' else {'property_id':'home'}
        self.assertTrue(snapshot(store,True,NOW)['fresh'])
        stale=snapshot(store,True,instant('2026-10-15T12:05Z'))
        self.assertEqual(stale['state'],'stale');self.assertIsNone(stale['import_kw'])
        self.assertIsNone(snapshot(store,False,NOW)['export_kw'])
        value['error']='rate_limited';self.assertFalse(snapshot(store,True,NOW)['fresh'])
    def test_device_discovery_matches_selected_import_not_ev_or_other_property(self):
        gql=Mock();gql.query.return_value=({'account':{'properties':[{'electricityMeterPoints':[{'mpan':'selected','meters':[{'activeTo':None,'smartImportElectricityMeter':{'deviceId':'electricity','status':'COMMISSIONED','type':'ESME'}}]},{'mpan':'other','meters':[{'smartImportElectricityMeter':{'deviceId':'other','status':'COMMISSIONED','type':'ESME'}}]}]}]}},[])
        points=[{'mpan':'selected','is_export':False,'agreements':[{'valid_from':'2026-01-01','tariff_code':'EXACT'}]}]
        self.assertEqual(discover_device(gql,'fixture',points,NOW),'electricity')
        gql.query.return_value=({},['denied'])
        with self.assertRaises(ProviderError):discover_device(gql,'fixture',points,NOW)
    def test_rate_limit_keeps_data_and_uses_existing_job_backoff(self):
        store=Mock();store.claim.return_value='owner';store.get.side_effect=lambda kind,default=None: {'property_id':'home'} if kind=='config' else {}
        store.jobs.return_value=[]
        with patch.object(service,'Store',return_value=store),patch.object(service,'credentials',return_value={'account_number':'fictional'}),patch('app.integrations.octopus_platform.telemetry.sync',side_effect=ProviderError('rate_limited',600)):
            service.run_job(1,'telemetry')
        self.assertEqual(store.finish.call_args.args,('telemetry','owner',600,True))
    def test_refresh_auth_and_shared_schedule_do_not_fetch_supplier(self):
        from app.main import octopus_live_refresh
        from fastapi import HTTPException
        with patch('app.main.require_account',side_effect=HTTPException(401)):
            with self.assertRaises(HTTPException):octopus_live_refresh(None)
        store=Mock();store.get.return_value={}
        with patch('app.main.require_account',return_value=Mock(id=1)),patch.object(service,'Store',return_value=store),patch.object(service,'credentials',return_value={'account_number':'fixture'}),patch.object(service,'clients') as clients:
            octopus_live_refresh('session');octopus_live_refresh('session')
            clients.assert_not_called()
        self.assertEqual(store.schedule.call_args.args,('telemetry',))
