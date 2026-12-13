# Native EV Charging page

`/ev-charging` uses the existing navigation shell, car icon, typography, card
tokens, chart component, disclosures and responsive layout. Four headline cards
remain on Costs, with average/day incorporated into net cost. Costs links to EV
Charging with the same date/query filters. Both pages share `CostPeriodControls`
and the authenticated Octopus overview endpoint, including backend-defined
London date bounds and equivalent prior periods.

The overview's `ev` read model reuses discovered devices and stored dispatches.
Only the selected ELECTRIC_VEHICLES device's fresh plan is shown; stale (>10 min),
disconnected and mismatched-device plans are suppressed. Planned kWh is labelled
API-reported, never treated as measured session energy. The timeline is keyboard
operable, with duration-weighted slots and explicit full timestamps; gaps are
not drawn to scale. Plans are upcoming, independent of historical date filters.

Historical EV energy/cost, monthly totals, session history and comparisons are
unavailable in this integration. Their sections explain this rather than using
whole-house off-peak readings or planned charging as proxies. The existing chart
component is reused when a future verified EV chart series is supplied. No new
charger control, vehicle authentication or speculative session source is added.

Whole-home remains whole-home because no defensible EV/heat-pump allocation can
be subtracted. It is not relabelled Other household use until such an exclusive
partition exists. Solar avoided costs are distinct from export income. EV
summaries never add expenditure to or subtract it from whole-home net totals.

Changed: frontend EvCharging, CostPeriodControls, History, EnergyDashboard,
routing, main and octopus styles; backend octopus_platform ev and service.
Tests cover plan isolation, stale/disconnected data, no plan-to-session/cost
conversion, native route/date retention, four-card layout and timeline selection.
The browser's authenticated visual check requires a signed-in session.
