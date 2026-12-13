from urllib.parse import quote
from .policy import instant
from ..octopus import OctopusIntegration

def discover(transport, number):
    account=transport.get('accounts/'+quote(number,safe='')+'/')
    properties=[]
    raw=account.get('properties') or []
    if not raw and account.get('electricity_meter_points'):
        raw=[{'id':'account','electricity_meter_points':account['electricity_meter_points']}]
    for prop in raw:
        points=[]
        for point in prop.get('electricity_meter_points') or []:
            points.append({'mpan':str(point['mpan']),'is_export':bool(point.get('is_export',False)),
                'meters':[{'serial':str(meter['serial_number'])} for meter in point.get('meters',[]) if meter.get('serial_number')],
                'agreements':[{'tariff_code':a['tariff_code'],'product':OctopusIntegration._product_code(a['tariff_code']),'valid_from':a.get('valid_from'),'valid_to':a.get('valid_to')} for a in point.get('agreements',[]) if a.get('tariff_code')]})
        properties.append({'id':str(prop['id']),'label':', '.join(str(prop[k]) for k in ('address_line_1','town','postcode') if prop.get(k)) or 'Property '+str(prop['id']),
            'moved_in_at':prop.get('moved_in_at'),'moved_out_at':prop.get('moved_out_at'),'points':points})
    return properties

def selected_points(properties, config):
    prop=next((p for p in properties if p['id']==config.get('property_id')),None)
    if not prop:return []
    result=[]
    for point in prop['points']:
        agreements=[]
        for row in point['agreements']:
            starts=[v for v in (row.get('valid_from'),prop.get('moved_in_at')) if v]
            ends=[v for v in (row.get('valid_to'),prop.get('moved_out_at')) if v]
            agreements.append({**row,'valid_from':max(starts,key=instant) if starts else None,'valid_to':min(ends,key=instant) if ends else None})
        result.append({**point,'agreements':agreements})
    return result

def safe_properties(properties):
    return [{'id':p['id'],'label':p['label'],'moved_out_at':p['moved_out_at'],'meters':[{'direction':'export' if pt['is_export'] else 'import','serial_suffix':meter['serial'][-4:],'agreements':pt['agreements']} for pt in p['points'] for meter in pt['meters']]} for p in properties]

def rate_resources(transport, agreement):
    """Follow only GET links advertised for the exact tariff in product metadata."""
    from .transport import trusted_url, ProviderError
    product=agreement.get('product')
    if not product: raise ProviderError('product_unresolved')
    detail=transport.get('products/'+quote(product,safe='')+'/',private=False)
    kinds={'standing_charges':'standing','standard_unit_rates':'standard','day_unit_rates':'day','night_unit_rates':'night',
           'ev_device_peak_unit_rates':'ev_peak','ev_device_off_peak_unit_rates':'ev_off_peak'}
    resources={}
    def visit(node):
        if isinstance(node,dict):
            if node.get('code')==agreement['tariff_code']:
                for link in node.get('links',[]):
                    if link.get('method')=='GET' and link.get('rel') in kinds:
                        resources[kinds[link['rel']]]=trusted_url(link['href'])
            for value in node.values(): visit(value)
        elif isinstance(node,list):
            for value in node: visit(value)
    visit(detail)
    if not resources: raise ProviderError('rate_resources_unavailable')
    return resources
