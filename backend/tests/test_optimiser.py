"""Regression and simulation tests for the v2 optimiser, using the reference household as a fixture.

Reference household (test inputs, not production defaults): Cumbria, Europe/London; Vaillant aroTHERM Plus,
weather-compensated, curve 0.30, flow 25–45°C, room influence inactive; six wet underfloor zones with Meross
thermostats; 20°C wanted, hot water 50°C; GivEnergy Gen 3 about 3.2 kW with a 5.2 kWh battery; 2 kWp solar;
Intelligent Octopus Go, 7p from 23:30 to 05:30 and 35.9p otherwise, with an extra smart-charge slot 06:00–06:30;
7 kW EV charger.
"""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from app.domain.optimiser import battery as bat
from app.domain.optimiser import compressor
from app.domain.optimiser.commands import battery_commands, heating_commands, plan_id
from app.domain.optimiser.engine import EngineInputs, HouseState, optimise
from app.domain.optimiser.heating import plan_heating
from app.domain.optimiser.hot_water import Cylinder, plan_hot_water
from app.domain.optimiser.learning import cooling_spells, learn, time_constant
from app.domain.optimiser.settings import OptimiserSettings, from_dict
from app.domain.optimiser.solar import Array, calibrate, forecast, sun_position
from app.domain.optimiser.tariff import Interval, classify, dispatch_windows, half_hours, hm
from app.domain.optimiser.thermal import HeatPumpParams, SlotConditions, calibrate as calibrate_emitters, flow_temperature
from app.domain.optimiser.thermal import hours_to_drop, preset, simulate
from app.domain.optimiser.validation import Context, validate
from app.domain.planner import SLOT, ComfortSettings, HouseModel, PlanInputs, SlotInput, build_plan

UTC = timezone.utc
NOW = datetime(2026, 12, 17, 23, 20, tzinfo=UTC)
START = datetime(2026, 12, 17, 23, 0, tzinfo=UTC)
EXTRA = {"start": "2026-12-18T06:00:00+00:00", "end": "2026-12-18T06:30:00+00:00", "type": "SMART"}


def iog(t: datetime) -> float:
    minutes = t.hour * 60 + t.minute  # December: UK time is UTC
    return 7.0 if minutes >= 23 * 60 + 30 or minutes < 5 * 60 + 30 else 35.9


def intervals(count=48, start=START, outdoor=2.0, solar=0.0, price=iog, base=0.2):
    return [Interval(start=t, import_pence=price(t), export_pence=15.0, outdoor_c=outdoor,
                     solar_kwh=solar(t) if callable(solar) else solar, solar_low_kwh=(solar(t) if callable(solar) else solar) * 0.7,
                     base_kwh=base) for t in half_hours(start, count)]


def reference_battery(**changes):
    return replace(bat.BatterySpec(usable_kwh=5.2, reserve_pct=10, max_charge_kw=3.2, max_discharge_kw=3.2, inverter_kw=3.6), **changes)


def comfort(**changes):
    return replace(ComfortSettings(target_c=20.0, band_c=0.5, battery_capacity_kwh=5.2, battery_max_kw=3.2,
                                   battery_reserve_pct=10, hot_water_kwh=2.5), **changes)


def reference_hp(**changes):
    return replace(HeatPumpParams(heating_curve=0.3, min_flow_c=25, max_flow_c=45, room_influence="inactive",
                                  sources={"min_output": "configured"}), **changes)


def engine_inputs(dispatch=(EXTRA,), soc=30.0, **changes):
    windows = dispatch_windows({"state": "available", "updated_at": NOW.isoformat(), "slots": list(dispatch)}, NOW)
    base = EngineInputs(now=NOW, intervals=intervals(), comfort=comfort(),
                        state=HouseState(room_c=20.0, room_age=timedelta(minutes=10), battery_soc_pct=soc,
                                         battery_age=timedelta(minutes=2), cylinder_c=48.0, cylinder_target_c=50.0,
                                         zones_total=6, zones_calling=6),
                        dispatches=tuple(windows), thermal=preset("ufh", "high"), heat_pump=reference_hp(),
                        battery=reference_battery(), hot_water_connected=True, forecast_confidence=0.6)
    return replace(base, **changes)


def slot_at(plan, hh_mm, day=18):
    hour, minute = map(int, hh_mm.split(":"))
    stamp = datetime(2026, 12, day, hour, minute, tzinfo=UTC).isoformat()
    return next(s for s in plan["slots"] if s["start"] == stamp)


class OriginalPlanRegression(unittest.TestCase):
    """The plan that started this work, from the legacy planner, and what v2 does instead."""

    def legacy(self):
        slots = [SlotInput(start=t, import_pence=iog(t), export_pence=15.0, outdoor_c=2.0, base_kwh=0.2,
                           ev_dispatch=t.hour == 6 and t.minute == 0) for t in half_hours(START, 48)]
        return build_plan(PlanInputs(now=NOW, slots=slots, settings=ComfortSettings(target_c=20.5, band_c=0.5,
                                     battery_capacity_kwh=5.2, battery_max_kw=3.2, battery_reserve_pct=10),
                                     room_c=20.4, battery_soc_pct=12, house=HouseModel(2.5, "measured", 30),
                                     hot_water_connected=True))

    def test_legacy_planner_reproduces_the_reported_problem(self):
        summaries = [c["summary"] for c in self.legacy()["would_send"]]
        self.assertIn("GivEnergy: charge slot 06:00–06:30 up to 100%", summaries)
        self.assertTrue(any(s.startswith("GivEnergy: charge slot 23:30–05:30 up to 3") for s in summaries))
        self.assertIn("Vaillant: room target 21.0° 06:00–06:30, then back to the schedule", summaries)
        self.assertIn("Vaillant: room target 20.0° 05:30–06:00, then back to the schedule", summaries)

    def test_v2_plan_for_the_same_night_is_achievable_and_stable(self):
        plan = optimise(engine_inputs())
        self.assertTrue(plan["validation"]["eligible"], plan["validation"]["findings"])
        main = next(w for w in plan["battery_windows"] if w["when"] == "23:30–05:30")
        self.assertEqual(main["target_pct"], 100)
        self.assertTrue(main["feasible"])
        self.assertGreaterEqual(plan["summary"]["soc_at_end_of_cheap_pct"], 99)
        heating = [c for c in plan["commands"] if c["device"] == "vaillant:zones"]
        self.assertLessEqual(len(heating), 2)
        setpoints = [s["heating"]["setpoint_c"] for s in plan["slots"]]
        self.assertLessEqual(sum(1 for a, b in zip(setpoints, setpoints[1:], strict=False) if a != b), 2)
        self.assertNotEqual(slot_at(plan, "06:00")["heating"]["action"], "preheat")
        boosts = [c for c in plan["commands"] if c["action"] == "boost"]
        self.assertEqual(boosts, [])


class BatteryFeasibility(unittest.TestCase):
    def test_01_cannot_charge_30_to_100_in_30_minutes(self):
        spec = reference_battery()
        self.assertAlmostEqual(bat.stored_kwh_needed(spec, 30, 100), 3.64, places=2)
        reached = bat.achievable_pct(spec, 30, 30)
        self.assertLess(reached, 100)
        self.assertLess(spec.kwh(reached) - spec.kwh(30), 1.6 + 1e-9)  # 3.2 kW for 30 minutes, before losses
        self.assertGreater(bat.minutes_to_reach(spec, 30, 100), 60)

    def test_inverter_limit_caps_charge_power(self):
        spec = reference_battery(max_charge_kw=5.0, inverter_kw=3.0)
        self.assertLessEqual(bat.charge_kw_at(spec, 20), 3.0)

    def test_taper_and_cold_slow_charging(self):
        spec = reference_battery()
        self.assertLess(bat.charge_kw_at(spec, 97), bat.charge_kw_at(spec, 50))
        self.assertEqual(bat.charge_kw_at(replace(spec, temperature_c=-1), 50), 0.0)

    def test_02_charges_earlier_when_the_later_window_is_too_short(self):
        # Two reliable cheap windows: 01:00–04:00 and a single half-hour at 06:00. The day needs more than
        # 30 minutes of charging can give, so the earlier window charges for it.
        def price(t):
            return 8.0 if 1 <= t.hour < 4 or (t.hour == 6 and t.minute == 0) else 35.0
        ivs = classify(intervals(price=price, base=0.35))
        loads = [iv.base_kwh for iv in ivs]
        plan = bat.plan_battery(reference_battery(), 20.0, ivs, loads)
        early, _late = plan.windows[0], plan.windows[1]
        self.assertEqual(hm(ivs[early.first].start), "01:00")
        self.assertGreater(early.target_pct, early.required_pct - 1)
        self.assertIn("earlier", " ".join(plan.reasons[early.first:early.last + 1]).lower())

    def test_requested_limit_is_never_reported_as_achieved(self):
        ivs = classify(intervals(price=lambda t: 7.0 if (t.hour == 4 and t.minute == 0) else 35.9))
        plan = bat.plan_battery(reference_battery(), 20.0, ivs, [0.3] * len(ivs))
        window = plan.windows[0]
        self.assertEqual(window.target_pct, 100)
        self.assertFalse(window.feasible)
        self.assertLess(window.achievable_pct, 60)
        self.assertIn("can only reach", window.reason)


class OctopusSlots(unittest.TestCase):
    def test_03_withdrawn_extra_slot_doesnt_leave_the_battery_short(self):
        with_slot = optimise(engine_inputs())
        without = optimise(engine_inputs(dispatch=()))
        for plan in (with_slot, without):
            main = next(w for w in plan["battery_windows"] if w["when"] == "23:30–05:30")
            self.assertEqual(main["target_pct"], 100)
        self.assertEqual(slot_at(without, "06:00")["battery"]["mode"], "cover")
        self.assertNotEqual(with_slot["plan_id"], without["plan_id"])

    def test_04_extra_morning_slot_is_used_opportunistically(self):
        plan = optimise(engine_inputs())
        extra = slot_at(plan, "06:00")
        self.assertFalse(extra["reliable"])
        self.assertEqual(extra["price_source"], "dispatch")
        self.assertIn(extra["battery"]["mode"], ("charge", "hold"))
        self.assertTrue(any(d["code"] == "opportunistic" for d in plan["decisions"]))

    def test_boost_dispatch_is_ev_only(self):
        windows = dispatch_windows({"state": "available", "updated_at": NOW.isoformat(),
                                    "slots": [{**EXTRA, "type": "BOOST"}]}, NOW)
        ivs = classify(intervals(), windows)
        six = next(iv for iv in ivs if iv.start.hour == 6 and iv.start.minute == 0)
        self.assertFalse(six.cheap)
        self.assertGreater(six.ev_kwh, 0)

    def test_stale_dispatch_data_is_ignored(self):
        old = {"state": "available", "updated_at": (NOW - timedelta(hours=5)).isoformat(), "slots": [EXTRA]}
        self.assertEqual(dispatch_windows(old, NOW), [])


class HeatingStability(unittest.TestCase):
    def heat(self, ivs=None, params=None, hp=None, settings=None, **kw):
        ivs = ivs or classify(intervals(), dispatch_windows({"state": "available", "updated_at": NOW.isoformat(),
                                                            "slots": [EXTRA]}, NOW))
        return plan_heating(ivs, params=params or preset("ufh", "high"), hp=hp or reference_hp(),
                            settings=settings or OptimiserSettings(), target_c=kw.pop("target_c", 20.0),
                            band_c=kw.pop("band_c", 0.5), room_c=kw.pop("room_c", 20.0),
                            prices=[iv.import_pence for iv in ivs], dhw_minutes=kw.pop("dhw", [0.0] * len(ivs)), **kw)

    def test_05_no_oscillation_between_20_and_21(self):
        h = self.heat()
        changes = sum(1 for a, b in zip(h.setpoints, h.setpoints[1:], strict=False) if a != b)
        self.assertLessEqual(changes, 2)
        for block in h.blocks[1:-1]:
            self.assertGreaterEqual((block.last - block.first + 1) * 30, 120)

    def test_06_short_isolated_cheap_slot_doesnt_start_heating(self):
        h = self.heat()
        six = next(i for i, b in enumerate(h.setpoints) if h.kinds[i] and i == 14)  # 06:00
        self.assertNotEqual(h.kinds[six], "preheat")
        self.assertTrue(any(d["code"] == "skip_short_slot" for d in h.decisions))

    def test_small_saving_keeps_steady_target(self):
        h = self.heat(settings=OptimiserSettings(min_saving_gbp=5.0))
        self.assertEqual(set(h.setpoints), {20.0})
        self.assertTrue(any(d["code"] == "keep_steady" for d in h.decisions))

    def peak_intervals(self, hours=3):
        return classify(intervals(96, start=datetime(2026, 12, 17, 8, 0, tzinfo=UTC), outdoor=0.0,
                                  price=lambda t: 60.0 if 16 <= t.hour < 16 + hours else 25.0))

    def test_07_high_thermal_mass_coasts(self):
        high, low = preset("ufh", "high"), preset("ufh", "low")
        self.assertGreater(hours_to_drop(high, 20.0, 0.0, 0.5), hours_to_drop(low, 20.0, 0.0, 0.5))
        h = self.heat(ivs=self.peak_intervals(), params=high, hp=reference_hp(room_influence="active"))
        self.assertIn("coast", h.kinds)

    def test_08_low_thermal_mass_drops_faster_and_recovers_sooner(self):
        ivs = self.peak_intervals(hours=5)
        hp = reference_hp(room_influence="active")
        settings = OptimiserSettings(min_saving_gbp=0.0)
        high = self.heat(ivs=ivs, params=preset("ufh", "high"), hp=hp, settings=settings)
        low = self.heat(ivs=ivs, params=preset("radiators", "low"), hp=hp, settings=settings)
        coast_high = next(c for c in high.considered if c.name.startswith("coast through peak"))
        coast_low = next(c for c in low.considered if c.name.startswith("coast through peak"))
        peak = [i for i, iv in enumerate(ivs) if iv.import_pence == 60.0]

        def first_heat(c):
            return next((i for i in peak if c.steps[i].heat_kwh > 0.01), peak[-1] + 1)
        # The light house needs heat again part-way through the peak; the heavy one coasts further.
        self.assertLess(first_heat(coast_low), first_heat(coast_high))
        self.assertLess(hours_to_drop(preset("radiators", "low"), 20.0, 0.0, 0.5), 4)

    def test_09_closed_zones_reduce_heat_absorbed_and_flag_cycling(self):
        params, hp = preset("ufh", "medium"), reference_hp()
        k = calibrate_emitters(params, hp, 20.0, 8.0)
        cond = [SlotConditions(outdoor_c=8.0, setpoint_c=20.0, open_fraction=f) for f in (1.0,)]
        full = simulate(params, hp, 20.0, cond * 8, conductance=k)
        closed = simulate(params, hp, 20.0, [replace(cond[0], open_fraction=2 / 6)] * 8, conductance=k)
        self.assertLess(sum(s.heat_kwh for s in closed), sum(s.heat_kwh for s in full))
        self.assertGreater(sum(s.low_load_share for s in closed), sum(s.low_load_share for s in full) - 1e-9)
        plan = optimise(engine_inputs(state=replace(engine_inputs().state, zones_calling=1)))
        self.assertEqual(plan["cycling"]["predicted"]["risk"], "high")
        self.assertTrue(any(d["code"] == "zones_closed" for d in plan["decisions"]))

    def test_10_minimum_output_above_demand_predicts_cycling(self):
        mild = intervals(outdoor=12.0)
        plan = optimise(engine_inputs(intervals=mild, heat_pump=reference_hp(min_output_kw=3.0),
                                      comfort=comfort(season="heating")))
        self.assertIn(plan["cycling"]["predicted"]["risk"], ("medium", "high"))
        self.assertGreater(plan["cycling"]["predicted"]["low_load_share"], 0.2)
        preheat = [c for c in plan["commands"] if c["device"] == "vaillant:zones"]
        self.assertEqual(preheat, [])

    def test_13_hot_water_interrupts_space_heating(self):
        ivs = classify(intervals())
        dhw = [0.0] * len(ivs)
        dhw[10] = 30.0
        with_dhw = self.heat(ivs=ivs, dhw=dhw)
        without = self.heat(ivs=ivs)
        self.assertLess(with_dhw.steps[10].heat_kwh, without.steps[10].heat_kwh)
        self.assertEqual(with_dhw.steps[10].heat_kwh, 0.0)

    def test_19_manual_override_is_kept(self):
        state = replace(engine_inputs().state, quick_veto_active=True, manual_override="A Vaillant quick veto is active.")
        plan = optimise(engine_inputs(state=state, settings=OptimiserSettings(min_saving_gbp=0.0)))
        first_two_hours = {s["heating"]["setpoint_c"] for s in plan["slots"][:4]}
        self.assertEqual(first_two_hours, {20.0})
        self.assertTrue(any(f["code"] == "manual_override" for f in plan["validation"]["findings"]))

    def test_26_weather_compensation_with_room_influence_off(self):
        hp = reference_hp()
        # A room target change shifts the curve: flow rises by more than the target change, it doesn't switch heat on/off.
        self.assertGreater(flow_temperature(hp, 20.5, 0.0) - flow_temperature(hp, 20.0, 0.0), 0.5)
        self.assertEqual(flow_temperature(hp, 20.0, 15.0), 25.0)  # minimum flow
        self.assertEqual(flow_temperature(hp, 20.0, -40.0), 45.0)  # maximum flow
        params = preset("ufh", "high")
        k = calibrate_emitters(params, hp, 20.0, 2.0)
        warm = simulate(params, hp, 20.6, [SlotConditions(outdoor_c=2.0, setpoint_c=20.0)] * 4, conductance=k)
        self.assertTrue(all(s.heat_kwh > 0 for s in warm))  # room above target: weather compensation keeps heating
        active = simulate(params, replace(hp, room_influence="active"), 20.6,
                          [SlotConditions(outdoor_c=2.0, setpoint_c=20.0)] * 4, conductance=k)
        self.assertEqual(active[0].heat_kwh, 0.0)
        plan = optimise(engine_inputs(settings=OptimiserSettings(min_saving_gbp=0.0, max_preheat_uplift_c=0.5)))
        for block in plan["heating_blocks"]:
            if block["kind"] in ("preheat", "coast"):
                self.assertIn("heating curve", block["reason"])


class CompressorMonitoring(unittest.TestCase):
    def test_11_short_cycling_detected_from_state_samples(self):
        t0 = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
        samples = []
        for minute in range(0, 120):
            running = (minute % 15) < 6  # 6 minutes on, 9 off: short cycling
            samples.append(compressor.StateSample(t0 + timedelta(minutes=minute), running, "space_heating" if running else "idle"))
        m = compressor.event_metrics(samples)
        self.assertTrue(m.available)
        self.assertGreaterEqual(m.short_cycles, 6)
        self.assertGreaterEqual(m.starts_per_hour, 3.5)
        self.assertEqual(compressor.assess(None, m)["risk"], "high")

    def test_12_defrost_isnt_short_cycling(self):
        t0 = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
        samples = []
        for minute in range(0, 180):
            block = minute % 60
            if block < 40:
                mode, running = "space_heating", True
            elif block < 45:
                mode, running = "defrost", True
            elif block < 50:
                mode, running = "defrost", True
            else:
                mode, running = "idle", False
            samples.append(compressor.StateSample(t0 + timedelta(minutes=minute), running, mode))
        # A short defrost-only run between heating runs, and a heating/hot water hand-over.
        samples.append(compressor.StateSample(t0 + timedelta(minutes=180), False, "idle"))
        m = compressor.event_metrics(samples)
        self.assertEqual(m.short_cycles, 0)
        self.assertGreaterEqual(m.defrost_runs, 2)
        handover = [compressor.StateSample(t0 + timedelta(minutes=i), i < 8, "hot_water" if i < 4 else "space_heating")
                    for i in range(0, 30)]
        h = compressor.event_metrics([compressor.StateSample(t0 - timedelta(minutes=1), False, "idle")] + handover)
        self.assertEqual(h.short_cycles, 0)
        self.assertEqual(h.short_cycles_excluded, 1)

    def test_27_counter_resets_are_handled(self):
        t0 = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
        samples = [compressor.CounterSample(t0 + timedelta(minutes=15 * i), 4000 + i, 3000 + 10 * i) for i in range(8)]
        samples += [compressor.CounterSample(t0 + timedelta(minutes=15 * (8 + i)), 2 + i, 20 + 10 * i) for i in range(8)]
        m = compressor.counter_metrics(samples)
        self.assertEqual(m.resets, 1)
        self.assertEqual(m.starts, 14)
        self.assertAlmostEqual(m.starts_per_hour, 4.0, places=1)
        self.assertAlmostEqual(m.average_runtime_min, 10.0, places=1)

    def test_28_missing_telemetry_gives_no_fictitious_metrics(self):
        m = compressor.counter_metrics([])
        self.assertFalse(m.available)
        self.assertIsNone(m.starts_per_hour)
        self.assertIsNone(m.average_runtime_min)
        self.assertIn("median_runtime_min", m.unavailable)
        self.assertIn("short_cycles", m.unavailable)
        gap = compressor.counter_metrics([compressor.CounterSample(NOW, 10, 100),
                                          compressor.CounterSample(NOW + timedelta(hours=5), 30, 400)])
        self.assertFalse(gap.available)
        self.assertEqual(gap.gaps, 1)
        self.assertEqual(compressor.assess(m, None)["risk"], "unknown")
        cop = compressor.cop_metrics({}, {})
        self.assertIsNone(cop.heating_cop)
        self.assertIn("heating_cop", cop.unavailable)

    def test_cop_from_hourly_energy(self):
        hours = [NOW - timedelta(hours=i) for i in range(5)]
        e = {("heating", h): 1.0 for h in hours}
        q = {("heating", h): 3.8 for h in hours}
        self.assertEqual(compressor.cop_metrics(e, q).heating_cop, 3.8)

    def test_delayed_and_repeated_readings(self):
        t0 = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
        samples = [compressor.CounterSample(t0 + timedelta(minutes=15 * i), 100 + i, 50 + 12 * i) for i in range(5)]
        shuffled = [samples[3], samples[0], samples[4], samples[1], samples[2], samples[2]]
        self.assertEqual(compressor.counter_metrics(shuffled).starts, compressor.counter_metrics(samples).starts)


class HotWater(unittest.TestCase):
    def test_14_hot_cylinder_needs_no_reheat(self):
        ivs = classify(intervals(count=16))
        plan = plan_hot_water(Cylinder(temp_c=50.0, target_c=50.0, daily_draw_kwh=2.0), ivs, connected=True)
        self.assertTrue(plan.skipped)
        self.assertEqual(sum(plan.minutes), 0)
        self.assertTrue(any(d["code"] == "skip_hot" for d in plan.decisions))

    def test_cool_cylinder_reheats_in_reliable_cheap_power_without_boost(self):
        ivs = classify(intervals())
        plan = plan_hot_water(Cylinder(temp_c=42.0), ivs, connected=True)
        first = next(i for i, m in enumerate(plan.minutes) if m)
        self.assertTrue(ivs[first].reliable_cheap)
        self.assertEqual(plan.command, "dhw_window")
        self.assertIn("immersion", plan.reason)
        boosted = plan_hot_water(Cylinder(temp_c=42.0, boost_heat_pump_only=True), ivs, connected=True)
        self.assertEqual(boosted.command, "boost")

    def test_legionella_programme_is_avoided(self):
        ivs = classify(intervals())
        # Friday 18 December 2026, 05:00 local: the cylinder's hygiene cycle.
        plan = plan_hot_water(Cylinder(temp_c=42.0, legionella=((4, "05:00", 30),)), ivs, connected=True)
        on = [ivs[i].start for i, m in enumerate(plan.minutes) if m]
        self.assertTrue(on)
        self.assertNotIn(datetime(2026, 12, 18, 5, 0, tzinfo=UTC), on)


class Forecasting(unittest.TestCase):
    def test_15_low_solar_forecast_raises_overnight_charge(self):
        def sunny(t):
            return 0.8 if 10 <= t.hour < 14 else 0.0
        bright = optimise(engine_inputs(dispatch=(), intervals=intervals(solar=sunny, base=0.12),
                                        battery=reference_battery(usable_kwh=9.5), comfort=comfort(season="off")))
        dull = optimise(engine_inputs(dispatch=(), intervals=intervals(solar=0.0, base=0.12),
                                      battery=reference_battery(usable_kwh=9.5), comfort=comfort(season="off")))
        def target(plan):
            return next(w for w in plan["battery_windows"] if w["when"] == "23:30–05:30")["target_pct"]
        self.assertGreater(target(dull), target(bright))

    def test_solar_model_and_calibration(self):
        noon = datetime(2026, 6, 21, 12, 0, tzinfo=UTC)
        elevation, azimuth = sun_position(noon, 54.5, -3.0)
        self.assertGreater(elevation, 55)
        self.assertAlmostEqual(azimuth, 180, delta=10)
        array = Array(kwp=2.0, tilt_deg=35, azimuth_deg=180)
        starts = [datetime(2026, 12, 18, 12, 0, tzinfo=UTC)]
        central, low, confidence = forecast(array, starts, {starts[0]: (150.0, 50.0)}, 0.7)
        self.assertGreater(central[0], 150 / 1000 * 2 * 0.8 * 0.5)  # tilted panels beat horizontal in winter
        self.assertLess(low[0], central[0])
        self.assertEqual(calibrate([(1.0, 0.8)] * 3), (1.0, 0.0))
        factor, conf = calibrate([(1.0, 0.8)] * 10)
        self.assertAlmostEqual(factor, 0.8)


class WholeHouse(unittest.TestCase):
    def test_16_ev_charging_overlaps_battery_and_heating(self):
        plan = optimise(engine_inputs())
        six = slot_at(plan, "06:00")
        self.assertGreater(six["ev_kwh"], 3)
        self.assertNotEqual(six["battery"]["mode"], "cover")
        self.assertEqual(six["energy"]["discharge"], 0.0)
        self.assertFalse([f for f in plan["validation"]["findings"] if f["code"] == "battery_to_ev"])

    def test_battery_discharging_into_ev_is_blocked_by_validation(self):
        plan = optimise(engine_inputs())
        six = slot_at(plan, "06:00")
        six["battery"]["mode"] = "cover"
        six["energy"]["discharge"] = 1.0
        six["energy"]["grid_in"] -= 1.0
        result = validate(plan, plan["commands"], Context(now=NOW))
        self.assertFalse(result["eligible"])
        self.assertIn("battery_to_ev", {f["code"] for f in result["findings"]})

    def test_17_unavailable_telemetry(self):
        state = HouseState()  # no room, battery or cylinder readings
        plan = optimise(engine_inputs(state=state, hot_water_connected=False))
        self.assertTrue(plan["available"])
        self.assertEqual({s["battery"]["mode"] for s in plan["slots"]}, {"none"})
        self.assertFalse([c for c in plan["commands"] if c["device"].startswith("givenergy")])
        self.assertIsNone(plan["comfort"])
        stale = optimise(engine_inputs(state=replace(engine_inputs().state, battery_age=timedelta(hours=3))))
        self.assertIn("stale_battery", {f["code"] for f in stale["validation"]["findings"]})

    def test_energy_balances_every_half_hour(self):
        plan = optimise(engine_inputs())
        self.assertNotIn("energy_balance", {f["code"] for f in plan["validation"]["findings"]})
        for s in plan["slots"]:
            e = s["energy"]
            self.assertAlmostEqual(e["solar"] + e["discharge"] + e["grid_in"],
                                   e["load"] + e["ev"] + e["charge_grid"] + e["charge_solar"] + e["grid_out"] + e["curtailed"], places=6)

    def test_no_import_export_loops(self):
        plan = optimise(engine_inputs(intervals=intervals(solar=lambda t: 1.5 if 11 <= t.hour < 13 else 0.0)))
        for s in plan["slots"]:
            self.assertFalse(s["energy"]["charge_grid"] > 0.01 and s["energy"]["grid_out"] > 0.01)


class ValidationAndCommands(unittest.TestCase):
    def test_21_daylight_saving_days_have_correct_intervals(self):
        spring = half_hours(datetime(2027, 3, 28, 0, 0, tzinfo=UTC), 48)  # clocks go forward at 01:00 UTC
        autumn = half_hours(datetime(2026, 10, 24, 23, 0, tzinfo=UTC), 50)  # local day of 25 hours
        for starts in (spring, autumn):
            self.assertTrue(all(b - a == SLOT for a, b in zip(starts, starts[1:], strict=False)))
        local_spring = [hm(s) for s in spring]
        self.assertNotIn("01:30", local_spring)  # 01:00–02:00 local doesn't exist that day
        self.assertEqual([hm(s) for s in autumn].count("01:30"), 2)  # it happens twice in October
        ivs = [Interval(start=t, import_pence=iog(t), outdoor_c=5.0) for t in spring]
        plan = optimise(engine_inputs(intervals=ivs, now=spring[0], dispatch=()))
        self.assertNotIn("time_grid", {f["code"] for f in plan["validation"]["findings"]})

    def test_22_overnight_schedule_crosses_midnight(self):
        plan = optimise(engine_inputs())
        charge = next(c for c in plan["commands"] if c["action"] == "charge_slot")
        self.assertEqual(charge["summary"], "GivEnergy: charge slot 23:30–05:30 up to 100%")
        self.assertLess(datetime.fromisoformat(charge["start"]), datetime.fromisoformat(charge["end"]))

    def test_23_repeated_optimisation_doesnt_duplicate_commands(self):
        a, b = optimise(engine_inputs()), optimise(engine_inputs(now=NOW + timedelta(minutes=5)))
        self.assertEqual([c["key"] for c in a["commands"]], [c["key"] for c in b["commands"]])
        self.assertEqual(a["plan_id"], b["plan_id"])
        self.assertEqual(len({c["key"] for c in a["commands"]}), len(a["commands"]))

    def test_24_invalid_plan_is_not_eligible(self):
        plan = optimise(engine_inputs())
        bad = dict(plan["commands"][0], params={"value": 120, "target_pct": 120})
        result = validate(plan, [bad] + plan["commands"][1:], Context(now=NOW))
        self.assertFalse(result["eligible"])
        overlapping = [plan["commands"][0], dict(plan["commands"][0], key="x")]
        self.assertFalse(validate(plan, overlapping, Context(now=NOW))["eligible"])
        oscillating = dict(plan)
        oscillating["slots"] = [dict(s, heating={"action": "hold", "setpoint_c": 21.0 if i == 14 else 20.0})
                                for i, s in enumerate(plan["slots"])]
        result = validate(oscillating, [], Context(now=NOW))
        self.assertIn("heating_short_block", {f["code"] for f in result["findings"] if f["severity"] == "blocking"})

    def test_missing_prices_block_battery_commands(self):
        ivs = [replace(iv, import_pence=None) if i > 20 else iv for i, iv in enumerate(intervals())]
        plan = optimise(engine_inputs(intervals=ivs))
        self.assertFalse(plan["validation"]["eligible"])

    def test_25_savings_account_for_ending_stored_energy(self):
        plan = optimise(engine_inputs(intervals=intervals(36)))
        s = plan["summary"]
        self.assertAlmostEqual(s["saving_gbp"], round(s["saving_before_adjustment_gbp"] + s["stored_energy_adjustment_gbp"], 2), delta=0.011)
        # A horizon ending with the plan's battery fuller than the baseline's must credit that, not ignore it.
        self.assertGreaterEqual(plan["slots"][-1]["battery"]["soc_pct"], 10)
        if plan["slots"][-1]["battery"]["soc_pct"] > 15:
            self.assertGreater(s["stored_energy_adjustment_gbp"], 0)

    def test_heating_command_not_sent_when_already_at_target(self):
        from app.domain.optimiser.heating import Block
        ivs = classify(intervals(8))
        blocks = [Block(first=0, last=7, setpoint_c=20.5, kind="preheat", reason="r")]
        self.assertEqual(heating_commands(ivs, blocks, 20.0, current_setpoint=20.5), [])
        self.assertEqual(len(heating_commands(ivs, blocks, 20.0, current_setpoint=20.0)), 1)

    def test_hold_is_a_charge_slot_at_the_current_charge(self):
        ivs = classify(intervals(6, start=datetime(2026, 12, 18, 1, 0, tzinfo=UTC)))
        out = battery_commands(ivs, ["hold"] * 6, [None] * 6, [62.4] * 6, ["keep"] * 6)
        self.assertEqual(out[0]["params"]["target_pct"], 62)
        self.assertIn("keeps the battery's charge", out[0]["summary"])
        self.assertEqual(plan_id(out), plan_id(list(reversed(out))))


class Learning(unittest.TestCase):
    def test_cooling_rate_learned_from_heat_pump_off_spells(self):
        t0 = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
        room, outdoor, hp = [], [], []
        tau = 40.0
        from math import exp
        for day in range(5):
            start = t0 + timedelta(days=day)
            for i in range(0, 13):  # 6 hours off overnight, readings every 30 minutes
                at = start + timedelta(minutes=30 * i)
                room.append((at, 5.0 + 15.0 * exp(-(i * 0.5) / tau)))
                outdoor.append((at, 5.0))
                hp.append((at, 0.0))
            hp.append((start + timedelta(hours=7), 1500.0))
        spells = cooling_spells(room, outdoor, hp)
        self.assertGreaterEqual(len(spells), 3)
        self.assertAlmostEqual(time_constant(spells), tau, delta=2)
        learned = learn(preset("ufh", "medium"), kwh_per_hdd=3.0, days=30, heat_measured=False, cop=3.5, spells=spells)
        self.assertEqual(learned.time_constant_source, "learned")
        self.assertEqual(learned.heat_loss_source, "estimated")
        self.assertGreater(learned.confidence, 0.5)

    def test_defaults_until_history_exists(self):
        learned = learn(preset("ufh", "medium"), kwh_per_hdd=None, days=0, heat_measured=False, cop=None, spells=[])
        self.assertEqual(learned.heat_loss_source, "assumed")
        self.assertLessEqual(learned.confidence, 0.2)


class Settings(unittest.TestCase):
    def test_defaults_and_unknown_values(self):
        s = from_dict({"cycling_sensitivity": "extreme", "min_target_duration_min": 180, "made_up": 1})
        self.assertEqual(s.cycling_sensitivity, "normal")
        self.assertEqual(s.min_target_duration_min, 180)
        d = OptimiserSettings()
        self.assertEqual((d.min_target_duration_min, d.preferred_block_min, d.preferred_block_max, d.max_preheat_uplift_c,
                          d.adjustment_step_c, d.preferred_compressor_runtime_min, d.short_cycle_threshold_min,
                          d.cycling_investigation_starts_per_hour), (120, 180, 360, 1.0, 0.5, 30, 10, 3.0))
        self.assertFalse(d.optimise_weather_compensation)
        self.assertFalse(d.battery_to_ev)


if __name__ == "__main__":
    unittest.main()
