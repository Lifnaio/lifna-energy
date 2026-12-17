import asyncio
import logging
import unittest
from datetime import datetime, timezone

from lifna_energy.plugins.givenergy import GivEnergyPlugin, check_local_url, readings_from_cache, readings_from_states
from lifna_energy.sdk import PluginContext, PluginError, is_valid_metric

NOW = datetime(2026, 12, 17, 16, 0, tzinfo=timezone.utc)


class State(dict):
    def put(self, key, value):
        self[key] = value


def context(config=None):
    return PluginContext(1, "org.lifnaenergy.givenergy", config or {}, {}, State(), logging.getLogger("test"), clock=lambda: NOW)


def as_map(readings):
    return {reading.metric: reading.value for reading in readings}


STATES = [
    {"entity_id": "sensor.givtcp_sa2114g047_pv_power", "state": "1520", "attributes": {"unit_of_measurement": "W"}},
    {"entity_id": "sensor.givtcp_sa2114g047_grid_power", "state": "-640", "attributes": {"unit_of_measurement": "W"}},
    {"entity_id": "sensor.givtcp_sa2114g047_load_power", "state": "2.1", "attributes": {"unit_of_measurement": "kW"}},
    {"entity_id": "sensor.givtcp_sa2114g047_battery_power", "state": "-60", "attributes": {"unit_of_measurement": "W"}},
    {"entity_id": "sensor.givtcp_sa2114g047_soc", "state": "73", "attributes": {"unit_of_measurement": "%"}},
    {"entity_id": "sensor.givtcp_sa2114g047_pv_energy_today_kwh", "state": "4.6", "attributes": {"unit_of_measurement": "kWh"}},
    {"entity_id": "sensor.givtcp_bt2307g123_battery_soc", "state": "73", "attributes": {}},
    {"entity_id": "sensor.givtcp_sa2114g047_grid_voltage", "state": "241", "attributes": {}},
    {"entity_id": "sensor.givtcp_sa2114g047_soc", "state": "unavailable", "attributes": {}},
    {"entity_id": "sensor.kitchen_temperature", "state": "20", "attributes": {}},
]

CACHE = {"Power": {"Power": {"PV_Power": 1520, "Grid_Power": 300, "Load_Power": 900, "Battery_Power": 320, "SOC": 55}},
         "Energy": {"Today": {"Import_Energy_Today_kWh": 3.2, "Export_Energy_Today_kWh": 1.1}},
         "Invertor_Details": {"Invertor_Serial_Number": "SA2114G047"}}


class GivEnergyReadingTests(unittest.TestCase):
    def test_home_assistant_states_map_to_standard_metrics_and_signs(self):
        readings, labels = readings_from_states(STATES, NOW)
        values = as_map(readings)
        self.assertEqual(values["solar_power_w"], 1520)
        self.assertEqual(values["grid_power_w"], 640)  # GivTCP negative = importing; Lifna positive = importing
        self.assertEqual(values["home_power_w"], 2100)  # kW converted to W
        self.assertEqual(values["battery_power_w"], -60)  # charging
        self.assertEqual(values["battery_soc_pct"], 73)
        self.assertEqual(values["x-givenergy-solar_today_kwh"], 4.6)
        self.assertEqual(len(readings), 6)  # unknown, unavailable and other sensors skipped
        self.assertEqual({r.device_id for r in readings}, {"inverter:sa2114g047"})
        self.assertEqual(labels, {"inverter:sa2114g047": "GivEnergy inverter SA2114G047"})
        self.assertTrue(all(is_valid_metric(r.metric) and r.observed_at == NOW for r in readings))

    def test_givtcp_cache_maps_to_metrics_even_when_nested_under_a_serial(self):
        for data in (CACHE, {"SA2114G047": CACHE}):
            values = as_map(readings_from_cache(data, NOW)[0])
            self.assertEqual(values["grid_power_w"], -300)  # exporting
            self.assertEqual(values["battery_power_w"], 320)  # discharging
            self.assertEqual(values["battery_soc_pct"], 55)
            self.assertEqual(values["x-givenergy-export_today_kwh"], 1.1)
        with self.assertRaises(PluginError):
            readings_from_cache({"status": "starting"}, NOW)

    def test_only_home_network_addresses_are_allowed(self):
        for url in ("http://192.168.1.20:6345/", "http://localhost:6345", "http://givtcp.local:6345",
                    "http://a0d7b954-givtcp:6345", "http://supervisor/core", "http://[fd00::5]:6345"):
            self.assertTrue(check_local_url(url).startswith("http"))
        self.assertEqual(check_local_url("http://192.168.1.20:6345/"), "http://192.168.1.20:6345")
        for url in ("http://169.254.169.254/latest", "http://8.8.8.8", "https://example.com", "ftp://192.168.1.2",
                    "http://user:pw@192.168.1.2", "", "http://0.0.0.0"):
            with self.assertRaises(PluginError, msg=url):
                check_local_url(url)


class GivEnergyJobTests(unittest.TestCase):
    def test_home_assistant_source_uses_the_supervisor_token(self):
        calls = []
        plugin = GivEnergyPlugin(fetch=lambda url, token: calls.append((url, token)) or STATES,
                                 environ={"SUPERVISOR_TOKEN": "fictional-token"})
        ctx = context()
        result = asyncio.run(plugin.run_job("live", ctx))
        self.assertEqual(calls, [("http://supervisor/core/api/states", "fictional-token")])
        self.assertEqual(len(result.readings), 6)
        self.assertIn("inverter:sa2114g047", ctx.state["device_labels"])

    def test_home_assistant_source_explains_missing_token_and_sensors(self):
        with self.assertRaisesRegex(PluginError, "add-on"):
            asyncio.run(GivEnergyPlugin(fetch=lambda *a: [], environ={}).run_job("live", context()))
        with self.assertRaisesRegex(PluginError, "No GivTCP sensors"):
            asyncio.run(GivEnergyPlugin(fetch=lambda *a: [], environ={"SUPERVISOR_TOKEN": "t"}).run_job("live", context()))
        self.assertEqual(asyncio.run(GivEnergyPlugin(environ={}).validate(context()))[0][:3], "Run")

    def test_any_givtcp_prefix_is_accepted(self):
        states = [{"entity_id": "sensor.givtcp2_sa2114g047_pv_power", "state": "10", "attributes": {}},
                  {"entity_id": "sensor.givenergy_ce2232g123_soc", "state": "40", "attributes": {}},
                  {"entity_id": "sensor.other_sa2114g047_pv_power", "state": "10", "attributes": {}}]
        readings, labels = readings_from_states(states, NOW)
        self.assertEqual({(r.device_id, r.metric) for r in readings},
                         {("inverter:sa2114g047", "solar_power_w"), ("inverter:ce2232g123", "battery_soc_pct")})

    def test_home_assistant_without_sensors_reads_the_givtcp_add_on_directly(self):
        calls = []
        answers = {
            "http://supervisor/core/api/states": [{"entity_id": "sensor.kitchen_temperature", "state": "20"}],
            "http://supervisor/addons": {"data": {"addons": [
                {"slug": "core_mosquitto", "name": "Mosquitto broker", "state": "started"},
                {"slug": "a6a2857d_givtcp", "name": "GivTCP", "state": "started"}]}},
            "http://supervisor/addons/a6a2857d_givtcp/info": {"data": {"hostname": "a6a2857d-givtcp"}},
            "http://a6a2857d-givtcp:6345/getCache": CACHE,
        }

        def fetch(url, token):
            calls.append(url)
            if url not in answers:
                raise PluginError("not found")
            return answers[url]

        ctx = context()
        result = asyncio.run(GivEnergyPlugin(fetch=fetch, environ={"SUPERVISOR_TOKEN": "t"}).run_job("live", ctx))
        self.assertEqual(as_map(result.readings)["solar_power_w"], 1520)
        self.assertEqual(ctx.state["givtcp_url_found"], "http://a6a2857d-givtcp:6345")
        self.assertNotIn("http://supervisor/addons/core_mosquitto/info", calls)

        # When GivTCP stops answering, the error names where it looked.
        del answers["http://a6a2857d-givtcp:6345/getCache"]
        with self.assertRaisesRegex(PluginError, "did not answer at a6a2857d-givtcp:6345"):
            asyncio.run(GivEnergyPlugin(fetch=fetch, environ={"SUPERVISOR_TOKEN": "t"}).run_job("live", context()))

    def test_givtcp_source_reads_get_cache(self):
        calls = []
        plugin = GivEnergyPlugin(fetch=lambda url, token: calls.append((url, token)) or CACHE, environ={})
        result = asyncio.run(plugin.run_job("live", context({"source": "givtcp", "givtcp_url": "http://192.168.1.20:6345"})))
        self.assertEqual(calls, [("http://192.168.1.20:6345/getCache", None)])
        self.assertEqual(as_map(result.readings)["solar_power_w"], 1520)
        self.assertEqual(asyncio.run(plugin.validate(context({"source": "givtcp", "givtcp_url": "http://1.1.1.1"})))[0],
                         "Only addresses on your home network are allowed.")

    def test_manifest_is_read_only_and_local(self):
        manifest = GivEnergyPlugin.manifest
        self.assertEqual(manifest.capabilities, ("readings",))
        self.assertEqual(manifest.controls, ())
        self.assertEqual(manifest.secret_fields, ())
        self.assertEqual(manifest.execution_location, "local_agent")
