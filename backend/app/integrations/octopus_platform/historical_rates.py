"""Verified Octopus applicableRates export-only adapter (schema checked 2026-10-15).

No current-price extrapolation. A bounded request is committed only once every
page has been validated. Source timestamps and pence values are preserved.
"""
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from .policy import instant, utc, RateIndex, meter_rate, agreement_at
from .transport import ProviderError

QUERY='''query LifnaHistoricalExport($account:String!,$mpan:String!,$start:DateTime!,$end:DateTime!,$after:String){
 applicableRates(accountNumber:$account,mpxn:$mpan,startAt:$start,endAt:$end,first:100,after:$after){
 totalCount pageInfo{hasNextPage endCursor} edges{node{value validFrom validTo}}
 }}'''

def fetch_rates(gql,account,point,start,end,heartbeat=lambda:None):
    if not point['is_export']:raise ProviderError('export_meter_required')
    after=None;seen=set();nodes=[];total=None
    for _ in range(300):
        heartbeat()
        data,errors=gql.query(QUERY,{'account':account,'mpan':point['mpan'],'start':utc(start),'end':utc(end),'after':after})
        if errors:raise ProviderError('historical_export_query_failed')
        page=data.get('applicableRates')
        if not isinstance(page,dict) or not isinstance(page.get('edges'),list) or not isinstance(page.get('pageInfo'),dict):
            raise ProviderError('historical_export_response_incomplete')
        count=page.get('totalCount')
        if not isinstance(count,int) or count<0 or (total is not None and total!=count):raise ProviderError('historical_export_response_incomplete')
        total=count
        for edge in page['edges']:
            node=edge.get('node') if isinstance(edge,dict) else None
            if not isinstance(node,dict):raise ProviderError('historical_export_response_incomplete')
            try:
                value=Decimal(str(node['value']));begin,finish=instant(node['validFrom']),instant(node['validTo'])
                if not value.is_finite() or finish<=begin:raise ValueError()
            except (KeyError,ValueError,TypeError,AttributeError,InvalidOperation):raise ProviderError('historical_export_invalid_rate') from None
            nodes.append(node)
        info=page['pageInfo']
        if info.get('hasNextPage') is False:
            if len(nodes)!=total:raise ProviderError('historical_export_response_incomplete')
            return nodes
        cursor=info.get('endCursor')
        if info.get('hasNextPage') is not True or not cursor or cursor in seen or not page['edges']:raise ProviderError('pagination_loop')
        seen.add(cursor);after=cursor
    raise ProviderError('pagination_limit')

def sync_missing_export(store,gql,account,points,start,end,now,heartbeat=lambda:None):
    rates=store.rows('rate');readings=store.rows('reading');stored=0;requested=0
    for point in points:
        if not point['is_export']:continue
        index=RateIndex([r for r in rates if not r.get('mpan') or r['mpan']==point['mpan']])
        missing=[]
        for row in readings:
            begin,finish=instant(row['start']),instant(row['end'])
            if row['mpan']!=point['mpan'] or begin<start or finish>end:continue
            tariff=agreement_at(point,begin,finish)
            if tariff and meter_rate(index,tariff,begin,finish,{}) is None:missing.append((begin,finish))
        if not missing:continue
        first,last=min(s for s,e in missing),max(e for s,e in missing)
        nodes=fetch_rates(gql,account,point,first,last,heartbeat);requested+=1
        records={}
        for node in nodes:
            source_start,source_end=instant(node['validFrom']),instant(node['validTo'])
            # Split at known agreement boundaries, never prorate metered energy.
            for agreement in point['agreements']:
                begin=max(first,source_start,instant(agreement['valid_from']) if agreement.get('valid_from') else first)
                finish=min(last,source_end,instant(agreement['valid_to']) if agreement.get('valid_to') else last)
                code=agreement['tariff_code']
                if finish<=begin or agreement_at(point,begin,finish)!=code:continue
                value=str(Decimal(str(node['value'])))
                # Content-addressed evidence cannot overwrite a prior verified price.
                key='applicable:'+sha256(f"{point['mpan']}|{code}|{utc(begin)}|{utc(finish)}|{value}".encode()).hexdigest()
                if store.get('rate',key) is not None:continue
                records[key]={'mpan':point['mpan'],'tariff':code,'kind':'standard','valid_from':utc(begin),'valid_to':utc(finish),
                    'source_start':node['validFrom'],'source_end':node['validTo'],'inc_vat':value,'payment_method':None,
                    'currency':'GBP','unit':'p/kWh','vat_basis':'supplier_export_value_no_tax_added',
                    'source':'octopus-graphql-applicableRates','fetched_at':utc(now)}
        store.put_many('rate',list(records.items()));stored+=len(records)
    return {'stored_rates':stored,'requested_meters':requested}
