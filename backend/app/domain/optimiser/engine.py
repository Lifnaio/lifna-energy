"""Run the optimiser: forecast, simulate, choose, validate, cost.

Order of work for one plan:

1. classify the half-hours (cheap, reliable, household or EV-only rate);
2. decide hot water (the minutes it takes from space heating);
3. plan heating against grid prices, then plan the battery for the resulting load;
4. re-plan heating against the *marginal* price of electricity (stored battery
   energy where the battery will cover the house, the grid price elsewhere), then
   re-plan the battery: the house is optimised as one system;
5. generate commands with stable keys and validate the whole plan;
6. cost the plan and a baseline from the same forecasts and starting state,
   adjusting for the energy left in the battery and the building at the end so
   that savings aren't flattered by running stores down.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any
from datetime import datetime, timedelta

from . import battery as bat
from .arbitrage import DEFAULT_WEAR_PENCE, ExportHours, night_export_check
from . import commands as cmd
from .heating import HeatingPlan, heating_hours, plan_heating, season_for
from .hot_water import Cylinder, plan_hot_water
from .settings import OptimiserSettings
from .tariff import Interval, classify, hm, span
from .thermal import HeatPumpParams, ThermalParams, cop
from .validation import Context, validate


@dataclass(frozen=True)
class HouseState:
    room_c: float | None = None
    room_age: timedelta | None = None
    battery_soc_pct: float | None = None
    battery_age: timedelta | None = None
    current_setpoint_c: float | None = None
    zones_total: int = 0
    zones_calling: int | None = None
    cylinder_c: float | None = None
    cylinder_target_c: float | None = None
    quick_veto_active: bool = False
    manual_override: str | None = None


@dataclass(frozen=True)
class EngineInputs:
    now: datetime
    intervals: list[Interval]
    comfort: Any  # domain.planner.ComfortSettings
    settings: OptimiserSettings = field(default_factory=OptimiserSettings)
    state: HouseState = field(default_factory=HouseState)
    dispatches: tuple = ()
    thermal: ThermalParams = field(default_factory=ThermalParams)
    heat_pump: HeatPumpParams = field(default_factory=HeatPumpParams)
    battery: bat.BatterySpec | None = None
    hot_water_connected: bool = False
    forecast_available: bool = True
    forecast_confidence: float = 0.5
    observed_cycling: dict | None = None
    notes: tuple = ()
    model_notes: tuple = ()
    sources: dict = field(default_factory=dict)
    # For the night export check: the household's own export hours (None picks them) and battery wear per kWh.
    night_export_hours: ExportHours | None = None
    battery_wear_pence: float = DEFAULT_WEAR_PENCE


def _marginal(intervals: list[Interval], plan: bat.BatteryPlan | None, spec: bat.BatterySpec | None) -> list[float]:
    """Pence per extra kWh: the grid price, or the cost of stored energy where the battery covers the house."""
    prices = [iv.import_pence if iv.import_pence is not None else 0.0 for iv in intervals]
    if plan is None or spec is None:
        return prices
    out, stored_cost = [], None
    for i, _iv in enumerate(intervals):
        if plan.modes[i] == "charge":
            stored_cost = prices[i] / (spec.charge_efficiency * spec.discharge_efficiency)
        r = plan.results[i]
        if plan.modes[i] == "cover" and stored_cost is not None and r.grid_in < 0.01 and r.soc_pct > spec.reserve_pct + 2:
            out.append(min(prices[i], stored_cost))
        else:
            out.append(prices[i])
    return out


def _predicted_cycling(h: HeatingPlan, hp: HeatPumpParams, open_fraction: float, sources: dict) -> dict:
    heating = [s for s in h.steps if s.heat_kwh > 0.02]
    if not heating:
        return {"risk": "low", "source": "predicted", "text": "Little or no space heating is predicted."}
    low_share = sum(s.low_load_share for s in heating) / len(heating)
    assumed = sources.get("min_output") != "configured"
    note = " (minimum output is an assumption)" if assumed else ""
    if low_share > 0.5 or open_fraction < 0.35:
        return {"risk": "high", "source": "predicted", "low_load_share": round(low_share, 2),
                "text": f"Heat demand is below the heat pump's minimum output for {low_share:.0%} of heating time{note}; "
                        "expect on/off cycling. Keeping zones open and targets steady helps."}
    if low_share > 0.2 or open_fraction < 0.6:
        return {"risk": "medium", "source": "predicted", "low_load_share": round(low_share, 2),
                "text": f"Demand is below minimum output for {low_share:.0%} of heating time{note}."}
    return {"risk": "low", "source": "predicted", "low_load_share": round(low_share, 2),
            "text": "Demand stays above the heat pump's minimum output, so long steady runs are expected."}


def optimise(inputs: EngineInputs) -> dict:
    s, c = inputs.settings, inputs.comfort
    raw = list(inputs.intervals)
    if not raw or all(iv.import_pence is None for iv in raw):
        return {"available": False, "mode": "practice", "engine": "v2",
                "message": "The planner needs Octopus prices for the next day. Check the Octopus connection in Settings."}
    intervals = classify(raw, list(inputs.dispatches), tuple(c.events), s.ev_charger_kw)
    n = len(intervals)
    st = inputs.state
    target, band = c.target_c, c.band_c
    season = season_for(intervals, st.room_c, target, band, c.season)
    season_reason = {"heating": "Heating season.", "off": "Mild weather: no heating needed.",
                     "cooling": "Cooling season: the heat pump keeps your cooling target; pre-cooling isn't planned by this optimiser yet."}[season]

    # Zones: share open, from room thermostats calling for heat, if any are connected.
    zones = s.heating_zones or st.zones_total
    open_fraction = 1.0
    if zones and st.zones_calling is not None:
        open_fraction = max(0.0, min(1.0, st.zones_calling / zones))

    # Hot water.
    cyl = Cylinder(litres=s.cylinder_litres, temp_c=st.cylinder_c,
                   target_c=s.hot_water_target_c or st.cylinder_target_c or 50.0, min_c=s.hot_water_min_c,
                   daily_draw_kwh=max(1.0, c.hot_water_kwh * inputs.heat_pump.dhw_cop * 0.8),
                   output_kw=inputs.heat_pump.dhw_output_kw, cop=inputs.heat_pump.dhw_cop,
                   boost_heat_pump_only=s.dhw_boost_heat_pump_only)
    hw = plan_hot_water(cyl, intervals, inputs.hot_water_connected)
    dhw_elec = [m / 60 * cyl.output_kw / cyl.cop for m in hw.minutes]

    setback = (c.setback_start, c.setback_end, c.setback_c) if c.setback_enabled else None
    hp = inputs.heat_pump
    manual_hold = 4 if st.manual_override or st.quick_veto_active else 0
    heating_season = "heating" if season == "heating" else "off"

    def heat(prices):
        return plan_heating(intervals, params=inputs.thermal, hp=hp, settings=s, target_c=target, band_c=band,
                            room_c=st.room_c, prices=prices, dhw_minutes=hw.minutes, open_fraction=open_fraction,
                            setback=setback, season=heating_season, manual_hold_until=manual_hold)

    has_battery = inputs.battery is not None and st.battery_soc_pct is not None
    spec = inputs.battery

    def battery_for(h: HeatingPlan):
        loads = [iv.base_kwh + h.steps[i].elec_kwh + dhw_elec[i] for i, iv in enumerate(intervals)]
        if not has_battery:
            return loads, None
        return loads, bat.plan_battery(spec, st.battery_soc_pct, intervals, loads, allow_battery_to_ev=s.battery_to_ev,
                                       need_margin_pct=s.need_margin_pct, export_limit_kw=s.export_limit_kw)

    h1 = heat(_marginal(intervals, None, None))
    _, b1 = battery_for(h1)
    h = heat(_marginal(intervals, b1, spec))
    loads, bp = battery_for(h)

    # Simulate grid flows (no battery: everything from the grid).
    if bp is None:
        results = [bat.SlotResult(soc_pct=0.0, grid_in=max(0.0, loads[i] + iv.ev_kwh - iv.solar_kwh),
                                  grid_out=max(0.0, iv.solar_kwh - loads[i] - iv.ev_kwh)) for i, iv in enumerate(intervals)]
        modes, targets, battery_reasons = ["none"] * n, [None] * n, ["No battery reading, so the house is planned from the grid."] * n
    else:
        results, modes, targets, battery_reasons = bp.results, bp.modes, bp.targets, bp.reasons

    # Baseline: steady heating, the same hot water, battery in its default self-use mode (no timed grid charging).
    base_heat = h.baseline
    base_loads = [iv.base_kwh + base_heat.steps[i].elec_kwh + dhw_elec[i] for i, iv in enumerate(intervals)]
    if has_battery:
        soc, base_results = st.battery_soc_pct, []
        for i, iv in enumerate(intervals):
            r = bat.simulate_slot(spec, soc, "cover", load_kwh=base_loads[i], solar_kwh=iv.solar_kwh, ev_kwh=iv.ev_kwh,
                                  minutes=iv.minutes, export_limit_kw=s.export_limit_kw)
            base_results.append(r)
            soc = r.soc_pct
    else:
        base_results = [bat.SlotResult(soc_pct=0.0, grid_in=max(0.0, base_loads[i] + iv.ev_kwh - iv.solar_kwh),
                                       grid_out=max(0.0, iv.solar_kwh - base_loads[i] - iv.ev_kwh)) for i, iv in enumerate(intervals)]

    def cost(rows):
        return sum(r.grid_in * (iv.import_pence or 0.0) - r.grid_out * (iv.export_pence or 0.0)
                   for r, iv in zip(rows, intervals, strict=False)) / 100

    plan_cost, base_cost = cost(results), cost(base_results)
    # Value what's left in the stores at the end at what it would cost to replace in the next reliable cheap power.
    cheap = min((iv.import_pence for iv in intervals if iv.reliable_cheap and iv.import_pence is not None),
                default=min(iv.import_pence for iv in intervals if iv.import_pence is not None))
    stored_adj = 0.0
    if has_battery:
        stored_adj = (spec.kwh(results[-1].soc_pct) - spec.kwh(base_results[-1].soc_pct)) / spec.charge_efficiency * cheap / 100
    end_out = intervals[-1].outdoor_c if intervals[-1].outdoor_c is not None else 5.0
    end_cop = cop(hp, 30.0, end_out)
    p_end, b_end = h.steps[-1], base_heat.steps[-1]
    heat_diff = ((p_end.room_c - b_end.room_c) * inputs.thermal.building_kwh_per_k
                 + (p_end.emitter_c - b_end.emitter_c) * inputs.thermal.emitter_kwh_per_k)
    thermal_adj = heat_diff / end_cop * cheap / 100 if season == "heating" else 0.0
    saving = base_cost - plan_cost + stored_adj + thermal_adj

    # Commands.
    predicted = [r.soc_pct for r in results]
    commands: list[dict] = []
    if bp is not None:
        commands += cmd.battery_commands(intervals, modes, targets, predicted, battery_reasons)
    if season == "heating":
        commands += cmd.heating_commands(intervals, h.blocks, target, st.current_setpoint_c)
    commands += cmd.hot_water_commands(intervals, hw.minutes, hw.command, hw.reason,
                                       {d["at"]: d["text"] for d in hw.decisions if d.get("at")})
    pid = cmd.plan_id(commands)
    for item in commands:
        item["plan_id"] = pid

    # Slots.
    out_slots = []
    for i, iv in enumerate(intervals):
        r, step = results[i], h.steps[i]
        reasons = [b.reason for b in h.blocks if b.first <= i <= b.last][:1] + [battery_reasons[i]]
        if hw.minutes[i] > 0:
            reasons.append(next((x["reason"] for x in commands if x["device"] == "vaillant:hot_water"
                                 and x["start"] <= iv.start.isoformat() < x["end"]), hw.reason))
        out_slots.append({
            "start": iv.start.isoformat(), "end": iv.end.isoformat(),
            "level": "cheap" if iv.cheap else "standard" if iv.import_pence is not None else "unknown",
            "reliable": iv.reliable, "price_source": iv.price_source, "event": iv.event,
            "import_pence": iv.import_pence, "export_pence": iv.export_pence, "outdoor_c": iv.outdoor_c,
            "solar_kwh": round(iv.solar_kwh, 2), "solar_low_kwh": round(iv.solar_low_kwh, 2), "ev_kwh": round(iv.ev_kwh, 2),
            "load_kwh": round(loads[i], 2), "heat_pump_kwh": round(step.elec_kwh, 3), "hot_water_kwh": round(dhw_elec[i], 3),
            "battery": {"mode": modes[i], "target_pct": targets[i], "soc_pct": round(r.soc_pct) if bp is not None else None},
            "heating": {"action": {"steady": "hold", "event": "coast"}.get(h.kinds[i], h.kinds[i]), "setpoint_c": h.setpoints[i]},
            "room_c": round(step.room_c, 2), "flow_c": round(step.flow_c, 1) if step.flow_c is not None else None,
            "hot_water": hw.minutes[i] > 0, "cylinder_c": round(hw.temps[i], 1) if hw.temps[i] is not None else None,
            "grid_import_kwh": round(r.grid_in, 3), "grid_export_kwh": round(r.grid_out, 3),
            "cost_gbp": round((r.grid_in * (iv.import_pence or 0) - r.grid_out * (iv.export_pence or 0)) / 100, 3),
            "energy": {"solar": iv.solar_kwh, "discharge": r.discharge, "grid_in": r.grid_in, "load": loads[i], "ev": iv.ev_kwh,
                       "charge_grid": r.charge_grid, "charge_solar": r.charge_solar, "grid_out": r.grid_out, "curtailed": r.curtailed},
            "reasons": [x for x in reasons if x],
        })

    windows = []
    if bp is not None:
        for w in bp.windows:
            windows.append({"start": intervals[w.first].start.isoformat(), "end": intervals[w.last].end.isoformat(),
                            "when": span(intervals[w.first].start, intervals[w.last].end), "reliable": w.reliable,
                            "required_pct": w.required_pct, "target_pct": w.target_pct, "achievable_pct": w.achievable_pct,
                            "start_pct": round(w.start_pct, 1), "need_kwh": w.need_kwh, "feasible": w.feasible,
                            "deadline_local": hm(intervals[w.last].end), "reason": w.reason})

    # Actions for the page and for battery control (which reads charge and export windows).
    actions: list[dict] = []
    for item in commands:
        start, end = datetime.fromisoformat(item["start"]), datetime.fromisoformat(item["end"])
        when = span(start, end)
        if item["device"] == "givenergy:battery":
            charge = item["action"] == "charge_slot"
            held = charge and "keeps" in item["summary"]
            title = ("Keep the battery's charge" if held else f"Charge the battery to {item['params']['target_pct']:.0f}%") if charge \
                else "Export from the battery"
            actions.append({"kind": "battery", "mode": "charge" if charge else "export", "hold": held,
                            "target_pct": item["params"].get("target_pct"), "start": item["start"], "end": item["end"],
                            "when": when, "title": title, "reason": item["reason"]})
        elif item["device"] == "vaillant:zones":
            actions.append({"kind": "heating", "mode": next((b.kind for b in h.blocks if intervals[b.first].start == start), "hold"),
                            "start": item["start"], "end": item["end"], "when": when, "setpoint_c": item["params"]["value"],
                            "title": f"Room target {item['params']['value']:.1f}°", "reason": item["reason"]})
        else:
            actions.append({"kind": "hot_water", "mode": "heat", "start": item["start"], "end": item["end"], "when": when,
                            "title": "Heat hot water", "reason": item["reason"]})
    actions.sort(key=lambda a: (a["start"], a["kind"]))

    # Explanations.
    decisions = list(h.decisions)
    reheats = [d for d in hw.decisions if d.get("code") == "reheat"]
    if len(reheats) > 1:
        times = ", ".join(c["summary"].split("window ")[-1].split(" (")[0] for c in commands if c["device"] == "vaillant:hot_water")
        decisions.append({"kind": "hot_water", "code": "reheat", "at": reheats[0]["at"],
                          "text": f"Hot water reheats {len(reheats)} times ({times}), each only when the cylinder is predicted "
                                  "to run low, by normal heat pump production."})
    else:
        decisions += list(hw.decisions)
    for w in windows:
        if w["target_pct"]:
            decisions.append({"kind": "battery", "code": "charge" if w["feasible"] else "charge_short", "at": w["start"], "text": w["reason"]})
    if bp is not None:
        for i, iv in enumerate(intervals):
            if iv.opportunistic_cheap:
                decisions.append({"kind": "battery", "code": "opportunistic", "at": iv.start.isoformat(), "text": battery_reasons[i]})
                break
        low_solar = sum(iv.solar_low_kwh for iv in intervals[:48]) < 1.0 and sum(iv.solar_kwh for iv in intervals[:48]) > 0
        if low_solar and any(w["target_pct"] >= 90 for w in windows):
            decisions.append({"kind": "battery", "code": "low_solar", "text": "Charging high overnight because the solar forecast for tomorrow is low."})

    cycling = {"predicted": _predicted_cycling(h, hp, open_fraction, inputs.sources), "observed": inputs.observed_cycling}
    deadline = next((w for w in (bp.windows if bp else []) if w.target_pct), None)
    depletion = bat.depletion_index(bp, spec, deadline.deadline) if bp is not None and deadline else None
    rooms = [x["room_c"] for x in out_slots]
    summary = {
        "cost_gbp": round(plan_cost, 2), "baseline_gbp": round(base_cost, 2), "saving_gbp": round(saving, 2),
        "saving_before_adjustment_gbp": round(base_cost - plan_cost, 2),
        "stored_energy_adjustment_gbp": round(stored_adj + thermal_adj, 2),
        "import_kwh": round(sum(r.grid_in for r in results), 1), "export_kwh": round(sum(r.grid_out for r in results), 1),
        "baseline_import_kwh": round(sum(r.grid_in for r in base_results), 1),
        "battery_losses_kwh": round(sum(r.losses for r in results), 2),
        "heating_kwh": round(sum(st_.elec_kwh for st_ in h.steps), 1), "hot_water_kwh": round(sum(dhw_elec), 1),
        "solar_kwh": round(sum(iv.solar_kwh for iv in intervals), 1),
        "ending_soc_pct": round(results[-1].soc_pct) if bp is not None else None,
        "soc_at_end_of_cheap_pct": round(results[deadline.deadline - 1].soc_pct) if deadline else None,
        "cheap_ends_at": intervals[deadline.last].end.isoformat() if deadline else None,
        "battery_depleted_at": intervals[depletion].start.isoformat() if depletion is not None else None,
        "room_min_c": round(min(rooms), 1), "room_max_c": round(max(rooms), 1),
        "heating_hours": heating_hours(h.steps), "target_changes": int(h.chosen.penalties.get("target_changes", 0)),
        "penalty_points": round(h.chosen.points, 2), "baseline_penalty_points": round(h.baseline.points, 2),
        "penalties": h.chosen.penalties,
        "baseline": "Steady heating at your target, the same hot water, and the battery in its normal self-use mode with no timed grid charging.",
    }
    # Night export: would exporting the battery overnight and charging either side pay? An evaluation only.
    night_export = None
    if bp is not None:
        night_export = night_export_check(spec, st.battery_soc_pct, intervals, loads, modes, targets, results,
                                          export_limit_kw=s.export_limit_kw, wear_pence=inputs.battery_wear_pence,
                                          hours=inputs.night_export_hours)
    confidence = round(min(1.0, 0.25 + 0.35 * inputs.thermal.confidence + 0.25 * inputs.forecast_confidence
                           + (0.15 if has_battery and (st.battery_age or timedelta()) <= timedelta(minutes=30) else 0.0)), 2)
    plan = {
        "available": True, "mode": "practice", "engine": "v2", "plan_id": pid, "generated_at": inputs.now.isoformat(),
        "from": intervals[0].start.isoformat(), "to": intervals[-1].end.isoformat(), "horizon_hours": n / 2,
        "season": season, "season_reason": season_reason, "night_export": night_export,
        "comfort": None if st.room_c is None or season == "off" else {
            "room_c": st.room_c, "target_c": target, "band_c": band,
            "state": "comfortable" if abs(st.room_c - target) <= band else ("warm" if st.room_c > target else "cool")},
        "settings": {"target_c": target, "band_c": band, "cooling_target_c": c.cooling_target_c},
        "summary": summary, "confidence": confidence, "battery_windows": windows, "cycling": cycling,
        "heating_blocks": [{"start": intervals[b.first].start.isoformat(), "end": intervals[b.last].end.isoformat(),
                            "when": span(intervals[b.first].start, intervals[b.last].end), "setpoint_c": b.setpoint_c,
                            "kind": b.kind, "reason": b.reason} for b in h.blocks],
        "heating_candidates": [{"name": x.name, "cost_gbp": round(x.cost_gbp, 2), "points": round(x.points, 2),
                                "comfort_ok": x.comfort_ok} for x in sorted(h.considered, key=lambda x: x.cost_gbp)[:5]],
        "decisions": decisions, "actions": actions,
        "highlights": [a for a in actions], "slots": out_slots,
        "commands": commands,
        "zones": {"total": zones, "calling": st.zones_calling, "open_fraction": round(open_fraction, 2)},
        "heat_pump": {"room_influence": hp.room_influence, "heating_curve": hp.heating_curve, "min_flow_c": hp.min_flow_c,
                      "max_flow_c": hp.max_flow_c, "min_output_kw": hp.min_output_kw, "sources": dict(hp.sources)},
        "house_model": {"heat_loss_w_per_k": round(inputs.thermal.heat_loss_kw_per_k * 1000), "time_constant_h": round(inputs.thermal.time_constant_h, 1),
                        "sources": dict(inputs.thermal.sources), "confidence": inputs.thermal.confidence, "notes": list(inputs.model_notes),
                        "kwh_per_degree_day": round(inputs.thermal.heat_loss_kw_per_k * 24 / 3.5, 2),
                        "source": inputs.thermal.sources.get("heat_loss_kw_per_k", "assumed"), "days_used": 0},
        "notes": list(inputs.notes),
        "message": "Practice mode: this is what lifnaEnergy would do. Nothing is sent to your battery, heat pump or EV charger.",
    }
    ctx = Context(now=inputs.now, battery_reserve_pct=spec.reserve_pct if spec else 0.0, battery_soc_age=st.battery_age,
                  room_age=st.room_age, prices_known=sum(1 for iv in raw if iv.import_pence is not None), slots=n,
                  forecast_available=inputs.forecast_available, forecast_confidence=inputs.forecast_confidence,
                  min_forecast_confidence=s.min_forecast_confidence, target_c=target, band_c=band,
                  min_target_duration_min=s.min_target_duration_min, battery_to_ev=s.battery_to_ev,
                  grid_import_limit_kw=s.grid_import_limit_kw, export_limit_kw=s.export_limit_kw,
                  manual_override=st.manual_override,
                  hot_water_min_c=cyl.cold_c + (cyl.min_c - cyl.cold_c) * cyl.stratification)
    plan["validation"] = validate(plan, commands, ctx)
    plan["would_send"] = [{**item, "state": "simulated"} for item in commands]
    return plan


def with_slots(inputs: EngineInputs, intervals: list[Interval]) -> EngineInputs:
    return replace(inputs, intervals=intervals)
