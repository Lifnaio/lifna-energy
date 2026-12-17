import unittest
from unittest.mock import Mock

from app.integrations.octopus_platform.service import autofill
from app.integrations.octopus_platform.tariff_history import tariff_history

POINT = {'mpan': 'fictional-import', 'is_export': False, 'agreements': [
    {'tariff_code': 'E-1R-VAR-22-11-01-A', 'valid_from': '2025-01-01T00:00:00Z', 'valid_to': '2026-03-01T00:00:00Z'},
    {'tariff_code': 'E-1R-INTELLI-VAR-24-10-01-A', 'valid_from': '2026-03-01T00:00:00Z', 'valid_to': None}]}


def rate(tariff, kind, value, start, end, payment='DIRECT_DEBIT'):
    return {'tariff': tariff, 'kind': kind, 'inc_vat': value, 'valid_from': start, 'valid_to': end, 'payment_method': payment}


class TariffHistoryTests(unittest.TestCase):
    def test_agreements_with_dated_price_changes_and_merged_repeats(self):
        rates = [rate('E-1R-VAR-22-11-01-A', 'standard', '24.5', '2025-01-01T00:00:00Z', '2025-04-01T00:00:00Z'),
                 rate('E-1R-VAR-22-11-01-A', 'standard', '24.50', '2025-04-01T00:00:00Z', '2025-07-01T00:00:00Z'),
                 rate('E-1R-VAR-22-11-01-A', 'standard', '22.1', '2025-07-01T00:00:00Z', None),
                 rate('E-1R-VAR-22-11-01-A', 'standard', '30', '2025-01-01T00:00:00Z', None, 'NON_DIRECT_DEBIT'),
                 rate('E-1R-VAR-22-11-01-A', 'standing', '53.2', '2025-01-01T00:00:00Z', None)]
        result = tariff_history([POINT], rates, {'payment_method': 'DIRECT_DEBIT'})
        first, second = result['meters'][0]['agreements']
        self.assertEqual([c['pence'] for c in first['prices']['standard']['changes']], ['24.5', '22.1'])
        self.assertEqual(first['prices']['standard']['changes'][0]['to'], '2025-07-01T00:00:00Z')
        self.assertEqual(first['prices']['standing']['changes'][0]['pence'], '53.2')
        self.assertFalse(second['prices_stored'])
        self.assertFalse(result['payment_method_needed'])

    def test_half_hourly_prices_are_summarised_by_month(self):
        rows = [rate('E-1R-INTELLI-VAR-24-10-01-A', 'standard', str(5 + i % 30), f'2026-04-{1 + i // 48:02d}T{(i % 48) // 2:02d}:{30 * (i % 2):02d}:00Z', None, None) for i in range(96)]
        prices = tariff_history([POINT], rows, {})['meters'][0]['agreements'][1]['prices']['standard']
        self.assertTrue(prices['variable'])
        self.assertEqual(prices['monthly'][0]['month'], '2026-04')
        self.assertEqual(prices['monthly'][0]['prices'], 96)


class AutofillTests(unittest.TestCase):
    def setUp(self):
        self.values = {'properties': [{'id': 'p1', 'moved_out_at': None, 'points': [POINT]}],
                       'devices': [{'id': 'car', 'name': 'Car', 'type': 'ELECTRIC_VEHICLES'}, {'id': 'hp', 'type': 'HEAT_PUMPS'}]}
        self.store = Mock()
        self.store.get.side_effect = lambda key, default=None: self.values.get(key, default)
        self.store.put.side_effect = lambda key, value: self.values.__setitem__(key, value)

    def test_fills_everything_needed_from_the_account(self):
        config = autofill(self.store, {'payment_method': 'unknown', 'billing_policy': 'unknown'})
        self.assertEqual(config['property_id'], 'p1')
        self.assertEqual(config['payment_method'], 'DIRECT_DEBIT')
        self.assertEqual(config['billing_policy'], 'intelligent-unallocated')
        self.assertEqual(config['device_id'], 'car')

    def test_never_overrides_a_later_choice(self):
        config = autofill(self.store, {'payment_method': 'unknown'})
        config = autofill(self.store, {**config, 'payment_method': 'unknown', 'device_id': None})
        self.assertEqual(config['payment_method'], 'unknown')
        self.assertIsNone(config['device_id'])
        self.assertEqual(autofill(self.store, {'payment_method': 'NON_DIRECT_DEBIT'})['payment_method'], 'NON_DIRECT_DEBIT')


if __name__ == '__main__':
    unittest.main()


class StatusAutofillTests(unittest.TestCase):
    setUp = AutofillTests.setUp
    def test_status_fills_settings_for_already_connected_households(self):
        from unittest.mock import patch
        from app.integrations.octopus_platform import service
        self.values['properties'][0].update(label='Fictional home'); POINT.setdefault('meters', [])
        self.values['config'] = {'payment_method': 'unknown', 'billing_policy': 'unknown'}
        self.store.jobs.return_value = []
        with patch.object(service, 'Store', lambda _: self.store), patch.object(service, 'credentials', return_value={'account_number': 'x'}):
            result = service.status(1)
        self.assertEqual(result['config']['payment_method'], 'DIRECT_DEBIT')
        self.assertEqual(result['config']['device_id'], 'car')
