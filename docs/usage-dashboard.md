# Usage dashboard and week-ahead forecast

## Usage (`/usage`, `GET /api/v1/energy/usage`)

Query: `period=day|week|month|year`, `date=YYYY-MM-DD` (any day in the period),
`direction=import|export`. Periods are whole Europe/London calendar periods,
clipped to now. Day returns 48 half-hours (46/50 on clock-change days); week and
month return one bar per day; year returns one bar per month.

**Peak and off-peak.** When the import tariff has a known off-peak window
(confirmed manual hours in Settings, or the dated supplier terms in
`schedules.py`), each half-hour is classed by the clock, for import and export
alike. Otherwise each day's half-hours below the midpoint of that day's price
range count as off-peak, and a single-rate day is "standard".

**Costs** use the same rates and rounding as the Costs page. Totals are withheld
when any half-hour lacks a confirmed price. Standing charge is added to import.

**EV estimate.** For each half-hour of the day, the household baseline is the
lower quartile of the last 28 days in that slot. A half-hour counts as charging
when it is at least 40% of a charger half-hour (7 kW by default, set in
Settings) above the baseline and falls in the off-peak window or a planned
smart-charge slot seen in stored dispatch snapshots. The EV share is the excess
over the baseline, priced pro rata. It is an estimate, not charger telemetry;
a heat pump running hard overnight can be counted as EV.

## Forecast (`GET /api/v1/energy/forecast`)

One Open-Meteo request (60 past days + 7 forecast days, cached hourly) supplies
daily mean temperature, shortwave radiation and sunshine duration.

**Heat pump.** Fits `kWh = base + slope × HDD` (HDD below 15.5 °C) to complete
recent days. Uses `heat_pump_electric_kwh` plugin readings (e.g. the Vaillant
plugin) when 14+ days exist, priced at the rates of the hours it ran; otherwise
whole-home import minus the EV estimate, showing only the weather-driven part,
priced at the recent home average. Withheld with a reason when there are fewer
than 14 days, too little temperature spread, or no rise in use on colder days.
The range is ±1 residual standard error. Standing charge is excluded.

**Solar.** Days are rated sunny (≥ 4 h sunshine, or near the week's best
radiation), some sun (≥ 1.5 h) or dull. Generation is calibrated from
`solar_energy_kwh` plugin readings when 7+ days exist, otherwise kWp × daily
horizontal radiation × 0.8. Value uses the recent home unit rate.
