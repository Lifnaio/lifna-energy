"""Indicative tomorrow pricing, never a supplier bill or an EV allocation."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from .policy import LONDON, RateIndex, agreement_at, meter_rate, rate_at
from .fallback import fallback_rate

def forecast_price(analysis, points, rates, config):
    result={'available':False,'message':'More complete history is needed to estimate tomorrow’s cost.'}
    if not analysis.get('available'): return result
    imports=[p for p in points if not p['is_export']]
    if len(imports)!=1:
        return {**result,'message':'A single import meter is needed for this price estimate.'}
    day=date.fromisoformat(analysis['target_date'])
    start=datetime.combine(day,time(),LONDON).astimezone(timezone.utc)
    end=datetime.combine(day+timedelta(days=1),time(),LONDON).astimezone(timezone.utc)
    index=RateIndex(rates);values=[];at=start;entered=False
    while at<end:
        finish=min(at+timedelta(minutes=30),end)
        tariff=agreement_at(imports[0],at,finish)
        price=meter_rate(index,tariff,at,finish,config) if tariff else None
        if price is None and tariff:
            price=fallback_rate(config,tariff,'import',at,finish)
            entered=entered or price is not None
        if price is None:
            return {**result,'message':'Tomorrow’s prices are not fully available yet. Refresh after your supplier publishes them.'}
        values.append(price);at=finish
    tariff=agreement_at(imports[0],start,end)
    standing=rate_at(index,tariff,'standing',start,end,config.get('payment_method')) if tariff else None
    if standing is None and tariff:
        standing=fallback_rate(config,tariff,'import',start,end,standing=True)
        entered=entered or standing is not None
    if standing is None:
        return {**result,'message':'Tomorrow’s standing charge is unavailable; a complete price estimate cannot be shown.'}
    money=lambda v:str((v/100).quantize(Decimal('.01')))
    demand=Decimal(analysis['forecast_kwh'])
    low,high=[Decimal(v) for v in analysis['range_kwh']]
    possibilities=[k*p+standing for k in (low,high) for p in (min(values),max(values))]
    return {'available':True,'estimate_gbp':money(demand*sum(values)/len(values)+standing),
            'range_gbp':[money(min(possibilities)),money(max(possibilities))],
            'standing_gbp':money(standing),'entered_tariff':entered,
            'method':'Assumes forecast import is spread evenly across tomorrow’s half-hours. Range combines observed demand extremes with lowest/highest available rates; it is not a confidence interval.',
            'message':'Includes standing charge. Excludes export income and unverified smart-charging discounts; not a net-cost forecast.'}
