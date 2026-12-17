import unittest
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, ReadingRecord
from app.domain.heating_forecast import degree_days
from app.integrations.octopus_platform.forecast import energy_forecast, plugin_daily
from app.integrations.octopus_platform.store import Store

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
PROPERTY = [{'id': 'p1', 'moved_out_at': None, 'meters': [], 'points': [
    {'mpan': 'fictional-import', 'is_export': False, 'meters': [], 'agreements': [{'tariff_code': 'FLAT', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None}]}]}]


def temperature(day):
    return 2 + (day.toordinal() % 9)  # 2..10 °C, deterministic


def weather(days_back=30, ahead=7):
    days = []
    for offset in range(-days_back, ahead):
        day = NOW.date() + timedelta(days=offset)
        days.append({'date': day.isoformat(), 'mean_c': temperature(day), 'min_c': temperature(day) - 3, 'max_c': temperature(day) + 3,
                     'radiation_kwh_m2': 1.0 + (offset % 3) * 0.5, 'sunshine_hours': [0.5, 2.0, 5.0][offset % 3], 'cloud_cover_pct': 50})
    return {'available': True, 'provider': 'Open-Meteo', 'days': days}


class ForecastTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.store = Store(1, self.sessions)
        self.store.put('properties', PROPERTY)
        self.store.put('config', {'property_id': 'p1', 'solar_kwp': 4})
        self.store.put_many('rate', [('flat', {'tariff': 'FLAT', 'kind': 'standard', 'inc_vat': '25', 'valid_from': '2026-01-01T00:00Z', 'valid_to': None})])

    def add_whole_home_days(self, count=30):
        rows = []
        for back in range(1, count + 1):
            day = NOW.date() - timedelta(days=back)
            per_half_hour = (5 + 3 * degree_days(temperature(day))) / 48
            start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
            for i in range(48):
                at = start + timedelta(minutes=30 * i)
                rows.append((f'r{back}-{i}', {'mpan': 'fictional-import', 'start': at.isoformat(), 'end': (at + timedelta(minutes=30)).isoformat(), 'kwh': f'{per_half_hour:.6f}'}))
        self.store.put_many('reading', rows)

    def test_whole_home_heating_forecast_and_solar_estimate(self):
        self.add_whole_home_days()
        result = energy_forecast(1, weather(), NOW, self.sessions)
        heating = result['heating']
        self.assertTrue(heating['available'], heating)
        self.assertEqual(heating['source'], 'whole_home')
        self.assertAlmostEqual(heating['model']['kwh_per_degree_day'], 3, places=1)
        first = heating['days'][0]
        self.assertAlmostEqual(first['kwh'], 3 * degree_days(first['mean_c']), places=0)
        self.assertAlmostEqual(heating['rate_pence'], 25.0, delta=0.1)
        self.assertEqual(len(heating['days']), 7)
        solar = result['solar']
        self.assertEqual(solar['days'][2]['rating'], 'sunny')
        self.assertEqual(solar['days'][0]['rating'], 'dull')
        self.assertEqual(solar['days'][0]['kwh'], 3.2)  # 4 kWp × 1.0 kWh/m² × 0.8
        self.assertIsNotNone(solar['best_day'])

    def test_heat_pump_meter_preferred_and_modes_not_double_counted(self):
        self.add_whole_home_days()
        with self.sessions() as db:
            for back in range(1, 21):
                day = NOW.date() - timedelta(days=back)
                kwh = 2 + 2 * degree_days(temperature(day))
                end = datetime(day.year, day.month, day.day, 13, tzinfo=timezone.utc)
                db.add(ReadingRecord(household_id=1, plugin_id='vendor', device_id='hp:heating', metric='heat_pump_electric_kwh', observed_at=end, value=kwh - 1, quality='measured'))
                db.add(ReadingRecord(household_id=1, plugin_id='vendor', device_id='hp:domestic_hot_water', metric='heat_pump_electric_kwh', observed_at=end, value=1, quality='measured'))
                db.add(ReadingRecord(household_id=1, plugin_id='vendor', device_id='hp:total', metric='heat_pump_electric_kwh', observed_at=end, value=kwh, quality='measured'))
            db.commit()
        daily, _ = plugin_daily(1, 'heat_pump_electric_kwh', NOW - timedelta(days=60), self.sessions)
        day = (NOW.date() - timedelta(days=1)).isoformat()
        self.assertAlmostEqual(daily[day], 2 + 2 * degree_days(temperature(NOW.date() - timedelta(days=1))))
        heating = energy_forecast(1, weather(), NOW, self.sessions)['heating']
        self.assertEqual(heating['source'], 'heat_pump_meter')
        self.assertAlmostEqual(heating['model']['kwh_per_degree_day'], 2, places=3)
        self.assertEqual(heating['rate_pence'], 25.0)

    def test_not_enough_history_and_weather_down(self):
        result = energy_forecast(1, weather(), NOW, self.sessions)
        self.assertFalse(result['heating']['available'])
        self.assertFalse(energy_forecast(1, {'available': False, 'message': 'down'}, NOW, self.sessions)['available'])


if __name__ == '__main__':
    unittest.main()
