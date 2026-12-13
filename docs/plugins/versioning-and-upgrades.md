# Versioning and upgrades

- The contract id is `lifna.energy/extensions/v1`. Minor releases of
  `lifna_energy.sdk` only add optional fields and methods with defaults. A breaking
  change becomes `v2`, and the core will load v1 and v2 plugins side by side for at
  least one release.
- A plugin lists the contract versions it supports in `compatible_api_versions`. The
  loader refuses a plugin that does not support the running core's version and
  reports why in `GET /api/v1/plugins` under `unavailable`.
- Pin the SDK major version in your package dependencies so pip refuses an
  incompatible install.
- Each household's install records the plugin version that last saved it. Removing a
  plugin for a household (`DELETE /api/v1/plugins/{id}`) deletes its settings,
  credentials, state, jobs and readings for that household only.
