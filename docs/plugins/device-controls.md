# Device controls

Enabling a plugin is not authorising control. A command requires declared write capability, permission, configured bounds, fresh telemetry, acknowledgement, rate-limit handling, expiry, and an idempotency key. Reject duplicates, stale commands, and competing controller leases. The current release has no direct device-control plugin.
