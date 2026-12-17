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


class DailyForecastFailureTests(unittest.TestCase):
    def setUp(self):
        from app.integrations import weather
        weather._DAILY_CACHE.clear(); weather._LAST_GOOD.clear(); weather._BACKOFF.clear(); weather._CURRENT.clear()
        from unittest import mock
        self.no_db = mock.patch.object(weather, "_saved", return_value=None); self.no_db.start(); self.addCleanup(self.no_db.stop)
        mock.patch.object(weather, "_save").start(); self.addCleanup(mock.patch.stopall)

    def test_rate_limit_is_retried_then_explained(self):
        import io
        from unittest import mock
        from urllib.error import HTTPError
        def error(*args, **kwargs):
            raise HTTPError("https://api.open-meteo.com/v1/forecast", 429, "Too Many Requests", {}, io.BytesIO(b'{"reason":"Too many requests"}'))
        with mock.patch("app.integrations.weather.urlopen", side_effect=error) as opened, mock.patch("app.integrations.weather.time.sleep"):
            result = WeatherIntegration(51.5, -0.1, "Europe/London").daily_forecast()
        self.assertEqual(opened.call_count, 2)
        self.assertFalse(result["available"])
        self.assertIn("HTTP 429: Too many requests", result["message"])
        self.assertNotIn("51.5", result["message"])
        self.assertIn("lifnaEnergy", opened.call_args.args[0].get_header("User-agent"))

    def test_last_good_forecast_is_served_when_open_meteo_fails(self):
        import io, json
        from unittest import mock
        from app.integrations import weather
        body = json.dumps({"daily": {"time": ["2026-12-17"], "temperature_2m_mean": [5.0]}}).encode()
        response = mock.MagicMock(); response.__enter__.return_value = io.BytesIO(body)
        with mock.patch("app.integrations.weather.urlopen", return_value=response):
            first = WeatherIntegration(51.5, -0.1, "Europe/London").daily_forecast()
        self.assertTrue(first["available"])
        weather._DAILY_CACHE.clear()
        # A forecast younger than DAILY_FOR is reused without a request; age it past that.
        for place, (at, result) in list(weather._LAST_GOOD.items()):
            weather._LAST_GOOD[place] = (at - weather.DAILY_FOR - 60, result)
        with mock.patch("app.integrations.weather.urlopen", side_effect=OSError("timed out")), mock.patch("app.integrations.weather.time.sleep"):
            again = WeatherIntegration(51.5, -0.1, "Europe/London").daily_forecast()
        self.assertTrue(again["available"])
        self.assertTrue(again["stale"])
        self.assertEqual(again["days"], first["days"])

    def test_after_a_rate_limit_nothing_is_requested_for_a_while(self):
        import io
        from unittest import mock
        from urllib.error import HTTPError
        def error(*args, **kwargs):
            raise HTTPError("https://api.open-meteo.com/v1/forecast", 429, "Too Many Requests", {}, io.BytesIO(b'{"reason":"Daily API request limit exceeded"}'))
        with mock.patch("app.integrations.weather.urlopen", side_effect=error) as opened, mock.patch("app.integrations.weather.time.sleep"):
            WeatherIntegration(51.5, -0.1, "Europe/London").daily_forecast()
            WeatherIntegration(51.5, -0.1, "Europe/London").current()
            calls = opened.call_count
            later = WeatherIntegration(51.5, -0.1, "Europe/London").daily_forecast()
            WeatherIntegration(51.5, -0.1, "Europe/London").current()
        self.assertEqual(opened.call_count, calls)
        self.assertIn("daily limit", later["message"])

    def test_current_weather_is_shared_for_twenty_minutes(self):
        import io, json
        from unittest import mock
        body = json.dumps({"current": {"temperature_2m": 6.1}, "daily": {}, "hourly": {}}).encode()
        def response(*args, **kwargs):
            handle = mock.MagicMock(); handle.__enter__.return_value = io.BytesIO(body); return handle
        with mock.patch("app.integrations.weather.urlopen", side_effect=response) as opened:
            for _ in range(5):
                self.assertEqual(WeatherIntegration(51.5, -0.1, "Europe/London").current()["temperature_c"], 6.1)
        self.assertEqual(opened.call_count, 1)
