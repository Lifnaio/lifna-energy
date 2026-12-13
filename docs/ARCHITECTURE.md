# Architecture and deployment model

lifnaEnergy has one domain/planning core and one extension contract. Deployment changes where the API, data store, scheduler, and provider adapters run; it does not create a second set of energy models or safety rules.

## Implemented today: local/self-hosted

Docker Compose runs the UI, API, SQLite storage, observation scheduler, deterministic planning domain, and extension manifest registry on the user's own machine. It works with no Home Assistant, lifnaEnergy account, or cloud service. The fictional demo remains the default until a provider is deliberately configured.

Bundled integrations are trusted code shipped with lifnaEnergy. Home Assistant is a bundled, read-only migration adapter with a declared manifest. It is not required and its authentication/entity polling is not implemented yet. Real weather is an optional direct provider adapter and only runs when private coordinates are supplied locally.

User-installed extensions are local-only. The registry reads a versioned manifest before an extension can be considered. The subprocess protocol establishes a separate-process boundary, restricted environment, explicit input/output, and timeout. The future local agent will own extension execution. A shared hosted backend will never execute user-supplied extension code.

## Planned, not running or offered

The managed hosted service and local home agent are architecture targets, not an available product:

- hosted accounts and household-isolated credential storage;
- an authenticated, encrypted outbound agent connection (no router port forwarding);
- pairing, revocation, reconnect/backoff, version compatibility, and local credential rotation;
- local command gate enforcement, safe schedules through outages, command expiry/deduplication, and a device lease so local and cloud planners cannot control the same device simultaneously.

No subscription, hosted endpoint, cloud account, cloud credential store, or remote control plane is introduced by this repository.

## Boundaries

```text
React UI -> FastAPI API -> domain/planner -> ProviderExtension contract -> bundled adapter or local extension
                                       \-> SQLite + scheduler

Future hosted deployment: hosted API/planner <encrypted outbound link> local home agent -> LAN adapters
```

The planner must continue to issue only validated, idempotent, unexpired commands. Provider adapters expose their actual capabilities; a sensor never grants control. The local agent will retain limits, acknowledgements, fallback schedules, manual overrides, and device leases even when the hosted service is unreachable.
