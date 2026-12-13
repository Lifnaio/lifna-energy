# Plugin security

Discovery and installation do not execute untrusted code. Custom local plugins run outside the core process with scoped configuration and timeouts; subprocess isolation is not a complete security sandbox. Install trusted code only. The shared hosted backend must never run arbitrary uploaded plugins. Report vulnerabilities privately via `SECURITY.md`.
