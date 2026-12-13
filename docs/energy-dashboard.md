# Costs dashboard

The Costs page now uses the existing authenticated Octopus overview response,
London date bounds, server-calculated totals and prior equivalent period. No
supplier accounting, device controls or ingestion behaviour was changed.

## Layout and interactions

- Five summary cards: net cost, daily average, import cost, export income and
  tomorrow's estimated import cost. Standing charges are shown separately.
- Combined SVG chart using the existing native SVG approach: daily, weekly or
  monthly aggregation; import/standing/export/net toggles; prior-period net
  markers; keyboard-selectable bars and an accessible values table.
- Grouping and comparison are URL-backed, alongside existing period/date filters.
- Period comparison and the existing forecast share a responsive row.
- Whole-home/source disclosure and reusable system insight cards explain missing
  device evidence. Existing detailed kWh and tariff-band charts are retained in
  a disclosure. Tariffs, data quality and history operations are secondary.
- Rewards remain in their existing integration/settings flow, outside Costs.

## Accounting assumptions

Net cost is the backend's import + standing − export result, never recalculated
by subtracting export twice. Average/day divides the displayed subtotal by the
inclusive London calendar-day count (not 24-hour durations across DST).
Percentage changes are withheld when either period is partial. Negative and
zero comparison baselines are handled without division by zero.

The daily endpoint exposes aggregate unpriced counts, not component-level
missing-price attribution. The combined chart conservatively omits a daily
bucket with unavailable prices rather than displaying a false zero. A grouped
bar can therefore be a subtotal of usable days; it is marked partial. Detailed
interval charts retain more granular available values. No interpolation occurs.

Forecasts retain existing sample-history and uniform-use assumptions. They include
standing charges, but do not predict export or claim tomorrow's net cost.

## Device extension boundary

`energyCostModel.ts` defines source evidence and a tested allocation adapter:
measured intervals, provenance, non-overlapping time bounds and fully covering
tariff windows are required for an allocated cost. Avoided-cost sources require
an explicitly validated model. These allocations are never added to whole-home
grid totals. This adapter is a future integration boundary, not a claim that
device feeds currently exist.

Current Octopus overview data supplies no measured EV/heat-pump allocation,
heat output/COP, solar generation/self-consumption, or battery energy origin.
Those metrics remain unavailable. A connected device's metadata or planned
dispatch does not establish measured charging energy or actual billing.

## Verification

Frontend regression coverage includes London DST day counts, net-cost reuse,
partial comparisons, missing daily buckets, grouped costs and device interval
alignment/overlap validation, as well as existing refresh/navigation tests.
The deployed nested Costs URL reaches the sign-in screen and retains its URL;
authenticated visual verification requires a signed-in browser session.
