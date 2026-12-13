import unittest
from unittest.mock import patch, Mock
from app.main import get_dashboard
from app.integrations.octopus import OctopusIntegration


class LiveDashboardTests(unittest.TestCase):
    @patch('app.main.octopus_service.overview')
    @patch('app.main.require_account')
    def test_provider_failure_never_returns_demo_values(self, account, provider):
        account.return_value = Mock(id=1)
        provider.return_value = {'status': {'last_success': None}, 'costs': {'available': False, 'import_gbp': '0', 'export_gbp': '0', 'standing_gbp': '0', 'net_gbp': '0', 'received_intervals': 0}}
        result = get_dashboard('test-session')
        self.assertEqual(result['mode'], 'live')
        self.assertFalse(result['costs']['available'])
        self.assertIn('octopus', result['home'])
        self.assertEqual(result['heating'], {})

    def test_export_meter_cannot_supply_import_consumption(self):
        account = {'properties': [{'electricity_meter_points': [
            {'is_export': True, 'mpan': 'fictional-export', 'meters': [{'serial_number': 'export'}]},
            {'mpan': 'fictional-import', 'meters': [{'serial_number': 'import'}]},
        ]}]}
        self.assertEqual(OctopusIntegration._electricity_meters(account), [('fictional-import', 'import')])
