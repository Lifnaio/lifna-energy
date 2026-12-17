"""Fictional history fixtures: never contact suppliers or send commands."""
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch,Mock
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db import Base
from app.integrations.octopus_platform import history,service
from app.integrations.octopus_platform.store import Store
from app.integrations.octopus_platform.policy import bounds,previous_bounds,instant,utc,RateIndex,rate_at
from test_octopus_platform import POINT,reading,rate

class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.engine=create_engine('sqlite:///'+self.temp.name+'/history.db')
        Base.metadata.create_all(self.engine);self.sessions=sessionmaker(self.engine);self.store=Store(1,self.sessions)
        self.store.put('config',{'property_id':'fictional'})
        self.store.put('properties',[{'id':'fictional','moved_in_at':None,'moved_out_at':None,'points':[POINT]}])
        self.patches=[patch.object(history,'Store',lambda _:self.store),patch.object(service,'Store',lambda _:self.store),patch.object(service,'credentials',return_value={'account_number':'fixture'})]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in self.patches:p.stop()
        self.engine.dispose();self.temp.cleanup()
    def test_recent_first_and_durable_resume_cancel(self):
        result=history.start_import(1,'custom','2026-03-01','2026-03-31')
        self.assertEqual(result['batches'][0]['end'],'2026-04-01')
        self.assertEqual(result['total_batches'],5)
        job=self.store.get('history');job['batches'][0]['state']='complete';self.store.put('history',job)
        self.assertEqual(history.control(1,'pause')['state'],'paused');self.assertFalse(history.runnable(self.store))
        self.assertEqual(history.control(1,'cancel')['state'],'cancelled')
        self.assertEqual(history.control(1,'resume')['completed_batches'],1)
        restored=Store(1,self.sessions)
        self.assertEqual(history.report(restored)['completed_batches'],1)
    def test_default_is_twelve_calendar_months_clamped_to_authorised_agreements(self):
        value=history.start_import(1)
        self.assertEqual(value['mode'],'12months')
        self.assertGreaterEqual(value['requested_start'],'2026-01-01')
    def test_all_starts_from_agreement_not_catalogue(self):
        value=history.start_import(1,'all');self.assertEqual(value['requested_start'],'2026-01-01')
    def test_failed_batch_retries_without_losing_completed_checkpoint(self):
        history.start_import(1,'custom','2026-02-01','2026-02-15')
        job=self.store.get('history');job['batches'][0]['state']='complete';self.store.put('history',job)
        history.record_failure(self.store,'rate_limited')
        self.assertEqual(history.report(self.store)['state'],'retrying')
        value=history.control(1,'retry')
        self.assertEqual(value['completed_batches'],1);self.assertEqual(value['batches'][1]['state'],'pending')
    def test_completed_empty_batches_report_gaps_and_retry(self):
        history.start_import(1,'custom','2026-03-29','2026-03-29')
        self.store.schedule('history');owner=self.store.claim('history')
        with patch.object(service,'sync_meter',return_value={'readings':0,'rate_failures':1}):history.run_batch(1,owner)
        self.store.finish('history',owner,0)
        value=history.report(self.store)
        self.assertEqual(value['state'],'complete');self.assertEqual(value['batches'][0]['missing_intervals'],46)
        self.assertIsNone(value['imported_start'])
        self.assertEqual(history.control(1,'retry')['completed_batches'],0)
    def test_property_change_pauses_import(self):
        history.start_import(1,'custom','2026-01-01','2026-01-02');self.store.put('config',{'property_id':'different'})
        with patch.object(service,'sync_meter') as sync:history.run_batch(1,'unused');sync.assert_not_called()
        self.assertEqual(history.report(self.store)['state'],'paused')
    def test_prices_only_uses_existing_readings_and_checkpoints(self):
        history.start_import(1,'custom','2026-02-01','2026-02-15',prices_only=True)
        self.store.schedule('history');owner=self.store.claim('history')
        with patch.object(service,'sync_meter') as meter,patch.object(service,'clients',return_value=({'account_number':'fixture'},None,Mock())),patch('app.integrations.octopus_platform.historical_rates.sync_missing_export',return_value={'stored_rates':3}) as rates:
            history.run_batch(1,owner)
            meter.assert_not_called();rates.assert_called_once()
        self.store.finish('history',owner,0)
        value=history.report(self.store)
        self.assertEqual(value['completed_batches'],1)
        self.assertEqual(value['batches'][0]['stored_rates'],3)
        history.control(1,'pause');history.control(1,'resume')
        self.assertEqual(history.report(self.store)['completed_batches'],1)
    def test_window_sync_filters_overlap_and_keeps_raw_source_dates(self):
        self.store.schedule('history');owner=self.store.claim('history');transport=Mock()
        item={'interval_start':'2026-03-29T02:00:00+01:00','interval_end':'2026-03-29T02:30:00+01:00','consumption':'1.005'}
        transport.pages.return_value=iter([[item],[item]])
        with patch.object(service,'clients',return_value=({'account_number':'fixture'},transport,None)),patch.object(service,'discover',return_value=self.store.get('properties')),patch.object(service,'rate_resources',return_value={}):
            service.sync_meter(1,owner,(history.local_boundary('2026-03-29'),history.local_boundary('2026-03-30')))
        rows=self.store.rows('reading');self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['kwh'],'1.005');self.assertEqual(rows[0]['source_start'],item['interval_start'])
        self.assertIsNone(self.store.get('cursor'))
        query=transport.pages.call_args.args[1];self.assertEqual(query['page_size'],1500)
    def test_local_custom_and_year_boundaries(self):
        start,end=bounds('custom','2026-03-29',now=instant('2026-04-02'),from_date='2026-03-29')
        self.assertEqual((end-start).total_seconds()/3600,23)
        start,end=bounds('year','2026-05-01',now=instant('2026-06-01'))
        self.assertEqual(start,instant('2026-01-01'))
        before,finish=previous_bounds(start,end,'year');self.assertEqual(before.year,2025)
    def test_authenticated_history_api_start_pause_resume_and_range_validation(self):
        from fastapi import HTTPException
        from types import SimpleNamespace
        from app.main import OctopusHistoryRequest,start_octopus_history,control_octopus_history,octopus_history,octopus_data
        with patch('app.main.require_account',return_value=SimpleNamespace(id=1)):
            result=start_octopus_history(OctopusHistoryRequest(mode='custom',start='2026-03-01',end='2026-03-29'),'fictional-session')
            self.assertEqual(result['state'],'running')
            self.assertEqual(control_octopus_history('pause','fictional-session')['state'],'paused')
            self.assertEqual(control_octopus_history('resume','fictional-session')['state'],'running')
            self.assertEqual(octopus_history('fictional-session')['total_batches'],5)
            with self.assertRaises(HTTPException) as caught:octopus_data('custom','2026-05-01','2026-05-02','fictional-session')
            self.assertEqual(caught.exception.status_code,400)
    def test_interval_index_matches_list_policy(self):
        rates=[rate('standard',20,start='2026-01-01',end='2026-02-01'),rate('standard',30,start='2026-02-01')]
        for stamp in ('2026-01-15','2026-02-01','2026-03-01'):
            self.assertEqual(rate_at(RateIndex(rates),'E-1R-FICTIONAL-26-01-01-A','standard',instant(stamp),None,None),rate_at(rates,'E-1R-FICTIONAL-26-01-01-A','standard',instant(stamp),None,None))
    def test_forecast_only_complete_days_and_never_device_or_savings_claim(self):
        rows=[]
        for d in range(1,9):
            start=instant(f'2026-01-{d:02d}')
            for n in range(48):rows.append(reading(utc(start+timedelta(minutes=30*n)),utc(start+timedelta(minutes=30*(n+1))),'0.5'))
        value=history.insights([POINT],rows,instant('2026-01-10'))
        self.assertTrue(value['available']);self.assertEqual(value['forecast_kwh'],'24.00')
        self.assertEqual(value['scope'],'whole_house_grid_import');self.assertNotIn('cop',value)
        self.assertFalse(history.insights([POINT],rows[:47],instant('2026-01-10'))['available'])
    def test_second_sync_fetches_the_full_backfill_once(self):
        from datetime import timedelta
        self.store.put('config',{**self.store.get('config',default={}),'backfill_days':90,'overlap_days':7})
        transport=Mock();transport.pages.return_value=iter([])
        spans=[]
        def pages(path,query=None,private=True):
            if 'consumption' in path: spans.append((instant(query['period_to'])-instant(query['period_from'])).days)
            return iter([])
        transport.pages.side_effect=pages
        self.store.schedule('meter');owner=self.store.claim('meter')
        with patch.object(service,'clients',return_value=({'account_number':'fixture'},transport,None)),patch.object(service,'discover',return_value=self.store.get('properties')),patch.object(service,'rate_resources',return_value={}),patch.object(service,'Store',lambda _:self.store):
            for _ in range(3): service.sync_meter(1,owner)
        self.assertEqual([spans[0],spans[1],spans[2]],[7,90,7])
        self.assertTrue(self.store.get('cursor')['backfilled'])
