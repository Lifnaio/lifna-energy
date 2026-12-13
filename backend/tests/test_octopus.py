import base64
import io
import json
import unittest
from unittest.mock import patch

from app.integrations.octopus import OctopusIntegration


class _Response(io.StringIO):
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class OctopusIntegrationTests(unittest.TestCase):
    def test_unconfigured_status_is_safe(self):
        result = OctopusIntegration(None, None).status()
        self.assertFalse(result["connected"])
        self.assertEqual(result["state"], "not_configured")

    @patch("app.integrations.octopus.urlopen")
    def test_status_uses_basic_auth_and_hides_identifiers(self, urlopen):
        urlopen.return_value = _Response(json.dumps({
            "electricity_meter_points": [{"mpan": "123456789", "meters": [{"serial_number": "ABC123"}]}],
            "properties": [{"address": "Private address"}],
        }))
        result = OctopusIntegration("A-123", "private-key").status()
        request = urlopen.call_args.args[0]
        self.assertTrue(result["connected"])
        self.assertEqual(result["electricity_meter_count"], 1)
        self.assertEqual(request.get_header("Authorization"), "Basic " + base64.b64encode(b"private-key:").decode())
        serialised = json.dumps(result)
        for private_value in ("A-123", "private-key", "123456789", "ABC123", "Private address"):
            self.assertNotIn(private_value, serialised)

    @patch("app.integrations.octopus.urlopen")
    def test_recent_consumption_returns_only_aggregate(self, urlopen):
        urlopen.side_effect = [
            _Response(json.dumps({"electricity_meter_points": [{"mpan": "123", "meters": [{"serial_number": "ABC"}]}]})),
            _Response(json.dumps({"results": [{"consumption": 1.25}, {"consumption": 0.75}]})),
        ]
        result = OctopusIntegration("A-123", "private-key").recent_consumption(99)
        self.assertTrue(result["connected"])
        self.assertEqual(result["period_days"], 7)
        self.assertEqual(result["interval_count"], 2)
        self.assertEqual(result["total_kwh"], 2.0)
        self.assertNotIn("123", json.dumps(result))
        self.assertNotIn("ABC", json.dumps(result))

    @patch("app.integrations.octopus.urlopen")
    def test_today_costs_uses_matching_tariff_intervals(self, urlopen):
        urlopen.side_effect = [
            _Response(json.dumps({"electricity_meter_points": [{"mpan": "123", "meters": [{"serial_number": "ABC"}], "agreements": [{"tariff_code": "E-1R-AGILE-FLEX-22-11-25-C"}]}]})),
            _Response(json.dumps({"results": [{"consumption": 1.0, "interval_start": "2026-10-15T00:00:00Z"}]})),
            _Response(json.dumps({"results": [{"valid_from": "2026-10-15T00:00:00Z", "valid_to": "2026-10-16T00:00:00Z", "value_inc_vat": 20.0}]})),
            _Response(json.dumps({"results": [{"value_inc_vat": 50.0}]})),
        ]
        with patch("app.integrations.octopus.datetime") as clock:
            clock.now.return_value = __import__("datetime").datetime(2026, 10, 15, 12, tzinfo=__import__("datetime").timezone.utc)
            clock.fromisoformat.side_effect = __import__("datetime").datetime.fromisoformat
            result = OctopusIntegration("A-123", "private-key").today_costs()
        self.assertTrue(result["connected"])
        self.assertEqual(result["imported_gbp"], 0.2)
        self.assertEqual(result["standing_gbp"], 0.5)
        self.assertEqual(result["net_gbp"], 0.7)

    @patch("app.integrations.octopus.urlopen")
    def test_tariff_summary_does_not_need_meter_readings(self, urlopen):
        urlopen.side_effect = [
            _Response(json.dumps({"electricity_meter_points": [{"agreements": [{"tariff_code": "E-1R-AGILE-FLEX-22-11-25-C"}]}]})),
            _Response(json.dumps({"results": [{"value_inc_vat": 21.5}]})),
            _Response(json.dumps({"results": [{"value_inc_vat": 48.75}]})),
        ]
        result = OctopusIntegration("A-123", "private-key").tariff_summary()
        self.assertTrue(result["connected"])
        self.assertEqual(result["unit_rate_pence"], 21.5)
        self.assertEqual(result["standing_charge_pence"], 48.75)

    @patch("app.integrations.octopus.urlopen")
    def test_tariff_summary_reports_identified_tariff_without_rates(self, urlopen):
        urlopen.side_effect = [
            _Response(json.dumps({"electricity_meter_points": [{"agreements": [{"tariff_code": "E-1R-AGILE-FLEX-22-11-25-C"}]}]})),
            _Response(json.dumps({"results": []})),
        ]
        result = OctopusIntegration("A-123", "private-key").tariff_summary()
        self.assertTrue(result["connected"])
        self.assertEqual(result["state"], "rates_unavailable")
        self.assertEqual(result["tariff_code"], "E-1R-AGILE-FLEX-22-11-25-C")

    def test_date_only_agreement_is_accepted_as_active(self):
        account = {"electricity_meter_points": [{"agreements": [{"tariff_code": "E-1R-AGILE-FLEX-22-11-25-C", "valid_from": "2026-01-01"}]}]}
        tariff = OctopusIntegration("A-123", "private-key")._active_tariff(account, __import__("datetime").datetime(2026, 10, 15, tzinfo=__import__("datetime").timezone.utc))
        self.assertEqual(tariff, "E-1R-AGILE-FLEX-22-11-25-C")

    def test_meter_points_nested_under_property_are_discovered(self):
        account = {"properties": [{"electricity_meter_points": [{"mpan": "123", "meters": [{"serial_number": "ABC"}]}]}]}
        self.assertEqual(OctopusIntegration("A-123", "private-key")._electricity_meters(account), [("123", "ABC")])
