import unittest
from datetime import datetime, timedelta, timezone
from app.domain.automation import AutomationMode, Command, is_expired, validate_command


class AutomationTests(unittest.TestCase):
    def test_observe_never_writes(self):
        command = Command("battery", "target", 80, "demo-1")
        self.assertEqual(validate_command(command, mode=AutomationMode.OBSERVE, telemetry_fresh=True, supported=True, enabled=True), "observed")

    def test_auto_requires_fresh_enabled_supported_telemetry(self):
        command = Command("battery", "target", 80, "demo-1")
        self.assertEqual(validate_command(command, mode=AutomationMode.AUTO, telemetry_fresh=False, supported=True, enabled=True), "blocked")
        self.assertEqual(validate_command(command, mode=AutomationMode.AUTO, telemetry_fresh=True, supported=True, enabled=True), "planned")

    def test_expired_override(self):
        self.assertTrue(is_expired(datetime.now(timezone.utc) - timedelta(minutes=1)))
