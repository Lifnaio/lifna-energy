# Extension developer guide

New integrations should be written as installable plugins: see the
[plugin quickstart](plugins/quickstart.md). This page describes the shared v1
contract and the older manifest-only local extensions.

Extensions use `lifna.energy/extensions/v1`, defined in `backend/lifna_energy/sdk/contracts.py` (imported as `lifna_energy.sdk`). The same provider-neutral contract supports device readings, controls, tariffs, events, and forecasts. Every implementation must provide health information with freshness, rate-limit state, and diagnostics.

## Manifest

Each local extension starts with `manifest.json`. See `extensions/example-static/manifest.json`.

Required fields are `id`, `name`, `api_version`, `version`, and `capabilities`. The manifest must also declare supported device types, JSON configuration schema, and required permissions. The registry rejects unsupported API versions and unknown capabilities; malformed manifests are not executed.

## Capabilities and safety

- `readings`: timestamped measured/estimated/forecast values.
- `tariffs`, `events`, `forecasts`: timestamped source data, never silently represented as actual readings.
- `controls`: only when the adapter has implemented acknowledgement, configured bounds, rate limits, expiry, and idempotency handling.

`ControlRequest` includes a command id, idempotency key, and expiry. Extensions must reject stale, duplicate, or out-of-scope requests. Do not claim a device protocol is supported until it has tests and real-device verification.

## Local execution

Custom code is local-only and communicates with a future home agent over JSON lines on standard input/output. The included `local_process.py` is the reference boundary: it never imports a custom extension into the API process, has a timeout, uses a minimal environment, and supplies only explicitly scoped configuration. It is not a security sandbox; deploy local extensions from trusted sources and grant the narrowest permissions possible.

The managed backend will accept manifests and data from an authenticated agent, but will not run arbitrary user extension code.

## Test an extension

Start with fictional fixture data and a `health` operation. Copy the example directory outside source control, configure it under the private `EXTENSIONS_DIR`, and verify its manifest at `/api/v1/extensions`. Add contract tests for malformed configuration, stale data, rate limits, command duplication, expiry, and every declared write capability.
