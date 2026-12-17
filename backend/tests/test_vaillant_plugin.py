import asyncio
import logging
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from lifna_energy.plugins.vaillant import QUOTA_BACKOFF_SECONDS, VaillantPlugin
from lifna_energy.sdk import PluginContext, PluginError, RateLimited, is_valid_metric
from app.plugins.loader import PluginRegistry

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


class MemoryState:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def put(self, key, value):
        self.values[key] = value


def context(secrets=None, config=None, state=None, household=1):
    return PluginContext(household_id=household, plugin_id="org.lifnaenergy.vaillant", config=config or {},
                         secrets={"username": "owner@example.com", "password": "pw"} if secrets is None else secrets,
                         state=state or MemoryState(), logger=logging.getLogger("test"), clock=lambda: NOW)


def bucket(hours_ago, wh):
    end = NOW - timedelta(hours=hours_ago)
    return SimpleNamespace(start_date=end - timedelta(hours=1), end_date=end, value=wh)


def fictional_system():
    heat_pump = SimpleNamespace(device_uuid="hp-1", type="HEAT_PUMP", name_display="aroTHERM plus", current_power=850,
                                timezone=timezone.utc, data=[object()])
    controller = SimpleNamespace(device_uuid="ctrl-1", type="CONTROL", name_display="sensoCOMFORT", current_power=None,
                                 timezone=timezone.utc, data=[])
    zone = SimpleNamespace(index=0, general=SimpleNamespace(name="Living room"), current_room_temperature=20.5,
                           desired_room_temperature_setpoint=21.0)
    dhw = SimpleNamespace(index=255, current_dhw_temperature=47.0, tapping_setpoint=50.0)
    return SimpleNamespace(id="sys-1", home=SimpleNamespace(home_name="Fictional home"), outdoor_temperature=4.5,
                           system_flow_temperature=38.0, water_pressure=1.6, zones=[zone], domestic_hot_water=[dhw],
                           devices=[heat_pump, controller])


class FakeApi:
    def __init__(self, *args, fail=None):
        self.args, self.fail, self.logins, self.closed = args, fail, 0, False
        self.oauth_session_expires = NOW + timedelta(hours=1)
        self.ranges = []
        self.aiohttp_session = SimpleNamespace(closed=False, close=self._close)

    async def _close(self):
        self.closed = True

    async def login(self):
        self.logins += 1
        if self.fail:
            raise self.fail

    async def get_systems(self, **kwargs):
        yield fictional_system()

    async def get_data_by_device(self, device, resolution, start, end):
        self.ranges.append((start, end))
        # Real bucket responses carry energy_type and leave value_type empty.
        yield SimpleNamespace(operation_mode="HEATING", value_type=None, energy_type="CONSUMED_ELECTRICAL_ENERGY",
                              data=[bucket(2, 1200), bucket(1, 900), bucket(0, None)])
        yield SimpleNamespace(operation_mode="DOMESTIC_HOT_WATER", value_type="HEAT_GENERATED", data=[bucket(1, 3000)])
        yield SimpleNamespace(operation_mode="HEATING", value_type="CONSUMED_PRIMARY_ENERGY", data=[bucket(1, 5)])


class VaillantPluginTests(unittest.TestCase):
    def setUp(self):
        self.apis = []

        def factory(*args):
            api = FakeApi(*args)
            self.apis.append(api)
            return api
        self.plugin = VaillantPlugin(api_factory=factory)

    def test_live_job_maps_system_zone_hot_water_and_power(self):
        ctx = context(config={"brand": "vaillant", "country": "unitedkingdom"})
        result = asyncio.run(self.plugin.run_job("live", ctx))
        values = {(r.device_id, r.metric): r.value for r in result.readings}
        self.assertEqual(values[("sys-1", "outdoor_temp_c")], 4.5)
        self.assertEqual(values[("sys-1", "flow_temp_c")], 38.0)
        self.assertEqual(values[("sys-1:zone:0", "room_temp_c")], 20.5)
        self.assertEqual(values[("sys-1:zone:0", "room_setpoint_c")], 21.0)
        self.assertEqual(values[("sys-1:dhw:255", "dhw_temp_c")], 47.0)
        self.assertEqual(values[("hp-1", "heat_pump_electric_power_w")], 850.0)
        self.assertNotIn(("ctrl-1", "heat_pump_electric_power_w"), values)
        self.assertTrue(all(is_valid_metric(r.metric) and r.observed_at.tzinfo for r in result.readings))
        names = {d["id"]: d["name"] for d in ctx.state.get("devices")}
        self.assertEqual(names["sys-1:zone:0"], "Living room")
        self.assertEqual(ctx.state.get("device_labels")["hp-1"], "aroTHERM plus")
        self.assertEqual(self.apis[0].args, ("owner@example.com", "pw", "vaillant", "unitedkingdom"))

    def test_energy_job_converts_wh_to_kwh_and_keeps_modes_apart(self):
        ctx = context()
        result = asyncio.run(self.plugin.run_job("energy", ctx))
        values = {(r.device_id, r.metric, r.observed_at): r.value for r in result.readings}
        self.assertEqual(values[("hp-1:heating", "heat_pump_electric_kwh", NOW - timedelta(hours=1))], 0.9)
        self.assertEqual(values[("hp-1:domestic_hot_water", "heat_pump_heat_kwh", NOW - timedelta(hours=1))], 3.0)
        self.assertEqual(len(result.readings), 3)  # empty bucket and primary energy skipped
        self.assertEqual(ctx.state.get("energy_cursor"), NOW.isoformat())
        self.assertEqual(ctx.state.get("device_labels")["hp-1:domestic_hot_water"], "aroTHERM plus, hot water")
        self.assertEqual(ctx.state.get("device_labels")["hp-1:heating"], "aroTHERM plus, heating")
        self.assertEqual(self.apis[0].ranges[0][0], NOW - timedelta(days=2))
        # The next run only goes back to the cursor minus an overlap.
        asyncio.run(self.plugin.run_job("energy", ctx))
        self.assertEqual(self.apis[0].ranges[-1][0], NOW - timedelta(hours=6))

    def test_login_is_reused_until_credentials_change(self):
        asyncio.run(self.plugin.run_job("live", context()))
        asyncio.run(self.plugin.run_job("live", context()))
        self.assertEqual(len(self.apis), 1)
        self.assertEqual(self.apis[0].logins, 1)
        asyncio.run(self.plugin.run_job("live", context(secrets={"username": "owner@example.com", "password": "new"})))
        self.assertEqual(len(self.apis), 2)
        self.assertTrue(self.apis[0].closed)
        asyncio.run(self.plugin.run_job("live", context(household=2)))
        self.assertEqual(len(self.apis), 3)

    def test_missing_credentials_and_rejected_login_are_household_errors(self):
        with self.assertRaises(PluginError):
            asyncio.run(self.plugin.run_job("live", context(secrets={})))

        class AuthenticationFailed(ConnectionError):
            pass
        plugin = VaillantPlugin(api_factory=lambda *a: FakeApi(*a, fail=AuthenticationFailed("bad")))
        with self.assertRaises(PluginError) as error:
            asyncio.run(plugin.run_job("live", context()))
        self.assertNotIn("pw", str(error.exception))
        self.assertEqual(plugin._clients, {})

    def test_network_failures_are_explained(self):
        class ClientConnectorDNSError(OSError):
            pass
        plugin = VaillantPlugin(api_factory=lambda *a: FakeApi(*a, fail=ClientConnectorDNSError("dns")))
        with self.assertRaises(PluginError) as error:
            asyncio.run(plugin.run_job("live", context()))
        self.assertIn("Could not reach", str(error.exception))

    def test_quota_errors_back_off_three_hours(self):
        error = Exception("Quota Exceeded")
        error.status = 403
        plugin = VaillantPlugin(api_factory=lambda *a: FakeApi(*a, fail=error))
        with self.assertRaises(RateLimited) as limited:
            asyncio.run(plugin.run_job("live", context()))
        self.assertEqual(limited.exception.retry_after_seconds, QUOTA_BACKOFF_SECONDS)

    def test_manifest_is_read_only_and_polls_gently(self):
        manifest = VaillantPlugin.manifest
        self.assertNotIn("controls", manifest.capabilities)
        self.assertEqual({job.name: job.minimum_seconds for job in manifest.jobs}, {"live": 600, "energy": 3600})

    def test_builtin_loads_only_when_enabled(self):
        self.assertEqual(PluginRegistry().load("").all(), [])
        registry = PluginRegistry().load("org.lifnaenergy.vaillant")
        self.assertEqual([p.manifest.id for p in registry.all()], ["org.lifnaenergy.vaillant"])
        self.assertEqual(registry.errors, [])


if __name__ == "__main__":
    unittest.main()


class FlowTemperatureTests(unittest.TestCase):
    def test_falls_back_to_warmest_circuit_when_system_reports_none(self):
        from lifna_energy.plugins.vaillant import _flow_temperature
        circuits = [SimpleNamespace(current_circuit_flow_temperature=31.5), SimpleNamespace(current_circuit_flow_temperature=36.0),
                    SimpleNamespace(current_circuit_flow_temperature=None)]
        self.assertEqual(_flow_temperature(SimpleNamespace(system_flow_temperature=None, circuits=circuits)), 36.0)
        self.assertEqual(_flow_temperature(SimpleNamespace(system_flow_temperature=40, circuits=circuits)), 40.0)
        self.assertIsNone(_flow_temperature(SimpleNamespace(system_flow_temperature=None, circuits=[])))
