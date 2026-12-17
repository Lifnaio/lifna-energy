"""Durable recent-first imports. A completed date batch is the restart checkpoint."""
import calendar
import uuid
from datetime import datetime, timedelta, time, date, timezone
from decimal import Decimal
from .store import Store
from .policy import LONDON, instant, utc, costs, agreement_at, same_interval
from .discovery import selected_points


def month_shift(day, months):
    total=day.year*12+day.month-1+months
    year,month=divmod(total,12)
    return day.replace(year=year,month=month+1,day=min(day.day,calendar.monthrange(year,month+1)[1]))


def local_boundary(value):
    return datetime.combine(date.fromisoformat(value),time(),LONDON).astimezone(timezone.utc)


def start_import(household, mode='12months', start=None, end=None, prices_only=False):
    from .service import exclusive_configuration, credentials
    @exclusive_configuration
    def create(household):
        store=Store(household)
        if not credentials(household): raise ValueError('Connect Octopus before importing history.')
        config=store.get('config',default={})
        points=selected_points(store.get('properties',default=[]),config)
        if not points: raise ValueError('Select a property before importing history.')
        old=store.get('history',default={})
        if old and report(store)['state'] in ('running','paused','retrying'):
            raise ValueError('Finish or cancel the current import before starting another.')
        today=datetime.now(LONDON).date()
        last=date.fromisoformat(end) if mode=='custom' and end else today
        if mode=='custom':
            if not start or not end: raise ValueError('Enter both start and end dates.')
            first=date.fromisoformat(start)
        elif mode=='all':
            known=[instant(a['valid_from']).astimezone(LONDON).date() for p in points for a in p['agreements'] if a.get('valid_from')]
            if not known: raise ValueError('No earliest agreement date is available. Choose a custom range instead.')
            first=min(known)
        else: first=month_shift(today,-3 if mode=='3months' else -12)
        if first>last or last>today: raise ValueError('Choose a date range ending no later than today.')
        # Occupancy-adjusted agreements establish the authorised range, not catalogue dates.
        known=[instant(a['valid_from']).astimezone(LONDON).date() for p in points for a in p['agreements'] if a.get('valid_from')]
        if known: first=max(first,min(known))
        if first>last: raise ValueError('This range is before the selected property’s agreements.')
        batches=[];finish=last+timedelta(days=1)
        while finish>first:
            begin=max(first,finish-timedelta(days=7))
            batches.append({'start':begin.isoformat(),'end':finish.isoformat(),'state':'pending','attempts':0})
            finish=begin
        job={'id':uuid.uuid4().hex,'property_id':config['property_id'],'mode':mode,'requested_start':first.isoformat(),'requested_end':last.isoformat(),'batches':batches,'created_at':utc(datetime.now(LONDON))}
        job['prices_only']=prices_only
        store.put('history',job);store.put('history_control',{'state':'running'})
        store.schedule('history')
        return report(store)
    return create(household)


def control(household, action):
    if action=='retry':
        from .service import exclusive_configuration
        @exclusive_configuration
        def retry(household):
            store=Store(household);job=store.get('history')
            if not job: raise ValueError('Start an import first.')
            for batch in job['batches']:
                if batch['state']=='failed' or batch.get('missing_intervals',0)>0 or batch.get('rate_failures',0)>0 or (batch.get('export_pricing') or {}).get('missing_intervals'):
                    batch['state']='pending'
            store.put('history',job);store.put('history_control',{'state':'running'});store.schedule('history')
            return report(store)
        return retry(household)
    store=Store(household)
    if not store.get('history'): raise ValueError('Start an import first.')
    state={'pause':'paused','cancel':'cancelled','resume':'running','retry':'running'}[action]
    store.put('history_control',{'state':state})
    # Resume keeps the durable batch checkpoints and respects provider backoff.
    store.schedule('history')
    return report(store)


def runnable(store):
    job=store.get('history',default={})
    return store.get('history_control',default={}).get('state')=='running' and any(b['state']!='complete' for b in job.get('batches',[]))


def report(store):
    job=store.get('history',default={})
    if not job: return {'state':'not_started','completed_batches':0,'total_batches':0,'batches':[]}
    state=store.get('history_control',default={}).get('state','paused')
    done=sum(b['state']=='complete' for b in job['batches'])
    if done==len(job['batches']): state='complete'
    elif state=='running' and any(b['state']=='failed' for b in job['batches']): state='retrying'
    completed=[b for b in job['batches'] if b['state']=='complete']
    return {**job,'state':state,'completed_batches':done,'total_batches':len(job['batches']),
            'imported_start':min((b.get('actual_start') for b in completed if b.get('actual_start')),default=None),
            'imported_end':max((b.get('actual_end') for b in completed if b.get('actual_end')),default=None),
            'message':'All available means retrievable readings within the selected property’s authorised agreements. Empty or missing periods are not zero usage. Pause/cancel takes effect after the current bounded batch.'}


def record_failure(store, code):
    job=store.get('history',default={})
    for batch in job.get('batches',[]):
        if batch['state']!='complete':
            batch.update(state='failed',error=code,attempts=batch.get('attempts',0)+1);break
    store.put('history',job)


def run_batch(household, owner):
    from .service import sync_meter
    store=Store(household)
    if not runnable(store): return
    job=store.get('history');config=store.get('config',default={})
    if config.get('property_id')!=job['property_id']:
        store.put('history_control',{'state':'paused'});return
    batch=next(b for b in job['batches'] if b['state']!='complete')
    start=local_boundary(batch['start']);end=min(local_boundary(batch['end']),datetime.now(LONDON))
    if job.get('prices_only'):
        from .service import clients
        from .historical_rates import sync_missing_export
        saved,_,gql=clients(household)
        points=selected_points(store.get('properties',default=[]),config)
        result=sync_missing_export(store,gql,saved['account_number'],points,start,end,datetime.now(timezone.utc),lambda:store.heartbeat('history',owner))
        outcome={'rate_failures':0,**result}
    else:outcome=sync_meter(household,owner,(start,end))
    points=selected_points(store.get('properties',default=[]),config)
    rows=store.rows('reading');summary=costs(points,rows,store.rows('rate'),start,end,config)
    selected={p['mpan'] for p in points}
    actual=[r for r in rows if r['mpan'] in selected and start<=instant(r['start'])<end and instant(r['end'])<=end]
    batch.update(state='complete',attempts=batch.get('attempts',0)+1,readings=summary['received_intervals'],
                 missing_intervals=summary['missing_intervals'],cost_complete=summary['complete'],
                 rate_failures=outcome['rate_failures'],gaps=summary['gaps'],
                 actual_start=min((r['start'] for r in actual),default=None),actual_end=max((r['end'] for r in actual),default=None))
    batch.pop('error',None)
    batch['stored_rates']=outcome.get('stored_rates',0)
    batch['export_pricing']=summary.get('export_pricing')
    store.put('history',job)


def insights(points, rows, now=None):
    """Whole-house baseline, using complete observed days only. Never a device model."""
    now=now or datetime.now(LONDON);today=now.astimezone(LONDON).date()
    imports=[p for p in points if not p['is_export']]
    selected={p['mpan'] for p in imports};days={}
    for row in rows:
        at=instant(row['start']);day=at.astimezone(LONDON).date()
        if row['mpan'] not in selected or not today-timedelta(days=56)<=day<today: continue
        days.setdefault(day,{}).setdefault((row['mpan'],utc(at)),[]).append(row)
    totals=[]
    for day, readings in sorted(days.items()):
        start=local_boundary(day.isoformat());end=local_boundary((day+timedelta(days=1)).isoformat())
        expected=set();at=instant(utc(start))
        while at<end:
            for p in imports:
                if agreement_at(p,at,at+timedelta(minutes=30)):expected.add((p['mpan'],utc(at)))
            at+=timedelta(minutes=30)
        readings={key:same_interval(rows) for key,rows in readings.items()}
        if not expected or set(readings)!=expected or any(len(v)!=1 or instant(v[0]['end'])-instant(v[0]['start'])!=timedelta(minutes=30) for v in readings.values()):continue
        totals.append((day,sum((Decimal(v[0]['kwh']) for v in readings.values()),Decimal(0))))
    target=today+timedelta(days=1);matched=[v for d,v in totals if d.weekday()==target.weekday()]
    values=matched if len(matched)>=3 else [v for d,v in totals]
    available=len(values)>=7 or len(matched)>=3
    return {'available':available,'scope':'whole_house_grid_import','complete_days':len(totals),'sample_days':len(values),'target_date':target.isoformat(),
        'forecast_kwh':str((sum(values)/len(values)).quantize(Decimal('.01'))) if available else None,
        'range_kwh':[str(min(values)),str(max(values))] if available else None,
        'confidence':'baseline_only' if available else 'insufficient_history',
        'method':'Mean of matching weekdays (at least three), otherwise at least seven complete days in the last eight weeks. Range is observed sample min/max, not a statistical confidence interval.',
        'recommendation':'Use this whole-house baseline to review demand against verified tariff windows. It does not identify heat-pump or EV demand; no automatic control or attributable savings is inferred.' if available else 'A few more complete days of meter readings are needed before tomorrow can be forecast.',
        'limitations':'No weather normalisation or device allocation. Solar and battery operation affect grid import. Observed changes are not savings attributable to lifnaEnergy.'}
