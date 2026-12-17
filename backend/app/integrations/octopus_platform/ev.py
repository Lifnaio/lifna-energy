"""EV read model: planned dispatches are never measured charging sessions."""
from datetime import datetime,timezone
from .policy import instant

def summary(store,current,previous,now=None,connected=False,estimate=None):
    estimate=estimate or {}
    now=now or datetime.now(timezone.utc)
    config=store.get('config',default={});dispatch=store.get('dispatch',default={})
    device=next((d for d in store.get('devices',default=[]) if d['id']==config.get('device_id') and d.get('type')=='ELECTRIC_VEHICLES'),None)
    fresh=False
    try:fresh=0<=(now-instant(dispatch['updated_at'])).total_seconds()<=600
    except (KeyError,ValueError,TypeError):pass
    valid=connected and device and dispatch.get('device_id')==device['id'] and dispatch.get('state')=='available' and fresh
    slots=[]
    if valid:
        for row in dispatch.get('slots',[]):
            try:
                if instant(row['end'])>now and instant(row['end'])>instant(row['start']):
                    slots.append({k:row.get(k) for k in ('start','end','planned_kwh','type','quality')})
            except (KeyError,ValueError,TypeError):continue
    slots.sort(key=lambda r:instant(r['start']))
    unavailable=lambda period:{'from':period.get('from'),'to':period.get('to'),'kwh':None,'cost_gbp':None,'quality':'unavailable','complete':False,'chart':[]}
    return {'device_name':device.get('name') if device else None,'connection':'disconnected' if not connected else 'selected' if device else 'select_device',
        'schedule_state':'available' if valid else 'stale' if fresh is False and dispatch.get('updated_at') else 'unavailable',
        'updated_at':dispatch.get('updated_at'),'slots':slots,'next_charge':slots[0] if slots else None,
        'current':estimate.get('current') or unavailable(current),'previous':estimate.get('previous') or unavailable(previous),
        'monthly':{k:(estimate.get('monthly') or {}).get(k) for k in ('kwh','cost_gbp')},
        'sessions':(estimate.get('current') or {}).get('sessions',[]),
        'history_state':'estimated' if estimate.get('current') else 'unsupported','attribution':'meter_estimate' if estimate.get('current') else 'unallocated',
        'message':('Estimated from your smart meter: sustained draw well above your usual level for that half-hour, during off-peak or Intelligent Octopus charging slots. Not measured charger data, and already included in whole-home import.'
                   if estimate.get('current') else 'Octopus supplies planned dispatches, not verified charging-session energy or historical EV billing allocation. Whole-home import is not EV consumption.')}
