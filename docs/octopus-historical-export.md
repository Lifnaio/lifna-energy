# Historical export prices

## Verified source (15 October 2026)

The exact Intelligent Flux Export public REST tariff endpoint returned 404. That
does not mean the agreement is invalid. The authenticated `agreementRates` probe
returned a provider error. The separate authenticated GraphQL `applicableRates`
query successfully returned historical prices for the selected export MPAN.

Production introspection confirmed `accountNumber`, `mpxn`, `startAt`, `endAt`,
`first` and `after`, returning `totalCount`, `edges.node` and `pageInfo`.
`ApplicableRate` exposes `value`, `validFrom`, `validTo`; it does **not** expose
currency or VAT metadata. Values 20.91420 and 27.88220 were cross-checked against
the account's export tariff quotes and supplier display as pence/kWh. This adapter
is export-only: GBP, supplier export value, no added VAT. It must not be reused
for import VAT treatment or other currencies without separate verification.
Reference: https://docs.octopus.energy/graphql/reference/queries/

## Retrieval and accounting

- Reuses encrypted credentials, token renewal, transport, household job leases,
  retry/backoff and the existing recent-first seven-day historical batches.
- Uses 100-node cursor pages (within the introspected pagination interface),
  checks completion/count/cursor consistency, and commits only after all pages
  for that meter request validate. Live two-page traversal was verified.
- Requests the span of missing supplier prices within each bounded batch. Known
  spans inside that request can overlap; immutable content-addressed keys prevent
  duplicate evidence. Fully priced batches make no rate request.
- Associates rates with the selected export MPAN and its actual historical
  agreements. Clips usable ranges to agreement boundaries while retaining exact
  source timestamps, price, source, fetch time, currency and unit.
- Existing prices are retained. Conflicting overlapping evidence is not silently
  replaced. Missing prices remain unavailable; no other tariff is substituted.
- Export revenue uses Decimal(raw exported kWh × pence/kWh / 100). Rounds only
  displayed monetary totals. Import's existing rounding behaviour is unchanged.
- An interval must have a consistent applicable price throughout. Ambiguous
  tariff/rate boundaries are not prorated without more detailed meter evidence.
- Net cost deducts export income once. Supplier-rate reconstruction is not a
  reconciled bill or confirmed payment. Manual fallback use remains opt-in and
  is separately counted in the coverage data.

## Run a backfill

Settings → Integrations → Octopus → Import your history. Select the dates and
check **Retrieve missing export prices only (keep existing readings)**, then
select **Retrieve missing export prices**. Pause, resume, cancel and retry use
the existing durable checkpoints. Batch details show prices added, missing
readings and incomplete pricing. Regular meter sync also attempts missing
export prices in its recent window.

Costs supports day/week/month/year/custom views; select Custom for whole-history
totals. Export coverage shows unpriced kWh, average achieved price and whether
entered estimates contributed. Zero-kWh priced intervals no longer cause
unpriced positive energy to display a misleading £0 income.

## Live validation

A 12-month prices-only backfill was started for 15 October 2025–15 October 2026.
The prior completed import report was archived before starting; readings were
not reimported. After the first three batches, October through 15 October showed:

- 60.965 kWh received export, all priced; 0 kWh awaiting rates.
- £15.36 reconstructed export income; 25.199p/kWh weighted average.
- 0 kWh using entered/manual fallback prices.

Older batches continue independently in the background. A completed batch means
the request was processed, not that all expected meter readings exist. The job
report is the current source of progress and gaps; do not claim year-wide
completeness from the October validation above.

## Changed implementation

`backend/app/integrations/octopus_platform/historical_rates.py` (new adapter),
`history.py`, `service.py` (job integration), `policy.py` (meter-scoped prices,
decimal export accounting and coverage), `tariff_details.py`, `extension.py`
(meter scoping), `backend/app/main.py` (prices-only request),
`frontend/src/History.tsx`, `NetCostSummary.tsx` (backfill and coverage UI).
Tests: `backend/tests/test_historical_export_rates.py`,
`test_octopus_history.py`, `frontend/src/NetCostSummary.test.tsx`.
