# Octopus Energy integration

Official REST and GraphQL APIs, reviewed 15 October 2026. Independent of Octopus
Energy. Home Assistant and paid AI services are not required. Observation only:
no Boost, target changes, readiness changes, event enrolment or equipment commands.

## Connect

Open Settings → Integrations → Octopus Energy (stable URL:
`/settings/integrations/octopus`). Obtain a customer API key from
[Octopus Developer settings](https://octopus.energy/dashboard/new/accounts/personal-details/api-access/).
Enter that key and your account number in the form, never in chat or source files.
Test without saving, then save. A failed replacement leaves the existing key intact.
A single active property is selected automatically; multiple properties require
your selection. Review import/export meter suffixes and select the correct
registered EV/charger. Optional device access does not block billing ingestion.

Confirm payment method, billing arrangement and (for day/night resources) household
off-peak hours and their effective date against your account terms. No hours,
prices, regions, meter IDs or household identifiers are defaulted in the code.
Disconnect removes the encrypted key and stops future sync; historical records
remain local for export/backup. Connecting a different supplier account requires
a separate local household account to avoid mixing or deleting historical records.

## Storage and jobs

Migration 0003 adds composite household/kind/key records and durable leased jobs.
Each local login account is currently one household; a hosted membership/role
system is not implemented. Provider credentials, caches, jobs, readings, rates,
dispatches and plans are scoped by that account ID. Global environment credentials
are not shared across accounts by this integration. Existing encrypted form
credentials are enrolled by the worker. Environment-only users must connect using
the form. Managed hosted deployment is not certified or published.

The server makes the most recent seven days available first. Settings offers three
months, twelve calendar months (the selected default), a custom inclusive local date
range, or all available history. The user starts the historical import explicitly.
All available is bounded by occupancy-adjusted customer agreements, not the public
catalogue or a promise of unlimited supplier retention. The regular sync rechecks a seven-day
overlap for delayed/corrected intervals (configurable 1–30). Meter polling defaults
to hourly (15 minutes–24 hours configurable). UTC bounds and trusted-host pagination
are mandatory. Readings are upserted by meter point, serial and interval start;
rate history retains validity periods, VAT-inclusive/exclusive prices and provenance.

The scheduler works without an open browser. Single-household leases prevent
duplicate workers/configuration changes during ingestion. Leases are renewed
between requests and recover after 120 seconds if a process dies. Work is bounded
to one job at a time per process. Failures back off exponentially (up to six hours),
respect numeric Retry-After, and include jitter. Manual refresh cannot bypass a
failed-job backoff; a successful meter sync has a 60-second refresh cooldown.
Per-request timeouts are 15 seconds. History runs in seven-local-day batches, newest
first. Each batch checkpoints independently in household-scoped storage. A restart
replays only the unfinished batch; interval upserts prevent duplicates. Pause/cancel
is cooperative at the batch boundary, retains imported records, and can be resumed.
Retry requeues failed batches and batches with missing readings or failed rate
resources without discarding completed ranges; provider backoff still applies.
Changing the selected property pauses an old property's history job.

The verified REST guide documents 100-record pages (consumption and rates). Requests
use 100 and follow trusted `next` URLs; there is no assumed 25,000-record maximum.
Consumption endpoint overlap is filtered to explicit half-open UTC windows and
deduplicated. Original interval timestamps and raw precision are retained alongside
normalised UTC timestamps. Local midnight is converted through Europe/London before
batching, including DST. Missing/rate-gap counts and actual retrieved bounds are
visible under **Imported ranges and gaps**; requested bounds are shown separately.

Device discovery and the one user-confirmed device's dispatches share a job every
three minutes plus jitter. This is below the documented five dispatch requests per
minute per user. Do not operate multiple installations polling the same credentials
without coordinating their schedules. Browser polling reads the local database only.

## Authentication and privacy

REST uses HTTP Basic: customer API key as username, empty password.
GraphQL uses `obtainKrakenToken(input: { APIKey: ... })` and the returned token as
the Authorization header value. Expiry is read from the token; refreshToken is used
when available, with one API-key fallback. Token renewal is locked per household and
credential generation, with failure cooldown. HTTP-200 GraphQL errors are inspected;
valid device data survives optional-field errors. Incomplete dispatch results do not
cancel the last snapshot. Token and raw provider errors are not sent to the browser.

API keys are encrypted using the existing Fernet key in the persistent private data
directory. Back up both the database and credentials key securely. Validation errors
omit input values, and diagnostics never include provider error bodies or secrets.
Properties/addresses are returned only to the authenticated household's settings page;
meter serials are shown by suffix. Private data is not included in fixtures or docs.

## Costs and reconciliation

`octopus-published-meter-v1` uses Decimal throughout. Raw kWh remains unchanged;
the billing reconstruction rounds interval kWh to .01 using half-even before
multiplying by VAT-inclusive p/kWh, then rounds display totals to pennies.
London midnight/week/month boundaries convert to UTC, including 46/50-interval DST
days. Standing charges are per import meter point/local day, not per replacement
serial. Agreement and property occupancy intervals constrain calculations.
Ambiguous overlapping replacement readings, ambiguous payment-method rates and
unpriced intervals are excluded and flagged, never silently summed or zero-filled.

Net = import + standing − export. Rewards are separate. EV planned energy and
battery flows are never added to whole-meter energy. Missing readings remain
missing. Costs shows coverage, priced counts, daily breakdown and gaps for each
Day/Week/Month/Year and custom inclusive dates. URL parameters `period`, `date` and
`start` preserve the selected view. Standard periods are period-to-date, with
previous/next navigation. Equivalent periods compare local elapsed days/hours;
incomplete coverage suppresses reduction claims. Metered kWh, reconstructed cost,
supplier-reported cost (unavailable) and reconciled bill cost (unavailable) remain
separate. An estimate never becomes a reconciled bill merely because all rates exist.

## History-based forecasts and recommendations

Home and Costs expose a transparent whole-house grid-import baseline. It uses only
complete days in the previous eight weeks, averaging matching weekdays when at
least three exist, otherwise requiring seven complete days. The displayed range is
the observed sample minimum/maximum, not a statistical confidence interval. Sparse
or overlapping-meter days are excluded. There is no weather-normalisation or device
disaggregation; solar/battery behaviour can change grid import independently of
household demand. This cannot establish heat-pump consumption, COP or EV sessions.
No vehicle database is used. Observed differences are not attributed savings.
The observation planner receives the baseline when an import updates its revision;
device execution remains disabled without independently authorised, fresh telemetry.

## Historical import verification

Fictional tests cover recent-first checkpoints, pause/cancel/resume, failed and
missing batch retries, restart persistence, duplicate/overlapping responses, DST,
meter replacement ambiguity, corrected readings, historical tariffs and missing EV
allocation. Live retrieved dates and gap counts are private household information:
inspect the import report in Settings rather than committing household reports to
this repository. A completed job means the selected range was checked, not that
every interval or historical price exists. Export-resource failures remain visible.

Product metadata supplies exact rate-resource links, including four-rate EV products
whose tariff identifier can still contain 1R. Historical resource values are kept.
Day/night baseline pricing requires explicit confirmed hours/effective date.
EV peak/off-peak rates are stored and displayed but are **not** applied to the whole
meter. Allowance consumption, Boost allocation and bonus household eligibility
cannot be reconstructed from planned slots. No supplier allocation/reconciled billing
API has been verified for this implementation, so no exact home/EV split is claimed.
Even complete interval coverage is not a reconciled supplier bill.

Some public export products/resources return 404; their energy still imports but
income is unpriced. Costs shows a partial subtotal, not a full cost. No substitute
product/rate is guessed.

## Smart charging and rewards

`devices(accountNumber: ...)` requests the documented common interface fields
id/name/deviceType. `flexPlannedDispatches(deviceId: ...)` requests start/end/
energyAddedKwh/type. Planned energy remains planned; actual telemetry and completed
charging history are not implemented. Changed/empty successful dispatch responses
produce snapshots and supersede the observation plan. Failed responses retain the
old snapshot as unavailable. No deprecated plannedDispatches query is used.

Customer flexibility events require a legitimate campaign slug and supply-point
identifier. A general account-specific campaign discovery and event-linked award
path has not been verified. The adapter therefore returns unsupported, no invented
events or zero reward balances, and links to the official Octopus account dashboard.
It does not equate loyalty balances with event rewards. No scraping, automatic
enrolment or removed Saving Sessions operations are used.

## Domain and planner boundary

`OctopusExtension(household_id)` implements the provider contract for historical
DeviceReading energy, TariffInterval published rates, EnergyEvent updates and health.
Never expose this instance across households. HTTP APIs return normalised snapshots,
not raw REST/GraphQL payloads. Mapping:

| Normalised field | Official source |
| --- | --- |
| Property/meters/agreements | REST /v1/accounts/{account_number}/ |
| Historical import/export kWh | REST electricity-meter-points/{mpan}/meters/{serial}/consumption/ |
| Rate validity, VAT and price families | Product metadata links to unit-rate and standing-charge resources |
| Device choices | GraphQL devices |
| Planned slots/energy/type | GraphQL flexPlannedDispatches |
| Costs, coverage, observation plan | Local derivation; never supplier-confirmed |
| Rewards / actual charging | Explicitly unavailable unless independently implemented |

Tariff/reading and dispatch changes emit household events and replace a versioned,
expiring observation plan. Plan command lists remain empty. Existing device safety
gates are unchanged. A battery/heating execution planner and live device telemetry
are not currently implemented: integrating these events must still enforce fresh
telemetry, price/eligibility confidence, limits, single-controller ownership and
explicit authorisation. Do not interpret an available tariff as permission to control.

## Verification and troubleshooting

Run `PYTHONPATH=backend python -m unittest discover -s backend/tests`, then
`cd frontend && npm test && npm run build`. Fixtures are fictional and never send
device commands or enrol in events. Coverage includes DST, transitions, corrected
readings, isolation, leases, GraphQL partial errors/renewal and safe pagination.

Live verification during implementation: existing customer REST account, historical
import/export ingestion and GraphQL device discovery succeeded. Current import
metadata advertised four-rate resources; export resources returned 404. Dispatches
await explicit device selection. Payment method/hours/effective date require user
confirmation. Rewards discovery, actual EV telemetry and reconciled allocation are
not live-verified.

If readings are absent, inspect initial-sync progress, selected property, last
successful update and next retry. Supplier data is historical, often delayed by a
day or more. If pricing is absent, confirm billing settings and review capability
limitations. If a key is revoked, replace it in Settings. Report only redacted state
codes/counts; never attach your key, address, full account response or database to a
public issue. See SECURITY.md for private reporting.

## Official sources

- [API home](https://developer.octopus.energy/)
- [REST endpoints, VAT, rounding, pagination](https://docs.octopus.energy/rest/guides/endpoints/)
- [REST authentication](https://docs.octopus.energy/rest/guides/api-basics/)
- [GraphQL basics](https://developer.octopus.energy/graphql/guides/basics)
- [Token input](https://developer.octopus.energy/graphql/reference/input-objects/obtainjsonwebtokeninput/)
- [Token mutation](https://developer.octopus.energy/graphql/reference/mutations/obtainkrakentoken/)
- [Devices](https://developer.octopus.energy/graphql/reference/queries/devices/)
- [Dispatches and limits](https://developer.octopus.energy/graphql/reference/queries/flexplanneddispatches/)
- [Flexibility events](https://developer.octopus.energy/graphql/reference/queries/customerflexibilitycampaignevents/)
- [Changelog](https://developer.octopus.energy/graphql/changelog/) (full page exceeds browser fetch size; indexed removal notices reviewed)
- [Intelligent Go billing explanation](https://octopus.energy/blog/intelligent-octopus-go-smarter-charging-for-a-greener-grid/)
# Automatic off-peak schedules

## Costs presentation

Costs charts stack verified meter-rate estimates (standard/off-peak or published
interval rates), dated entered fallbacks, and standing charges. Unpriced energy
remains visible in kWh mode; it is never assigned a zero cost. Import cost charts
include standing charges, while export income remains separate. Category totals
include previous-period data and partial-data warnings. The current tariff panel
shows today’s rate schedule only, explicitly separate from historical prices.
Whole-house meter data includes EV energy: these are not home-only or EV billing
allocations. The separate EV unit prices are displayed when available, but no
exact EV charges, additional-slot eligibility or billed home/EV split is inferred.


## Manual tariff fallback

Open Settings → Integrations → Octopus → Tariff fallback. Choose a discovered
import/export agreement, enter its name, inclusive effective dates and prices in
pence including VAT, then Save settings. Optional off-peak rates use London
time; import standing charges are optional. Unknown prices are never defaulted.
Date ranges for the same agreement/direction cannot overlap. Supplier prices
always take precedence; manual entries fill unresolved prices only. Costs show
“Estimated using your entered tariff” when a fallback contributes. Removing an
entry recalculates estimates without deleting readings. These prices do not
establish historical EV allocation, bonus eligibility or a reconciled bill.


Timestamped standard unit-rate intervals take priority. Separate day/night
prices use versioned supplier-term baselines for recognised `E-1R-IOG-` and
`E-1R-INTELLI-` (excluding Flux) tariffs from 16 February 2026, and `E-1R-GO-`
from 10 April 2025. London civil time handles DST. These dates bound the
verified terms, not the customer's agreement; account agreements still select
the tariff for every reading. Earlier periods and unrecognised schedules are
not extrapolated. Explicit confirmed manual hours remain a fallback/override.

Source: [Octopus smart tariff terms](https://octopus.energy/policies/smart-tariffs-terms-and-condition/),
versions 2.6 and 1.6, checked 15 October 2026. Rules require maintenance when
terms change. This is a published household baseline, never exact Intelligent
EV allocation, bonus eligibility or reconciled billing. No reimport is needed:
stored readings and rates are recalculated on the next Costs request.
