"""Household-scoped orchestration. Browser GETs only read persisted snapshots."""
import asyncio
import hashlib
import json
import logging
import random
import threading
import time
from functools import wraps
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from sqlalchemy import select
from ...db import SessionLocal, SettingRecord, ProviderJob
from ...config import get_settings
from ...local_secrets import encrypt, decrypt
from .store import Store
from .transport import Transport, GraphQL, ProviderError
from .queries import DEVICES, DISPATCHES
from .discovery import discover, selected_points, safe_properties, rate_resources
from .policy import instant, utc, bounds, costs, rate_at, meter_rate, agreement_at, VERSION
from . import rewards
from .schedules import supplier_schedule

logger=logging.getLogger(__name__)
# Octopus allows up to 1,500 rows per page; 100 meant dozens of requests per sync and hit rate limits.
PAGE_SIZE=1500
_lock=threading.RLock()
_clients={}

def credentials(household):
    settings=get_settings()
    with SessionLocal() as db:
        row=db.get(SettingRecord,f'octopus_credentials:{household}')
    if not row: return None
    try: return json.loads(decrypt(row.value,settings.credentials_key_path) or '{}') or None
    except ValueError: return None

def clients(household):
    saved=credentials(household)
    if not saved: raise ProviderError('not_configured')
    fingerprint=hashlib.sha256(json.dumps(saved,sort_keys=True).encode()).hexdigest()
    with _lock:
        old=_clients.get(household)
        if not old or old[0]!=fingerprint:
            transport=Transport(saved['api_key'])
            _clients[household]=(fingerprint,transport,GraphQL(transport))
        return saved,_clients[household][1],_clients[household][2]

def test_credentials(number,key):
    return discover(Transport(key),number)

def exclusive_configuration(operation):
    @wraps(operation)
    def wrapped(household,*args,**kwargs):
        store=Store(household);store.schedule('configuration')
        owner=store.claim('configuration')
        if not owner: raise ProviderError('sync_running')
        try:return operation(household,*args,**kwargs)
        finally:store.finish('configuration',owner,0)
    return wrapped

EV_TYPES={'ELECTRIC_VEHICLES','ELECTRIC_VEHICLE','CHARGE_POINTS','CHARGE_POINT'}

def autofill(store,config=None):
    """Fill settings Octopus lets us infer, once each, so setup needs only the API key and account number.

    Each key is filled at most once (tracked in `autofilled`), so a later choice in
    Settings is never overwritten. Payment method can't be read from the public API;
    most Octopus customers pay by Direct Debit, so that is assumed and shown as such.
    """
    config=dict(config if config is not None else store.get('config',default={}))
    done=set(config.get('autofilled',[]));changed=False
    properties=store.get('properties',default=[])
    active=[p for p in properties if not p.get('moved_out_at')]
    if not config.get('property_id') and len(active)==1 and 'property_id' not in done:
        config['property_id']=active[0]['id'];done.add('property_id');changed=True
    points=selected_points(properties,config)
    if config.get('payment_method','unknown')=='unknown' and 'payment_method' not in done:
        config['payment_method']='DIRECT_DEBIT';done.add('payment_method');changed=True
    if config.get('billing_policy','unknown')=='unknown' and 'billing_policy' not in done and points:
        now=datetime.now(timezone.utc)
        tariffs=[agreement_at(p,now) or '' for p in points if not p['is_export']]
        if tariffs:
            smart=any(any(m in t.upper() for m in ('INTELLI','IOG-')) for t in tariffs)
            config['billing_policy']='intelligent-unallocated' if smart else 'published-meter'
            done.add('billing_policy');changed=True
    evs=[d for d in store.get('devices',default=[]) if (d.get('type') or '').upper() in EV_TYPES]
    if not config.get('device_id') and len(evs)==1 and 'device_id' not in done:
        config['device_id']=evs[0]['id'];done.add('device_id');changed=True
    if changed:
        config['autofilled']=sorted(done);store.put('config',config)
    return config

@exclusive_configuration
def connect(household,number,key):
    # Verify first: a mistyped replacement never overwrites a working key.
    properties=test_credentials(number,key)
    store=Store(household)
    if any(job['running'] and job['kind']!='configuration' for job in store.jobs()):
        raise ProviderError('sync_running')
    with SessionLocal() as db:
        record=db.get(SettingRecord,f'octopus_credentials:{household}')
        previous=credentials(household)
        identity=hashlib.sha256(number.encode()).hexdigest()
        previous_identity=store.get('connection_identity')
        if (previous and previous.get('account_number')!=number) or (previous_identity and previous_identity!=identity):
            raise ValueError('This household already has history for another Octopus account. Use a separate local household account to avoid mixing records.')
        sealed=encrypt(json.dumps({'account_number':number,'api_key':key}),get_settings().credentials_key_path)
        if record: record.value=sealed
        else: db.add(SettingRecord(key=f'octopus_credentials:{household}',value=sealed))
        db.commit()
    store.put('connection_identity',identity)
    store.put('properties',properties)
    config=store.get('config',default={})
    active=[p for p in properties if not p.get('moved_out_at')]
    if not config.get('property_id') and len(active)==1: config['property_id']=active[0]['id']
    config.setdefault('backfill_days',90);config.setdefault('sync_minutes',60);config.setdefault('overlap_days',7)
    config.setdefault('billing_policy','unknown');config.setdefault('payment_method','unknown')
    store.put('config',config);config=autofill(store,config)
    store.put('health',{'connected':True,'state':'queued' if config.get('property_id') else 'select_property','message':'Credentials verified. Select your property, then allow initial sync to finish.','last_success':None})
    store.schedule('meter');store.schedule('dispatch')
    return status(household)

@exclusive_configuration
def configure(household,changes):
    store=Store(household)
    if any(job['running'] and job['kind']!='configuration' for job in store.jobs()): raise ProviderError('sync_running')
    properties=store.get('properties',default=[])
    if changes.get('property_id') not in {p['id'] for p in properties}: raise ValueError('Choose a discovered property.')
    if changes.get('device_id') and changes['device_id'] not in {d['id'] for d in store.get('devices',default=[])}: raise ValueError('Choose a discovered device.')
    old=store.get('config',default={})
    from .fallback import validate_fallbacks
    fallbacks=changes.get('tariff_fallbacks',old.get('tariff_fallbacks',[]))
    validate_fallbacks(fallbacks)
    allowed={(a['tariff_code'],'export' if p['is_export'] else 'import') for p in selected_points(properties,changes) for a in p['agreements']}
    if any((r['tariff_code'],r['direction']) not in allowed for r in fallbacks):
        raise ValueError('Tariff fallback: choose an agreement belonging to the selected property.')
    if changes.get('policy_effective_from'):
        datetime.fromisoformat(changes['policy_effective_from'])
    if changes.get('off_peak_start') == changes.get('off_peak_end') and changes.get('off_peak_start'):
        raise ValueError('Off-peak start and end must differ.')
    changed=old.get('property_id')!=changes.get('property_id')
    merged={**old,**changes,'autofilled':old.get('autofilled',[])}
    # Manual off-peak hours only apply once a billing arrangement is known.
    if merged.get('off_peak_start') and merged.get('billing_policy','unknown')=='unknown': merged['billing_policy']='published-meter'
    store.put('config',merged)
    if changed or changes.get('backfill_days',90)>old.get('backfill_days',90): store.put('cursor',{})
    if old.get('device_id')!=changes.get('device_id'): store.put('dispatch',{'state':'awaiting_sync','slots':[]})
    store.schedule('meter',True);store.schedule('dispatch')
    return status(household)

@exclusive_configuration
def disconnect(household):
    store=Store(household)
    if any(job['running'] and job['kind']!='configuration' for job in store.jobs()): raise ProviderError('sync_running')
    saved=credentials(household)
    if saved: store.put('connection_identity',hashlib.sha256(saved['account_number'].encode()).hexdigest())
    with SessionLocal() as db:
        record=db.get(SettingRecord,f'octopus_credentials:{household}')
        if record: db.delete(record);db.commit()
    with _lock: _clients.pop(household,None)
    # Retain historical meter/rate records, but never continue scheduling.
    store.put('health',{'connected':False,'state':'disconnected','message':'Disconnected. Historical records remain local; no new supplier requests will run.'})
    return status(household)

def status(household):
    store=Store(household); health=store.get('health',default={})
    configured=credentials(household) is not None
    # Fill detected settings straight away for households connected before autofill existed.
    config=autofill(store) if configured else store.get('config',default={})
    properties=store.get('properties',default=[]);points=selected_points(properties,config)
    device_state=store.get('device_health',default={'state':'awaiting_sync'})
    now=datetime.now(timezone.utc)
    from .policy import LONDON
    schedules=[]
    for point in points:
        if point['is_export']: continue
        tariff=agreement_at(point,now)
        schedule=supplier_schedule(tariff or '',now.astimezone(LONDON).date().isoformat())
        if schedule: schedules.append({'tariff':tariff,**schedule})
    return {'provider':'Octopus Energy','configured':configured,'connected':bool(configured and health.get('connected')),
        'automatic_schedules':schedules,
        'state':health.get('state','not_configured'),'message':health.get('message','Enter your API key and account number. No Octopus password is needed.'),
        'last_success':health.get('last_success'),'progress':health.get('progress'),'config':config,'properties':safe_properties(properties),'devices':store.get('devices',default=[]),'jobs':store.jobs(),
        'capabilities':{'consumption':'available' if points else 'select_property','tariffs':store.get('tariff_health',default={'state':'awaiting_sync'})['state'],'export':'available' if any(p['is_export'] for p in points) else 'no_export_meter','smart_charging':device_state['state'],'rewards':'manage_in_octopus'},'rewards':rewards.summary()}

def sync_meter(household,owner,window=None):
    saved,transport,gql=clients(household);store=Store(household)
    config=store.get('config',default={});previous=store.get('health',default={})
    properties=discover(transport,saved['account_number']);store.put('properties',properties)
    config=autofill(store,config)
    points=selected_points(properties,config)
    if not points:
        store.put('health',{**previous,'connected':True,'state':'select_property','message':'Select a property with electricity meters.'});return
    now=datetime.now(timezone.utc);cursor=store.get('cursor',default={})
    backfill=config.get('backfill_days',90)
    # The first sync fetches a week so the dashboard fills quickly. The next one
    # fetches the full backfill window once; after that only recent days are
    # rechecked. (Previously the full window was never fetched.)
    if not cursor.get('at'): start=now-timedelta(days=min(backfill,7))
    elif not cursor.get('backfilled'): start=now-timedelta(days=backfill)
    else: start=max(now-timedelta(days=backfill),instant(cursor['at'])-timedelta(days=config.get('overlap_days',7)))
    finish=now
    job_kind='history' if window else 'meter'
    if window: start,finish=window
    query={'period_from':utc(start),'period_to':utc(finish),'page_size':PAGE_SIZE,'order_by':'period'}
    read_count=0;rate_failures=0
    for point in points:
        for meter in point['meters']:
            path=f"electricity-meter-points/{quote(point['mpan'],safe='')}/meters/{quote(meter['serial'],safe='')}/consumption/"
            for page in transport.pages(path,query):
                store.heartbeat(job_kind,owner)
                batch=[]
                for row in page:
                    if row.get('consumption') is None: continue
                    begin,end=instant(row['interval_start']),instant(row['interval_end'])
                    if begin<start or end>finish or end<=begin: continue
                    key=f"{point['mpan']}:{meter['serial']}:{utc(begin)}"
                    if not agreement_at(point,begin,end): continue
                    batch.append((key,{'mpan':point['mpan'],'serial':meter['serial'],'direction':'export' if point['is_export'] else 'import','start':utc(begin),'end':utc(end),'source_start':row['interval_start'],'source_end':row['interval_end'],'kwh':str(row['consumption']),'source':'octopus-rest-consumption','fetched_at':utc(now)}))
                store.put_many('reading',batch);read_count+=len(batch)
                store.put('health',{**previous,'connected':True,'state':'syncing','progress':read_count,'message':'Importing historical meter intervals…'})
        for agreement in point['agreements']:
            if not agreement.get('product'): rate_failures+=1;continue
            if agreement.get('valid_to') and instant(agreement['valid_to'])<start: continue
            if agreement.get('valid_from') and instant(agreement['valid_from'])>=finish: continue
            tariff=agreement['tariff_code']
            try:
                resources=rate_resources(transport,agreement)
            except ProviderError as error:
                if error.code=='rate_limited': raise
                rate_failures+=1;continue
            store.put('rate_resources',{'tariff':tariff,'kinds':list(resources)},key=tariff)
            for kind, resource in resources.items():
                if point['is_export'] and kind=='standing': continue
                try:
                    # Revisit rate history so a previously unavailable resource can recover.
                    for page in transport.pages(resource,{'period_from':utc(start if window else now-timedelta(days=config.get('backfill_days',90))),'period_to':utc(finish if window else now+timedelta(days=2)),'page_size':PAGE_SIZE},private=False):
                        store.heartbeat(job_kind,owner)
                        store.put_many('rate',[(f"{tariff}:{kind}:{r['valid_from']}:{r.get('payment_method')}",{'tariff':tariff,'product':agreement['product'],'kind':kind,'valid_from':r['valid_from'],'valid_to':r.get('valid_to'),'payment_method':r.get('payment_method'),'inc_vat':str(r['value_inc_vat']),'exc_vat':str(r.get('value_exc_vat')),'source':'octopus-rest-'+resource,'fetched_at':utc(now)}) for r in page if r.get('value_inc_vat') is not None])
                except ProviderError as error:
                    if error.code=='rate_limited': raise
                    rate_failures+=1
    if not window and any(p['is_export'] for p in points):
        from .account_rates import sync_export_rates
        try:
            sync_export_rates(store,gql,saved['account_number'],points,now)
        except ProviderError as error:
            if error.code=='rate_limited':raise
            rate_failures+=1
    from .historical_rates import sync_missing_export
    export_result=sync_missing_export(store,gql,saved['account_number'],points,start,finish,now,lambda:store.heartbeat(job_kind,owner))
    if not window: store.put('cursor',{'at':utc(now),'backfilled':bool(cursor.get('at'))})
    store.put('tariff_health',{'state':'partial' if rate_failures else 'available'})
    store.put('health',{'connected':True,'state':'ready','progress':read_count,'last_success':utc(now),'message':'Historical meter sync complete. Supplier readings can arrive a day or more late.'})
    publish_plan(household,'tariff_or_readings_updated')
    return {'readings':read_count,'rate_failures':rate_failures,**export_result}

EVENT_KINDS={'TURN_DOWN':'saving_session','TURN_UP':'happy_hour','WEEKEND_HAPPY_HOUR':'happy_hour'}
EVENTS_EVERY=timedelta(minutes=30)

def sync_events(store,gql,account,now=None):
    """Joined Octoplus events (Saving Sessions, Power Downs, Happy Hours) for the planner. Failures keep what's stored."""
    from .queries import SAVING_SESSIONS
    now=now or datetime.now(timezone.utc)
    previous=store.get('octopus_events',default={}) or {}
    try:
        if previous.get('checked_at') and now-instant(previous['checked_at'])<EVENTS_EVERY: return previous
    except (TypeError,ValueError): pass
    try:
        data,errors=gql.query(SAVING_SESSIONS,{'account':account})
    except ProviderError as error:
        if error.code=='rate_limited': raise
        return previous
    account_data=((data or {}).get('savingSessions') or {}).get('account')
    if errors or not isinstance(account_data,dict):
        store.put('octopus_events',{**previous,'checked_at':utc(now),'state':'unavailable'});return previous
    events=[]
    for row in account_data.get('joinedEvents') or []:
        kind=EVENT_KINDS.get((row or {}).get('eventType'))
        try: begin,finish=instant(row['startAt']),instant(row['endAt'])
        except (KeyError,TypeError,ValueError): continue
        if not kind or finish<=begin or finish<=now-timedelta(days=1) or finish-begin>timedelta(hours=6): continue
        events.append({'kind':kind,'start':utc(begin),'end':utc(finish),'source':'octopus','id':str(row.get('eventId') or '')})
    value={'state':'available','checked_at':utc(now),'joined_campaign':bool(account_data.get('hasJoinedCampaign')),
           'events':sorted(events,key=lambda e:e['start'])}
    store.put('octopus_events',value)
    if [e['start'] for e in previous.get('events') or []]!=[e['start'] for e in value['events']]:
        store.put('replan',{'reason':'octopus_events_changed','at':utc(now)})
    return value

def sync_dispatch(household,owner):
    saved,transport,gql=clients(household);store=Store(household)
    data,errors=gql.query(DEVICES,{'account':saved['account_number']})
    raw=data.get('devices')
    if raw is None:
        store.put('device_health',{'state':'unavailable','codes':errors});return
    devices=[{'id':str(d['id']),'name':d.get('name') or 'Registered device','type':d.get('deviceType')} for d in raw if d and d.get('id')]
    store.put('devices',devices);store.put('device_health',{'state':'partial' if errors else 'available' if devices else 'no_devices','codes':errors})
    device=autofill(store).get('device_id')
    if not device or device not in {d['id'] for d in devices}: return
    store.heartbeat('dispatch',owner)
    sync_completed_dispatches(store,gql,saved['account_number'])
    data,errors=gql.query(DISPATCHES,{'device':device})
    # Never interpret a failed/partial operation as cancellation.
    if errors or data.get('flexPlannedDispatches') is None:
        previous=store.get('dispatch',default={});store.put('dispatch',{**previous,'state':'unavailable'});return
    now=datetime.now(timezone.utc)
    slots=[{'start':utc(instant(r['start'])),'end':utc(instant(r['end'])),'planned_kwh':str(r['energyAddedKwh']) if r.get('energyAddedKwh') is not None else None,'type':r['type'],'quality':'planned'} for r in data['flexPlannedDispatches'] if r and instant(r['end'])>now]
    previous=store.get('dispatch',default={})
    snapshot={'state':'available','updated_at':utc(now),'device_id':device,'slots':slots,'actual_status':'unknown'}
    store.put('dispatch',snapshot)
    if previous.get('slots')!=slots:
        store.put('dispatch_snapshot',snapshot,key=utc(now))
        publish_plan(household,'dispatch_changed')
        # Ask the comfort planner to re-plan now rather than at the next half-hour.
        store.put('replan',{'reason':'dispatch_changed','at':utc(now)})

def sync_completed_dispatches(store,gql,account):
    """Keep the smart-charge slots Octopus reports as run. Failures leave stored slots as they are."""
    from .queries import COMPLETED_DISPATCHES
    try:
        data,errors=gql.query(COMPLETED_DISPATCHES,{'account':account})
    except ProviderError as error:
        if error.code=='rate_limited': raise
        return
    rows=(data or {}).get('completedDispatches')
    if errors or not isinstance(rows,list): return
    slots={s['start']:s for s in store.get('dispatch_completed',default={}).get('slots',[])}
    for row in rows:
        try:
            begin,finish=instant(row['start']),instant(row['end'])
        except (KeyError,TypeError,ValueError):continue
        if finish<=begin: continue
        try: delta=str(abs(Decimal(str(row['delta'])))) if row.get('delta') is not None else None
        except InvalidOperation: delta=None
        slots[utc(begin)]={'start':utc(begin),'end':utc(finish),'delta_kwh':delta,'quality':'completed'}
    kept=sorted(slots.values(),key=lambda s:s['start'])[-2000:]
    store.put('dispatch_completed',{'slots':kept,'updated_at':utc(datetime.now(timezone.utc))})

def publish_plan(household,reason):
    """Replace the observation plan atomically; no command executor is invoked."""
    store=Store(household);now=datetime.now(timezone.utc)
    previous=store.get('plan',default={})
    from .history import insights
    baseline=insights(selected_points(store.get('properties',default=[]),store.get('config',default={})),store.rows('reading'))
    plan={'revision':previous.get('revision',0)+1,'supersedes':previous.get('revision'),'reason':reason,'updated_at':utc(now),'expires_at':utc(now+timedelta(minutes=15)),
          'mode':'observe','commands':[],'demand_baseline':baseline,'ev_authority':'Octopus','confidence':'insufficient_for_device_control',
          'message':'Octopus manages EV charging. Tariffs and dispatch changes are observed; battery and heating actions require independent fresh telemetry, verified eligibility and authorised controls.'}
    store.put('plan',plan)
    store.put('event',{'kind':reason,'starts_at':utc(now),'revision':plan['revision']},key=str(plan['revision']))

def overview(household,period='today',date=None,from_date=None):
    store=Store(household);config=store.get('config',default={});points=selected_points(store.get('properties',default=[]),config)
    start,end=bounds(period,date,from_date=from_date);rates=store.rows('rate');readings=store.rows('reading')
    summary=costs(points,readings,rates,start,end,config,chart_granularity={'today':'hour','week':'day','month':'day','year':'month'}.get(period))
    from .history import insights, report
    from .policy import previous_bounds
    before_start,before_end=previous_bounds(start,end,period)
    comparison=costs(points,readings,rates,before_start,before_end,config,chart_granularity=summary['chart_granularity'])
    analysis=insights(points,readings)
    from .forecast_price import forecast_price
    analysis['price']=forecast_price(analysis,points,rates,config)
    now=datetime.now(timezone.utc);current=[];standing=[];future=[];published=[]
    for point in points:
        if point['is_export']: continue
        tariff=agreement_at(point,now)
        if tariff:
            for kind in ('standard','day','night','ev_peak','ev_off_peak'):
                quoted=rate_at(rates,tariff,kind,now,None,config.get('payment_method'))
                if quoted is not None: published.append({'kind':kind,'rate_pence':str(quoted)})
            value=meter_rate(rates,tariff,now,None,config)
            charge=rate_at(rates,tariff,'standing',now,None,config.get('payment_method'))
            if value is not None: current.append(value)
            if charge is not None: standing.append(charge)
            for row in rates:
                if row['tariff']==tariff and row['kind']=='standard' and row.get('valid_to') and now<instant(row['valid_to'])<=now+timedelta(days=2) and row.get('payment_method') in (None,'',config.get('payment_method')):
                    future.append({'start':utc(max(now,instant(row['valid_from']))),'end':row['valid_to'],'rate_pence':row['inc_vat']})
    cheap=min(future,key=lambda r:(float(r['rate_pence']),r['start'])) if future and len(current)==1 else None
    from .tariff_details import tariff_details
    from .ev import summary as ev_summary
    from .usage import ev_period, dispatch_windows
    windows=dispatch_windows(stored_dispatches(store))
    month_start,month_end=bounds('month',date)
    estimate={'current':ev_period(points,readings,rates,config,start,end,windows,summary['chart'],summary['chart_granularity']),
              'previous':ev_period(points,readings,rates,config,before_start,before_end,windows,comparison['chart'],comparison['chart_granularity']),
              'monthly':ev_period(points,readings,rates,config,month_start,month_end,windows)}
    return {'costs':summary,'comparison':comparison,'ev':ev_summary(store,summary,comparison,connected=bool(credentials(household)),estimate=estimate),'history':report(store),'insights':analysis,'status':status(household),'tariff':{'unit_rate_pence':float(current[0]) if len(current)==1 else None,'standing_charge_pence':float(sum(standing)) if standing else None,'published_rates':published,'next_lowest_published':cheap,'message':'Published meter-rate estimate; confirm payment method and day/night hours in Settings where needed. Smart-charging allocation and bonus eligibility may differ.','policy_version':VERSION},
            'tariff_details':tariff_details(points,rates,config),
            'dispatch':store.get('dispatch',default={'state':'select_device','slots':[],'actual_status':'unknown'}),'rewards':rewards.summary(),'plan':store.get('plan',default={'message':'Connect Octopus and select your property to start observation.','mode':'observe','commands':[]})}

def stored_dispatches(store):
    """Planned slot snapshots plus completed dispatches reported by Octopus."""
    return store.rows('dispatch_snapshot')+[store.get('dispatch',default={}),store.get('dispatch_completed',default={})]

def usage_view(household,period='day',date=None,direction='import'):
    from .usage import usage, dispatch_windows
    store=Store(household);config=store.get('config',default={});points=selected_points(store.get('properties',default=[]),config)
    dispatches=dispatch_windows(stored_dispatches(store))
    return usage(points,store.rows('reading'),store.rows('rate'),config,period,date,direction,dispatches=dispatches)

def events_view(household,now=None):
    """Upcoming Octoplus events the household has joined, for the Comfort page.
    state: not_connected (no Octopus account), waiting (not read yet), available, or unavailable (not in Octoplus or the read failed)."""
    now=now or datetime.now(timezone.utc)
    if not credentials(household): return {'state':'not_connected','checked_at':None,'joined_campaign':False,'events':[]}
    stored=Store(household).get('octopus_events',default={}) or {}
    upcoming=[]
    for event in stored.get('events') or []:
        try:
            if instant(event['end'])>now: upcoming.append({k:event[k] for k in ('kind','start','end')})
        except (KeyError,TypeError,ValueError): continue
    return {'state':stored.get('state') or 'waiting','checked_at':stored.get('checked_at'),
            'joined_campaign':bool(stored.get('joined_campaign')),'events':sorted(upcoming,key=lambda e:e['start'])}

def run_job(household,kind):
    store=Store(household);owner=store.claim(kind)
    if not owner: return
    failed=False;delay=3600
    try:
        if not credentials(household): return
        if kind=='meter': sync_meter(household,owner)
        elif kind=='telemetry':
            from .telemetry import sync
            sync(household,owner)
        elif kind=='history':
            from .history import run_batch
            run_batch(household,owner)
        else:
            sync_dispatch(household,owner)
            try:
                saved,_,gql=clients(household)
                sync_events(Store(household),gql,saved['account_number'])
            except Exception:  # noqa: BLE001 - events are optional; dispatch results stand
                logger.warning('Octopus events for household %s could not be read',household)
        delay=60 if kind=='telemetry' else 5 if kind=='history' else max(15,store.get('config',default={}).get('sync_minutes',60))*60 if kind=='meter' else 180
    except Exception as error:
        failed=True
        failures=next((j['failures'] for j in store.jobs() if j['kind']==kind),0)
        delay=min(21600,120*2**min(failures,7))
        if isinstance(error,ProviderError): delay=max(delay,error.retry_after)
        code=error.code if isinstance(error,ProviderError) else 'sync_error'
        if isinstance(error,ProviderError): logger.warning('Octopus %s job for household %s failed: %s',kind,household,code)
        else: logger.exception('Octopus %s job for household %s failed unexpectedly',kind,household)
        if kind=='history':
            from .history import record_failure
            record_failure(store,code)
        elif kind=='telemetry':
            value=store.get('telemetry',default={})
            store.put('telemetry',{**value,'property_id':store.get('config',default={}).get('property_id'),'error':code})
        elif kind=='meter':
            previous=store.get('health',default={})
            store.put('health',{**previous,'state':code,'connected':False if code=='credentials_rejected' else previous.get('connected',False),'message':'Sync could not finish. Previous data is retained. Check credentials if rejected; otherwise retry after the scheduled backoff.'})
        else: store.put('device_health',{'state':'unavailable','codes':[code]})
    finally:
        store.finish(kind,owner,delay+(0 if kind=='telemetry' else random.randint(5,30)),failed)

def configured_households():
    with SessionLocal() as db:
        # Migration: existing encrypted form credentials are enrolled, not exposed.
        # A household that moved to Home Assistant is synced there, not here.
        moved={key.split(':')[1] for key in db.scalars(select(SettingRecord.key).where(SettingRecord.key.like('home-moved:%')))}
        return [int(r.key.split(':')[1]) for r in db.scalars(select(SettingRecord).where(SettingRecord.key.like('octopus_credentials:%'))) if r.key.split(':')[1] not in moved]

def due_kinds(household):
    store=Store(household)
    if not store.get('config'):
        store.put('config',{'backfill_days':90,'overlap_days':7,'sync_minutes':60,'billing_policy':'unknown','payment_method':'unknown'})
    from .history import runnable
    kinds=[]
    for kind in ('telemetry','meter','dispatch','history'):
        if kind=='telemetry' and store.get('telemetry_interest',default={}).get('until',0)<time.time():continue
        if kind=='history' and not runnable(store): continue
        store.schedule(kind);kinds.append(kind)
    return kinds

async def worker(stop):
    while not stop.is_set():
        try:
            # Database work runs off the event loop, which also serves web requests.
            for household in await asyncio.to_thread(configured_households):
                try:
                    for kind in await asyncio.to_thread(due_kinds,household):
                        if stop.is_set(): break
                        await asyncio.to_thread(run_job,household,kind)
                except Exception:
                    # One household's failure must not stop sync for the others.
                    logger.exception('Octopus sync failed for household %s',household)
        except Exception:
            # A database blip must not end the worker for the life of the process.
            logger.exception('Octopus worker iteration failed; retrying')
        try: await asyncio.wait_for(stop.wait(),timeout=5)
        except asyncio.TimeoutError: pass
