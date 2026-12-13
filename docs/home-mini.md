# Home Mini live grid monitoring

## Verified API support — 15 October 2026

Production GraphQL introspection and authenticated requests using the configured
account confirmed `smartMeterTelemetry(deviceId: String!)`. Omitting range
arguments retrieves the latest available sample, not necessarily an instantaneous
reading. The device ID is the ESME's EUI64, discovered via the selected import
MPAN's active meter → `smartImportElectricityMeter.deviceId`; it is not the EV
device ID used for dispatches. One commissioned electricity device matched.

Schema field meanings:

- `readAt`: source timestamp (grouped queries use bucket timestamps).
- `consumption` and `export`: cumulative energy counters in Wh.
- `demand`: meter demand in W; signed export interpretation was not established.
- `consumptionDelta`: Wh between this and the next reading; null in the latest
  live probe. It is not used to invent power or billing energy.

Live latest probe: 424 W demand, source timestamp eight seconds old. Export
counter was present. A separate five-minute TEN_SECONDS query returned 29 samples
with rising import counters and a stable export counter. Positive export flow
has not yet been observed; availability of an export counter is verified, not a
claim that the home was exporting during the test.

The deployed shared job subsequently collected two samples 62 seconds apart and
normalised them to 0.465 kW average import and 0.000 kW average export. This
verified discovery, authentication, persistence, scheduling and conversion end
to end without reimporting historical readings. Backend: 100 tests passed;
frontend: 28 tests passed; TypeScript/production build passed. Authenticated UI
visual verification still requires a signed-in browser session.

Official reference: https://docs.octopus.energy/graphql/reference/queries/

## Normalisation and scope

The display uses consecutive **ungrouped latest samples**, not grouped averages.
Counters are converted Wh→kWh and differences divided by elapsed hours to give
interval-average kW. Import and export are independent. Negative counter deltas,
missing counters, future timestamps and intervals over 180 seconds do not produce
power values. Duplicate timestamps are upserted. Source timestamps and counters
are retained in a bounded three-hour/180-sample snapshot.

The grid-flow contract has source, scope, timestamp, quality, interval bounds,
power basis and nullable import/export kW. Future solar, battery, heat pump or EV
adapters must use distinct scopes and explicit measured/estimated provenance.
Their flows must not be added to grid counters as additional billed energy.

No telemetry is inserted into historical readings/rates or cost calculations.
Today's kWh and cost display comes from the existing Home dashboard's supplier
history snapshot, with its sync timestamp and partial-data label. It can lag live
telemetry. No live tariff cost or full-day counter extrapolation is fabricated.

## Scheduling and safety

- Existing household credentials, token refresh, safe transport and database
  leases are reused. Device IDs stay server-side.
- A browser POST renews interest for 180 seconds and schedules the existing
  shared job; it never advances an existing due time or resets backoff.
- Supplier requests run no more frequently than 60 seconds after completion.
  Multiple browser sessions share the same cache and job lease.
- Browser GETs read cached snapshots every 15 seconds. Hidden/unmounted pages
  stop polling; supplier polling ceases when no interest remains.
- Provider failures use exponential backoff, respecting Retry-After; unsupported
  devices get a minimum 15-minute retry. GraphQL rate-limit code KT-GB-4042 is
  treated as rate limiting, not successful empty data.
- Current power is hidden after 180 seconds or on an API failure. Older chart
  samples remain explicitly historical. No equipment controls are issued.

## Limitations

Two fresh readings are required, normally about a minute apart. This is not
instantaneous power or individual-device telemetry. Multiple active electricity
devices are treated as ambiguous rather than silently choosing one. Device
discovery refreshes daily and on relevant unsupported-device errors.

Tests cover unit conversion, counter resets/gaps, missing export, device scoping,
staleness/disconnection, authentication, shared refresh scheduling and rate-limit
backoff, alongside existing token-renewal tests and historical regressions.
