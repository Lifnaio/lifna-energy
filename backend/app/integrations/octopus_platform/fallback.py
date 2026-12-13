"""User-entered prices: scoped to an exact agreement tariff and local dates."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
import re

LONDON=ZoneInfo('Europe/London')

def validate_fallbacks(rows):
    if len(rows)>50: raise ValueError('Tariff fallback: use at most 50 dated entries.')
    for row in rows:
        try:
            first,last=date.fromisoformat(row['start']),date.fromisoformat(row['end'])
            if first>last or last.year>2200: raise ValueError()
        except (ValueError,KeyError,TypeError): raise ValueError('Tariff fallback: enter valid start/end dates in order.') from None
        if row.get('direction') not in ('import','export') or not row.get('tariff_code') or not row.get('name','').strip():
            raise ValueError('Tariff fallback: choose an agreement and enter a tariff name.')
        for key in ('unit_pence','night_pence','standing_pence'):
            value=row.get(key)
            if value is None or value=='': continue
            try:
                number=Decimal(str(value))
                if not number.is_finite() or abs(number)>1000 or (key=='standing_pence' and number<0): raise ValueError()
            except (InvalidOperation,ValueError): raise ValueError('Tariff fallback: prices must be finite pence values between -1000 and 1000; standing charges cannot be negative.') from None
        if row.get('unit_pence') in (None,''): raise ValueError('Tariff fallback: enter the unit or peak rate.')
        if row.get('night_pence') not in (None,''):
            if any(not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d',row.get(k) or '') for k in ('night_start','night_end')) or row['night_start']==row['night_end']:
                raise ValueError('Tariff fallback: enter different valid off-peak start/end times.')
    for i,row in enumerate(rows):
        for other in rows[:i]:
            if (row['direction'],row['tariff_code'])==(other['direction'],other['tariff_code']) and row['start']<=other['end'] and other['start']<=row['end']:
                raise ValueError('Tariff fallback: date ranges for the same agreement must not overlap.')

def fallback_rate(config,tariff,direction,start,end=None,standing=False):
    matches=[]
    for row in config.get('tariff_fallbacks',[]):
        if row['tariff_code']!=tariff or row['direction']!=direction: continue
        begin=datetime.combine(date.fromisoformat(row['start']),time(),LONDON)
        finish=datetime.combine(date.fromisoformat(row['end'])+timedelta(days=1),time(),LONDON)
        if not (begin<=start<finish) or (end and end>finish): continue
        if standing:
            price=row.get('standing_pence') if direction=='import' else None
        else:
            price=row['unit_pence']
            if row.get('night_pence') not in (None,''):
                def night(at):
                    clock=at.astimezone(LONDON).strftime('%H:%M');low,high=row['night_start'],row['night_end']
                    return low<=clock<high if low<high else clock>=low or clock<high
                if end and night(start)!=night(end-timedelta(microseconds=1)): return None
                if night(start): price=row['night_pence']
        if price not in (None,''): matches.append(Decimal(str(price)))
    return matches[0] if len(matches)==1 else None
