"""Today's cost so far, filling the smart meter's publishing lag with live data.

Octopus publishes half-hourly smart meter readings a day or more late, so a
"today" figure built from them alone covers only the first few hours. For each
half-hour since London midnight this takes, in order:

1. the smart meter reading (billing quality),
2. the Octopus Home Mini half-hourly import (what the Octopus app shows),
3. GivEnergy grid import/export integrated from inverter grid power,

and prices it at that half-hour's import or export rate. Meter readings replace
the live figures as they arrive.
"""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from .discovery import selected_points
from .fallback import fallback_rate
from .policy import LONDON, RateIndex, agreement_at, instant, meter_rate, rate_at, same_interval, utc

HALF_HOUR = timedelta(minutes=30)
SOURCES = ('meter', 'home_mini', 'givenergy')


def _money(value):
    return str(value.quantize(Decimal('.01')))


def _meter(readings, point, start, end):
    grouped = {}
    for row in readings:
        if row['mpan'] != point['mpan']:
            continue
        at = instant(row['start'])
        if start <= at < end:
            grouped.setdefault(at, []).append(row)
    out = {}
    for at, rows in grouped.items():
        rows = same_interval(rows)
        if len(rows) == 1:
            out[at] = Decimal(str(rows[0]['kwh']))
    return out


def today(store, now=None, grid=None):
    """Import, export, standing and net for today so far, with where each part came from.

    grid: optional {slot_start: {'import_kwh', 'export_kwh'}} from GivEnergy.
    """
    now = now or datetime.now(timezone.utc)
    config = store.get('config', default={}) or {}
    points = selected_points(store.get('properties', default=[]) or [], config)
    importer = next((p for p in points if not p['is_export']), None)
    exporter = next((p for p in points if p['is_export']), None)
    if importer is None:
        return {'available': False}
    midnight = datetime.combine(now.astimezone(LONDON).date(), time(), LONDON).astimezone(timezone.utc)
    readings = store.rows('reading')
    rates = store.rows('rate')
    mini = store.get('telemetry_half_hours', default={}) or {}
    mini_slots = {instant(k): Decimal(v) for k, v in (mini.get('slots') or {}).items()} if mini.get('from') == utc(midnight) else {}
    grid = grid or {}
    payment = config.get('payment_method')

    def price(point, index, direction, at, finish):
        tariff = agreement_at(point, at, finish)
        if not tariff:
            return None
        rate = meter_rate(index, tariff, at, finish, config)
        return rate if rate is not None else fallback_rate(config, tariff, direction, at, finish)

    def side(point, direction):
        if point is None:
            return None
        meter = _meter(readings, point, midnight, now + HALF_HOUR)
        index = RateIndex([r for r in rates if not r.get('mpan') or r['mpan'] == point['mpan']])
        total = {'kwh': Decimal(0), 'gbp': Decimal(0), 'unpriced_kwh': Decimal(0), 'sources': {s: Decimal(0) for s in SOURCES}, 'slots': 0}
        at = midnight
        while at < now:
            finish = at + HALF_HOUR
            if at in meter:
                kwh, source = meter[at], 'meter'
            elif direction == 'import' and at in mini_slots:
                kwh, source = mini_slots[at], 'home_mini'
            elif at in grid:
                kwh, source = Decimal(str(round(grid[at][direction + '_kwh'], 4))), 'givenergy'
            else:
                at = finish
                continue
            total['slots'] += 1
            total['kwh'] += kwh
            total['sources'][source] += kwh
            rate = price(point, index, direction, at, finish)
            if rate is None:
                total['unpriced_kwh'] += kwh
            else:
                billed = kwh if direction == 'export' else kwh.quantize(Decimal('.01'))
                total['gbp'] += billed * rate / 100
            at = finish
        return total

    imp, exp = side(importer, 'import'), side(exporter, 'export')
    if not imp['slots']:
        return {'available': False}
    tariff = agreement_at(importer, midnight)
    standing = rate_at(RateIndex(rates), tariff, 'standing', midnight, None, payment) if tariff else None
    if standing is None and tariff:
        standing = fallback_rate(config, tariff, 'import', midnight, standing=True)
    standing_gbp = standing / 100 if standing is not None else None
    import_gbp = imp['gbp'] if not imp['unpriced_kwh'] else None
    export_gbp = (exp['gbp'] if not exp['unpriced_kwh'] else None) if exp and exp['slots'] else Decimal(0) if not exp else None
    live = {s: str(v.quantize(Decimal('.001'))) for s, v in imp['sources'].items() if v and s != 'meter'}
    expected = int((now - midnight) / HALF_HOUR)
    return {
        'available': True, 'from': utc(midnight), 'to': utc(now),
        'import_kwh': str(imp['kwh'].quantize(Decimal('.001'))),
        'import_gbp': _money(import_gbp) if import_gbp is not None else None,
        'standing_gbp': _money(standing_gbp) if standing_gbp is not None else None,
        'export_kwh': str(exp['kwh'].quantize(Decimal('.001'))) if exp and exp['slots'] else None,
        'export_gbp': _money(export_gbp) if export_gbp is not None else None,
        'net_gbp': _money(import_gbp + (standing_gbp or 0) - export_gbp) if import_gbp is not None and export_gbp is not None and standing_gbp is not None else None,
        'meter_kwh': str(imp['sources']['meter'].quantize(Decimal('.001'))),
        'live_kwh': live,
        'source': 'meter' if not live else 'home_mini' if 'home_mini' in live else 'givenergy',
        'complete': imp['slots'] >= expected,
    }
