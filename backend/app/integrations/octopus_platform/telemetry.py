"""Read-only Home Mini telemetry. Never writes billing readings or device commands."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from .policy import instant, utc, agreement_at
from .discovery import selected_points
from .transport import ProviderError

DISCOVER='''query($account:String!){account(accountNumber:$account){properties{electricityMeterPoints{mpan meters{activeTo smartImportElectricityMeter{deviceId status type}}}}}}'''
LATEST='''query($device:String!){smartMeterTelemetry(deviceId:$device){readAt consumption export demand consumptionDelta}}'''
HALF_HOURLY='''query($device:String!,$start:DateTime!,$end:DateTime!){smartMeterTelemetry(deviceId:$device,grouping:HALF_HOURLY,start:$start,end:$end){readAt consumptionDelta}}'''
STALE_SECONDS=180
HALF_HOURLY_EVERY=timedelta(minutes=10)

def number(value):
    try:
        result=Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation,ValueError,TypeError):return None

def normalize(raw,now):
    try:at=instant(raw['readAt'])
    except (KeyError,ValueError,TypeError,AttributeError):return None
    if at>now+timedelta(seconds=30):return None
    result={'read_at':utc(at),'source':'octopus_home_mini','scope':'grid','quality':'meter_telemetry'}
    for field,key in [('consumption','import_counter_kwh'),('export','export_counter_kwh'),('demand','demand_kw')]:
        value=number(raw.get(field))
        result[key]=str(value/1000) if value is not None and (field=='demand' or value>=0) else None
    return result

def flow(previous,current):
    seconds=(instant(current['read_at'])-instant(previous['read_at'])).total_seconds()
    result={**current,'interval_start':previous['read_at'],'interval_seconds':seconds,'import_kw':None,'export_kw':None,'power_basis':'counter_delta_average'}
    if not 0<seconds<=180:return result
    for direction in ('import','export'):
        before=number(previous.get(direction+'_counter_kwh'));after=number(current.get(direction+'_counter_kwh'))
        if before is not None and after is not None and after>=before:
            result[direction+'_kw']=str((after-before)*3600/Decimal(str(seconds)))
    return result

def discover_device(gql,account,points,now):
    selected={p['mpan'] for p in points if not p['is_export'] and agreement_at(p,now)}
    data,errors=gql.query(DISCOVER,{'account':account})
    if errors:raise ProviderError('telemetry_discovery_unavailable',900)
    devices=set()
    for prop in (data.get('account') or {}).get('properties') or []:
        for point in prop.get('electricityMeterPoints') or []:
            if point.get('mpan') not in selected:continue
            for meter in point.get('meters') or []:
                device=meter.get('smartImportElectricityMeter') or {}
                if not meter.get('activeTo') and device.get('type')=='ESME' and device.get('status')=='COMMISSIONED' and device.get('deviceId'):
                    devices.add(device['deviceId'])
    if len(devices)!=1:raise ProviderError('telemetry_meter_unavailable' if not devices else 'telemetry_meter_ambiguous',900)
    return devices.pop()

def sync(household,owner):
    from .service import Store, clients
    store=Store(household);saved,_,gql=clients(household);now=datetime.now(timezone.utc)
    config=store.get('config',default={});property_id=config.get('property_id')
    cached=store.get('telemetry_device',default={})
    if cached.get('property_id')!=property_id or not cached.get('checked_at') or (now-instant(cached['checked_at'])).total_seconds()>86400:
        device=discover_device(gql,saved['account_number'],selected_points(store.get('properties',default=[]),config),now)
        cached={'property_id':property_id,'device':device,'checked_at':utc(now)};store.put('telemetry_device',cached)
    store.heartbeat('telemetry',owner)
    data,errors=gql.query(LATEST,{'device':cached['device']})
    if errors:
        if 'KT-GB-4042' in errors:raise ProviderError('rate_limited',120)
        if any(e in errors for e in ('KT-GB-4050','KT-GB-4056','KT-CT-1113')):
            store.put('telemetry_device',{})
            raise ProviderError('telemetry_unsupported',900)
        raise ProviderError('telemetry_unavailable',120)
    raw=data.get('smartMeterTelemetry')
    if not isinstance(raw,list):raise ProviderError('telemetry_unavailable',120)
    samples=[s for r in raw if isinstance(r,dict) and (s:=normalize(r,now))]
    if not samples:raise ProviderError('telemetry_no_readings',120)
    latest=max(samples,key=lambda s:instant(s['read_at']))
    old=store.get('telemetry',default={})
    same=old.get('device')==cached['device'] and old.get('property_id')==property_id
    history=old.get('samples',[]) if same else []
    merged={s['read_at']:s for s in history}
    for s in samples:merged[s['read_at']]=s
    history=sorted((s for s in merged.values() if instant(s['read_at'])>=now-timedelta(hours=3)),key=lambda s:instant(s['read_at']))[-180:]
    store.put('telemetry',{'property_id':property_id,'device':cached['device'],'samples':history,'last_fetch':utc(now),'error':None})
    sync_half_hours(store,gql,cached['device'],property_id,now)

def sync_half_hours(store,gql,device,property_id,now):
    """Today's half-hourly import from the Home Mini, for the hours the smart meter hasn't published yet.

    Best effort and throttled; failures keep whatever was stored and never stop live telemetry.
    """
    from .policy import LONDON
    previous=store.get('telemetry_half_hours',default={})
    midnight=datetime.combine(now.astimezone(LONDON).date(),datetime.min.time(),LONDON).astimezone(timezone.utc)
    same=previous.get('device')==device and previous.get('property_id')==property_id and previous.get('from')==utc(midnight)
    try:
        if same and now-instant(previous['fetched_at'])<HALF_HOURLY_EVERY:return
    except (KeyError,ValueError,TypeError):pass
    try:
        data,errors=gql.query(HALF_HOURLY,{'device':device,'start':utc(midnight),'end':utc(now)})
    except ProviderError as error:
        if error.code=='rate_limited':raise
        return
    raw=(data or {}).get('smartMeterTelemetry')
    if errors or not isinstance(raw,list):return
    slots={}
    for row in raw:
        try:at=instant(row['readAt'])
        except (KeyError,ValueError,TypeError,AttributeError):continue
        wh=number(row.get('consumptionDelta'))
        if wh is None or wh<0 or not midnight<=at<=now:continue
        # readAt marks the start of the half-hour the delta covers.
        slots[utc(at)]=str(wh/1000)
    store.put('telemetry_half_hours',{'device':device,'property_id':property_id,'from':utc(midnight),'fetched_at':utc(now),'slots':slots})

def snapshot(store,connected,now=None):
    now=now or datetime.now(timezone.utc);value=store.get('telemetry',default={})
    if value.get('property_id')!=store.get('config',default={}).get('property_id'):value={}
    samples=value.get('samples',[]);latest=samples[-1] if samples else None
    fresh=bool(connected and latest and 0<=(now-instant(latest['read_at'])).total_seconds()<=STALE_SECONDS and not value.get('error'))
    series=[flow(a,b) for a,b in zip(samples,samples[1:])]
    current=series[-1] if series else None
    state='disconnected' if not connected else 'unavailable' if value.get('error') else 'awaiting_readings' if not latest else 'fresh' if fresh else 'stale'
    messages={'disconnected':'Connect Octopus to check Home Mini telemetry.','unavailable':'Home Mini telemetry is unavailable. Check your Mini connection; automatic retries respect provider backoff.','awaiting_readings':'Checking Home Mini access. Two fresh readings are needed for average power.','fresh':'Recent meter telemetry · interval-average power, not instantaneous.','stale':'Readings are stale. Current power is hidden until a fresh reading arrives.'}
    return {'source':'octopus_home_mini','scope':'grid','state':state,'fresh':fresh,'message':messages[state],
        'read_at':latest['read_at'] if latest else None,'last_fetch':value.get('last_fetch'),'stale_after_seconds':STALE_SECONDS,
        'import_kw':current['import_kw'] if fresh and current else None,'export_kw':current['export_kw'] if fresh and current else None,
        'interval_seconds':current['interval_seconds'] if current else None,'export_supported':bool(latest and latest.get('export_counter_kwh') is not None),
        'series':series,'error':value.get('error')}
