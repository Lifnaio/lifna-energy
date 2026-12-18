# Hosting on Laravel Cloud

Laravel Cloud runs lifnaEnergy as a FastAPI application on its Python runtime.
Its filesystem is wiped on every deploy, restart and scale-down, so the app keeps
all state in a Cloud Postgres database and reads its credentials key from the
environment. Home Assistant and other devices on your home network are not
reachable from Cloud, and user-installed extensions must not run there.

## Resources

- **App cluster**: one instance. Turn **Scale to zero** off, so that the
  scheduler and the Octopus sync keep running, and leave **Autoscaling** off.
- **Database**: attach a Laravel Serverless Postgres database. Cloud injects
  `DATABASE_URL`; the app selects the psycopg 3 driver for it automatically.

## Environment settings

**Python version**: `.python-version` pins Python 3.12, the version CI and the
Docker image use. Without it Cloud picks the lowest version that satisfies
`requires-python` (3.11).

**Build commands**

Cloud installs the Python dependencies from `pyproject.toml` before the build
commands run, inside its own virtualenv (so `pip install --user` fails). Only the
UI needs building:

```sh
cd frontend && npm ci --ignore-scripts && npm run build
```

The Vite build writes the UI into `backend/static`, which FastAPI serves.

**Deploy commands** (run before each release goes live)

```sh
alembic upgrade head
```

**Start command**

```sh
uvicorn app.main:app --app-dir backend --host :: --port $PORT --proxy-headers --forwarded-allow-ips='*'
```

Cloud reaches the app over IPv6 on `$PORT`, so keep `--host ::`.

**Health checks**: point the startup and readiness checks at `/api/v1/health`.

**Environment variables**

| Variable | Value |
| --- | --- |
| `CREDENTIALS_KEY` | A Fernet key. Generate one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and keep it secret. Changing it makes saved provider credentials unreadable; to rotate, set `new-key,old-key`. |
| `ENABLED_PLUGINS` | Comma-separated ids of installed plugin packages to load. Leave empty until a plugin is added to `pyproject.toml`. Households can only use plugins listed here and cannot upload code. |
| `SECURE_COOKIES` | `true` |
| `DEMO_MODE` | `false` for real accounts, `true` for the fictional demo |
| `ALLOW_LIVE_COMMANDS` | `false`. Set `true` only when you want battery control available; it still needs the switch on the Comfort page (see [automation](automation.md)). |
| `OPTIMISER_V2_LIVE` | `false`. Battery control keeps using the previous planner's decisions until this is `true`; the new optimiser always plans in practice mode. |
| `WEB_CONCURRENCY` | `1` |
| `ALLOW_REGISTRATION` | Leave unset: only the first account can register. Set `true` to let more households sign up. |
| `TIMEZONE` | `Europe/London` (default) |

`DATABASE_URL` is injected by Cloud when the database is attached; do not set it
by hand.

## Background work

By default the observation scheduler and the Octopus sync run inside the web
process. Octopus jobs are claimed with database leases, so extra processes never
run the same job twice. To run them separately instead, set
`BACKGROUND_WORKERS=false` and add a custom background process to the App cluster:

```sh
cd backend && python -m app.worker
```

## Forgotten password

lifnaEnergy has no email reset yet. From the environment's **Commands** tab, run:

```sh
cd backend && python -m app.reset_password you@example.com
```

It prints a new random password once and signs that account out everywhere.
Sign in with it and keep it in a password manager. The command output stays in
Cloud's command history, so treat that history as private.
