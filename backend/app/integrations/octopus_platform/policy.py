"""Versioned conservative meter-rate policy. Never infer allocation from plans."""
from datetime import datetime, timedelta, timezone, time
from decimal import Decimal, ROUND_HALF_EVEN
from zoneinfo import ZoneInfo
from bisect import bisect_right
from .schedules import supplier_schedule
from .fallback import fallback_rate

VERSION = 'octopus-published-meter-v1'
PUBLISH_DELAY = timedelta(days=2)
LONDON = ZoneInfo('Europe/London')

def instant(value):
    parsed = datetime.fromisoformat(value.replace('Z','+00:00'))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)

def utc(value):
    return value.astimezone(timezone.utc).isoformat()

def bounds(period='today', date=None, now=None, from_date=None):
    now=now or datetime.now(timezone.utc)
    end_date = datetime.fromisoformat(date).date() if date else now.astimezone(LONDON).date()
    start_date = end_date - timedelta(days=end_date.weekday()) if period=='week' else end_date.replace(day=1) if period=='month' else end_date.replace(month=1,day=1) if period=='year' else datetime.fromisoformat(from_date).date() if period=='custom' and from_date else end_date
    if start_date>end_date: raise ValueError('Start date must be on or before the end date.')
    if (end_date-start_date).days>3660: raise ValueError('View at most ten years at a time.')
    if period=='week': end_date=start_date+timedelta(days=6)
    return datetime.combine(start_date,time(),LONDON).astimezone(timezone.utc), min(now,datetime.combine(end_date+timedelta(days=1),time(),LONDON).astimezone(timezone.utc))

def previous_bounds(start,end,period):
    from .history import month_shift
    local_start,local_end=start.astimezone(LONDON),end.astimezone(LONDON)
    if period in ('month','year'):
        months=-12 if period=='year' else -1
        shifted=month_shift(local_start.date(),months)
        before=local_start.replace(year=shifted.year,month=shifted.month,day=shifted.day)
        # Compare the same elapsed local days/hours, clipped to the previous period.
        finish=min(local_start,before+(local_end-local_start))
    else:
        days=(local_end.date()-local_start.date()).days+(local_end.time()!=time())
        delta=timedelta(days=7) if period=='week' else timedelta(days=1) if period=='today' else timedelta(days=max(1,days))
        before,finish=local_start-delta,local_end-delta
    return before.astimezone(timezone.utc),finish.astimezone(timezone.utc)

def active(row, start, end=None):
    begins = not row.get('valid_from') or instant(row['valid_from']) <= start
    finishes = not row.get('valid_to') or (instant(row['valid_to']) >= end if end else start < instant(row['valid_to']))
    return begins and finishes

class RateIndex:
    """Interval index: historical half-hour tariffs must not require quadratic scans."""
    def __init__(self, rows):
        self.groups={}
        for row in rows:self.groups.setdefault((row['tariff'],row['kind']),[]).append(row)
        self.index={}
        for key,items in self.groups.items():
            items.sort(key=lambda r:instant(r['valid_from']).timestamp() if r.get('valid_from') else float('-inf'))
            starts=[];maximum=[];last=float('-inf')
            for row in items:
                starts.append(instant(row['valid_from']).timestamp() if row.get('valid_from') else float('-inf'))
                last=max(last,instant(row['valid_to']).timestamp() if row.get('valid_to') else float('inf'));maximum.append(last)
            self.index[key]=(items,starts,maximum)
    def candidates(self,tariff,kind,start):
        items,starts,maximum=self.index.get((tariff,kind),([],[],[]));at=start.timestamp();i=bisect_right(starts,at)-1
        while i>=0 and maximum[i]>at:
            yield items[i];i-=1

def rate_at(rates, tariff, kind, start, end, payment):
    if isinstance(rates,RateIndex):rates=rates.candidates(tariff,kind,start)
    candidates=[row for row in rates if row['tariff']==tariff and row['kind']==kind and active(row,start,end) and row.get('payment_method') in (None,'',payment)]
    values={Decimal(str(row['inc_vat'])) for row in candidates}
    return values.pop() if len(values)==1 else None

def agreement_at(point, start, end=None):
    candidates=[row['tariff_code'] for row in point.get('agreements',[]) if active(row,start,end)]
    return candidates[0] if len(set(candidates))==1 else None

def meter_rate(rates, tariff, start, end, config):
    standard=rate_at(rates,tariff,'standard',start,end,config.get('payment_method'))
    if standard is not None: return standard
    low,high=config.get('off_peak_start'),config.get('off_peak_end')
    effective=config.get('policy_effective_from')
    local_date=start.astimezone(LONDON).date().isoformat()
    # Explicit confirmed fallback is retained; otherwise use versioned supplier
    # terms. Never copy one agreement's hours into another historical tariff.
    manual=low and high and effective and local_date>=effective and config.get('billing_policy')!='unknown'
    if not manual:
        schedule=supplier_schedule(tariff,local_date)
        if not schedule: return None
        low,high=schedule['start'],schedule['end']
    def band(at):
        clock=at.astimezone(LONDON).strftime('%H:%M')
        cheap=(low<=clock<high) if low<high else (clock>=low or clock<high)
        return 'night' if cheap else 'day'
    kind=band(start)
    if end and band(end-timedelta(microseconds=1))!=kind:return None
    return rate_at(rates,tariff,kind,start,end,config.get('payment_method'))

def same_interval(rows):
    """Collapse identical readings of one interval reported under several meter serials.

    Octopus often lists more than one serial on an MPAN (for example after a
    meter exchange or a SMETS1 migration) and returns the same consumption for
    each. Identical copies are one reading; differing values stay ambiguous.
    """
    unique={}
    for row in rows:
        unique.setdefault((instant(row['end']),Decimal(str(row['kwh']))),row)
    return list(unique.values())

def costs(points, readings, rates, start, end, config, chart_granularity=None, now=None):
    """Retain raw precision, half-even consumption rounding, no inferred EV split."""
    rate_rows=rates
    rates=RateIndex(rates)
    totals={'import':Decimal(0),'export':Decimal(0),'standing':Decimal(0)}
    energy={'import':Decimal(0),'export':Decimal(0)}
    direction_count={'import':0,'export':0}
    expected=present=priced=0
    missing_rates=0
    manual_prices=0
    export_priced_kwh=Decimal(0);export_unpriced_kwh=Decimal(0);export_manual_kwh=Decimal(0);export_missing=[]
    daily={}
    chart={}
    export_chart={}
    granularity=chart_granularity or ('hour' if end-start<=timedelta(hours=26) else 'day' if end-start<=timedelta(days=62) else 'month')
    def chart_bucket(at, direction='import'):
        local=at.astimezone(LONDON)
        key=utc(at.replace(minute=0,second=0,microsecond=0)) if granularity=='hour' else local.strftime('%Y-%m-%d' if granularity=='day' else '%Y-%m')
        label=local.strftime('%H:%M %Z' if granularity=='hour' else '%d %b' if granularity=='day' else '%b %Y')
        origin=start.astimezone(LONDON)
        slot=local.hour*2+local.fold if granularity=='hour' else (local.date()-origin.date()).days if granularity=='day' else (local.year-origin.year)*12+local.month-origin.month
        series=export_chart if direction=='export' else chart
        return series.setdefault(key,{'start':key,'label':label,'slot':slot,'kwh':Decimal(0),'gbp':Decimal(0),'expected':0,'received':0,'priced':0,'segments':{}})
    def add_segment(bar,kind,kwh=Decimal(0),gbp=None):
        part=bar['segments'].setdefault(kind,{'kwh':Decimal(0),'gbp':Decimal(0),'priced':False})
        part['kwh']+=kwh
        if gbp is not None: part['gbp']+=gbp;part['priced']=True
    point_ids={point['mpan'] for point in points}
    grouped={}
    for row in readings:
        t=instant(row['start'])
        if row['mpan'] in point_ids and start<=t<end and instant(row['end'])<=end:
            grouped.setdefault((row['mpan'],row['start']),[]).append(row)
    grouped={key:same_interval(rows) for key,rows in grouped.items()}
    conflicts=0
    overlapping=set()
    for mpan in point_ids:
        ordered=sorted((r for values in grouped.values() for r in values if r['mpan']==mpan),key=lambda r:instant(r['start']))
        open_rows=[]
        for row in ordered:
            open_rows=[r for r in open_rows if instant(r['end'])>instant(row['start'])]
            for prior in open_rows:
                overlapping.add((mpan,prior['start']));overlapping.add((mpan,row['start']))
            open_rows.append(row)
    # Octopus publishes smart meter readings in batches, usually a day or more
    # late. Recent half-hours after a meter's newest reading are awaiting the
    # supplier, not missing.
    newest={}
    for row in readings:
        if row['mpan'] in point_ids:
            finish=instant(row['end'])
            if row['mpan'] not in newest or finish>newest[row['mpan']]: newest[row['mpan']]=finish
    publish_window=(now or datetime.now(timezone.utc))-PUBLISH_DELAY
    pending=0
    for point in points:
        direction='export' if point['is_export'] else 'import'
        rates=RateIndex([r for r in rate_rows if not r.get('mpan') or r['mpan']==point['mpan']])
        awaiting=max(newest.get(point['mpan'],publish_window),publish_window)
        t=start
        while t+timedelta(minutes=30)<=end:
            if agreement_at(point,t,t+timedelta(minutes=30)):
                expected+=1
                chart_bucket(t,direction)['expected']+=1
                if t>=awaiting: pending+=1
            t+=timedelta(minutes=30)
        for (mpan,stamp), rows in grouped.items():
            if mpan!=point['mpan']: continue
            # Replacement meters overlapping in time are ambiguous, never summed.
            if len(rows)!=1 or (mpan,stamp) in overlapping:
                conflicts+=1
                continue
            row=rows[0]; t=instant(stamp); finish=instant(row['end'])
            tariff=agreement_at(point,t,finish)
            if not tariff: continue
            kwh=Decimal(row['kwh']); energy[direction]+=kwh; present+=1;direction_count[direction]+=1
            day=t.astimezone(LONDON).date().isoformat()
            bucket=daily.setdefault(day,{'import':Decimal(0),'export':Decimal(0),'standing':Decimal(0),'intervals':0,'unpriced':0})
            bucket['intervals']+=1
            rate=meter_rate(rates,tariff,t,finish,config)
            kind='published'
            if rate is not None and rate_at(rates,tariff,'standard',t,finish,config.get('payment_method')) is None:
                day_rate=rate_at(rates,tariff,'day',t,finish,config.get('payment_method'))
                night_rate=rate_at(rates,tariff,'night',t,finish,config.get('payment_method'))
                if day_rate!=night_rate: kind='off_peak' if rate==night_rate else 'standard'
            if rate is None:
                rate=fallback_rate(config,tariff,direction,t,finish)
                if rate is not None: manual_prices+=1;kind='entered'
            bar=chart_bucket(t,direction);bar['received']+=1;bar['kwh']+=kwh
            # Day/night rates are stored but no meter switching clock is guessed.
            if rate is None:
                missing_rates+=1; bucket['unpriced']+=1
                add_segment(bar,'unpriced',kwh)
                if direction=='export':
                    export_unpriced_kwh+=kwh
                    export_missing.append({'start':utc(t),'end':utc(finish)})
            else:
                charge=(kwh if direction=='export' else kwh.quantize(Decimal('.01'),rounding=ROUND_HALF_EVEN))*rate/100
                if direction=='export':
                    export_priced_kwh+=kwh
                    if kind=='entered':export_manual_kwh+=kwh
                totals[direction]+=charge; bucket[direction]+=charge; priced+=1
                bar['priced']+=1;bar['gbp']+=charge
                add_segment(bar,kind,kwh,charge)
        if direction=='import':
            day=start.astimezone(LONDON).date()
            while datetime.combine(day,time(),LONDON).astimezone(timezone.utc)<end:
                t=datetime.combine(day,time(),LONDON).astimezone(timezone.utc)
                tariff=agreement_at(point,t)
                if tariff:
                    charge=rate_at(rates,tariff,'standing',t,None,config.get('payment_method'))
                    if charge is None:
                        charge=fallback_rate(config,tariff,'import',t,standing=True)
                        if charge is not None: manual_prices+=1
                    bucket=daily.setdefault(day.isoformat(),{'import':Decimal(0),'export':Decimal(0),'standing':Decimal(0),'intervals':0,'unpriced':0})
                    if charge is None: missing_rates+=1; bucket['unpriced']+=1
                    else:
                        totals['standing']+=charge/100; bucket['standing']+=charge/100
                        add_segment(chart_bucket(t),'standing',gbp=charge/100)
                day+=timedelta(days=1)
    def money(value): return str(value.quantize(Decimal('.01'),rounding=ROUND_HALF_EVEN))
    gaps=[]
    # Octopus publishes separate Direct Debit and non-Direct Debit prices for
    # many tariffs. Until the household confirms which applies, those prices
    # are ambiguous and every interval stays unpriced.
    tariffs={a['tariff_code'] for p in points for a in p.get('agreements',[])}
    payment_method_needed=bool(missing_rates) and config.get('payment_method') not in ('DIRECT_DEBIT','NON_DIRECT_DEBIT') and any(r['tariff'] in tariffs and r.get('payment_method') for r in rate_rows)
    if payment_method_needed: gaps.append('Octopus publishes different Direct Debit and non-Direct Debit prices for your tariff. Choose your payment method in Settings to price these intervals.')
    if manual_prices: gaps.append('Estimated using your entered tariff for missing supplier prices. This is not verified supplier billing.')
    if pending: gaps.append(f'{pending} recent half-hours have not been published by Octopus yet. Smart meter readings usually arrive within a day or two.')
    if expected>present+pending: gaps.append('Some supplier intervals have not arrived. Import history in Settings to fetch older readings.')
    if missing_rates: gaps.append('Some rates or standing charges are unavailable/ambiguous; those charges are excluded.')
    if missing_rates: gaps.append('Timestamped supplier rates are used first. Recognised day/night tariffs use dated supplier terms; older or unknown switching schedules need confirmation in Octopus settings.')
    if conflicts: gaps.append('Overlapping replacement-meter readings require review; ambiguous intervals are excluded.')
    intelligent=any(any(marker in a['tariff_code'].upper() for marker in ('INTELLI','IOG-')) for p in points for a in p.get('agreements',[]))
    if intelligent or config.get('billing_policy')=='intelligent-unallocated':
        gaps.append('Intelligent Octopus EV allocation, allowance use, Boost and bonus household eligibility are not supplied here. Published meter-rate estimate only; no home/EV split.')
    if any(not p['is_export'] and supplier_schedule(a['tariff_code'],(end-timedelta(microseconds=1)).astimezone(LONDON).date().isoformat()) for p in points for a in p.get('agreements',[])):
        gaps.append('Where timestamped prices are unavailable, day/night pricing uses a dated Octopus published-terms baseline or your confirmed manual hours. This is not account-specific smart-charging billing.')
    gaps.append('Supplier bill adjustments are not included; this is not a reconciled bill.')
    def serialize_chart(series,direction):
        return [{**{k:v for k,v in b.items() if k not in ('kwh','gbp','segments')},direction+'_kwh':str(b['kwh']) if b['received'] else None,direction+'_gbp':money(b['gbp']) if b['priced'] else None,
                 'segments':{kind:{'kwh':str(v['kwh']),'gbp':str(v['gbp']) if v['priced'] else None} for kind,v in b['segments'].items()}} for _,b in sorted(series.items())]
    return {'policy_version':VERSION,'estimate':True,'metered_energy_quality':'supplier_meter_readings','supplier_reported_cost':None,'reconciled_billed_cost':None,'cost_confidence':'user_tariff_estimate' if manual_prices else 'published_rate_estimate' if expected>0 and expected==present and not missing_rates and not conflicts else 'partial_estimate','ev_allocation':'unavailable' if intelligent else 'not_provided','available':present>0,'from':utc(start),'to':utc(end),'import_kwh':str(energy['import']) if direction_count['import'] else None,'export_kwh':str(energy['export']) if direction_count['export'] else None,
            'export_pricing':{'priced_kwh':str(export_priced_kwh),'unpriced_kwh':str(export_unpriced_kwh),'manual_kwh':str(export_manual_kwh),'missing_intervals':export_missing,'average_pence':str((totals['export']*100/export_priced_kwh).quantize(Decimal('.001'))) if export_priced_kwh else None,'income_gbp':money(totals['export']) if export_priced_kwh or (direction_count['export'] and not export_unpriced_kwh) else None},
            'export_meter':any(p['is_export'] for p in points),
            'payment_method_needed':payment_method_needed,'manual_price_count':manual_prices,'pricing_source':'includes_user_tariff' if manual_prices else 'supplier_rates',
            'import_gbp':money(totals['import']),'export_gbp':money(totals['export']),'standing_gbp':money(totals['standing']),'net_gbp':money(totals['import']+totals['standing']-totals['export']),
            'expected_intervals':expected,'received_intervals':present,'priced_intervals':priced,'missing_intervals':max(0,expected-present-pending),'pending_intervals':pending,'complete':expected>0 and expected==present and not missing_rates and not conflicts,'gaps':gaps,'home_ev_split':None,
            'chart_granularity':granularity,'chart':serialize_chart(chart,'import'),
            'export_chart':serialize_chart(export_chart,'export'),
            'daily':[{'date':day,**{k:(money(v) if isinstance(v,Decimal) else v) for k,v in bucket.items()},'net':money(bucket['import']+bucket['standing']-bucket['export'])} for day,bucket in sorted(daily.items())]}
