# Plugin security

Python cannot sandbox code inside the same process, so lifnaEnergy is explicit
about who decides what runs.

| Plugin source | Who installs it | Where it runs |
| --- | --- | --- |
| First-party | Shipped with lifnaEnergy | Worker process |
| Third-party package | The operator of an instance (a self-hoster on their own machine, or whoever runs a hosted instance) | Worker process, with the same trust as core code |
| Household upload | Not supported | Never |

- Installing a package does not run it. Only entry points listed in
  `ENABLED_PLUGINS` are imported.
- Households on a shared instance choose from loaded plugins and enter their own
  credentials. They can never add code.
- Credentials are encrypted with `CREDENTIALS_KEY`, decrypted only when a job runs,
  and handed only to that plugin for that household. The API never returns them.
- Each manifest declares the network hosts, secret fields and controls it needs.
  Review them before adding a plugin to `ENABLED_PLUGINS`; a plugin with network
  access and your credentials can do anything those credentials allow.
- Plugin exception details are logged on the server only, never shown in the UI.

Install plugins only from sources you trust. Report vulnerabilities privately via
`SECURITY.md`.
