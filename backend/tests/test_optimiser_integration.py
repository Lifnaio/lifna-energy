"""The v2 optimiser wired into battery control, decision history and Octopus events. External APIs are mocked."""
import tempfile
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import control, optimiser_service
from app.db import Base
from app.domain.optimiser.engine import optimise
from app.domain.optimiser.settings import OptimiserSettings
from app.integrations.octopus_platform import service
from app.integrations.octopus_platform.store import Store
from app.plugins.store import PluginStore
from lifna_energy.sdk import DeviceReading

from test_optimiser import NOW, engine_inputs

LIVE = SimpleNamespace(allow_live_commands=True, optimiser_v2_live_commands=True)


class Base_(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_engine(f"sqlite:///{self.temp.name}/o.db")
        Base.metadata.create_all(self.engine)
        self.s = sessionmaker(self.engine, expire_on_commit=False)
        PluginStore(self.s).save_readings(1, "org.lifnaenergy.givenergy", [
            DeviceReading("inv", "battery_soc_pct", 30.0, NOW - timedelta(minutes=1), "measured")])
        self.agent = patch.object(control, "_agent_seen", lambda h, sessions=None: NOW - timedelta(minutes=1))
        self.agent.start()

    def tearDown(self):
        self.agent.stop()
        self.engine.dispose()
        self.temp.cleanup()


class SafeExecution(Base_):
    def plan(self, **changes):
        return optimise(engine_inputs(**changes))

    def test_20_practice_mode_prevents_all_device_writes(self):
        plan = self.plan()
        self.assertEqual({c["state"] for c in plan["would_send"]}, {"simulated"})
        self.assertIn("Nothing is sent", plan["message"])
        with patch.object(control, "get_settings", lambda: SimpleNamespace(allow_live_commands=False, optimiser_v2_live_commands=True)):
            control.set_enabled(1, True, self.s)
            self.assertEqual(control.sync_battery(1, plan, NOW, self.s), [])
            self.assertEqual(control.due(1, NOW, self.s), [])
        self.assertEqual(control.commands(1, self.s), [])
        # Heating and hot water are never live-capable.
        self.assertFalse(any(c["live_capable"] for c in plan["commands"] if c["device"].startswith("vaillant")))

    def test_new_optimiser_is_not_live_without_its_own_flag(self):
        plan = self.plan()
        with patch.object(control, "get_settings", lambda: SimpleNamespace(allow_live_commands=True, optimiser_v2_live_commands=False)):
            self.assertEqual(control.live_engine(plan), "legacy")
        with patch.object(control, "get_settings", lambda: LIVE):
            self.assertEqual(control.live_engine(plan), "v2")

    def test_24_invalid_plan_is_never_dispatched(self):
        plan = self.plan()
        plan["validation"] = {"eligible": False, "findings": [{"severity": "blocking", "message": "Bad plan."}]}
        with patch.object(control, "get_settings", lambda: LIVE):
            control.set_enabled(1, True, self.s)
            self.assertEqual(control.sync_battery(1, plan, NOW, self.s), [])
        self.assertEqual(control.commands(1, self.s), [])
        self.assertIn("not dispatched", control.last_dispatch_note(1, self.s))

    def test_valid_plan_queues_an_achievable_charge_slot_once(self):
        with patch.object(control, "get_settings", lambda: LIVE):
            control.set_enabled(1, True, self.s)
            first = control.sync_battery(1, self.plan(), NOW, self.s)
            again = control.sync_battery(1, self.plan(now=NOW + timedelta(minutes=2)), NOW + timedelta(minutes=2), self.s)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["params"], {"start": "23:30", "finish": "05:30", "target_pct": 100})
        self.assertEqual(again, [])  # 23: no duplicate

    def test_superseded_commands_cannot_execute(self):
        with patch.object(control, "get_settings", lambda: LIVE):
            control.set_enabled(1, True, self.s)
            early = NOW - timedelta(hours=2)
            control.sync_battery(1, self.plan(now=early), early, self.s)
            queued = [c for c in control.commands(1, self.s) if c["state"] == "queued"]
            self.assertEqual(len(queued), 1)
            # Octopus withdraws the extra slot and the house needs less: a new plan with a different charge target.
            from test_optimiser import reference_battery
            plan = self.plan(dispatch=(), battery=reference_battery(usable_kwh=40))
            self.assertNotEqual(plan["battery_windows"][0]["target_pct"], 100)
            control.sync_battery(1, plan, early + timedelta(minutes=30), self.s)
            states = {c["key"]: c["state"] for c in control.commands(1, self.s)}
            self.assertEqual(states[queued[0]["key"]], "superseded")
            # A queued command whose plan is no longer current is never handed out.
            stale = control.queue(1, "set_charge_slot", {"start": "01:00", "finish": "02:00", "target_pct": 50}, key="stale",
                                  expires_at=(NOW + timedelta(hours=8)).isoformat(), plan_id="old-plan", now=NOW, sessions=self.s)
            self.assertIsNotNone(stale)
            sent = control.due(1, NOW, self.s)
            self.assertNotIn("stale", [c["id"] for c in sent])
            self.assertEqual({c["key"]: c["state"] for c in control.commands(1, self.s)}["stale"], "superseded")

    def test_18_rejected_command_is_recorded_and_retried_by_the_next_plan(self):
        with patch.object(control, "get_settings", lambda: LIVE):
            control.set_enabled(1, True, self.s)
            control.sync_battery(1, self.plan(), NOW, self.s)
            sent = control.due(1, NOW, self.s)
            self.assertEqual(len(sent), 1)
            control.record_result(1, sent[0]["id"], "failed", "GivTCP returned 500", None, None, NOW, self.s)
            self.assertEqual(control.commands(1, self.s)[0]["state"], "failed")
            self.assertFalse(control.load(1, self.s)["paused"])
            retry = control.sync_battery(1, self.plan(), NOW + timedelta(minutes=2), self.s)
        self.assertEqual(len(retry), 1)

    def test_19_manual_change_pauses_control(self):
        with patch.object(control, "get_settings", lambda: LIVE):
            control.set_enabled(1, True, self.s)
            control.sync_battery(1, self.plan(), NOW, self.s)
            sent = control.due(1, NOW, self.s)
            control.record_result(1, sent[0]["id"], "manual_change", "Changed in the GivEnergy app", None, None, NOW, self.s)
            self.assertTrue(control.load(1, self.s)["paused"])
            self.assertEqual(control.sync_battery(1, self.plan(), NOW, self.s), [])


class DecisionHistory(Base_):
    def test_log_has_decisions_and_no_secrets(self):
        plan = optimise(engine_inputs())
        optimiser_service.log_decision(1, plan, self.s)
        history = optimiser_service.decision_history(1, sessions=self.s)
        self.assertEqual(history[0]["plan_id"], plan["plan_id"])
        self.assertTrue(history[0]["decisions"])
        self.assertIn("day_costs", history[0])
        text = str(history)
        for word in ("password", "token", "api_key"):
            self.assertNotIn(word, text)

    def test_settings_round_trip(self):
        optimiser_service.save_settings(1, OptimiserSettings(min_target_duration_min=180, thermal_mass="high"), self.s)
        settings, saved = optimiser_service.load_settings(1, self.s)
        self.assertTrue(saved)
        self.assertEqual((settings.min_target_duration_min, settings.thermal_mass), (180, "high"))

    def test_performance_uses_vaillant_counters_and_names_gaps(self):
        readings = []
        for i in range(9):
            at = NOW - timedelta(hours=2) + timedelta(minutes=15 * i)
            readings += [DeviceReading("hp", "x-vaillant-compressor_starts", 4000 + i, at, "measured"),
                         DeviceReading("hp", "x-vaillant-compressor_minutes", 10000 + 12 * i, at, "measured")]
        PluginStore(self.s).save_readings(1, "org.lifnaenergy.vaillant", readings)
        perf = optimiser_service.performance(1, NOW, OptimiserSettings(), self.s)
        self.assertTrue(perf["last_24h"]["available"])
        self.assertAlmostEqual(perf["last_24h"]["starts_per_hour"], 4.0, places=1)
        self.assertAlmostEqual(perf["last_24h"]["average_runtime_min"], 12.0, places=1)
        self.assertEqual(perf["assessment"]["risk"], "high")
        self.assertIn("short_cycles", perf["unavailable"])
        self.assertIsNone(perf["cop"]["heating"])

    def test_house_state_reads_zones_and_controller(self):
        rows = [DeviceReading("z0", "room_temp_c", 20.2, NOW - timedelta(minutes=5), "measured"),
                DeviceReading("z0", "room_setpoint_c", 20.0, NOW - timedelta(minutes=5), "measured"),
                DeviceReading("c0", "x-vaillant-heating_curve", 0.3, NOW - timedelta(minutes=5), "measured"),
                DeviceReading("c0", "x-vaillant-room_influence", "NON", NOW - timedelta(minutes=5), "measured")]
        PluginStore(self.s).save_readings(1, "org.lifnaenergy.vaillant", rows)
        PluginStore(self.s).save_readings(1, "org.lifnaenergy.meross", [
            DeviceReading(f"t{i}", "x-meross-heating", i < 2, NOW - timedelta(minutes=5), "measured") for i in range(6)])
        state, info = optimiser_service.house_state(1, NOW, self.s)
        self.assertEqual((state.zones_total, state.zones_calling), (6, 2))
        self.assertEqual(state.room_c, 20.2)
        self.assertEqual(info["room_influence"], "inactive")
        hp = optimiser_service.heat_pump_params(OptimiserSettings(), info)
        self.assertEqual((hp.heating_curve, hp.sources["heating_curve"]), (0.3, "measured"))
        self.assertEqual(hp.sources["min_output"], "assumed")


class OctopusEvents(Base_):
    def test_joined_events_are_stored_and_trigger_a_replan(self):
        store = Store(1, self.s)
        gql = Mock()
        gql.query.return_value = ({"savingSessions": {"account": {"hasJoinedCampaign": True, "joinedEvents": [
            {"eventId": 1, "startAt": "2026-12-18T17:00:00+00:00", "endAt": "2026-12-18T18:00:00+00:00", "eventType": "TURN_DOWN"},
            {"eventId": 2, "startAt": "2026-12-19T13:00:00+00:00", "endAt": "2026-12-19T14:00:00+00:00", "eventType": "WEEKEND_HAPPY_HOUR"},
            {"eventId": 3, "startAt": "2026-12-01T17:00:00+00:00", "endAt": "2026-12-01T18:00:00+00:00", "eventType": "TURN_DOWN"},
        ]}}}, [])
        value = service.sync_events(store, gql, "fictional", now=NOW)
        self.assertEqual([e["kind"] for e in value["events"]], ["saving_session", "happy_hour"])
        self.assertEqual(store.get("replan")["reason"], "octopus_events_changed")
        # Throttled: a second call within 30 minutes doesn't ask Octopus again.
        service.sync_events(store, gql, "fictional", now=NOW + timedelta(minutes=5))
        self.assertEqual(gql.query.call_count, 1)

    def test_errors_keep_stored_events(self):
        store = Store(1, self.s)
        store.put("octopus_events", {"events": [{"kind": "saving_session", "start": "a", "end": "b"}],
                                     "checked_at": (NOW - timedelta(hours=1)).isoformat()})
        gql = Mock()
        gql.query.return_value = ({}, ["KT-CT-1111"])
        service.sync_events(store, gql, "fictional", now=NOW)
        self.assertEqual(store.get("octopus_events")["events"][0]["kind"], "saving_session")

    def test_events_view_lists_upcoming_joined_events(self):
        Store(1, self.s).put("octopus_events", {"state": "available", "checked_at": NOW.isoformat(), "events": [
            {"kind": "saving_session", "start": "2026-12-01T17:00:00+00:00", "end": "2026-12-01T18:00:00+00:00", "source": "octopus"},
            {"kind": "happy_hour", "start": "2026-12-19T13:00:00+00:00", "end": "2026-12-19T14:00:00+00:00", "source": "octopus"}]})
        with patch.object(service, "credentials", lambda h: {"account_number": "fictional"}), \
                patch.object(service, "Store", lambda h: Store(h, self.s)):
            view = service.events_view(1, now=NOW)
        self.assertEqual(view["state"], "available")
        self.assertEqual(view["events"], [{"kind": "happy_hour", "start": "2026-12-19T13:00:00+00:00", "end": "2026-12-19T14:00:00+00:00"}])

    def test_events_view_without_octopus(self):
        with patch.object(service, "credentials", lambda h: None):
            self.assertEqual(service.events_view(1, now=NOW)["state"], "not_connected")

    def test_events_merge_with_hand_added_ones(self):
        from app.domain.planner import ComfortSettings
        Store(1, self.s).put("octopus_events", {"events": [
            {"kind": "saving_session", "start": "2026-12-18T17:00:00+00:00", "end": "2026-12-18T18:00:00+00:00", "source": "octopus"}]})
        comfort = ComfortSettings(events=({"kind": "saving_session", "start": "2026-12-18T17:00:00+00:00",
                                           "end": "2026-12-18T18:00:00+00:00"},))
        self.assertEqual(len(optimiser_service.events_for(1, comfort, self.s)), 1)


if __name__ == "__main__":
    unittest.main()
