import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from app.extensions.contracts import EXTENSION_API_VERSION, ExtensionManifest
from app.extensions.registry import ExtensionRegistry
from app.integrations.home_assistant import HomeAssistantIntegration
from app.extensions.contracts import Forecast
from app.extensions.weather_selection import select_forecasts
from datetime import datetime, timedelta, timezone


def manifest(**overrides):
    value = {
        "id": "local.example.meter", "name": "Example", "api_version": EXTENSION_API_VERSION,
        "version": "1.0.0", "capabilities": ["readings"],
    }
    value.update(overrides)
    return value


class ExtensionContractTests(unittest.TestCase):
    def test_manifest_rejects_unknown_api_or_capability(self):
        with self.assertRaises(ValueError):
            ExtensionManifest.from_mapping(manifest(api_version="v0"))
        with self.assertRaises(ValueError):
            ExtensionManifest.from_mapping(manifest(capabilities=["telepathy"]))

    def test_registry_discovers_manifest_without_executing_code(self):
        with tempfile.TemporaryDirectory() as directory:
            extension = Path(directory) / "example"
            extension.mkdir()
            (extension / "manifest.json").write_text(json.dumps(manifest()))
            registry = ExtensionRegistry(Path(directory))
            discovered = registry.manifests()
        self.assertEqual(discovered[0].id, "local.example.meter")
        self.assertFalse(discovered[0].trusted)

    def test_home_assistant_is_a_bundled_read_only_adapter(self):
        adapter = HomeAssistantIntegration()
        self.assertEqual(adapter.manifest.capabilities, ("readings",))
        self.assertEqual(asyncio.run(adapter.control(None)), "blocked")

    def test_preferred_forecast_is_selected_without_blending(self):
        now = datetime.now(timezone.utc)
        forecasts = [
            Forecast("temperature_c", now, now + timedelta(hours=1), 11.0, "fallback"),
            Forecast("temperature_c", now, now + timedelta(hours=1), 10.0, "preferred"),
        ]
        chosen = select_forecasts(forecasts, "preferred", now)
        self.assertEqual(chosen[0].forecast.value, 10.0)
        self.assertEqual(chosen[0].provenance, ("preferred",))
