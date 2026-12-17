import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.integrations import met_office
from app.integrations.met_office import MetOffice, MetOfficeError


def hour(offset):
    return (datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(hours=offset)).strftime("%Y-%m-%dT%H:%MZ")


HOURLY = {"features": [{"properties": {"timeSeries": [
    {"time": hour(-1), "screenTemperature": 3.0},
    {"time": hour(0), "screenTemperature": 4.5, "screenRelativeHumidity": 88, "windSpeed10m": 5.0, "probOfPrecipitation": 20},
    {"time": hour(1), "screenTemperature": 5.0}]}}]}
DAILY = {"features": [{"properties": {"timeSeries": [
    {"time": "2026-12-17T00:00Z", "dayMaxScreenTemperature": 8.0, "nightMinScreenTemperature": 2.0},
    {"time": "2026-12-18T00:00Z", "dayMaxScreenTemperature": 9.5, "nightMinScreenTemperature": 1.5}]}}]}


class MetOfficeTests(unittest.TestCase):
    def setUp(self):
        met_office._CACHE.clear()
        self.calls = []

    def fetch(self, kind, latitude, longitude, key):
        self.calls.append((kind, key))
        return HOURLY if kind == "hourly" else DAILY

    def test_current_and_daily_from_the_site_specific_forecast(self):
        client = MetOffice(51.5, -0.1, "k" * 30, fetch=self.fetch)
        current = client.current()
        self.assertEqual(current["provider"], "Met Office")
        self.assertEqual(current["temperature_c"], 4.5)
        self.assertEqual(current["hourly"]["wind_speed_10m"][0], 18.0)  # m/s to km/h
        self.assertEqual((current["tomorrow_low_c"], current["tomorrow_high_c"]), (1.5, 9.5))
        daily = client.daily_forecast()
        self.assertEqual(daily["days"][0], {"date": "2026-12-17", "mean_c": 5.0, "min_c": 2.0, "max_c": 8.0,
                                            "radiation_kwh_m2": None, "sunshine_hours": None, "cloud_cover_pct": None})
        client.current()
        self.assertEqual(len(self.calls), 2)  # Cached: one hourly and one daily call.

    def test_errors_are_explained(self):
        with self.assertRaisesRegex(MetOfficeError, "location"):
            MetOffice(None, None, "k" * 30, fetch=self.fetch).current()
        with self.assertRaisesRegex(MetOfficeError, "without a forecast"):
            MetOffice(51.5, -0.1, "k" * 30, fetch=lambda *a: {"features": []}).current()


class SavedKeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        settings = mock.Mock(credentials_key=None, credentials_key_path=Path(self.tmp.name) / "key")
        mock.patch.object(met_office, "SessionLocal", sessionmaker(engine, expire_on_commit=False)).start()
        mock.patch.object(met_office, "get_settings", return_value=settings).start()
        mock.patch("app.local_secrets.get_settings", return_value=settings).start()
        met_office._CACHE.clear()

    def tearDown(self):
        mock.patch.stopall()
        self.tmp.cleanup()

    def test_key_is_checked_saved_encrypted_and_removed(self):
        self.assertFalse(met_office.status(1)["configured"])
        bad = MetOffice(51.5, -0.1, "bad-key" * 5, fetch=lambda *a: (_ for _ in ()).throw(MetOfficeError("not accepted")))
        with self.assertRaises(MetOfficeError):
            met_office.save_key(1, "bad-key" * 5, bad)
        self.assertFalse(met_office.status(1)["configured"])
        key = "fictional-datahub-key-0123456789"
        met_office.save_key(1, key, MetOffice(51.5, -0.1, key, fetch=lambda kind, *a: HOURLY if kind == "hourly" else DAILY))
        self.assertTrue(met_office.status(1)["configured"])
        self.assertEqual(met_office.saved_key(1), key)
        self.assertNotIn(key, str(met_office._record(1)))
        met_office.remove_key(1)
        self.assertIsNone(met_office.saved_key(1))


class FallbackTests(unittest.TestCase):
    def test_open_meteo_first_then_met_office(self):
        from app.main import WeatherWithFallback

        primary = mock.Mock(latitude=51.5, longitude=-0.1)
        primary.name = "Open-Meteo"
        primary.current.return_value = {"connected": True, "provider": "Open-Meteo"}
        weather = WeatherWithFallback(primary, 1)
        with mock.patch.object(met_office, "saved_key", return_value="k" * 30), \
                mock.patch.object(met_office, "_fetch", lambda kind, *a: HOURLY if kind == "hourly" else DAILY):
            met_office._CACHE.clear()
            self.assertEqual(weather.current()["provider"], "Open-Meteo")
            primary.current.return_value = {"connected": False, "message": "HTTP 429"}
            self.assertEqual(weather.current()["provider"], "Met Office")
            primary.daily_forecast.return_value = {"available": True, "stale": True,
                                                   "days": [{"date": "2026-12-10"}, {"date": "2026-12-17"}]}
            daily = weather.daily_forecast()
            self.assertEqual([d["date"] for d in daily["days"]], ["2026-12-10", "2026-12-17", "2026-12-18"])
            self.assertEqual(daily["fallback_from"], "Open-Meteo")
        with mock.patch.object(met_office, "saved_key", return_value=None):
            self.assertEqual(weather.current(), {"connected": False, "message": "HTTP 429"})
