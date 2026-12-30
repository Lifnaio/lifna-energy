# Changelog

All notable changes are documented here.

## [Unreleased]

### Added

- Lifna UI throughout: the same cards, buttons, badges, alerts, type and icons as the
  other Lifna apps, with one set of colours for every page (`frontend/src/theme.css`).
- Home Assistant app 0.3.0: tabs across the top instead of a second sidebar and logo,
  and light or dark to match your Home Assistant theme.
- Settings lists integrations on one line each. Log out is hidden where Home Assistant
  signs you in, and the cloud panels are folded away unless they are in use.
- Pages open straight away instead of waiting for Home's readings, and the Inter font
  is bundled, so the interface loads nothing from the internet.
- Fixed: the "Price now" tile was unreadable at the peak rate.
- Move a cloud household to Home Assistant: a one-time move code copies history,
  settings, integrations and logins into the Home Assistant app, which then runs on
  its own. The cloud copy keeps its data and stops polling and battery control.
- Battery control without a cloud: an unpaired Home Assistant app sends its own
  commands to GivTCP, behind the same safety gate. It never does while paired.
- Home Assistant app 0.2.0: options for battery control, the new optimiser and the
  energy assistant; backups stop the app so the database copy is complete.

- Whole-house optimiser (v2), in practice mode by default: a time-stepped battery
  simulation that only asks for charge it can physically reach and meets essential
  needs from the reliable off-peak window (Intelligent Octopus smart-charge slots
  are used, never depended on); heating targets in blocks of at least two hours
  with a minimum worthwhile saving and cycling penalties; a two-node building
  model with weather compensation and room influence; hot water reheats only when
  the cylinder needs them, by normal heat pump production; a solar forecast with a
  conservative estimate; deterministic plan validation (blocking errors are never
  dispatched); stable command keys; a 48-hour horizon where prices allow; and a
  baseline costed from the same forecasts with stored energy accounted for.
- Battery control now skips plans that fail validation, supersedes queued commands
  from older plans, and only uses the new optimiser's decisions live when
  `OPTIMISER_V2_LIVE=true` is also set.
- Comfort page: plan summary, a timeline that fits phones (price, battery, charge,
  heating, hot water, EV, solar), explanations, plan checks, heat pump performance
  and advanced optimisation settings.
- Octopus: joined Saving Sessions, Power Downs and Happy Hours are read from the
  Octoplus API and planned for, alongside events added by hand; the plan is
  recalculated when Octopus changes a dispatch or an event.
- Vaillant: compressor on/off cycles and operating time (RTS), heating curve, flow
  limits, target flow, room influence mode, quick veto and boost state are read;
  cycling metrics and COP are shown with unavailable metrics named, never estimated.

- Battery control (off by default): with `ALLOW_LIVE_COMMANDS=true` on the server
  and the switch on the Comfort page, the planner sets the GivEnergy charge slot
  and target for the next cheap window and exports in Octopus saving events.
  lifnaEnergy in Home Assistant fetches the commands, writes them to GivTCP, reads
  them back and reports; it saves the inverter settings first for one-tap restore,
  and pauses if the settings were changed outside lifnaEnergy. Home Assistant
  add-on 0.1.7 adds the command channel and an optional GivTCP REST API key.
- Comfort page: comfort target and a half-hourly plan for the next 24 hours in
  practice mode, with reasons, a cost against a baseline and the commands it
  would send.

- Home page: **Energy through the day** graph of GivEnergy solar, home use, grid,
  battery power and battery charge in five-minute steps, with the inverter's day
  totals and previous/next day and date picking for past days.
- Costs → Cost by source: Heat pump (metered electricity priced at each hour's
  import rate, with COP) and Solar (self-used solar valued at the import it
  avoided, each half-hour priced) are filled in. Device insights show heat pump,
  solar and battery figures for the period.
- Met Office Weather DataHub: save an API key (checked, then stored encrypted) and
  it is used when Open-Meteo is unavailable, for current weather and the week's
  forecast.

- Home page leads with live GivEnergy readings when they are recent (last 10
  minutes): grid import and export, solar, battery charge and direction, home use
  and a flow diagram, with today's totals. The Octopus Home Mini card is one click
  away, and returns as the main card when GivEnergy is not live. GivTCP is now read
  every minute.

- Home Assistant add-on 0.1.6: when Home Assistant has no GivTCP sensors, GivEnergy
  reads the GivTCP add-on directly (found automatically, port 6345), and accepts
  any GivTCP device prefix such as `givtcp2`. Installs paired before GivEnergy was
  turned on at pairing now turn it on automatically. The error says where it looked.

- Home Assistant paired from its first-run screen now shows the cloud account's
  dashboard: its server forwards reads to the cloud with the pairing code, and
  Settings there holds only the pairing, a send on/off switch and the local
  GivEnergy status. Changes are made in the cloud app.
- Home page: live solar, battery charge and flow, grid import/export and home use
  from GivEnergy, with today's totals.
- Cloud GivEnergy page: choose GivTCP via Home Assistant (recommended) or the
  GivEnergy cloud API (not available yet); direct GivTCP is under Advanced.
- Settings → Integrations → Home Assistant shows the pairing status.
- Home Assistant first run offers **Pair with your cloud account**: paste one code
  from the cloud app (it carries the cloud address) and setup is done, with
  GivEnergy turned on. Full local setup stays available.
- Heating page: seasonal efficiency (SCOP), heat delivered divided by electricity
  used over the last 12 months, split into heating and hot water. Until a full
  year of readings exists it is labelled as building up.
- Settings → Integrations → Home Assistant now opens the pairing box.
- Readings from Home Assistant to the cloud: pair lifnaEnergy in Home Assistant
  with a cloud install using a one-time code. It then sends GivEnergy readings to
  the cloud every minute over HTTPS, with no router ports opened. The cloud's
  GivEnergy page shows them as connected through Home Assistant.
- Home Assistant add-on: Home Assistant administrators are signed in
  automatically with their Home Assistant login when they open the panel.
- `python -m app.reset_password EMAIL` gives an account a new random password
  and signs it out everywhere, for owners who cannot sign in.
- Home Assistant add-on: lifnaEnergy runs inside Home Assistant (Home Assistant
  Green and other 64-bit installs), in the sidebar and the Home Assistant app
  through ingress, with its database and key in the add-on's backed-up `/data`.
  Add this repository as an add-on repository to install it.
- GivEnergy plugin (`org.lifnaenergy.givenergy`), read-only: solar, grid, home
  and battery power, battery charge and GivTCP's daily totals, read locally from
  the GivTCP sensors in Home Assistant or from GivTCP's REST service. Only
  home-network addresses are accepted.
- The app works under a path prefix: the server writes Home Assistant's ingress
  path into the page, and links, navigation and API calls use it.

### Fixed

- Weather: Open-Meteo is asked at most every 20 minutes (current) and 3 hours
  (daily) per location, shared by all pages and households and kept in the
  database across restarts. After a 429 limit it pauses for an hour and shows
  the last good forecast (up to 48 hours old).
- "Last readings received" only counts real readings, not the pairing check.
- The example extension no longer appears outside demo mode.
- Integrations without a login no longer say "Enter your login details to connect".
- Home Assistant add-on: updates and rebuilds now always build the latest source.
  The download step was cached, so an update could keep running old code.
- Heat pump cost is priced the same way as the Costs page prices Octopus
  readings: rates for the household's own import meter only, then any tariff
  price entered in Settings. When hours still can't be priced, the page says
  why (no Octopus property, payment method mismatch, or where downloaded rates
  end) instead of only "No rates yet".
- Vaillant flow temperature falls back to the warmest heating circuit when the
  system reports no system flow temperature.
- Week-ahead weather: Open-Meteo requests use a named client, retry once on
  rate limits and server errors, serve the last good forecast for up to a day
  when Open-Meteo fails, and show the failure reason (for example HTTP 429).

### Added

- A history import in progress now shows as a banner at the top of every page,
  with weeks imported, how far back it has reached and a progress bar. It links
  to Octopus settings and disappears when the import finishes.
- Heating page shows the heat pump when Vaillant is connected: room, outdoor,
  hot water and flow temperatures, current power, today's electricity, heat,
  efficiency (COP) and cost, and a seven-day table. Without a heat pump the
  page is unchanged.
- Costs page has a "Heat pump" card for the selected period: Vaillant's hourly
  electricity priced at the Octopus import rate for each half-hour, its share
  of import cost, heat delivered, COP and cost per mode. It is an estimate
  included in import cost, not added to it.
- `GET /api/v1/heating` and `GET /api/v1/heating/costs`.

### Changed

- Octopus settings trimmed further: under "Change detected settings" only the EV
  charger and payment method remain (plus property when there are several).
  Billing arrangement is no longer shown (it comes from the tariff). Charger
  power, solar size, manual off-peak hours, tariff fallback and sync settings
  sit under "More options". Households already connected get detected settings
  the next time the page loads, without waiting for a sync.

- Octopus setup needs only the account number and API key. The property, EV
  charger (when there is exactly one), billing arrangement and payment method
  (Direct Debit assumed) are filled in from the account, once each, so a later
  change in Settings is never overwritten. Settings show what was found, with
  the manual options folded under "Change detected settings".

### Added

- Tariff and price history in Octopus settings
  (`GET /api/v1/integrations/octopus/tariff-history`): every tariff agreement
  with its dated unit-rate and standing-charge changes, or monthly averages for
  half-hourly tariffs such as Agile.

### Fixed

- An integration page now explains when the server's running version doesn't
  include that integration yet (redeploy to pick it up), or shows the load error
  when a plugin in `ENABLED_PLUGINS` failed to load, instead of calling it
  "planned".
- Plugin readings in Settings are grouped by device with readable names (for
  Vaillant: system, room, hot water, and each heat generator by mode such as
  "heating" or "hot water"). Hourly energy rows show the hour they cover.

- Octopus sync now fetches the full initial history (`backfill_days`, 90 by
  default). Before, only the first week was ever fetched unless a history import
  was run, so month and year views showed very low reading coverage.
- Identical readings reported under two meter serials on the same MPAN now count
  once instead of being excluded as conflicting replacement-meter readings.
- Data status coverage leaves out recent half-hours Octopus hasn't published yet
  (readings usually arrive a day or two late) and says so.
- Octopus requests use 1,500-row pages instead of 100, cutting requests per sync.

### Added

- Meross thermostat plugin (`org.lifnaenergy.meross`): signs in with the Meross
  account email and password and reads room temperature, target temperature,
  mode, heating and window-open state from MTS200, MTS960 and MTS100/MTS150
  (MSH300 hub) thermostats every 5 minutes through the unofficial meross_iot
  library. It declares setpoint and mode controls and implements them with
  read-back, but nothing issues controls yet. Adds the `meross_iot` dependency (MIT).

- Settings › Integrations now lets each household connect plugins loaded on the
  server (starting with Vaillant): enter the login, pick settings, see connection
  state, latest readings and update schedule, pause, update now, or disconnect and
  remove data. Saved logins are never shown. Turning a plugin on now requires its
  login to be saved first, and Vaillant explains network failures plainly.

- Vaillant plugin (`org.lifnaenergy.vaillant`, read-only): reads temperatures,
  setpoints, hot water, heat pump power and hourly energy from the myVAILLANT cloud
  through the unofficial myPyllant library. Polls slowly and pauses for three
  hours when Vaillant's account quota is hit. Adds the `myPyllant` dependency (MIT).
- First-party plugins inside this repository are offered to the loader alongside
  installed packages; they still load only when listed in `ENABLED_PLUGINS`.

- Usage page (`/usage`): Day, Week, Month and Year views of import or export, in
  kWh or £, split into peak and off-peak using the tariff's off-peak window (or
  each day's cheaper half-hours when no window is known). The Day view shows
  half-hourly bars, a separate unit-rate strip and a half-hourly table. A Home &
  EV / Home / EV switch uses an estimated EV share from the meter's shape.
  API: `GET /api/v1/energy/usage`.
- Week-ahead forecast from Open-Meteo (`GET /api/v1/energy/forecast`): heat pump
  running cost from a degree-day model of your own usage (measured heat pump
  electricity from a plugin when available, otherwise whole-home minus EV), and
  a sunny-days outlook with estimated solar generation. Shown on Usage and Heating.
- Octopus settings accept an EV charger power and a solar array size (kWp).
- Plugin foundation: installed Python packages can register plugins under the
  `lifna_energy.plugins` entry point, built against the public `lifna_energy.sdk`.
  Only plugins listed in `ENABLED_PLUGINS` are loaded. Households enable plugins,
  save encrypted credentials and read the latest readings through `/api/v1/plugins`.
  The background worker runs declared plugin jobs with database leases, timeouts,
  minimum intervals and rate-limit backoff. Migration `0004` adds the plugin tables.
- `CREDENTIALS_KEY` accepts `new-key,old-key` for key rotation.

### Fixed

- Export prices now also sync from authenticated account-linked HalfHourlyTariff
  windows when public Intelligent Flux product resources are unavailable. Exact
  meter, direction and agreement matching is required; no historical extrapolation.
- Forecast, cost completeness and chart-data disclosures now use consistent
  full-width controls with descriptive help, focus states and expanded indicators.
- Tomorrow's forecast now presents demand and an indicative import price together.
  Pricing requires full next-day rate coverage and a standing charge, assumes
  uniform half-hour usage and excludes unforecast export income. Missing prices
  remain pending rather than zero; method and limitations are expandable.
- Costs now lead with selected and previous period net subtotals after deducting
  export income, with import, standing, export income and kWh breakdowns. Missing
  prices remain unavailable and incomplete totals are explicitly partial.
- Week charts show all Monday–Sunday dates, distinguish future days from missing
  readings and load complete historical weeks rather than stopping midweek.
- Octopus day/night pricing resolves recognised off-peak schedules automatically
  from dated supplier terms, with timestamped prices taking priority, London DST
  handling, provenance in settings and no extrapolation into unverified history.
- URL-backed navigation now retains costs periods, room selection and integration detail pages across reloads, login and browser history.
- Development and Docker route fallbacks preserve JSON/404 responses for missing APIs and assets.
- Settings separate connection status, unsaved edits and advanced permissions, retain failed form entries and provide explicit refresh feedback.

### Added

- Stacked meter-rate Costs bars with rate-category totals, standing-charge stripes,
  full month/year axes and preserved comparison. Current import/export tariff
  details show available published rates, today's schedule and explicit gaps.
  No home-only or EV billing split is inferred from whole-house readings.
- Dated, agreement-scoped manual tariff fallbacks in Octopus settings for import
  and export, including optional day/night and import standing charges. Supplier
  rates take priority; affected estimates disclose user-entered pricing.
- Current and previous-period price/kWh totals inside the chart card, using
  server-calculated aggregates with partial-data and unavailable-price labels.
- Export energy and estimated export-income charts with URL-backed import/export
  selection, previous-period comparison and export-specific completeness markers.
- Optional URL-persisted previous-period comparison on Costs charts, with paired
  bars, shared axes, calendar-slot alignment and independent missing-data markers.
- Restored the teal Costs chart using stored supplier readings and reconstructed
  import charges, with hourly/daily/monthly grouping, energy toggle, missing-data
  markers, negative-rate support and an accessible chart data table.
- Household-scoped Octopus background ingestion, encrypted connection flow, property/device selection, persisted rates/readings, dispatch snapshots, conservative Decimal cost summaries and planner observation events. Optional capabilities and unreconciled billing gaps are explicit.

- Initial open-source release foundation: Apache-2.0 licence, configurable fictional demo, modular integration contract, privacy guidance, Docker deployment, tests, CI, templates, and security documentation.
- FastAPI backend, React/TypeScript PWA, SQLite/Alembic foundation, deterministic accounting and automation safety gates, and a responsive three-screen fictional demo.
# Historical Octopus imports

- Added durable recent-first history imports with date presets, pause/cancel/resume,
  bounded batches, safe retries and actual retrieved-range/gap reporting.
- Added year/custom cost ranges, equivalent-period comparisons and URL filters.
- Added complete-day whole-house demand baselines; no inferred device consumption,
  EV allocation, reconciled bills or attributable savings.
