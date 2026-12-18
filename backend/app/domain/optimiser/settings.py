"""Per-household optimisation preferences.

These are optimisation preferences and monitoring thresholds, not manufacturer
safety limits. The heat pump's own anti-cycling, frost, defrost and minimum-flow
protections always apply and are never overridden.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields

HEATING_SYSTEMS = ("ufh", "radiators", "mixed")
THERMAL_MASSES = ("high", "medium", "low")
SENSITIVITIES = ("low", "normal", "high")
PRIORITIES = ("cost", "balanced", "comfort")
ROOM_INFLUENCE = ("auto", "inactive", "active")
ENGINES = ("v2", "legacy")

# Allowance in £ that one penalty point must be outweighed by before a less stable
# pattern is adopted. A decision threshold, not a cost of compressor wear.
SENSITIVITY_ALLOWANCE_GBP = {"low": 0.01, "normal": 0.03, "high": 0.08}


@dataclass(frozen=True)
class OptimiserSettings:
    engine: str = "v2"
    # Heating system and building
    heating_system: str = "ufh"
    thermal_mass: str = "medium"
    heating_zones: int | None = None  # None: count connected room thermostats
    # Heating stability
    max_preheat_uplift_c: float = 1.0
    adjustment_step_c: float = 0.5
    min_target_duration_min: int = 120
    preferred_block_min: int = 180
    preferred_block_max: int = 360
    preferred_compressor_runtime_min: int = 30
    short_cycle_threshold_min: int = 10
    cycling_investigation_starts_per_hour: float = 3.0
    cycling_sensitivity: str = "normal"
    max_efficient_flow_c: float = 40.0
    min_saving_gbp: float = 0.10
    priority: str = "balanced"
    # Heat pump (None: from Vaillant telemetry, else a conservative assumption)
    heat_pump_min_output_kw: float | None = None
    heat_pump_max_output_kw: float | None = None
    heating_curve: float | None = None
    min_flow_c: float | None = None
    max_flow_c: float | None = None
    room_influence: str = "auto"
    optimise_weather_compensation: bool = False  # never changes the curve unless turned on
    # Battery (capacity, rate and reserve stay in the comfort settings)
    battery_discharge_kw: float | None = None
    inverter_kw: float | None = None
    battery_charge_efficiency: float = 0.95
    battery_discharge_efficiency: float = 0.95
    battery_taper_from_pct: float = 90.0
    battery_to_ev: bool = False
    grid_import_limit_kw: float | None = None
    export_limit_kw: float | None = None
    # Forecasts
    solar_conservatism: float = 0.7  # share of the central solar forecast relied on for essential decisions
    solar_tilt_deg: float | None = None
    solar_azimuth_deg: float | None = None  # 180 = south
    min_forecast_confidence: float = 0.3
    need_margin_pct: float = 10.0  # extra stored energy kept for forecast error
    # Hot water
    hot_water_target_c: float | None = None  # None: the Vaillant hot water setpoint, else 50
    hot_water_min_c: float = 40.0
    cylinder_litres: float = 200.0
    dhw_boost_heat_pump_only: bool = False  # set only once it is verified that boost does not use the immersion
    # EV
    ev_charger_kw: float = 7.0
    dispatch_household_rate: bool = True  # Intelligent Octopus: smart-charge slots price the whole house cheaply

    @property
    def penalty_allowance_gbp(self) -> float:
        return SENSITIVITY_ALLOWANCE_GBP.get(self.cycling_sensitivity, SENSITIVITY_ALLOWANCE_GBP["normal"])


def from_dict(raw: dict | None) -> OptimiserSettings:
    """Settings from stored JSON, ignoring unknown keys and invalid choices."""
    raw = raw or {}
    known = {f.name for f in fields(OptimiserSettings)}
    values = {k: v for k, v in raw.items() if k in known}
    choices = {"engine": ENGINES, "heating_system": HEATING_SYSTEMS, "thermal_mass": THERMAL_MASSES,
               "cycling_sensitivity": SENSITIVITIES, "priority": PRIORITIES, "room_influence": ROOM_INFLUENCE}
    for key, allowed in choices.items():
        if key in values and values[key] not in allowed:
            values.pop(key)
    return OptimiserSettings(**values)


def to_dict(settings: OptimiserSettings) -> dict:
    return asdict(settings)
