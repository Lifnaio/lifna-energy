"""Read-only tariff presentation from account agreements and stored prices."""
from datetime import datetime,time,timedelta,timezone
from .policy import LONDON,RateIndex,agreement_at,rate_at,meter_rate,utc
from .fallback import fallback_rate

def tariff_details(points,rates,config,now=None):
    now=now or datetime.now(timezone.utc)
    index=RateIndex(rates);result=[]
    today=now.astimezone(LONDON).date()
    start=datetime.combine(today,time(),LONDON).astimezone(timezone.utc)
    end=datetime.combine(today+timedelta(days=1),time(),LONDON).astimezone(timezone.utc)
    for point in points:
        index=RateIndex([r for r in rates if not r.get('mpan') or r['mpan']==point['mpan']])
        tariff=agreement_at(point,now)
        if not tariff:continue
        direction='export' if point['is_export'] else 'import'
        quotes=[]
        for kind in ('standard','day','night','ev_peak','ev_off_peak'):
            value=rate_at(index,tariff,kind,now,None,config.get('payment_method'))
            if value is not None:quotes.append({'kind':kind,'pence':str(value)})
        def price(at,until=None):
            agreement=agreement_at(point,at,until)
            if not agreement:return None,'unavailable'
            value=meter_rate(index,agreement,at,until,config)
            source='supplier'
            if value is None:value=fallback_rate(config,agreement,direction,at,until);source='entered_tariff'
            return (str(value) if value is not None else None),source if value is not None else 'unavailable'
        schedule=[];at=start
        while at<end:
            until=at+timedelta(minutes=30);value,source=price(at,until)
            if schedule and schedule[-1]['pence']==value and schedule[-1]['source']==source:
                schedule[-1]['end']=utc(until)
            else:schedule.append({'start':utc(at),'end':utc(until),'pence':value,'source':source})
            at=until
        current,source=price(now)
        standing=rate_at(index,tariff,'standing',now,None,config.get('payment_method'))
        standing_source='supplier'
        if standing is None and direction=='import':standing=fallback_rate(config,tariff,direction,now,standing=True);standing_source='entered_tariff'
        result.append({'direction':direction,'tariff_code':tariff,'current_pence':current,'source':source,'standing_pence':str(standing) if standing is not None else None,'standing_source':standing_source,'quotes':quotes,'schedule':schedule,'date':today.isoformat(),'timezone':'Europe/London','vat':'VAT-inclusive supplier rates or VAT-inclusive entered fallback','ev_allocation':'unavailable'})
    return result
