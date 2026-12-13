"""Shared reading vocabulary so cost and dashboard code works for any vendor.

Use these names where they fit. Anything vendor-specific goes under
``x-<plugin-short-name>-<metric>``; the core stores it but does not interpret it.
Power is instantaneous (W), energy is accumulated over the reading's interval (kWh).
"""

STANDARD_METRICS: dict[str, str] = {
    # Solar and battery
    "solar_power_w": "W", "solar_energy_kwh": "kWh",
    "battery_soc_pct": "%", "battery_power_w": "W",  # positive = discharging
    "battery_charge_kwh": "kWh", "battery_discharge_kwh": "kWh",
    # Grid and home
    "grid_power_w": "W",  # positive = importing
    "grid_import_kwh": "kWh", "grid_export_kwh": "kWh",
    "home_power_w": "W", "home_energy_kwh": "kWh",
    # Heat pump and heating
    "heat_pump_electric_power_w": "W", "heat_pump_electric_kwh": "kWh", "heat_pump_heat_kwh": "kWh",
    "flow_temp_c": "°C", "return_temp_c": "°C", "outdoor_temp_c": "°C",
    "room_temp_c": "°C", "room_setpoint_c": "°C",
    "dhw_temp_c": "°C", "dhw_setpoint_c": "°C",
    # Switchable loads
    "plug_on": "", "plug_power_w": "W", "plug_energy_kwh": "kWh",
}


def is_valid_metric(name: str) -> bool:
    if name in STANDARD_METRICS:
        return True
    if not name.startswith("x-") or len(name) > 120:
        return False
    return all(part and part.replace("_", "").isalnum() for part in name[2:].split("-"))
