"""Tariff and price history from stored account agreements and supplier rates.

Agreements come from the Octopus account endpoint and rates from the product
endpoints, both refreshed on every meter sync. This only presents them: each
agreement's dated price changes, or monthly averages for tariffs whose unit rate
changes every half-hour (such as Agile).
"""
from collections import defaultdict
from decimal import Decimal
from .policy import LONDON, instant

KINDS = ('standard', 'day', 'night', 'standing')
MAX_CHANGES = 24


def _overlaps(row, agreement):
    start = instant(row['valid_from']) if row.get('valid_from') else None
    end = instant(row['valid_to']) if row.get('valid_to') else None
    a_start = instant(agreement['valid_from']) if agreement.get('valid_from') else None
    a_end = instant(agreement['valid_to']) if agreement.get('valid_to') else None
    return (a_end is None or start is None or start < a_end) and (a_start is None or end is None or end > a_start)


def _changes(rows):
    """Consecutive periods with the same price, oldest first."""
    rows = sorted(rows, key=lambda r: r.get('valid_from') and instant(r['valid_from']).timestamp() or float('-inf'))
    periods = []
    for row in rows:
        value = str(Decimal(str(row['inc_vat'])).normalize())
        if periods and periods[-1]['pence'] == value and periods[-1]['to'] == row.get('valid_from'):
            periods[-1]['to'] = row.get('valid_to')
        else:
            periods.append({'from': row.get('valid_from'), 'to': row.get('valid_to'), 'pence': value})
    return periods


def _monthly(rows):
    months = defaultdict(list)
    for row in rows:
        if row.get('valid_from'):
            months[instant(row['valid_from']).astimezone(LONDON).strftime('%Y-%m')].append(Decimal(str(row['inc_vat'])))
    return [{'month': m, 'min_pence': str(min(v)), 'avg_pence': str((sum(v) / len(v)).quantize(Decimal('.01'))), 'max_pence': str(max(v)), 'prices': len(v)}
            for m, v in sorted(months.items())]


def tariff_history(points, rates, config):
    payment = config.get('payment_method')
    result = []
    for point in points:
        direction = 'export' if point['is_export'] else 'import'
        agreements = []
        for agreement in sorted(point.get('agreements', []), key=lambda a: a.get('valid_from') or ''):
            prices = {}
            for kind in KINDS:
                if direction == 'export' and kind == 'standing':
                    continue
                rows = [r for r in rates if r['tariff'] == agreement['tariff_code'] and r['kind'] == kind
                        and r.get('payment_method') in (None, '', payment) and (not r.get('mpan') or r['mpan'] == point['mpan'])
                        and _overlaps(r, agreement)]
                if not rows:
                    continue
                changes = _changes(rows)
                prices[kind] = {'changes': changes} if len(changes) <= MAX_CHANGES else {'variable': True, 'monthly': _monthly(rows)}
            agreements.append({'tariff_code': agreement['tariff_code'], 'from': agreement.get('valid_from'), 'to': agreement.get('valid_to'),
                               'prices': prices, 'prices_stored': bool(prices)})
        result.append({'direction': direction, 'agreements': agreements})
    payment_needed = payment not in ('DIRECT_DEBIT', 'NON_DIRECT_DEBIT') and any(r.get('payment_method') for r in rates)
    return {'meters': result, 'payment_method_needed': payment_needed,
            'message': 'Tariffs and prices are fetched from Octopus automatically on every sync. Older prices are fetched when you import history.'}
