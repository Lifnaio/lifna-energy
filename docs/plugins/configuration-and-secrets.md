# Configuration and secrets

- A plugin's `configuration_schema` lists its settings under `properties`, each with
  a simple `type` (`string`, `integer`, `number`, `boolean`) and optional `enum`. The
  API rejects unknown keys and wrong types. `job_intervals` lets a household slow a
  job down; it can never go below the job's `minimum_seconds`.
- `secret_fields` names the credentials a plugin needs. They are saved through
  `PUT /api/v1/plugins/{id}/credentials`, encrypted with `CREDENTIALS_KEY` in the
  `plugin_credentials` table, and never appear in API responses, manifests, logs or
  source control. The API shows only which fields are saved and when.
- Rotate `CREDENTIALS_KEY` by setting it to `new-key,old-key`: new values are sealed
  with the new key and existing ones still decrypt. Remove the old key once every
  credential has been saved again.
