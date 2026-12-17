"""Octopus-style usage read model: half-hours, peak/off-peak bands and an EV estimate.

Everything here is derived from supplier meter intervals and published (or
user-entered) rates. Peak and off-peak follow the tariff's off-peak clock window
when one is known (supplier terms or confirmed manual hours); otherwise each
day's cheaper half of the price range counts as off-peak. The EV split is an
estimate from the meter's shape, never verified charger telemetry.
"""
from datetime import date as Date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_EVEN
from statistics import quantiles

from .fallback import fallback_rate
from .policy import LONDON, RateIndex, agreement_at, instant, meter_rate, rate_at, same_interval, utc
from .schedules import supplier_schedule

PERIODS = ('day', 'week', 'month', 'year')
HALF_HOUR = timedelta(minutes=30)
DEFAULT_CHARGER_KW = Decimal('7')
BASELINE_DAYS = 28


def money(value):
    return str(value.quantize(Decimal('.01'), rounding=ROUND_HALF_EVEN))


def off_peak_window(config, import_point, at):
    """Return the (start, end) off-peak clock window for the import tariff at `at`, if known."""
    if not import_point:
        return None
    local_date = at.astimezone(LONDON).date().isoformat()
    low, high = config.get('off_peak_start'), config.get('off_peak_end')
    effective = config.get('policy_effective_from')
    if low and high and effective and local_date >= effective and config.get('billing_policy') != 'unknown':
        return low, high
    tariff = agreement_at(import_point, at, at + HALF_HOUR)
    schedule = supplier_schedule(tariff or '', local_date)
    return (schedule['start'], schedule['end']) if schedule else None


def in_window(window, at):
    clock = at.astimezone(LONDON).strftime('%H:%M')
    low, high = window
    return (low <= clock < high) if low < high else (clock >= low or clock < high)


def _intervals(point, readings, rates, config, start, end):
    """Priced half-hours for one meter point between start and end (UTC)."""
    direction = 'export' if point['is_export'] else 'import'
    index = RateIndex([r for r in rates if not r.get('mpan') or r['mpan'] == point['mpan']])
    grouped = {}
    for row in readings:
        if row['mpan'] != point['mpan']:
            continue
        at = instant(row['start'])
        if start <= at < end and instant(row['end']) <= end:
            grouped.setdefault(at, []).append(row)
    result = []
    for at, rows in sorted(grouped.items()):
        rows = same_interval(rows)
        # Overlapping replacement-meter readings are ambiguous; never sum them.
        if len(rows) != 1:
            continue
        row = rows[0]
        finish = instant(row['end'])
        tariff = agreement_at(point, at, finish)
        if not tariff:
            continue
        rate = meter_rate(index, tariff, at, finish, config)
        if rate is None:
            rate = fallback_rate(config, tariff, direction, at, finish)
        kwh = Decimal(row['kwh'])
        gbp = None
        if rate is not None:
            billed = kwh if direction == 'export' else kwh.quantize(Decimal('.01'), rounding=ROUND_HALF_EVEN)
            gbp = billed * rate / 100
        result.append({'start': at, 'end': finish, 'kwh': kwh, 'rate': rate, 'gbp': gbp, 'tariff': tariff})
    return result


def _classify(intervals, config, import_point):
    """Label each interval peak, off_peak or standard (single-rate day)."""
    by_day = {}
    for item in intervals:
        by_day.setdefault(item['start'].astimezone(LONDON).date(), []).append(item)
    for day_items in by_day.values():
        prices = [i['rate'] for i in day_items if i['rate'] is not None]
        low, high = (min(prices), max(prices)) if prices else (None, None)
        for item in day_items:
            window = off_peak_window(config, import_point, item['start'])
            if window:
                item['band'] = 'off_peak' if in_window(window, item['start']) else 'peak'
            elif item['rate'] is None:
                item['band'] = 'unpriced'
            elif low == high:
                item['band'] = 'standard'
            else:
                item['band'] = 'off_peak' if item['rate'] < (low + high) / 2 else 'peak'
            if item['rate'] is None and item['band'] != 'unpriced':
                item['unpriced'] = True


def _standing(point, rates, config, start, end):
    index = RateIndex(rates)
    days = {}
    day = start.astimezone(LONDON).date()
    while datetime.combine(day, time(), LONDON).astimezone(timezone.utc) < end:
        at = datetime.combine(day, time(), LONDON).astimezone(timezone.utc)
        tariff = agreement_at(point, at)
        if tariff:
            charge = rate_at(index, tariff, 'standing', at, None, config.get('payment_method'))
            if charge is None:
                charge = fallback_rate(config, tariff, 'import', at, standing=True)
            days[day] = charge / 100 if charge is not None else None
        day += timedelta(days=1)
    return days


def dispatch_windows(snapshots):
    """Planned smart-charge slots seen in stored dispatch snapshots (planned, not verified)."""
    seen = set()
    for snapshot in snapshots:
        for slot in (snapshot or {}).get('slots', []):
            try:
                seen.add((instant(slot['start']), instant(slot['end'])))
            except (KeyError, ValueError, TypeError):
                continue
    return sorted(seen)


def ev_estimate(intervals, history, config, import_point, dispatches=()):
    """Mark the share of each import half-hour that looks like EV charging.

    The household baseline for each half-hour of the day is the lower quartile of
    the previous weeks' readings in that slot. A half-hour counts as charging
    when it sits at least 40% of a charger-power half-hour above that baseline and
    falls inside the off-peak window or a planned smart-charge slot (any time
    when neither is known). The EV share is the excess over the baseline.
    """
    charger_kw = Decimal(str(config.get('ev_charger_kw') or DEFAULT_CHARGER_KW))
    threshold = charger_kw / 2 * Decimal('0.4')
    slots = {}
    for item in history:
        local = item['start'].astimezone(LONDON)
        slots.setdefault((local.hour, local.minute), []).append(item['kwh'])
    lower_quartile = lambda values: Decimal(str(quantiles(values, n=4)[0])) if len(values) >= 4 else min(values)
    everything = [kwh for values in slots.values() for kwh in values]
    fallback = lower_quartile(everything) if everything else Decimal(0)
    # Too few days in a slot: fall back to the household's overall low level.
    baseline = {key: lower_quartile(values) if len(values) >= 4 else fallback for key, values in slots.items()}
    for item in intervals:
        local = item['start'].astimezone(LONDON)
        base = baseline.get((local.hour, local.minute), fallback)
        excess = item['kwh'] - base
        window = off_peak_window(config, import_point, item['start'])
        dispatched = any(s < item['end'] and item['start'] < e for s, e in dispatches)
        allowed = dispatched or (in_window(window, item['start']) if window else not dispatches)
        ev = min(excess, item['kwh']) if allowed and excess >= threshold else Decimal(0)
        item['ev_kwh'] = ev
        item['ev_gbp'] = (item['gbp'] * ev / item['kwh']) if item['gbp'] is not None and item['kwh'] else None
    return {'charger_kw': str(charger_kw), 'threshold_kwh': str(threshold), 'baseline_days': BASELINE_DAYS,
            'dispatch_slots_used': len(dispatches)}


def _bucket(granularity, at):
    local = at.astimezone(LONDON)
    if granularity == 'half_hour':
        return utc(at), local.strftime('%H:%M')
    if granularity == 'day':
        return local.date().isoformat(), local.strftime('%a %d %b')
    return local.strftime('%Y-%m'), local.strftime('%b %Y')


def _empty_totals():
    return {band: {'kwh': Decimal(0), 'gbp': Decimal(0), 'priced': 0, 'count': 0} for band in ('peak', 'off_peak', 'standard', 'unpriced')}


def _serialize_totals(totals):
    return {band: {'kwh': str(v['kwh']), 'gbp': money(v['gbp']) if v['priced'] else None,
                   'rate_pence': str((v['gbp'] * 100 / v['kwh']).quantize(Decimal('.01'))) if v['priced'] and v['kwh'] else None}
            for band, v in totals.items() if v['count']}


def usage(points, readings, rates, config, period='day', date=None, direction='import', now=None, dispatches=()):
    now = now or datetime.now(timezone.utc)
    if period not in PERIODS:
        raise ValueError('Choose day, week, month or year.')
    anchor = datetime.fromisoformat(date).date() if date else now.astimezone(LONDON).date()
    start, end = period_bounds(period, anchor, now)
    granularity = {'day': 'half_hour', 'week': 'day', 'month': 'day', 'year': 'month'}[period]
    chosen = [p for p in points if p['is_export'] == (direction == 'export')]
    import_point = next((p for p in points if not p['is_export']), None)
    local_start = start.astimezone(LONDON).date()
    previous_date = _step(period, local_start, -1)
    next_start = _step(period, local_start, 1)
    today = now.astimezone(LONDON).date()
    base = {'period': period, 'direction': direction, 'from': utc(start), 'to': utc(end), 'granularity': granularity,
            'date': anchor.isoformat(), 'previous_date': previous_date.isoformat(),
            'next_date': next_start.isoformat() if next_start <= today else None,
            'meter_available': bool(chosen)}
    if not chosen:
        return {**base, 'available': False, 'buckets': [], 'totals': {}, 'message': 'No export meter is linked to this property.' if direction == 'export' else 'Select a property with an import meter.'}
    intervals = []
    for point in chosen:
        intervals += _intervals(point, readings, rates, config, start, end)
    _classify(intervals, config, import_point)
    ev = None
    if direction == 'import':
        history_start = min(start, end - timedelta(days=BASELINE_DAYS))
        history = [i for p in chosen for i in _intervals(p, readings, [], {}, history_start, end)]
        ev = ev_estimate(intervals, history, config, import_point, dispatches)
    standing = _standing(import_point, rates, config, start, end) if direction == 'import' and import_point else {}

    buckets, totals = {}, _empty_totals()
    ev_totals = {'kwh': Decimal(0), 'gbp': Decimal(0), 'priced': True}
    if granularity == 'half_hour':
        at = start
        while at < end:
            key, label = _bucket(granularity, at)
            buckets[key] = {'key': key, 'label': label, 'start': utc(at), 'kwh': None, 'gbp': None, 'rate_pence': None, 'band': None}
            at += HALF_HOUR
    for item in intervals:
        band = item['band']
        totals[band]['count'] += 1
        totals[band]['kwh'] += item['kwh']
        if item['gbp'] is not None:
            totals[band]['gbp'] += item['gbp']
            totals[band]['priced'] += 1
        if ev is not None:
            ev_totals['kwh'] += item['ev_kwh']
            if item['ev_gbp'] is None and item['ev_kwh']:
                ev_totals['priced'] = False
            elif item['ev_gbp'] is not None:
                ev_totals['gbp'] += item['ev_gbp']
        key, label = _bucket(granularity, item['start'])
        if granularity == 'half_hour':
            bar = buckets.setdefault(key, {'key': key, 'label': label, 'start': utc(item['start'])})
            bar.update({'kwh': str(item['kwh']), 'gbp': money(item['gbp']) if item['gbp'] is not None else None,
                        'rate_pence': str(item['rate']) if item['rate'] is not None else None, 'band': band})
            if ev is not None:
                bar['ev_kwh'] = str(item['ev_kwh'])
        else:
            bar = buckets.setdefault(key, {'key': key, 'label': label, 'bands': {}, 'ev_kwh': Decimal(0), 'intervals': 0})
            part = bar['bands'].setdefault(band, {'kwh': Decimal(0), 'gbp': Decimal(0), 'priced': 0})
            part['kwh'] += item['kwh']
            bar['intervals'] += 1
            if item['gbp'] is not None:
                part['gbp'] += item['gbp']
                part['priced'] += 1
            if ev is not None:
                bar['ev_kwh'] += item['ev_kwh']
    if granularity != 'half_hour':
        # Show every calendar day/month in range, even before readings arrive.
        cursor = local_start
        while datetime.combine(cursor, time(), LONDON).astimezone(timezone.utc) < end:
            key, label = _bucket(granularity, datetime.combine(cursor, time(12), LONDON))
            buckets.setdefault(key, {'key': key, 'label': label, 'bands': {}, 'ev_kwh': Decimal(0), 'intervals': 0})
            cursor = cursor + timedelta(days=1) if granularity == 'day' else _shift_month(cursor, 1)
        for day, charge in standing.items():
            key, _ = _bucket(granularity, datetime.combine(day, time(12), LONDON))
            if key in buckets and charge is not None:
                buckets[key]['standing_gbp'] = buckets[key].get('standing_gbp', Decimal(0)) + charge
        for bar in buckets.values():
            bar['bands'] = {band: {'kwh': str(v['kwh']), 'gbp': money(v['gbp']) if v['priced'] else None} for band, v in bar['bands'].items()}
            bar['kwh'] = str(sum((Decimal(v['kwh']) for v in bar['bands'].values()), Decimal(0))) if bar['intervals'] else None
            bar['ev_kwh'] = str(bar['ev_kwh']) if ev is not None and bar['intervals'] else None
            if 'standing_gbp' in bar:
                bar['standing_gbp'] = money(bar['standing_gbp'])

    net = _net(points, readings, rates, config, start, end, granularity, intervals, standing, buckets) if direction == 'import' else None

    energy_kwh = sum((v['kwh'] for v in totals.values()), Decimal(0))
    energy_gbp = sum((v['gbp'] for v in totals.values()), Decimal(0))
    unpriced = sum(1 for i in intervals if i['gbp'] is None)
    standing_known = [v for v in standing.values() if v is not None]
    standing_gbp = sum(standing_known, Decimal(0))
    expected = int((end - start) / HALF_HOUR) * len(chosen)
    result = {**base, 'available': bool(intervals), 'buckets': [buckets[k] for k in sorted(buckets)],
              'totals': _serialize_totals(totals), 'kwh': str(energy_kwh) if intervals else None,
              'energy_gbp': money(energy_gbp) if intervals and not unpriced else None,
              'standing_gbp': money(standing_gbp) if direction == 'import' and standing_known else None,
              'total_gbp': (money(energy_gbp + standing_gbp) if direction == 'import' else money(energy_gbp)) if intervals and not unpriced and (direction == 'export' or len(standing_known) == len(standing)) else None,
              'received_intervals': len(intervals), 'expected_intervals': expected, 'unpriced_intervals': unpriced,
              'complete': bool(intervals) and len(intervals) >= expected and not unpriced,
              'band_basis': _band_basis(config, import_point, start, end)}
    if net is not None:
        result.update(net)
    if ev is not None:
        home_kwh = energy_kwh - ev_totals['kwh']
        result['ev'] = {**ev, 'kwh': str(ev_totals['kwh']), 'gbp': money(ev_totals['gbp']) if ev_totals['priced'] and not unpriced else None,
                        'home_kwh': str(home_kwh), 'home_gbp': money(energy_gbp - ev_totals['gbp'] + standing_gbp) if result['total_gbp'] is not None else None,
                        'quality': 'estimate',
                        'message': 'Estimated from your meter: sustained draw well above your usual level for that half-hour, during off-peak or planned smart-charge slots. Not measured charger data. Standing charge is counted with Home.'}
    if unpriced:
        result['message'] = 'Some half-hours have no confirmed price, so totals are withheld. Check the payment method in Settings.'
    elif not intervals:
        result['message'] = 'No supplier readings for this period yet. They can arrive a day or more late.'
    return result


def _net(points, readings, rates, config, start, end, granularity, intervals, standing, buckets):
    """Import + standing charge − export income, per bucket and per day.

    A figure is withheld (None) when any import or export half-hour in it has no
    price, or when the property has an export meter whose readings for that
    stretch haven't arrived yet. Without an export meter, export is zero.
    """
    exporters = [p for p in points if p['is_export']]
    exports = [i for p in exporters for i in _intervals(p, readings, rates, config, start, end)]
    def key_of(at):
        return _bucket(granularity, at)[0] if granularity != 'half_hour' else at.astimezone(LONDON).date().isoformat()
    def day_of(at):
        return at.astimezone(LONDON).date().isoformat()
    def tally(items, keyer):
        out = {}
        for item in items:
            row = out.setdefault(keyer(item['start']), {'gbp': Decimal(0), 'priced': True, 'count': 0})
            row['count'] += 1
            if item['gbp'] is None: row['priced'] = False
            else: row['gbp'] += item['gbp']
        return out
    def standing_by(keyer):
        out = {}
        for day, charge in standing.items():
            at = datetime.combine(day, time(12), LONDON)
            row = out.setdefault(keyer(at), {'gbp': Decimal(0), 'known': True})
            if charge is None: row['known'] = False
            else: row['gbp'] += charge
        return out
    def combine(imp, exp, stand):
        if not imp or not imp['priced']: return None
        if stand is not None and not stand['known']: return None
        export_gbp = Decimal(0)
        if exporters:
            if not exp or not exp['priced']: return None
            export_gbp = exp['gbp']
        standing_gbp = stand['gbp'] if stand else Decimal(0)
        return {'import_gbp': imp['gbp'], 'standing_gbp': standing_gbp, 'export_gbp': export_gbp, 'net_gbp': imp['gbp'] + standing_gbp - export_gbp}
    days_imp, days_exp, days_stand = tally(intervals, day_of), tally(exports, day_of), standing_by(day_of)
    daily = []
    for day in sorted(days_imp):
        row = combine(days_imp[day], days_exp.get(day), days_stand.get(day))
        daily.append({'date': day, **({k: money(v) for k, v in row.items()} if row else {'import_gbp': None, 'standing_gbp': None, 'export_gbp': None, 'net_gbp': None}),
                      'awaiting_export': bool(exporters) and day not in days_exp})
    if granularity != 'half_hour':
        b_imp, b_exp, b_stand = tally(intervals, key_of), tally(exports, key_of), standing_by(key_of)
        for key, bar in buckets.items():
            row = combine(b_imp.get(key), b_exp.get(key), b_stand.get(key))
            bar['export_gbp'] = money(b_exp[key]['gbp']) if key in b_exp and b_exp[key]['priced'] else None
            bar['net_gbp'] = money(row['net_gbp']) if row else None
    export_priced = all(i['gbp'] is not None for i in exports)
    export_total = sum((i['gbp'] for i in exports if i['gbp'] is not None), Decimal(0))
    known = [d for d in daily if d['net_gbp'] is not None]
    return {'export_meter': bool(exporters),
            'export_gbp': (money(export_total) if export_priced else None) if exporters else '0.00',
            'net_daily': daily,
            'net_gbp': money(sum((Decimal(d['net_gbp']) for d in known), Decimal(0))) if daily and len(known) == len(daily) else None,
            'net_per_day_gbp': money(sum((Decimal(d['net_gbp']) for d in known), Decimal(0)) / len(known)) if known else None,
            'net_days': len(known)}


def _band_basis(config, import_point, start, end):
    window = off_peak_window(config, import_point, end - HALF_HOUR) if import_point else None
    if window:
        return {'kind': 'clock_window', 'off_peak_start': window[0], 'off_peak_end': window[1], 'timezone': 'Europe/London'}
    return {'kind': 'price', 'message': 'No off-peak window is known for this tariff, so each day’s cheaper half-hours count as off-peak.'}


def _period_start(period, day):
    if period == 'week':
        return day - timedelta(days=day.weekday())
    if period == 'month':
        return day.replace(day=1)
    if period == 'year':
        return day.replace(month=1, day=1)
    return day


def _step(period, day, n):
    day = _period_start(period, day)
    if period == 'day':
        return day + timedelta(days=n)
    if period == 'week':
        return day + timedelta(days=7 * n)
    if period == 'month':
        return _shift_month(day, n)
    return day.replace(year=day.year + n)


def period_bounds(period, anchor, now):
    """Whole local calendar period containing `anchor`, clipped to now."""
    if anchor > now.astimezone(LONDON).date():
        raise ValueError('Choose a date no later than today.')
    first = _period_start(period, anchor)
    last = _step(period, first, 1)
    to_utc = lambda d: datetime.combine(d, time(), LONDON).astimezone(timezone.utc)
    return to_utc(first), min(now, to_utc(last))


def _shift_month(day, months):
    total = day.year * 12 + day.month - 1 + months
    return Date(total // 12, total % 12 + 1, 1)


def _chart_key(granularity, at):
    local = at.astimezone(LONDON)
    if granularity == 'hour':
        return utc(at.replace(minute=0, second=0, microsecond=0))
    return local.strftime('%Y-%m-%d' if granularity == 'day' else '%Y-%m')


def ev_period(points, readings, rates, config, start, end, dispatches=(), cost_chart=(), granularity='day'):
    """EV charging estimate for a cost period, shaped like the cost chart.

    Uses the same meter-based estimate as the usage view: sustained draw above
    the household's usual level for that half-hour, inside the off-peak window or
    an Intelligent Octopus dispatch slot. Returns None when there are no readings.
    """
    import_points = [p for p in points if not p['is_export']]
    if not import_points:
        return None
    import_point = import_points[0]
    intervals = [i for p in import_points for i in _intervals(p, readings, rates, config, start, end)]
    if not intervals:
        return None
    _classify(intervals, config, import_point)
    history_start = min(start, end - timedelta(days=BASELINE_DAYS))
    history = [i for p in import_points for i in _intervals(p, readings, [], {}, history_start, end)]
    meta = ev_estimate(intervals, history, config, import_point, dispatches)
    kwh, gbp, priced = Decimal(0), Decimal(0), True
    bars, sessions, run = {}, [], None
    for item in sorted(intervals, key=lambda i: i['start']):
        ev = item['ev_kwh']
        if ev and item['ev_gbp'] is None:
            priced = False
        kwh += ev
        gbp += item['ev_gbp'] or 0
        key = _chart_key(granularity, item['start'])
        bar = bars.setdefault(key, {'kwh': Decimal(0), 'gbp': Decimal(0), 'priced': True, 'segments': {}})
        bar['kwh'] += ev
        if ev:
            band = 'off_peak' if item['band'] == 'off_peak' else 'standard'
            part = bar['segments'].setdefault(band, {'kwh': Decimal(0), 'gbp': Decimal(0)})
            part['kwh'] += ev
            if item['ev_gbp'] is None:
                bar['priced'] = False
            else:
                bar['gbp'] += item['ev_gbp']
                part['gbp'] += item['ev_gbp']
            if run and run['end'] == item['start']:
                run['end'] = item['end']; run['kwh'] += ev; run['gbp'] = None if run['gbp'] is None or item['ev_gbp'] is None else run['gbp'] + item['ev_gbp']
            else:
                run = {'start': item['start'], 'end': item['end'], 'kwh': ev, 'gbp': item['ev_gbp']}
                sessions.append(run)
    chart = []
    for source in cost_chart:
        bar = bars.get(source['start'])
        chart.append({**{k: source.get(k) for k in ('start', 'label', 'slot', 'expected', 'received')},
                      'import_kwh': str(bar['kwh']) if bar else None,
                      'import_gbp': money(bar['gbp']) if bar and bar['priced'] else None,
                      'priced': source.get('received', 0) if bar and bar['priced'] else 0,
                      'segments': {band: {'kwh': str(v['kwh']), 'gbp': money(v['gbp']) if bar['priced'] else None} for band, v in bar['segments'].items()} if bar else {}})
    return {'from': utc(start), 'to': utc(end), 'kwh': str(kwh), 'cost_gbp': money(gbp) if priced else None,
            'quality': 'estimate', 'complete': False, 'chart': chart,
            'sessions': [{'start': utc(s['start']), 'end': utc(s['end']), 'kwh': str(s['kwh']),
                          'cost_gbp': money(s['gbp']) if s['gbp'] is not None else None} for s in sessions if s['kwh'] >= Decimal('0.5')],
            'method': meta}
