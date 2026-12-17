"""Weather-driven week ahead: heat pump running cost and sunny days for solar.

Combines Octopus meter history (or a heat pump plugin's measured electricity,
when one is connected) with the Open-Meteo daily forecast. Every figure is an
estimate and says what it is based on.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from ...db import ReadingRecord, SessionLocal
from ...domain.heating_forecast import HDD_BASE_C, degree_days, fit
from .discovery import selected_points
from .policy import LONDON
from .store import Store
from .usage import BASELINE_DAYS, _intervals, dispatch_windows, ev_estimate

HISTORY_DAYS = 60
DEFAULT_PERFORMANCE_RATIO = 0.8


def _money(value):
    return f'{value:.2f}' if value is not None else None


def plugin_daily(household, metric, since, sessions=SessionLocal):
    """Daily kWh per local date from any plugin reporting `metric` (hourly buckets, stamped at bucket end)."""
    with sessions() as db:
        rows = db.execute(select(ReadingRecord.device_id, ReadingRecord.observed_at, ReadingRecord.value).where(
            ReadingRecord.household_id == household, ReadingRecord.metric == metric,
            ReadingRecord.observed_at >= since)).all()
    by_device = defaultdict(list)
    for device, at, value in rows:
        if value is not None:
            by_device[device].append((at, value))
    # A device reporting per-mode series (heating, hot water) also may report a
    # mode-less total; never count both.
    moded = {d.split(':')[0] for d in by_device if ':' in d and not d.endswith(':total')}
    daily, hourly = defaultdict(float), defaultdict(float)
    for device, values in by_device.items():
        if device.endswith(':total') and device.split(':')[0] in moded:
            continue
        for at, value in values:
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            begin = at - timedelta(hours=1)
            daily[begin.astimezone(LONDON).date().isoformat()] += value
            hourly[begin.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)] += value
    return dict(daily), dict(hourly)


def _meter_days(store, config, points, now):
    """Per local day: import kWh, estimated EV kWh, £ (unit rates) for complete days."""
    import_point = next((p for p in points if not p['is_export']), None)
    if not import_point:
        return {}, {}
    start = now - timedelta(days=HISTORY_DAYS + BASELINE_DAYS)
    readings, rates = store.rows('reading'), store.rows('rate')
    intervals = _intervals(import_point, readings, rates, config, start, now)
    snapshots = store.rows('dispatch_snapshot') + [store.get('dispatch', default={})]
    ev_estimate(intervals, intervals, config, import_point, dispatch_windows(snapshots))
    days = defaultdict(lambda: {'count': 0, 'kwh': Decimal(0), 'ev_kwh': Decimal(0), 'gbp': Decimal(0), 'ev_gbp': Decimal(0), 'priced': 0})
    rate_by_hour = defaultdict(list)
    for item in intervals:
        day = days[item['start'].astimezone(LONDON).date().isoformat()]
        day['count'] += 1
        day['kwh'] += item['kwh']
        day['ev_kwh'] += item['ev_kwh']
        if item['gbp'] is not None:
            day['priced'] += 1
            day['gbp'] += item['gbp']
            day['ev_gbp'] += item['ev_gbp'] or 0
        if item['rate'] is not None:
            rate_by_hour[item['start'].replace(minute=0)].append(item['rate'])
    complete = {}
    for key, day in days.items():
        local = datetime.fromisoformat(key).replace(tzinfo=LONDON)
        expected = int(((local + timedelta(days=1)).astimezone(timezone.utc) - local.astimezone(timezone.utc)) / timedelta(minutes=30))
        if day['count'] == expected:
            complete[key] = day
    return complete, {hour: sum(v) / len(v) for hour, v in rate_by_hour.items()}


def energy_forecast(household, weather, now=None, sessions=SessionLocal):
    now = now or datetime.now(timezone.utc)
    store = Store(household, sessions)
    config = store.get('config', default={})
    points = selected_points(store.get('properties', default=[]), config)
    days, rate_by_hour = _meter_days(store, config, points, now)
    today = now.astimezone(LONDON).date().isoformat()
    if not weather.get('available'):
        return {'available': False, 'message': weather.get('message', 'Weather forecast unavailable.'), 'heating': None, 'solar': None}
    temps = {d['date']: d for d in weather['days']}
    upcoming = [d for d in weather['days'] if d['date'] >= today][:7]

    # Blended home unit rate (EV excluded) over the last four weeks of priced days.
    recent = [d for k, d in sorted(days.items())[-28:] if d['priced'] == d['count']]
    home_kwh = sum((d['kwh'] - d['ev_kwh'] for d in recent), Decimal(0))
    home_gbp = sum((d['gbp'] - d['ev_gbp'] for d in recent), Decimal(0))
    home_rate = float(home_gbp * 100 / home_kwh) if home_kwh > 0 else None

    heating = _heating(household, days, temps, upcoming, rate_by_hour, home_rate, now, sessions)
    solar = _solar(household, config, temps, upcoming, home_rate, now, sessions)
    return {'available': True, 'provider': weather.get('provider'), 'generated_at': now.isoformat(), 'heating': heating, 'solar': solar}


def _heating(household, days, temps, upcoming, rate_by_hour, home_rate, now, sessions):
    since = now - timedelta(days=HISTORY_DAYS)
    hp_daily, hp_hourly = plugin_daily(household, 'heat_pump_electric_kwh', since, sessions)
    today = now.astimezone(LONDON).date().isoformat()
    if len([d for d in hp_daily if d < today]) >= 14:
        source = 'heat_pump_meter'
        # Yesterday's buckets may still be arriving; use days before it.
        samples = [(temps[d]['mean_c'], kwh) for d, kwh in hp_daily.items() if d < today and d in temps and temps[d]['mean_c'] is not None]
        priced = [(kwh, rate_by_hour.get(hour)) for hour, kwh in hp_hourly.items() if rate_by_hour.get(hour) is not None]
        weight = sum(k for k, _ in priced)
        rate = float(sum(Decimal(str(k)) * r for k, r in priced) / Decimal(str(weight))) if weight else home_rate
        basis = 'Measured heat pump electricity from your heat pump integration, priced at the rates it actually ran at.'
    else:
        source = 'whole_home'
        samples = [(temps[d]['mean_c'], float(v['kwh'] - v['ev_kwh'])) for d, v in days.items() if d in temps and temps[d]['mean_c'] is not None and d < today]
        rate = home_rate
        basis = 'No heat pump meter is connected yet, so this uses whole-home import (estimated EV charging removed). The heating part is the extra electricity used on colder days.'
    model, reason = fit(samples)
    if model is None:
        return {'available': False, 'source': source, 'message': reason, 'days_used': len(samples)}
    forecast = []
    for day in upcoming:
        if day['mean_c'] is None:
            continue
        total, heat = model.predict(day['mean_c'])
        shown = total if source == 'heat_pump_meter' else heat
        low, high = max(0.0, shown - model.residual_kwh), shown + model.residual_kwh
        forecast.append({'date': day['date'], 'mean_c': day['mean_c'], 'min_c': day['min_c'], 'max_c': day['max_c'],
                         'degree_days': round(degree_days(day['mean_c']), 1), 'kwh': round(shown, 1),
                         'range_kwh': [round(low, 1), round(high, 1)],
                         'home_total_kwh': round(total, 1) if source == 'whole_home' else None,
                         'cost_gbp': _money(shown * rate / 100) if rate is not None else None})
    week_kwh = sum(d['kwh'] for d in forecast)
    return {'available': True, 'source': source, 'basis': basis, 'days': forecast,
            'week_kwh': round(week_kwh, 1), 'week_cost_gbp': _money(week_kwh * rate / 100) if rate is not None else None,
            'rate_pence': round(rate, 2) if rate is not None else None,
            'model': {'base_kwh': round(model.base_kwh, 2), 'kwh_per_degree_day': round(model.slope_kwh_per_hdd, 2),
                      'r_squared': round(model.r_squared, 2), 'days_used': model.days, 'hdd_base_c': HDD_BASE_C},
            'message': 'Forecast from how your usage has tracked outdoor temperature over recent weeks. Excludes standing charge. The range is ±1 typical daily error.'}


def _solar(household, config, temps, upcoming, home_rate, now, sessions):
    kwp = config.get('solar_kwp')
    measured, _ = plugin_daily(household, 'solar_energy_kwh', now - timedelta(days=HISTORY_DAYS), sessions)
    today = now.astimezone(LONDON).date().isoformat()
    pairs = [(measured[d], temps[d]['radiation_kwh_m2']) for d in measured if d < today and d in temps and temps[d].get('radiation_kwh_m2')]
    factor, basis = None, None
    if len(pairs) >= 7 and sum(r for _, r in pairs) > 0:
        factor = sum(k for k, _ in pairs) / sum(r for _, r in pairs)
        basis = f'Calibrated from {len(pairs)} days of your measured solar generation against recorded sunlight.'
    elif kwp:
        factor = float(kwp) * DEFAULT_PERFORMANCE_RATIO
        basis = f'Estimated for a {kwp} kWp array with typical losses, using forecast sunlight on a flat surface. Panel angle and shading will change this.'
    best = max((d.get('radiation_kwh_m2') or 0 for d in upcoming), default=0)
    forecast = []
    for day in upcoming:
        radiation, sunshine = day.get('radiation_kwh_m2'), day.get('sunshine_hours')
        rating = None
        if radiation is not None:
            rating = 'sunny' if (sunshine or 0) >= 4 or (best and radiation >= 0.8 * best and radiation >= 1.5) else 'mixed' if (sunshine or 0) >= 1.5 else 'dull'
        kwh = round(radiation * factor, 1) if factor is not None and radiation is not None else None
        forecast.append({'date': day['date'], 'rating': rating, 'radiation_kwh_m2': radiation, 'sunshine_hours': sunshine,
                         'cloud_cover_pct': day.get('cloud_cover_pct'), 'kwh': kwh,
                         'value_gbp': _money(kwh * home_rate / 100) if kwh is not None and home_rate is not None else None})
    best_day = max((d for d in forecast if d['radiation_kwh_m2'] is not None), key=lambda d: d['radiation_kwh_m2'], default=None)
    return {'available': bool(forecast), 'days': forecast, 'best_day': best_day['date'] if best_day else None,
            'generation_basis': basis, 'week_kwh': round(sum(d['kwh'] for d in forecast if d['kwh'] is not None), 1) if factor is not None else None,
            'message': 'Plan flexible loads, like the dishwasher, washing or a top-up EV charge, for the sunniest days.' + ('' if factor is not None else ' Add your array size (kWp) in Settings to estimate generation.')}
