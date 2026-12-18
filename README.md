# lifnaEnergy

> **A comfortable home. Smarter energy.**

lifnaEnergy is an open-source, self-hostable home-energy management app. It keeps the daily view calm and legible while putting the harder work—tariffs, data quality, attribution, forecasts, and safe automation—behind a deterministic backend.

It is independent of and not endorsed by Octopus Energy, Vaillant, GivEnergy, Meross, Sync Energy, or Heat Geek.

## Start with the fictional demo

No credentials or real household data are required. The shipped demo is labelled **Illustrative demo data** in the interface and uses invented readings only.

```sh
docker compose up --build
```

Visit `http://localhost:8000`. The PWA provides three primary tabs: Home, Costs, and Heating. It starts in **Monitoring only** mode: demo and unconfigured installations cannot control equipment.

### DDEV local hosting

DDEV can host the same local container through its router. The project includes the required configuration; Docker Desktop must be running.

```sh
ddev start
ddev launch
```

Open `https://lifna-energy.ddev.site` (or the URL printed by DDEV). The first visit shows the local account form; after creating an account, the dashboard opens. Use `ddev stop` to stop it and `ddev logs -s app` for application logs. DDEV stores its own local data volume, separate from the plain `docker compose` volume; do not switch between them expecting the same accounts or readings.

For private provider configuration in DDEV, add a non-committed `.ddev/docker-compose.local.yaml` that supplies only the required environment variables (copy names from `.env.example`). Do not add `.env` or credentials to the repository.

Do not open `frontend/index.html` directly in a browser: it is a TypeScript development entry point and will not run from `file://`. Use Docker Compose above, or start the backend and `npm run dev` in separate terminals; then open the Vite URL shown in the terminal.

For local development, use Python 3.11+ and Node 22+:

```sh
python -m pip install -r backend/requirements.txt
PYTHONPATH=backend python -m unittest discover -s backend/tests
cd frontend && npm install && npm run build
uvicorn app.main:app --app-dir backend --reload
```

## Home Assistant add-on

lifnaEnergy also runs inside Home Assistant (including Home Assistant Green) as an
add-on, in the sidebar and the Home Assistant app, and reads a GivEnergy battery
locally through GivTCP. Add this repository under Settings → Apps (Add-ons in
older versions) → store → Repositories. See [docs/home-assistant.md](docs/home-assistant.md).

## Deployment and data

Docker Compose is the supported **fully local** deployment on an always-on local host. It runs the UI, storage, observation scheduler, planning domain, and optional local extension registry. It persists SQLite data in the named `lifna-data` volume. Back up before upgrades and restore only while stopped; see [local operations](docs/OPERATIONS.md). For PostgreSQL, set `DATABASE_URL` to a PostgreSQL URL and run migrations with `alembic upgrade head`; both the app and Alembic read it. To host on Laravel Cloud, see [Hosting on Laravel Cloud](docs/laravel-cloud.md).

Home Assistant and a lifnaEnergy cloud account are optional. The onboarding model is “Run locally” or, in a future separately configured release, “Connect to hosted lifnaEnergy.” No hosted service or subscription is offered by this repository.

Copy `.env.example` to a private `.env`. Private configuration, Home Assistant tokens, device/entity IDs, addresses, telemetry, and supplier credentials must never be committed. The browser never receives integration tokens. Do not expose Home Assistant directly to the public internet; use an authenticated VPN or a carefully configured secure remote-access solution.

## Architecture

- `frontend/`: React + TypeScript responsive PWA.
- `backend/app/`: FastAPI API, provider-neutral extension contracts, demo data, and deterministic safety rules.
- `backend/app/domain/`: pure calculation and automation code that is testable without devices.
- `backend/migrations/`: Alembic migrations. SQLite is the default database.
- `backend/static/`: generated UI files; do not edit directly.

Timestamps are stored in UTC and displayed in the configured timezone. The accounting domain defines net cost as import charges plus standing charges minus export income. Confirmed and pending rewards are separate from net cost. Device allocation must preserve unallocated use, avoid double counting battery energy, and label estimates. See [architecture and delivery status](docs/ARCHITECTURE.md).

## Integrations and capabilities

The provider-neutral extension interface is the integration boundary. It declares readings, controls, tariffs, events, forecasts, health/freshness, rate limits, diagnostics, configuration schema, permissions, and supported devices. Home Assistant is one optional bundled adapter behind it. Current code ships its safe read-only placeholder and a manifest; REST/WebSocket authentication, entity polling, and device writes are not implemented and are not implied support.

| Integration | Basis | Current capability | Limitation |
| --- | --- | --- | --- |
| Demo | Local, fictional | Complete UI and simulated status | Never controls devices |
| Home Assistant | Official API intended | Optional bundled extension manifest; safe read-only placeholder | Authentication and websocket implementation pending |
| GivEnergy via GivTCP/HA | Community/HA | Planned read-first adapter | No device protocol is bundled |
| Vaillant (myVAILLANT) | Unofficial community library (myPyllant) | Read-only plugin: temperatures, setpoints, hot water, heat pump power and hourly energy, compressor on/off cycles and operating time, heating curve, flow limits, room influence | Unofficial; Vaillant quota limits polling; no controls |
| Meross thermostats | Unofficial community library (meross_iot) via the Meross cloud | Plugin: room temperature, target, mode and heating for MTS200, MTS960 and MTS100/MTS150 valves; setpoint and mode controls declared | Unofficial; no UI or planner issues controls yet |
| Octopus tariffs, dispatch, rewards | Official APIs where available | Planned | Eligibility, offer terms and charging authority are verified per account |
| Weather / solar forecasts / EV telemetry | Provider-specific | Planned | Provider, licence, and data quality must be documented per adapter |

Octopus retains EV scheduling authority. lifnaEnergy must not override a ready-by target or claim a discount until eligibility and timing are confirmed.

## Automation safety

Modes are **Observe**, **Simulate**, and explicitly enabled **Auto**. The safety gate blocks writes unless data is fresh, the capability is supported, the device is enabled, and an idempotency key exists. Future control adapters must also enforce configured bounds, command acknowledgement, rate limits, manual overrides with expiry, conflict detection, a single controller per device, and a pause/emergency stop. Never switch heat-pump mains power; preserve frost protection, hot-water hygiene, manufacturer limits, and native safe schedules.

No paid AI service is required. An optional AI explanation may describe a deterministic plan but must never issue commands.

### Energy assistant (optional)

Set `ASSISTANT_ENABLED=true` and `ANTHROPIC_API_KEY` to show an **Ask** button on every page. The assistant uses Claude (`ASSISTANT_MODEL`, default `claude-sonnet-5-5`; set `claude-opus-5-5` for deeper answers at about twice the cost) to answer questions about the household's costs, usage, tariff, comfort, heat pump, solar and battery and the practice plan, and suggests savings. Its heating suggestions follow Heat Geek principles (lowest workable flow temperature, weather compensation, long steady runs, avoiding short cycling); lifnaEnergy is not affiliated with Heat Geek.

It learns the household's needs from its own data: each room's temperatures and learned thermostat schedule (Vaillant zones and Meross thermostats), how often rooms run cold or overheat, the calibrated building model (heat loss and cooling rate), hot water use from the cylinder temperature and the heat pump's hot water energy (daily energy, times of use, reheat times), and cooling use. It combines that with the weather forecast and tariff, and remembers lasting facts the household tells it (such as when the home is empty), which are stored per household and can be removed by asking.

Notes can also lead to plan suggestions, in a few bounded kinds: thermostats held at a high setpoint as open valves (their setpoints are ignored), a secondary heat source such as a log burner and its usual hours (left out when learning how fast the home cools), and a room that runs cold (the plan judges comfort by the cooler of it and the home's average). Every suggestion waits for the household to **Approve** or **Dismiss** it, at the top of the Ask panel or on the Comfort page; the assistant cannot approve one. Once approved, its card can be closed: the adjustment stays in use and is listed in a compact "from your notes in use" line on the Comfort page, where the household can remove it at any time. Approved adjustments are listed in the plan's notes. They change only what the plan assumes: heating and hot water stay practice-only and battery commands stay behind the safety gate and live flags.

**Night export check.** Each optimiser plan includes `night_export`: whether exporting the battery overnight and charging it from cheap power either side would pay tonight. It simulates the chosen plan and the same plan with the night export, with the same battery model, and reports the gain or loss after round-trip losses and a wear allowance (2p per kWh cycled by default), plus the break-even export price. The assistant can run it for the household's own export hours (`get_night_export_check`). It only evaluates: the plan never exports at night by itself.

**Long answers.** The assistant can take a few minutes on a question that needs several lookups, which is longer than hosting platforms keep a request open. `POST /api/v1/assistant/chat` runs the answer in the background and waits up to 20 seconds; if it isn't ready it returns `202` with a job id, and the Ask panel fetches `GET /api/v1/assistant/chat/{job}` until it is. An answer stops looking things up after 4 minutes and replies with what it has.

Apart from those notes and adjustments it is read-only by construction: its tools are the same read functions behind the app's pages, it has none that change settings or send device commands, and a test fails if one is added. Each question and the readings it needs are sent to the Anthropic API. Requests are limited per household (`ASSISTANT_REQUESTS_PER_HOUR`, default 30).

To keep costs down, each household's **morning briefing** (a summary and up to four suggestions) is written overnight with the Message Batches API at half price: one batch after 04:30 UK time with a request per household, carrying its figures so no tools are needed. The shared prompt is cached across the batch. The briefing shows at the top of the Ask panel and the chat reads it before making a live lookup. Turn it off with `ASSISTANT_DAILY_INSIGHTS=false`. It runs with the web process's background workers.

## Adding an integration

Integrations are installable Python plugins built on `lifna_energy.sdk`; start with the [plugin quickstart](docs/plugins/quickstart.md) and the fictional example in `examples/plugin-example`. The operator of an instance chooses which plugins load (`ENABLED_PLUGINS`); households on a shared instance choose among them and never upload code. Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [extension developer guide](docs/EXTENSIONS.md). Implement the versioned extension contract first and declare connection state, capability, freshness, quality, recovery state, permissions, and diagnostics. Add fictional fixtures and tests. Do not infer a writable capability from a sensor. Before enabling writes, document the official/community API basis, rate limits, scopes, licence/attribution, safety limits, acknowledgements, expiry and idempotency behaviour.

## Plugins and weather

The initial versioned plugin framework is local-first. It has manifests, compatibility validation, lifecycle contract methods, scoped local subprocess protocol, health/freshness models, and a first-party catalog. Open-Meteo is the one working direct weather adapter: after a household confirms a location, it provides modelled current conditions and an hourly forecast. Met Office, Octopus, GivEnergy, Vaillant, Meross and Home Assistant are deliberately shown as optional configuration targets or manifest placeholders until their respective live adapters are implemented and verified. See [plugin docs](docs/plugins/quickstart.md) and [weather provider terms](docs/plugins/weather-providers.md).

## Security, licence, and support

Apache-2.0 applies; see [LICENSE](LICENSE), [NOTICE](NOTICE), and the initial [dependency licence review](DEPENDENCIES.md). The backend dependency set must be licence-reviewed before every release and any bundled notices retained. CI runs backend tests, frontend type/build checks, and Gitleaks secret scanning.

For private vulnerability reporting, follow [SECURITY.md](SECURITY.md). See [CHANGELOG.md](CHANGELOG.md) for release history and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) for community expectations.

## Remaining setup questions

Before configuring a live home, confirm the Home Assistant entity mappings, Meross models/room capability, Sync Energy charger model and telemetry route, export tariff/rates, and which verified controls may be enabled. These inputs belong in a private configuration, never source code.
