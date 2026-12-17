"""Fictional readings: today's cost fills the smart meter lag from the Home Mini, then GivEnergy."""
import unittest
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock

from app.advice import cost
from app.integrations.octopus_platform.policy import instant
from app.integrations.octopus_platform.telemetry import sync_half_hours
from app.integrations.octopus_platform.today import today
from app.integrations.octopus_platform.transport import ProviderError

IOG = 'E-1R-IOG-SMB-VAR-24-10-29-G'
NOW = instant('2026-12-17T03:00Z')
MIDNIGHT = instant('2026-12-17T00:00Z')


class FakeStore:
    def __init__(self, values=None, rows=None):
        self.values, self.data = dict(values or {}), dict(rows or {})
    def get(self, kind, default=None):
        return self.values.get(kind, default)
    def put(self, kind, value, key=None):
        self.values[kind] = value
    def rows(self, kind):
        return list(self.data.get(kind, []))


def reading(mpan, slot, kwh):
    start = MIDNIGHT + timedelta(minutes=30 * slot)
    return {'mpan': mpan, 'start': start.isoformat(), 'end': (start + timedelta(minutes=30)).isoformat(), 'kwh': str(kwh)}


def household(mini=None, export_meter=True):
    points = [{'mpan': 'in', 'is_export': False, 'meters': [], 'agreements': [{'tariff_code': IOG, 'valid_from': '2026-01-01T00:00Z', 'valid_to': None}]}]
    if export_meter:
        points.append({'mpan': 'out', 'is_export': True, 'meters': [], 'agreements': [{'tariff_code': 'E-1R-OUTGOING-FIX-12M-19-05-13-G', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None}]})
    rates = [{'tariff': IOG, 'kind': 'night', 'inc_vat': '7', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None},
             {'tariff': IOG, 'kind': 'day', 'inc_vat': '30', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None},
             {'tariff': IOG, 'kind': 'standing', 'inc_vat': '50', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None},
             {'tariff': 'E-1R-OUTGOING-FIX-12M-19-05-13-G', 'kind': 'standard', 'inc_vat': '15', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None}]
    values = {'config': {'property_id': 'home'}, 'properties': [{'id': 'home', 'points': points}]}
    if mini is not None:
        values['telemetry_half_hours'] = mini
    return FakeStore(values, {'reading': [reading('in', 0, 1), reading('in', 1, 1)], 'rate': rates})


class TodayTests(unittest.TestCase):
    def test_meter_then_home_mini_then_givenergy_priced_per_half_hour(self):
        mini = {'from': MIDNIGHT.isoformat(), 'slots': {(MIDNIGHT + timedelta(minutes=60)).isoformat(): '2', (MIDNIGHT + timedelta(minutes=90)).isoformat(): '2'}}
        grid = {MIDNIGHT + timedelta(minutes=30 * i): {'import_kwh': 0.5, 'export_kwh': 0.2} for i in range(6)}
        result = today(household(mini), NOW, grid)
        self.assertEqual(result['import_kwh'], '7.000')  # 1+1 meter, 2+2 Home Mini, 0.5+0.5 GivEnergy
        self.assertEqual(result['import_gbp'], '0.49')    # all off-peak at 7p
        self.assertEqual(result['standing_gbp'], '0.50')
        self.assertEqual(result['export_kwh'], '1.200')
        self.assertEqual(result['export_gbp'], '0.18')
        self.assertEqual(result['net_gbp'], '0.81')
        self.assertEqual(result['source'], 'home_mini')
        self.assertEqual(result['live_kwh'], {'home_mini': '4.000', 'givenergy': '1.000'})
        self.assertTrue(result['complete'])

    def test_meter_only_and_stale_mini_ignored(self):
        stale = {'from': (MIDNIGHT - timedelta(days=1)).isoformat(), 'slots': {MIDNIGHT.isoformat(): '9'}}
        result = today(household(stale, export_meter=False), NOW)
        self.assertEqual(result['source'], 'meter')
        self.assertEqual(result['import_kwh'], '2.000')
        self.assertEqual(result['export_gbp'], '0.00')
        self.assertFalse(result['complete'])

    def test_tile_uses_live_figures_only_when_meter_lags(self):
        live = today(household(), NOW, {MIDNIGHT + timedelta(minutes=90): {'import_kwh': 3.0, 'export_kwh': 0.0}})
        self.assertEqual(cost({'costs': {'available': True, 'import_kwh': '2'}}, live)['import_kwh'], 5.0)
        self.assertEqual(cost({'costs': {'available': True, 'import_kwh': '2'}}, live)['source'], 'givenergy')
        meter = today(household(), NOW)
        self.assertEqual(cost({'costs': {'available': True, 'import_kwh': '2'}}, meter)['source'], 'meter')


class HalfHourTelemetryTests(unittest.TestCase):
    def test_stores_throttles_and_survives_errors(self):
        store = FakeStore()
        gql = Mock()
        gql.query.return_value = ({'smartMeterTelemetry': [{'readAt': '2026-12-17T00:00:00+00:00', 'consumptionDelta': '1250'}, {'readAt': '2026-12-17T00:30:00+00:00', 'consumptionDelta': None}]}, [])
        sync_half_hours(store, gql, 'device', 'home', NOW)
        self.assertEqual(store.values['telemetry_half_hours']['slots'], {'2026-12-17T00:00:00+00:00': '1.25'})
        sync_half_hours(store, gql, 'device', 'home', NOW + timedelta(minutes=5))
        self.assertEqual(gql.query.call_count, 1)
        gql.query.side_effect = ProviderError('unavailable')
        sync_half_hours(store, gql, 'device', 'home', NOW + timedelta(minutes=20))
        self.assertEqual(store.values['telemetry_half_hours']['slots'], {'2026-12-17T00:00:00+00:00': '1.25'})
        gql.query.side_effect = ProviderError('rate_limited')
        with self.assertRaises(ProviderError):
            sync_half_hours(store, gql, 'device', 'home', NOW + timedelta(minutes=40))
