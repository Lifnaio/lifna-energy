"""Account-linked export rates when a retired public product returns 404.

Only explicit half-hour tariff validity windows are stored; current quotes are
never expanded over historical agreements.
"""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from .policy import LONDON, instant, utc, agreement_at
from .transport import ProviderError

EXPORT_RATES='''query LifnaExportRates($account:String!){
 account(accountNumber:$account){properties{electricityMeterPoints{
 mpan agreements{validFrom validTo tariff{__typename ... on HalfHourlyTariff{
 tariffCode isExport standingCharge unitRates{validFrom validTo value rateType}
 }}}}}}}'''

def export_rate_records(data,points,now):
    selected={p['mpan']:p for p in points if p['is_export']};records={}
    tomorrow=datetime.combine(now.astimezone(LONDON).date()+timedelta(days=1),time(),LONDON).astimezone(timezone.utc)
    def number(value):
        try:
            result=Decimal(str(value))
            return result if result.is_finite() else None
        except (InvalidOperation,ValueError):return None
    for prop in (data.get('account') or {}).get('properties') or []:
        for meter in prop.get('electricityMeterPoints') or []:
            point=selected.get(meter.get('mpan'))
            if not point:continue
            for agreement in meter.get('agreements') or []:
                tariff=agreement.get('tariff') or {};code=tariff.get('tariffCode')
                if tariff.get('__typename')!='HalfHourlyTariff' or tariff.get('isExport') is not True:continue
                def save(kind,value,start,end):
                    value=number(value)
                    if value is None or not start or not end:return
                    try:
                        begin,finish=instant(start),instant(end)
                        if agreement.get('validFrom'):begin=max(begin,instant(agreement['validFrom']))
                        if agreement.get('validTo'):finish=min(finish,instant(agreement['validTo']))
                    except (ValueError,TypeError):return
                    if finish<=begin or agreement_at(point,begin,finish)!=code:return
                    key=f'{code}:{kind}:{utc(begin)}:None'
                    if kind=='standing':key=f'{code}:standing-snapshot:{now.astimezone(LONDON).date()}'
                    records[key]={'tariff':code,'kind':kind,'valid_from':utc(begin),'valid_to':utc(finish),'payment_method':None,'inc_vat':str(value),'source':'octopus-graphql-account-tariff','fetched_at':utc(now)}
                for row in tariff.get('unitRates') or []:
                    if row.get('rateType')=='STANDARD':save('standard',row.get('value'),row.get('validFrom'),row.get('validTo'))
                # StandingCharge is an undated snapshot, not historical evidence.
                if agreement_at(point,now)==code:save('standing',tariff.get('standingCharge'),utc(now),utc(tomorrow))
    return list(records.items())

def sync_export_rates(store,gql,account,points,now):
    data,errors=gql.query(EXPORT_RATES,{'account':account})
    if errors:raise ProviderError('account_export_rates_unavailable')
    rows=export_rate_records(data,points,now)
    store.put_many('rate',rows)
    return len(rows)
