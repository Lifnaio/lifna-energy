# Plugin quickstart

Copy `extensions/example-static`, give it a unique dotted ID, retain `lifna.energy/extensions/v1`, and add it to the local `extensions/` directory. Restart Compose and inspect `/api/v1/extensions`. Manifests are discovered but custom code is not silently run.

Implement fixture-backed `health` and `readings` first. Use only provider-neutral types from `backend/app/extensions/contracts.py`.
