# Page URLs and refresh

The browser URL is the navigation source of truth. No routing package was present;
the small History API adapter in `frontend/src/routing.tsx` subscribes to popstate
and preserves native link behaviour (including opening links in another tab).

- `/home`: connected household overview
- `/costs?period=today|week|month`: selected reporting period
- `/heating?room=<id>`: selected room, including unavailable rooms
- `/settings`, `/settings/integrations`, `/settings/integrations/octopus`
- `/settings/setup`: household setup

Other integration slugs replace dots in manifest IDs with hyphens.
Unknown screens render Not Found. Authentication is resolved before displaying a
screen. Login can render at the requested URL, so it survives refresh without
storing a return destination. Explicit login returnTo parameters are validated as
same-origin internal destinations. Secrets are sent in POST bodies, never URLs.

Vite supplies development history fallback and proxies `/api` to the backend.
The production FastAPI catch-all runs after API/static routes, excluding API and
asset namespaces and file requests. Docker builds the same frontend into its
static directory. Do not configure an upstream proxy to rewrite API errors.

Refresh uses deduplicated GET requests only, never retries a mutation and retains
filters. Last checked refers to a successful fetch, not meter-reading freshness.
Octopus daily/weekly/monthly costs use persisted supplier data and retain the
report-through date in the `date` query parameter. Connected room readings remain
unavailable until a device integration provides them.

Regression checks: `cd frontend && npm test && npm run build`; backend:
`PYTHONPATH=backend python -m unittest discover -s backend/tests`.
