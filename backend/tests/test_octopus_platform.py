"""Entirely fictional fixtures. No network or device commands."""
import base64
import json
import tempfile
import time
import unittest
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import Mock, patch
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db import Base
from app.integrations.octopus_platform.transport import Transport, GraphQL, ProviderError, trusted_url
from app.integrations.octopus_platform.policy import costs, bounds, instant, rate_at
from app.integrations.octopus_platform.store import Store
from app.integrations.octopus_platform.discovery import discover, rate_resources
from app.integrations.octopus_platform import service, rewards

TARIFF='E-1R-FICTIONAL-26-01-01-A'
POINT={'mpan':'fictional-import','is_export':False,'meters':[{'serial':'fictional-meter'}],'agreements':[{'tariff_code':TARIFF,'product':'FICTIONAL-26-01-01','valid_from':'2026-01-01','valid_to':None}]}
def rate(kind,value,tariff=TARIFF,start='2026-01-01T00:00:00Z',end=None):
    return {'tariff':tariff,'kind':kind,'inc_vat':str(value),'valid_from':start,'valid_to':end,'payment_method':None}
def reading(start='2026-01-02T00:00:00Z',end='2026-01-02T00:30:00Z',kwh='1.005',mpan='fictional-import',serial='fictional-meter'):
    return {'mpan':mpan,'serial':serial,'start':start,'end':end,'kwh':kwh}

class PolicyTests(unittest.TestCase):
    def calculate(self,points=None,rows=None,rates=None,config=None):
        return costs(points or [POINT],rows if rows is not None else [reading()],rates or [rate('standard',20),rate('standing',50)],instant('2026-01-02'),instant('2026-01-03'),config or {})

    def test_missing_intervals_not_zero_and_half_even(self):
        result=self.calculate()
        self.assertEqual(result['import_gbp'],'0.20')
        self.assertEqual(result['import_kwh'],'1.005')
        self.assertEqual(result['missing_intervals'],47)
        self.assertFalse(result['complete'])
        self.assertIsNone(self.calculate(rows=[])['import_kwh'])

    def test_net_export_and_no_ev_battery_double_count(self):
        export={**POINT,'mpan':'fictional-export','is_export':True}
        result=self.calculate(points=[POINT,export],rows=[reading(),reading(kwh='0.5',mpan='fictional-export')])
        self.assertEqual(result['net_gbp'],'0.60')
        self.assertIsNone(result['home_ev_split'])

    def test_replacement_meter_overlap_not_summed(self):
        result=self.calculate(rows=[reading(kwh='1'),reading(kwh='2',serial='replacement')])
        self.assertEqual(result['received_intervals'],0)
        self.assertTrue(any('Overlapping' in gap for gap in result['gaps']))

    def test_identical_readings_under_two_serials_count_once(self):
        # Octopus can list one physical meter under two serials with the same data.
        result=self.calculate(rows=[reading(kwh='1'),reading(kwh='1',serial='second-serial')])
        self.assertEqual(result['received_intervals'],1)
        self.assertEqual(result['import_kwh'],'1')
        self.assertFalse(any('Overlapping' in gap for gap in result['gaps']))

    def test_historical_transition(self):
        point={**POINT,'agreements':[{'tariff_code':'OLD','valid_from':'2026-01-01','valid_to':'2026-01-02T00:30:00Z'},{'tariff_code':'NEW','valid_from':'2026-01-02T00:30:00Z','valid_to':None}]}
        result=self.calculate(points=[point],rows=[reading(kwh='1'),reading('2026-01-02T00:30:00Z','2026-01-02T01:00:00Z','1')],rates=[rate('standard',10,'OLD'),rate('standard',30,'NEW'),rate('standing',50,'OLD')])
        self.assertEqual(result['import_gbp'],'0.40')

    def test_dst_has_46_and_50_intervals(self):
        for day,count in [('2026-03-29',46),('2026-10-25',50)]:
            start,end=bounds('today',day,instant('2027-01-01'))
            result=costs([POINT],[],[],start,end,{})
            self.assertEqual(result['expected_intervals'],count)

    def test_unknown_payment_or_day_night_is_not_guessed(self):
        rates=[{**rate('standard',20),'payment_method':'DIRECT_DEBIT'},{**rate('standard',30),'payment_method':'NON_DIRECT_DEBIT'},rate('standing',50)]
        self.assertEqual(self.calculate(rates=rates)['priced_intervals'],0)
        self.assertEqual(self.calculate(rates=rates,config={'payment_method':'DIRECT_DEBIT'})['import_gbp'],'0.20')
        self.assertEqual(self.calculate(rates=[rate('day',30),rate('night',10)])['priced_intervals'],0)

    def test_intelligent_allowance_and_boost_not_inferred(self):
        result=self.calculate(config={'billing_policy':'intelligent-unallocated','planned_slots':[{'type':'BOOST','planned_kwh':'99'}]})
        self.assertEqual(result['import_gbp'],'0.20')
        self.assertTrue(result['estimate'])
        self.assertTrue(any('allowance' in gap for gap in result['gaps']))

    def test_confirmed_day_night_baseline_is_not_ev_allocation(self):
        rates=[rate('day',30),rate('night',10),rate('ev_off_peak',5),rate('ev_peak',40),rate('standing',50)]
        config={'billing_policy':'intelligent-unallocated','off_peak_start':'23:30','off_peak_end':'05:30','policy_effective_from':'2026-01-01'}
        result=self.calculate(rates=rates,config=config)
        self.assertEqual(result['import_gbp'],'0.10')
        self.assertIsNone(result['home_ev_split'])
        self.assertTrue(result['estimate'])
        config['policy_effective_from']='2026-02-01'
        self.assertEqual(self.calculate(rates=rates,config=config)['priced_intervals'],0)

class TransportTests(unittest.TestCase):
    def test_rest_rejected_key_and_rate_limit_are_redacted(self):
        transport=Transport('private-fixture-key')
        transport.opener=Mock()
        for http_code, expected in [(401,'credentials_rejected'),(429,'rate_limited')]:
            transport.opener.open.side_effect=HTTPError('https://api.octopus.energy/v1/accounts/fixture/',http_code,'sensitive body',{'Retry-After':'180'},None)
            with self.assertRaises(ProviderError) as error:transport.get('accounts/fixture/')
            self.assertEqual(error.exception.code,expected)
            self.assertEqual(error.exception.retry_after,180)
            self.assertNotIn('private-fixture-key',str(error.exception))

    def test_pagination_and_trusted_hosts(self):
        transport=Transport('fictional-key')
        transport.get=Mock(side_effect=[{'results':[1],'next':'https://api.octopus.energy/v1/items/?page=2'},{'results':[2],'next':None}])
        self.assertEqual(list(transport.pages('items/')),[[1],[2]])
        for url in ['http://api.octopus.energy/v1/a','https://evil.invalid/v1/a','https://api.octopus.energy@evil.invalid/v1/a','https://api.octopus.energy/not-v1/','https://api.oegb-kraken.energy.evil.invalid/v1/a','https://api.oegb-kraken.energy:8443/v1/a']:
            with self.assertRaises(ProviderError):trusted_url(url)

    def test_kraken_host_links_are_canonicalised(self):
        # Product metadata advertises tariff links on api.oegb-kraken.energy; requests still go to api.octopus.energy.
        self.assertEqual(trusted_url('https://api.oegb-kraken.energy/v1/products/P/electricity-tariffs/T/day-unit-rates/?page=2'),
                         'https://api.octopus.energy/v1/products/P/electricity-tariffs/T/day-unit-rates/?page=2')
        transport=Transport('fictional-key')
        transport.get=Mock(side_effect=[{'results':[1],'next':'https://api.oegb-kraken.energy/v1/items/?page=2'},{'results':[2],'next':None}])
        self.assertEqual(list(transport.pages('items/')),[[1],[2]])
        self.assertEqual(transport.get.call_args_list[1].args[0],'https://api.octopus.energy/v1/items/?page=2')

    def token(self,exp):
        return 'header.'+base64.urlsafe_b64encode(json.dumps({'exp':exp}).encode()).decode().rstrip('=')+'.signature'

    def test_simultaneous_token_refresh_single_flight(self):
        transport=Mock(key='fictional-key');transport.request.return_value={'data':{'obtainKrakenToken':{'token':self.token(time.time()+3600)}}}
        gql=GraphQL(transport)
        with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(lambda _:gql._token(),range(8)))
        self.assertEqual(transport.request.call_count,1)
        self.assertEqual(transport.request.call_args.kwargs['body']['variables']['input'],{'APIKey':'fictional-key'})
        gql.expires=0;gql._token();self.assertEqual(transport.request.call_count,2)

    def test_http_200_graphql_partial_data_preserved(self):
        transport=Mock(key='fictional');gql=GraphQL(transport);gql.token='token';gql.expires=time.time()+3600
        transport.request.return_value={'data':{'devices':[{'id':'fictional'}]},'errors':[{'extensions':{'errorCode':'KT-CT-1113'}}]}
        data,codes=gql.query('query',{})
        self.assertEqual(data['devices'][0]['id'],'fictional');self.assertEqual(codes,['KT-CT-1113'])
        self.assertEqual(transport.request.call_args.args[1],{'Authorization':'token'})

    def test_invalid_key_auth_backoff(self):
        transport=Mock(key='invalid');transport.request.return_value={'errors':[{'message':'secret must never escape'}]}
        gql=GraphQL(transport)
        for _ in range(2):
            with self.assertRaises(ProviderError) as error:gql._token()
            self.assertNotIn('secret',str(error.exception))
        self.assertEqual(transport.request.call_count,1)

    def test_properties_and_export_mapping(self):
        transport=Mock();transport.get.return_value={'properties':[{'id':1,'electricity_meter_points':[{'mpan':'in','meters':[{'serial_number':'first'},{'serial_number':'replacement'}],'agreements':[]}]},{'id':2,'moved_out_at':'2025-01-01','electricity_meter_points':[{'mpan':'out','is_export':True,'meters':[],'agreements':[]}]}]}
        properties=discover(transport,'A-FICTIONAL')
        self.assertEqual(len(properties),2);self.assertEqual(len(properties[0]['points'][0]['meters']),2);self.assertTrue(properties[1]['points'][0]['is_export'])

    def test_four_rate_resources_discovered_not_guessed_from_1r(self):
        transport=Mock();transport.get.return_value={'four_rate_ev_electricity_tariffs':{'_A':{'direct_debit_monthly':{'code':TARIFF,'links':[{'method':'GET','rel':'ev_device_peak_unit_rates','href':'https://api.octopus.energy/v1/products/fixture/peak/'},{'method':'GET','rel':'night_unit_rates','href':'https://api.octopus.energy/v1/products/fixture/night/'}]}}}}
        result=rate_resources(transport,POINT['agreements'][0])
        self.assertEqual(set(result),{'ev_peak','night'})

    def test_intelligent_go_product_with_kraken_links(self):
        base='https://api.oegb-kraken.energy/v1/products/IOG-SMB-VAR-24-10-29/electricity-tariffs/'+TARIFF+'/'
        links=[{'method':'GET','rel':rel,'href':base+path} for rel,path in [('standing_charges','standing-charges/'),('day_unit_rates','day-unit-rates/'),('night_unit_rates','night-unit-rates/'),('ev_device_peak_unit_rates','ev-device-peak-unit-rates/'),('ev_device_off_peak_unit_rates','ev-device-off-peak-unit-rates/')]]
        transport=Mock();transport.get.return_value={'code':'IOG-SMB-VAR-24-10-29','four_rate_ev_electricity_tariffs':{'_G':{'direct_debit_monthly':{'code':TARIFF,'links':links}}}}
        result=rate_resources(transport,POINT['agreements'][0])
        self.assertEqual(set(result),{'standing','day','night','ev_peak','ev_off_peak'})
        self.assertTrue(all(url.startswith('https://api.octopus.energy/v1/products/IOG-SMB-VAR-24-10-29/') for url in result.values()))

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.engine=create_engine('sqlite:///'+self.temp.name+'/fixture.db');Base.metadata.create_all(self.engine)
        self.sessions=sessionmaker(self.engine);self.store=Store(1,self.sessions)
    def tearDown(self):self.engine.dispose();self.temp.cleanup()

    def test_corrected_reading_upsert_household_isolation(self):
        self.store.put('reading',reading(),'same');self.store.put('reading',reading(kwh='2'),'same')
        self.assertEqual(len(self.store.rows('reading')),1);self.assertEqual(self.store.rows('reading')[0]['kwh'],'2')
        self.assertEqual(Store(2,self.sessions).rows('reading'),[])

    def test_restart_recovery_and_duplicate_jobs(self):
        self.store.schedule();self.store.schedule();self.assertEqual(len(self.store.jobs()),1)
        owner=self.store.claim('meter',now=10);self.assertTrue(owner);self.assertIsNone(Store(1,self.sessions).claim('meter',now=20))
        new_owner=Store(1,self.sessions).claim('meter',now=131);self.assertTrue(new_owner);self.assertNotEqual(owner,new_owner)
        self.store.finish('meter',owner,0);self.assertIsNone(self.store.claim('meter',now=140))

    def test_household_configuration_and_dispatch_cannot_overlap_ingestion(self):
        for kind in ('meter','dispatch','configuration'):self.store.schedule(kind)
        self.assertTrue(self.store.claim('meter',now=10))
        self.assertIsNone(self.store.claim('dispatch',now=11));self.assertIsNone(self.store.claim('configuration',now=11))

    def test_background_ingestion_persists_and_corrects_readings(self):
        from datetime import timedelta
        now=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=1)
        properties=[{'id':'fixture-property','moved_in_at':None,'moved_out_at':None,'points':[POINT]}]
        self.store.put('config',{'property_id':'fixture-property','backfill_days':90})
        self.store.schedule('meter');owner=self.store.claim('meter')
        transport=Mock()
        value=['1.001']
        def pages(path,query=None,private=True):
            if 'consumption' in path:
                return iter([[{'interval_start':now.isoformat(),'interval_end':(now+timedelta(minutes=30)).isoformat(),'consumption':value[0]}]])
            return iter([[{'valid_from':'2026-01-01T00:00:00Z','valid_to':None,'value_inc_vat':'20','value_exc_vat':'19.0476'}]])
        transport.pages.side_effect=pages
        with patch.object(service,'Store',lambda _:self.store),patch.object(service,'clients',return_value=({'account_number':'fictional'},transport,None)),patch.object(service,'discover',return_value=properties),patch.object(service,'rate_resources',return_value={'standard':'https://api.octopus.energy/v1/fixture/standard-unit-rates/'}):
            service.sync_meter(1,owner);value[0]='2.002';service.sync_meter(1,owner)
        self.assertEqual(len(self.store.rows('reading')),1)
        self.assertEqual(self.store.rows('reading')[0]['kwh'],'2.002')
        self.assertEqual(self.store.get('health')['state'],'ready')
        self.assertEqual(self.store.get('plan')['commands'],[])
        self.assertEqual(self.store.get('plan')['revision'],2)

    def test_dispatch_cancellation_replaces_plan_not_on_errors(self):
        self.store.put('config',{'device_id':'fixture-device'})
        self.store.put('dispatch',{'slots':[{'start':'old'}]})
        self.store.schedule('dispatch');owner=self.store.claim('dispatch')
        gql=Mock();gql.query.side_effect=[({'devices':[{'id':'fixture-device','name':'Fixture EV','deviceType':'ELECTRIC_VEHICLES'}]},[]),({'completedDispatches':[{'start':'2026-12-16T23:30:00+00:00','end':'2026-12-17T01:00:00+00:00','delta':'-5.25'}]},[]),({'flexPlannedDispatches':[]},[])]
        with patch.object(service,'Store',lambda _:self.store),patch.object(service,'clients',return_value=({'account_number':'fictional'},None,gql)):
            service.sync_dispatch(1,owner)
        self.assertEqual(self.store.get('dispatch')['slots'],[]);self.assertEqual(self.store.get('plan')['commands'],[])
        self.assertEqual(len(self.store.rows('dispatch_snapshot')),1)
        self.assertEqual(self.store.get('dispatch_completed')['slots'],[{'start':'2026-12-16T23:30:00+00:00','end':'2026-12-17T01:00:00+00:00','delta_kwh':'5.25','quality':'completed'}])
        # A failed completed-dispatch query keeps what was stored.
        gql.query.side_effect=[({'devices':[{'id':'fixture-device'}]},[]),({},['KT-CT-1113']),({},['KT-CT-1113'])]
        with patch.object(service,'Store',lambda _:self.store),patch.object(service,'clients',return_value=({'account_number':'fictional'},None,gql)):
            service.sync_dispatch(1,owner)
        self.assertEqual(self.store.get('dispatch')['state'],'unavailable');self.assertEqual(len(self.store.rows('dispatch_snapshot')),1)
        self.assertEqual(len(self.store.get('dispatch_completed')['slots']),1)

    def test_rewards_are_not_confirmed_or_enrolled(self):
        result=rewards.summary();self.assertEqual(result['state'],'unsupported');self.assertIsNone(result['confirmed_gbp']);self.assertEqual(result['events'],[])


class PendingReadingTests(unittest.TestCase):
    def test_unpublished_recent_half_hours_are_pending_not_missing(self):
        from app.integrations.octopus_platform.policy import costs, instant
        now=instant('2026-01-03T12:00:00Z')
        rows=[reading(f'2026-01-02T{h:02d}:{m:02d}:00Z',f'2026-01-02T{h+(m==30):02d}:{(m+30)%60:02d}:00Z','1') for h in range(0,12) for m in (0,30)]
        result=costs([POINT],rows,[],instant('2026-01-02T00:00:00Z'),now,{},now=now)
        # 24 received to 12:00 on the 2nd; the 48 half-hours since then are awaiting Octopus.
        self.assertEqual(result['received_intervals'],24)
        self.assertEqual(result['pending_intervals'],48)
        self.assertEqual(result['missing_intervals'],0)
        old=costs([POINT],rows,[],instant('2026-01-02T00:00:00Z'),now,{},now=instant('2026-01-10T00:00:00Z'))
        self.assertEqual(old['pending_intervals'],0)
        self.assertEqual(old['missing_intervals'],48)
