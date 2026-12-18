"""Two-node building model with a weather-compensated heat pump.

Nodes: the emitters (screed for underfloor heating, water and steel for radiators)
and the building (air, furniture and fabric). Heat flows from the water into the
emitter node, from the emitters into the building, and from the building outside.
The emitter node gives the response delay and the residual heat after demand
drops; the building node gives how long the house can coast.

Weather compensation: the controller sets the flow temperature from the outdoor
temperature and the room target along the heating curve. With room influence
inactive, the room target only shifts the curve; it does not act like a
thermostat and does not directly start or stop the compressor. With room
influence active, the controller also stops heating once the room is above the
target. Either way the model predicts heat delivered and the share of time the
heat pump would run below its minimum output (on/off cycling), and never controls
the compressor.

All parameters carry a source (assumed, configured, learned or measured).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

SUBSTEPS = 6
ASSUMED_HEAT_LOSS_KW_PER_K = 0.15
ASSUMED_SEASONAL_COP = 3.5

# (emitter capacity kWh/K, emitter-to-room kW/K) by heating system and thermal mass, and building capacity.
EMITTERS = {
    ("ufh", "high"): (3.0, 1.0), ("ufh", "medium"): (2.0, 0.9), ("ufh", "low"): (0.8, 0.8),
    ("radiators", "high"): (0.2, 0.5), ("radiators", "medium"): (0.15, 0.5), ("radiators", "low"): (0.1, 0.45),
    ("mixed", "high"): (1.5, 0.8), ("mixed", "medium"): (1.0, 0.7), ("mixed", "low"): (0.5, 0.6),
}
BUILDING_CAPACITY = {"high": 12.0, "medium": 8.0, "low": 3.5}


@dataclass(frozen=True)
class ThermalParams:
    heat_loss_kw_per_k: float = ASSUMED_HEAT_LOSS_KW_PER_K
    building_kwh_per_k: float = 8.0
    emitter_kwh_per_k: float = 2.0
    emitter_to_room_kw_per_k: float = 0.9
    internal_gain_kw: float = 0.25
    solar_gain_share: float = 0.3  # kW of heat into the house per kW of PV output, as a proxy for sunshine
    sources: dict = field(default_factory=dict)
    confidence: float = 0.2

    @property
    def time_constant_h(self) -> float:
        return self.building_kwh_per_k / self.heat_loss_kw_per_k


def preset(heating_system: str, thermal_mass: str, heat_loss_kw_per_k: float | None = None,
           source: str = "assumed") -> ThermalParams:
    emitter = EMITTERS.get((heating_system, thermal_mass), EMITTERS[("ufh", "medium")])
    sources = {"emitter": "configured", "building_kwh_per_k": "configured",
               "heat_loss_kw_per_k": source if heat_loss_kw_per_k else "assumed"}
    return ThermalParams(heat_loss_kw_per_k=heat_loss_kw_per_k or ASSUMED_HEAT_LOSS_KW_PER_K,
                         building_kwh_per_k=BUILDING_CAPACITY.get(thermal_mass, 8.0),
                         emitter_kwh_per_k=emitter[0], emitter_to_room_kw_per_k=emitter[1], sources=sources)


@dataclass(frozen=True)
class HeatPumpParams:
    min_output_kw: float = 2.0
    max_output_kw: float = 5.0
    heating_curve: float = 0.3
    min_flow_c: float = 25.0
    max_flow_c: float = 45.0
    room_influence: str = "inactive"  # inactive, active
    carnot_share: float = 0.5
    flow_return_dt: float = 5.0
    dhw_output_kw: float = 3.5
    dhw_cop: float = 2.8
    sources: dict = field(default_factory=dict)


def flow_temperature(hp: HeatPumpParams, setpoint: float, outdoor: float) -> float:
    """Flow temperature on the heating curve. A linear approximation of the controller's curve, clamped to its limits."""
    flow = setpoint + hp.heating_curve * max(0.0, setpoint - outdoor) * 1.6 + 2.0
    return max(hp.min_flow_c, min(hp.max_flow_c, flow))


def cop(hp: HeatPumpParams, flow_c: float, outdoor_c: float) -> float:
    """Coefficient of performance from a share of the Carnot limit, with a defrost allowance near freezing."""
    lift = max(8.0, flow_c - outdoor_c + 5.0)
    value = hp.carnot_share * (flow_c + 273.15) / lift
    if -3.0 <= outdoor_c <= 5.0:
        value *= 0.92
    return max(1.5, min(6.0, value))


@dataclass
class ThermalStep:
    room_c: float
    emitter_c: float
    heat_kwh: float
    elec_kwh: float
    flow_c: float | None
    cop: float | None
    low_load_share: float  # share of the half-hour the heat pump would run below its minimum output
    demand_kw: float


@dataclass(frozen=True)
class SlotConditions:
    outdoor_c: float
    setpoint_c: float | None  # None: heating off
    dhw_minutes: float = 0.0
    open_fraction: float = 1.0  # share of heating zones open
    solar_kw: float = 0.0
    minutes: int = 30


def steady_emitter(params: ThermalParams, room_c: float, outdoor_c: float) -> float:
    """Emitter temperature that holds the room steady."""
    q = max(0.0, params.heat_loss_kw_per_k * (room_c - outdoor_c) - params.internal_gain_kw)
    return room_c + q / params.emitter_to_room_kw_per_k


def calibrate(params: ThermalParams, hp: HeatPumpParams, target_c: float, outdoor_c: float) -> float:
    """Water-to-emitter conductance (kW/K) so the curve holds the target at this outdoor temperature.

    Assumes the installer tuned the curve for the house, which is what keeps the room near the target with
    room influence off. Returns a conductance bounded so a badly set curve can't make the model explode.
    """
    q = max(0.05, params.heat_loss_kw_per_k * (target_c - outdoor_c) - params.internal_gain_kw)
    emitter = steady_emitter(params, target_c, outdoor_c)
    water = flow_temperature(hp, target_c, outdoor_c) - hp.flow_return_dt / 2
    return q / max(0.5, water - emitter)


def simulate(params: ThermalParams, hp: HeatPumpParams, room_c: float, conditions: list[SlotConditions], *,
             conductance: float, emitter_c: float | None = None) -> list[ThermalStep]:
    """Room and emitter temperature, heat and electricity per half-hour."""
    first = conditions[0].outdoor_c if conditions else 5.0
    emitter = emitter_c if emitter_c is not None else steady_emitter(params, room_c, first)
    room = room_c
    out = []
    for c in conditions:
        dt = c.minutes / 60 / SUBSTEPS
        heat = elec = low = demand_sum = 0.0
        flow = cop_now = None
        heating_share = max(0.0, 1 - c.dhw_minutes / c.minutes)
        for _ in range(SUBSTEPS):
            q = 0.0
            if c.setpoint_c is not None and heating_share > 0:
                flow = flow_temperature(hp, c.setpoint_c, c.outdoor_c)
                water = flow - hp.flow_return_dt / 2
                q = max(0.0, conductance * max(0.05, c.open_fraction) * (water - emitter))
                if hp.room_influence == "active" and room > c.setpoint_c + 0.3:
                    q = 0.0
                q = min(q, hp.max_output_kw) * heating_share
                cop_now = cop(hp, flow, c.outdoor_c)
                if 0 < q < hp.min_output_kw:
                    low += 1 / SUBSTEPS
            demand_sum += q
            to_room = params.emitter_to_room_kw_per_k * (emitter - room)
            loss = params.heat_loss_kw_per_k * (room - c.outdoor_c)
            gains = params.internal_gain_kw + params.solar_gain_share * c.solar_kw
            emitter += (q - to_room) * dt / params.emitter_kwh_per_k
            room += (to_room - loss + gains) * dt / params.building_kwh_per_k
            heat += q * dt
            if q > 0 and cop_now:
                elec += q * dt / cop_now
        out.append(ThermalStep(room_c=room, emitter_c=emitter, heat_kwh=heat, elec_kwh=elec, flow_c=flow, cop=cop_now,
                               low_load_share=low, demand_kw=demand_sum / SUBSTEPS))
    return out


def hours_to_drop(params: ThermalParams, room_c: float, outdoor_c: float, drop_c: float, emitter_c: float | None = None,
                  cap_hours: float = 48) -> float:
    """Hours with no heat before the room falls by ``drop_c``: how long the house can coast."""
    conditions = [SlotConditions(outdoor_c=outdoor_c, setpoint_c=None)] * int(cap_hours * 2)
    steps = simulate(params, HeatPumpParams(), room_c, conditions, conductance=0.0, emitter_c=emitter_c)
    for i, step in enumerate(steps):
        if step.room_c <= room_c - drop_c:
            return (i + 1) / 2
    return cap_hours


def with_heat_loss(params: ThermalParams, kw_per_k: float, source: str, confidence: float) -> ThermalParams:
    return replace(params, heat_loss_kw_per_k=kw_per_k, sources={**params.sources, "heat_loss_kw_per_k": source},
                   confidence=confidence)
