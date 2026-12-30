# Dependency licence review

This project is Apache-2.0. The direct runtime/build dependencies selected for the initial release are compatible with that licence:

| Dependency | Purpose | Upstream licence |
| --- | --- | --- |
| FastAPI | API framework | MIT |
| Uvicorn | ASGI server | BSD-3-Clause |
| SQLAlchemy | persistence | MIT |
| Alembic | migrations | MIT |
| Pydantic Settings | configuration | MIT |
| psycopg 3 | PostgreSQL driver (used unmodified as a library) | LGPL-3.0-only |
| myPyllant | Vaillant plugin: unofficial myVAILLANT client (pulls in aiohttp, Apache-2.0 AND MIT) | MIT |
| meross_iot | Meross plugin: unofficial Meross cloud client (pulls in paho-mqtt, EPL-2.0 OR EDL-1.0, used under EDL-1.0; pycryptodomex, BSD-2-Clause and public domain) | MIT |
| anthropic | Optional energy assistant: official Anthropic Python SDK | Apache-2.0 |
| React / React DOM | interface | MIT |
| Vite and React plugin | frontend build | MIT |
| TypeScript | type checking | Apache-2.0 |
| Vitest | frontend tests | MIT |
| lucide-react | interface icons, the set Lifna UI uses | ISC |
| Inter (`@fontsource-variable/inter`) | interface font, bundled with the app | OFL-1.1 (the font keeps its own licence) |
| Lifna UI (`@lifnaio/ui`) | design tokens (CSS variables); its Tailwind peer dependencies are installed but unused | MIT |

Direct dependency licensing was reviewed against the upstream package metadata at the time of selection. Lockfiles record the resolved frontend tree. Before a release, run a fresh automated licence scan for all transitive dependencies, retain every required notice in `NOTICE`, and do not add a dependency whose obligations conflict with Apache-2.0 distribution.

GitHub Actions and Docker base images are not redistributed as part of the application source. Their upstream licence notices remain with their respective projects.
