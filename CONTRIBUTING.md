# Contributing

Thank you for helping make home-energy tooling more open and portable. By contributing, you agree that your contributions are licensed under Apache-2.0.

## Local workflow

Use Node.js 22+, run `npm install`, then run `npm test`, `npm run check`, and `npm run build` before opening a pull request. CI runs the same checks plus secret scanning.

## Adding an integration

1. Create an adapter under `backend/app/integrations/` that extends `ReadOnlyIntegration`.
2. Register/configure it server-side; never auto-enable it or expose its credentials to the React client.
3. Keep all account identifiers, URLs, limits, device mappings, and credentials in private user configuration or environment variables.
4. Make observation and control capabilities explicit. Control must be opt-in and implement the safeguards in the README.
5. Add backend unit tests and frontend tests using fictional fixtures only.
6. Add a row to the integration table in `README.md` identifying its API basis—official documented, official undocumented/private, or community—and its capabilities, limitations, authentication/scopes, rate limits, and attribution/licensing.
7. Review any new dependency's licence for compatibility with Apache-2.0, preserve required notices, and update `NOTICE` if attribution is required.

Do not submit credentials, tokens, device serial numbers, addresses, household readings, screenshots containing private data, or a real configuration file. If a secret is committed, revoke it immediately and report the exposure privately under `SECURITY.md`.

## Code and community

Keep changes small, documented, and tested. Discuss substantial designs in an issue first. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).
