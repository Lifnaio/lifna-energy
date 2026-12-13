# Local operations

## Install and upgrade

Copy `.env.example` to `.env`, review it, then run `docker compose up --build -d`. Upgrade by backing up first, pulling the desired source revision, and running the same command. Migrations run during startup.

## Backup and restore

The only default persistent state is the Docker `lifna-data` volume. Stop the service before restoring. Create a portable SQLite backup with:

```sh
mkdir -p backups
docker compose exec -T lifna-energy python -c "import sqlite3; s=sqlite3.connect('/app/data/lifna_energy.db'); d=sqlite3.connect('/app/data/lifna_energy.backup.db'); s.backup(d); d.close(); s.close()"
docker compose cp lifna-energy:/app/data/lifna_energy.backup.db backups/lifna_energy-$(date +%F).db
```

To restore, stop the service, copy the reviewed backup into the data volume as `lifna_energy.db`, then start Compose. Never restore an unknown backup or overwrite a running database. Configuration and extension credentials live outside the volume: back them up separately in an encrypted, access-controlled location.

## Data export

Use a database backup for complete local portability. The current API returns demo dashboard data only; a user-facing historical reading export is planned and is not claimed as implemented. Do not export or commit raw household readings to this repository.

## Local-only guarantees

The local installation does not require a lifnaEnergy account, Home Assistant, router port forwarding, or any lifnaEnergy cloud endpoint. Providers you configure may naturally receive the requests required for their own API.
