# Security policy

## Reporting a vulnerability

Please do not open a public issue for suspected vulnerabilities, leaked credentials, unsafe automation behaviour, or privacy exposures. Report them privately through GitHub's [private vulnerability reporting](https://github.com/Lifnaio/lifna-energy/security/advisories/new) (the **Report a vulnerability** button on the repository's Security tab).

Include a concise description, affected version/commit, reproduction using fictional data, impact, and any suggested mitigation. Do not attach real household telemetry, addresses, device IDs, account details, or active tokens.

## Safety and privacy scope

Control integrations can affect physical equipment. They must fail safe, remain opt-in, and avoid operating outside configured constraints. Credentials and private configuration must be kept outside source control; CI includes Gitleaks scanning, but it is not a substitute for revocation and incident response.
