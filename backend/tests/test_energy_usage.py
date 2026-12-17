import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.domain.heating_forecast import degree_days, fit
from app.integrations.octopus_platform.policy import instant
from app.integrations.octopus_platform.usage import ev_period, period_bounds, usage

IOG = 'E-1R-INTELLI-VAR-24-10-01-A'
POINTS = [{'mpan': 'fictional-import', 'is_export': False, 'agreements': [{'tariff_code': IOG, 'valid_from': '2026-01-01T00:00Z', 'valid_to': None}]},
          {'mpan': 'fictional-export', 'is_export': True, 'agreements': [{'tariff_code': 'EXPORT', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None}]}]
RATES = [{'tariff': IOG, 'kind': 'standard', 'inc_vat': '7', 'valid_from': '2026-12-11T23:30Z', 'valid_to': '2026-12-12T05:30Z'},
         {'tariff': IOG, 'kind': 'standard', 'inc_vat': '30', 'valid_from': '2026-12-12T05:30Z', 'valid_to': '2026-12-12T23:30Z'},
         {'tariff': IOG, 'kind': 'standard', 'inc_vat': '7', 'valid_from': '2026-12-12T23:30Z', 'valid_to': '2026-12-13T05:30Z'},
         {'tariff': IOG, 'kind': 'standing', 'inc_vat': '50', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None},
         {'tariff': 'EXPORT', 'kind': 'standard', 'inc_vat': '15', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None}]
NOW = instant('2026-12-14T12:00Z')


def reading(mpan, at, kwh):
    start = instant(at)
    return {'mpan': mpan, 'start': start.isoformat(), 'end': (start + timedelta(minutes=30)).isoformat(), 'kwh': str(kwh)}


def day_of_readings(day='2026-12-12', ev_slots=()):
    start = instant(day + 'T00:00Z')
    return [reading('fictional-import', (start + timedelta(minutes=30 * i)).isoformat(), Decimal('3.6') if i in ev_slots else Decimal('0.2')) for i in range(48)]


class UsageTests(unittest.TestCase):
    def test_day_splits_peak_and_off_peak_by_supplier_window(self):
        result = usage(POINTS, day_of_readings(), RATES, {}, 'day', '2026-12-12', now=NOW)
        self.assertEqual(len(result['buckets']), 48)
        self.assertEqual(result['band_basis']['kind'], 'clock_window')
        self.assertEqual(result['buckets'][0]['band'], 'off_peak')
        self.assertEqual(result['buckets'][0]['rate_pence'], '7')
        self.assertEqual(result['buckets'][24]['band'], 'peak')
        # 00:00-05:30 (11 half-hours) plus 23:30 = 12 off-peak; 36 peak.
        self.assertEqual(result['totals']['off_peak']['kwh'], '2.4')
        self.assertEqual(result['totals']['peak']['kwh'], '7.2')
        self.assertEqual(result['totals']['peak']['gbp'], '2.16')
        self.assertEqual(result['standing_gbp'], '0.50')
        self.assertEqual(result['previous_date'], '2026-12-11')
        self.assertEqual(result['next_date'], '2026-12-13')

    def test_week_month_year_buckets_and_navigation(self):
        rows = day_of_readings()
        week = usage(POINTS, rows, RATES, {}, 'week', '2026-12-12', now=NOW)
        self.assertEqual([b['key'] for b in week['buckets']][:2], ['2026-12-07', '2026-12-08'])
        self.assertEqual(len(week['buckets']), 7)
        saturday = next(b for b in week['buckets'] if b['key'] == '2026-12-12')
        self.assertEqual(saturday['bands']['off_peak']['kwh'], '2.4')
        self.assertIsNone(week['buckets'][0]['kwh'])
        self.assertEqual(week['next_date'], '2026-12-14')
        month = usage(POINTS, rows, RATES, {}, 'month', '2026-12-12', now=NOW)
        self.assertEqual(month['previous_date'], '2026-11-01')
        self.assertIsNone(month['next_date'])
        year = usage(POINTS, rows, RATES, {}, 'year', '2026-12-12', now=NOW)
        self.assertEqual(len(year['buckets']), 12)
        start, end = period_bounds('month', datetime(2026, 11, 5).date(), NOW)
        self.assertEqual((start, end), (instant('2026-11-01T00:00Z'), instant('2026-12-01T00:00Z')))

    def test_export_direction_and_missing_meter(self):
        rows = [reading('fictional-export', '2026-12-12T12:00Z', 2)]
        result = usage(POINTS, rows, RATES, {}, 'day', '2026-12-12', 'export', now=NOW)
        self.assertEqual(result['total_gbp'], '0.30')
        self.assertIsNone(result['standing_gbp'])
        self.assertFalse(usage(POINTS[:1], rows, RATES, {}, 'day', '2026-12-12', 'export', now=NOW)['meter_available'])

    def test_price_based_bands_without_a_window(self):
        points = [{'mpan': 'fictional-import', 'is_export': False, 'agreements': [{'tariff_code': 'AGILE', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None}]}]
        rates = [{'tariff': 'AGILE', 'kind': 'standard', 'inc_vat': '5', 'valid_from': '2026-12-12T00:00Z', 'valid_to': '2026-12-12T12:00Z'},
                 {'tariff': 'AGILE', 'kind': 'standard', 'inc_vat': '25', 'valid_from': '2026-12-12T12:00Z', 'valid_to': '2026-12-13T00:00Z'}]
        result = usage(points, day_of_readings(), rates, {}, 'day', '2026-12-12', now=NOW)
        self.assertEqual(result['band_basis']['kind'], 'price')
        self.assertEqual(result['buckets'][0]['band'], 'off_peak')
        self.assertEqual(result['buckets'][30]['band'], 'peak')

    def test_unpriced_withholds_totals(self):
        result = usage(POINTS, day_of_readings('2026-12-10'), RATES, {}, 'day', '2026-12-10', now=NOW)
        self.assertIsNone(result['total_gbp'])
        self.assertIn('message', result)

    def test_ev_estimate_takes_sustained_off_peak_excess_only(self):
        history = []
        for back in range(1, 10):
            day = (datetime(2026, 12, 12) - timedelta(days=back)).date().isoformat()
            history += day_of_readings(day)
        rows = history + day_of_readings(ev_slots=(0, 1, 2, 30))
        result = usage(POINTS, rows, RATES, {}, 'day', '2026-12-12', now=NOW)
        # Slots 0-2 are off-peak charging; slot 30 (15:00) is a peak spike, not EV.
        self.assertEqual(Decimal(result['ev']['kwh']), Decimal('10.2'))
        self.assertEqual(result['buckets'][0]['ev_kwh'], '3.4')
        self.assertEqual(result['buckets'][30]['ev_kwh'], '0')
        self.assertEqual(result['ev']['gbp'], '0.71')
        self.assertEqual(result['ev']['quality'], 'estimate')

    def test_planned_dispatch_counts_outside_off_peak(self):
        rows = day_of_readings(ev_slots=(30,))
        slot = (instant('2026-12-12T15:00Z'), instant('2026-12-12T15:30Z'))
        result = usage(POINTS, rows, RATES, {}, 'day', '2026-12-12', now=NOW, dispatches=[slot])
        self.assertEqual(result['buckets'][30]['ev_kwh'], '3.4')

    def test_ev_period_feeds_cost_chart_and_sessions(self):
        history = []
        for back in range(1, 10):
            day = (datetime(2026, 12, 12) - timedelta(days=back)).date().isoformat()
            history += day_of_readings(day)
        rows = history + day_of_readings(ev_slots=(0, 1, 2, 30))
        start, end = instant('2026-12-12T00:00Z'), instant('2026-12-13T00:00Z')
        chart = [{'start': '2026-12-12', 'label': '12 Dec', 'slot': 0, 'expected': 48, 'received': 48}]
        result = ev_period(POINTS, rows, RATES, {}, start, end, (), chart, 'day')
        self.assertEqual(Decimal(result['kwh']), Decimal('10.2'))
        self.assertEqual(result['cost_gbp'], '0.71')
        self.assertEqual(result['chart'][0]['import_kwh'], '10.2')
        self.assertEqual(result['chart'][0]['segments']['off_peak']['kwh'], '10.2')
        self.assertEqual(result['sessions'], [{'start': '2026-12-12T00:00:00+00:00', 'end': '2026-12-12T01:30:00+00:00', 'kwh': '10.2', 'cost_gbp': '0.71'}])
        self.assertIsNone(ev_period(POINTS, [], RATES, {}, start, end))

    def test_net_per_day_subtracts_export_income(self):
        rows = day_of_readings()
        start = instant('2026-12-12T00:00Z')
        rows += [reading('fictional-export', (start + timedelta(minutes=30 * i)).isoformat(), Decimal('1')) for i in range(20, 30)]
        day = usage(POINTS, rows, RATES, {}, 'day', '2026-12-12', now=NOW)
        imported = Decimal(day['energy_gbp'])
        self.assertEqual(day['export_gbp'], '1.50')
        self.assertEqual(day['net_daily'][0]['net_gbp'], str((imported + Decimal('0.50') - Decimal('1.50')).quantize(Decimal('.01'))))
        self.assertEqual(day['net_per_day_gbp'], day['net_gbp'])
        week = usage(POINTS, rows, RATES, {}, 'week', '2026-12-12', now=NOW)
        bar = next(b for b in week['buckets'] if b['key'] == '2026-12-12')
        self.assertEqual(bar['export_gbp'], '1.50')
        self.assertEqual(bar['net_gbp'], day['net_daily'][0]['net_gbp'])
        self.assertEqual(week['net_days'], 1)

    def test_net_waits_for_export_readings_or_ignores_missing_meter(self):
        rows = day_of_readings()
        waiting = usage(POINTS, rows, RATES, {}, 'day', '2026-12-12', now=NOW)
        self.assertIsNone(waiting['net_daily'][0]['net_gbp'])
        self.assertTrue(waiting['net_daily'][0]['awaiting_export'])
        self.assertIsNone(waiting['net_per_day_gbp'])
        no_export = usage(POINTS[:1], rows, RATES, {}, 'day', '2026-12-12', now=NOW)
        self.assertEqual(no_export['export_gbp'], '0.00')
        self.assertEqual(no_export['net_gbp'], no_export['total_gbp'])

    def test_future_date_rejected(self):
        with self.assertRaises(ValueError):
            usage(POINTS, [], RATES, {}, 'day', '2026-12-20', now=NOW)


class HeatingModelTests(unittest.TestCase):
    def test_fit_recovers_degree_day_slope(self):
        samples = [(t, 4 + 2.5 * degree_days(t)) for t in [0, 2, 4, 6, 8, 10, 12, 14, 16, 1, 3, 5, 7, 9]]
        model, reason = fit(samples)
        self.assertIsNone(reason)
        self.assertAlmostEqual(model.slope_kwh_per_hdd, 2.5, places=6)
        self.assertAlmostEqual(model.base_kwh, 4, places=6)
        total, heat = model.predict(5.5)
        self.assertAlmostEqual(heat, 25)
        self.assertAlmostEqual(total, 29)

    def test_fit_refuses_thin_or_flat_data(self):
        self.assertIsNone(fit([(5, 10)] * 5)[0])
        self.assertIn('too similar', fit([(5, 10)] * 20)[1])
        self.assertIn('does not rise', fit([(t, 10 + t) for t in range(0, 14)])[1])


if __name__ == '__main__':
    unittest.main()
