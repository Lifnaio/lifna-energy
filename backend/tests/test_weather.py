import unittest
from app.integrations.weather import WeatherIntegration


class WeatherIntegrationTests(unittest.TestCase):
    def test_missing_coordinates_never_selects_a_default_location(self):
        result = WeatherIntegration(None, None, "Europe/London").current()
        self.assertEqual(result["state"], "not_configured")
        self.assertFalse(result["connected"])

    def test_invalid_coordinates_are_rejected_before_network_access(self):
        result = WeatherIntegration(100, 0, "Europe/London").current()
        self.assertEqual(result["state"], "invalid_configuration")
