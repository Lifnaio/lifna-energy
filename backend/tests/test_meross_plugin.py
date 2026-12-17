import asyncio
import logging
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from meross_iot.controller.mixins.thermostat import ThermostatModeBMixin, ThermostatModeMixin
from meross_iot.controller.subdevice import Mts100v3Valve
from meross_iot.model.enums import Namespace, OnlineStatus

from app.plugins.loader import PluginRegistry
from lifna_energy.plugins.meross import MerossCloud, MerossPlugin, Thermostat, TOKEN_BACKOFF_SECONDS, snapshot
from lifna_energy.sdk import ControlRequest, PluginContext, PluginError, RateLimited, is_valid_metric

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


class MemoryState:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def put(self, key, value):
        self.values[key] = value


def context(secrets=None, household=1):
    return PluginContext(household_id=household, plugin_id="org.lifnaenergy.meross", config={},
                         secrets={"email": "owner@example.com", "password": "pw"} if secrets is None else secrets,
                         state=MemoryState(), logger=logging.getLogger("test"), clock=lambda: NOW)


# Fictional devices built on the real meross_iot classes, so the tests cover the
# library's own state parsing and command payloads without a network.

class FakeMts200(ThermostatModeMixin):
    def __init__(self, uuid="mts200-uuid", name="Hall", online=True):
        self._thermostat_state_by_channel = {}
        self.uuid, self.name, self.type = uuid, name, "mts200"
        self.online_status = OnlineStatus.ONLINE if online else OnlineStatus.OFFLINE
        self.sent, self.updates = [], 0

    def check_full_update_done(self):
        return True

    async def _execute_command(self, method, namespace, payload, timeout=None):
        self.sent.append((method, namespace, payload))
        channel = dict(payload["mode"][0])
        state = dict(self._thermostat_state_by_channel[0]._state)
        if "manualTemp" in channel:
            channel["targetTemp"] = channel["manualTemp"]
        state.update(channel)
        return {"mode": [state]}

    async def async_update(self, timeout=None):
        self.updates += 1


class FakeMts960(ThermostatModeBMixin):
    def __init__(self):
        self._thermostat_state_by_channel = {}
        self.uuid, self.name, self.type, self.online_status = "mts960-uuid", "Study", "mts960", OnlineStatus.ONLINE

    def check_full_update_done(self):
        return True

    async def async_update(self, timeout=None):
        pass


class FakeHub:
    def __init__(self):
        self.uuid, self.online_status, self.sent = "hub-uuid", OnlineStatus.ONLINE, []

    async def _execute_command(self, method, namespace, payload, timeout=None):
        self.sent.append((method, namespace, payload))
        return {}


def fake_valve(hub, temperature, mode=0, onoff=1, name="Bedroom radiator"):
    valve = Mts100v3Valve.__new__(Mts100v3Valve)
    valve._Mts100v3Valve__togglex, valve._Mts100v3Valve__mode = {}, {}
    valve._Mts100v3Valve__temperature, valve._Mts100v3Valve__adjust = {}, {}
    valve._uuid, valve._subdevice_id, valve._hub, valve._name, valve._type = hub.uuid, "sub-1", hub, name, "mts150"
    valve._online = OnlineStatus.ONLINE

    async def no_event(**kwargs):
        return None

    valve._fire_push_notification_event = no_event
    asyncio.run(valve.async_handle_subdevice_notification(Namespace.HUB_MTS100_ALL, {
        "id": "sub-1", "online": {"status": 1}, "togglex": {"onoff": onoff}, "mode": {"state": mode},
        "temperature": temperature}))

    async def update(timeout=None):
        return None

    valve.async_update = update
    return valve


VALVE_TEMPS = {"room": 195, "currentSet": 200, "custom": 200, "comfort": 215, "economy": 170, "away": 120,
               "min": 50, "max": 350, "heating": 1, "openWindow": 0}


def mts200():
    device = FakeMts200()
    device._update_mode([{"channel": 0, "onoff": 1, "mode": 3, "state": 1, "currentTemp": 204, "targetTemp": 210,
                          "manualTemp": 200, "min": 50, "max": 350}])
    return device


class FakeCloud:
    def __init__(self, thermostats=None, fail=None):
        self._thermostats = thermostats if thermostats is not None else [
            Thermostat("t1", "Hall", "MTS200", "mts200", True, 20.4, 21.0, "schedule", True, None, 5.0, 35.0),
            Thermostat("hub:sub-1", "Bedroom", "MTS150", "mts100", True, 19.5, 20.0, "manual", False, False, 5.0, 35.0),
            Thermostat("t2", "Loft", "MTS200", "mts200", False)]
        self.fail, self.closed, self.calls = fail, False, []

    async def thermostats(self):
        if self.fail:
            raise self.fail
        return self._thermostats

    async def set_target(self, device_id, celsius):
        self.calls.append(("target", device_id, celsius))
        return Thermostat(device_id, "Hall", "MTS200", "mts200", True, 20.4, celsius, "manual")

    async def set_mode(self, device_id, mode):
        self.calls.append(("mode", device_id, mode))
        return Thermostat(device_id, "Hall", "MTS200", "mts200", True, 20.4, 21.0, mode)

    async def close(self):
        self.closed = True


class Connector:
    def __init__(self, *clouds):
        self.clouds, self.logins = list(clouds), []

    async def __call__(self, email, password):
        self.logins.append((email, password))
        return self.clouds.pop(0) if self.clouds else FakeCloud()


def named_error(name, base=Exception):
    return type(name, (base,), {})("fictional")


class SnapshotTests(unittest.TestCase):
    def test_mts200_reads_temperatures_mode_and_heating(self):
        item = snapshot(mts200())
        self.assertEqual((item.device_id, item.family, item.model), ("mts200-uuid", "mts200", "MTS200"))
        self.assertEqual((item.room_temp_c, item.target_temp_c, item.mode, item.heating), (20.4, 21.0, "schedule", True))
        self.assertIn("off", item.modes)

    def test_mts200_switched_off_reports_off(self):
        device = mts200()
        device._update_mode([{"channel": 0, "onoff": 0}])
        self.assertEqual(snapshot(device).mode, "off")

    def test_mts960_uses_mode_b(self):
        device = FakeMts960()
        device._update_mode([{"channel": 0, "onoff": 1, "working": 1, "state": 2, "currentTemp": 185, "targetTemp": 190}])
        item = snapshot(device)
        self.assertEqual((item.family, item.mode, item.heating, item.room_temp_c), ("modeb", "heat", False, 18.5))

    def test_mts150_valve_through_hub(self):
        item = snapshot(fake_valve(FakeHub(), VALVE_TEMPS))
        self.assertEqual(item.device_id, "hub-uuid:sub-1")
        self.assertEqual((item.room_temp_c, item.target_temp_c, item.mode, item.heating, item.window_open),
                         (19.5, 20.0, "manual", True, False))

    def test_offline_device_has_no_values(self):
        item = snapshot(FakeMts200(online=False))
        self.assertFalse(item.online)
        self.assertIsNone(item.room_temp_c)

    def test_other_devices_are_ignored(self):
        self.assertIsNone(snapshot(SimpleNamespace(uuid="plug", name="Plug", type="mss310")))


class CloudControlTests(unittest.TestCase):
    def cloud(self, *devices):
        cloud = MerossCloud(http_client=None, manager=None)
        cloud._devices = {snapshot(device).device_id: device for device in devices}
        cloud._discovered_at = float("inf")
        return cloud

    def test_mts200_target_switches_to_manual_and_reads_back(self):
        device = mts200()
        result = asyncio.run(self.cloud(device).set_target("mts200-uuid", 21.5))
        _, namespace, payload = device.sent[0]
        self.assertEqual(namespace, Namespace.CONTROL_THERMOSTAT_MODE)
        self.assertEqual(payload, {"mode": [{"channel": 0, "mode": 4, "manualTemp": 215}]})
        self.assertEqual((result.target_temp_c, result.mode), (21.5, "manual"))
        self.assertEqual(device.updates, 1)

    def test_mts200_mode_and_off(self):
        device = mts200()
        cloud = self.cloud(device)
        self.assertEqual(asyncio.run(cloud.set_mode("mts200-uuid", "economy")).mode, "economy")
        self.assertEqual(device.sent[-1][2], {"mode": [{"channel": 0, "mode": 2, "onoff": 1}]})
        self.assertEqual(asyncio.run(cloud.set_mode("mts200-uuid", "off")).mode, "off")
        with self.assertRaises(PluginError):
            asyncio.run(cloud.set_mode("mts200-uuid", "away"))

    def test_valve_in_schedule_switches_to_manual_before_setting(self):
        hub = FakeHub()
        valve = fake_valve(hub, VALVE_TEMPS, mode=3)
        result = asyncio.run(self.cloud(valve).set_target("hub-uuid:sub-1", 22.0))
        self.assertEqual([namespace for _, namespace, _ in hub.sent], [Namespace.HUB_MTS100_MODE, Namespace.HUB_MTS100_TEMPERATURE])
        self.assertEqual(hub.sent[0][2], {"mode": [{"id": "sub-1", "state": 0}]})
        self.assertEqual(hub.sent[1][2], {"temperature": [{"id": "sub-1", "custom": 220.0}]})
        self.assertEqual(result.mode, "manual")

    def test_valve_in_comfort_changes_the_comfort_preset(self):
        hub = FakeHub()
        asyncio.run(self.cloud(fake_valve(hub, VALVE_TEMPS, mode=1)).set_target("hub-uuid:sub-1", 21.0))
        self.assertEqual(hub.sent, [("SET", Namespace.HUB_MTS100_TEMPERATURE, {"temperature": [{"id": "sub-1", "comfort": 210.0}]})])

    def test_valve_turns_on_before_changing_mode(self):
        hub = FakeHub()
        result = asyncio.run(self.cloud(fake_valve(hub, VALVE_TEMPS, onoff=0)).set_mode("hub-uuid:sub-1", "away"))
        self.assertEqual([namespace for _, namespace, _ in hub.sent], [Namespace.HUB_TOGGLEX, Namespace.HUB_MTS100_MODE])
        self.assertEqual(result.mode, "away")

    def test_unknown_device(self):
        cloud = self.cloud(mts200())

        async def rediscover(force=False):
            return None

        cloud._discover = rediscover
        with self.assertRaises(PluginError):
            asyncio.run(cloud.set_target("missing", 20))


class MerossPluginTests(unittest.TestCase):
    def test_manifest_metrics_and_controls(self):
        manifest = MerossPlugin.manifest
        self.assertEqual(manifest.secret_fields, ("email", "password"))
        self.assertEqual({job.name for job in manifest.jobs}, {"live"})
        self.assertEqual({control.action for control in manifest.controls}, {"thermostat.target_temp_c", "thermostat.mode"})

    def test_live_readings_and_devices(self):
        connector = Connector()
        ctx = context()
        result = asyncio.run(MerossPlugin(connector).run_job("live", ctx))
        values = {(r.device_id, r.metric): r.value for r in result.readings}
        self.assertEqual(values[("t1", "room_temp_c")], 20.4)
        self.assertEqual(values[("t1", "room_setpoint_c")], 21.0)
        self.assertEqual(values[("t1", "x-meross-mode")], "schedule")
        self.assertIs(values[("t1", "x-meross-heating")], True)
        self.assertIs(values[("hub:sub-1", "x-meross-window_open")], False)
        self.assertIs(values[("t2", "x-meross-online")], False)
        self.assertNotIn(("t2", "room_temp_c"), values)
        self.assertTrue(all(is_valid_metric(r.metric) and r.observed_at == NOW for r in result.readings))
        self.assertEqual(result.message, "2 of 3 thermostats online")
        self.assertEqual([d["name"] for d in ctx.state.get("devices")], ["Hall", "Bedroom", "Loft"])
        self.assertEqual(ctx.state.get("device_labels"), {"t1": "Hall", "hub:sub-1": "Bedroom", "t2": "Loft"})

    def test_reuses_session_and_signs_in_again_when_login_changes(self):
        first = FakeCloud()
        connector = Connector(first, FakeCloud())
        plugin = MerossPlugin(connector)
        asyncio.run(plugin.run_job("live", context()))
        asyncio.run(plugin.run_job("live", context()))
        self.assertEqual(len(connector.logins), 1)
        asyncio.run(plugin.run_job("live", context({"email": "owner@example.com", "password": "new"})))
        self.assertEqual(len(connector.logins), 2)
        self.assertTrue(first.closed)

    def test_missing_login(self):
        with self.assertRaises(PluginError):
            asyncio.run(MerossPlugin(Connector()).run_job("live", context({})))

    def test_no_thermostats(self):
        with self.assertRaises(PluginError) as raised:
            asyncio.run(MerossPlugin(Connector(FakeCloud(thermostats=[]))).run_job("live", context()))
        self.assertIn("No Meross thermostats", str(raised.exception))

    def test_error_translation(self):
        cases = [
            (named_error("BadLoginException"), PluginError, "did not accept"),
            (named_error("MissingMFA", type("BadLoginException", (Exception,), {})), PluginError, "verification code"),
            (named_error("TokenExpiredException"), PluginError, "sign in again"),
            (named_error("CommandTimeoutError"), PluginError, "did not answer"),
            (ConnectionError("down"), PluginError, "Could not reach"),
        ]
        for error, kind, text in cases:
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(kind) as raised:
                    asyncio.run(MerossPlugin(Connector(FakeCloud(fail=error))).run_job("live", context()))
                self.assertIn(text, str(raised.exception))
                self.assertNotIn("pw", str(raised.exception))

    def test_too_many_tokens_backs_off(self):
        cloud = FakeCloud(fail=named_error("TooManyTokensException"))
        with self.assertRaises(RateLimited) as raised:
            asyncio.run(MerossPlugin(Connector(cloud)).run_job("live", context()))
        self.assertEqual(raised.exception.retry_after_seconds, TOKEN_BACKOFF_SECONDS)
        self.assertTrue(cloud.closed)

    def test_bad_login_forgets_session(self):
        cloud = FakeCloud()
        connector = Connector(cloud, FakeCloud())
        plugin = MerossPlugin(connector)
        asyncio.run(plugin.run_job("live", context()))
        cloud.fail = named_error("BadLoginException")
        with self.assertRaises(PluginError):
            asyncio.run(plugin.run_job("live", context()))
        asyncio.run(plugin.run_job("live", context()))
        self.assertEqual(len(connector.logins), 2)

    def request(self, action, value, expires=NOW + timedelta(minutes=5)):
        return ControlRequest("cmd-1", "t1", action, value, expires, "key-1")

    def test_control_target_rounds_to_half_degrees(self):
        cloud = FakeCloud()
        status = asyncio.run(MerossPlugin(Connector(cloud)).control(self.request("thermostat.target_temp_c", 20.7), context()))
        self.assertEqual(status, "acknowledged")
        self.assertEqual(cloud.calls, [("target", "t1", 20.5)])

    def test_control_mode(self):
        cloud = FakeCloud()
        status = asyncio.run(MerossPlugin(Connector(cloud)).control(self.request("thermostat.mode", " Economy "), context()))
        self.assertEqual((status, cloud.calls), ("acknowledged", [("mode", "t1", "economy")]))

    def test_control_guards(self):
        plugin = MerossPlugin(Connector())
        self.assertEqual(asyncio.run(plugin.control(self.request("thermostat.mode", "off", NOW), context())), "expired")
        self.assertEqual(asyncio.run(plugin.control(self.request("plug.on", True), context())), "unsupported")
        for value in (40, 2, "warm", True):
            with self.subTest(value=value), self.assertRaises(PluginError):
                asyncio.run(plugin.control(self.request("thermostat.target_temp_c", value), context()))

    def test_loads_alongside_an_id_this_server_does_not_have(self):
        registry = PluginRegistry().load("org.lifnaenergy.vaillant,org.lifnaenergy.givenergy,org.lifnaenergy.meross")
        self.assertEqual({p.manifest.id for p in registry.all()}, {"org.lifnaenergy.vaillant", "org.lifnaenergy.meross"})
        self.assertEqual([(e.entry_point, e.missing) for e in registry.errors], [("org.lifnaenergy.givenergy", True)])

    def test_builtin_loads_through_registry(self):
        registry = PluginRegistry().load("org.lifnaenergy.meross", entry_points=None)
        self.assertIsNotNone(registry.get("org.lifnaenergy.meross"))
        self.assertEqual(registry.errors, [])


if __name__ == "__main__":
    unittest.main()
