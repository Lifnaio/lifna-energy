#!/bin/sh
# Start lifnaEnergy inside Home Assistant. The database and the key that
# encrypts saved logins live in /data, which survives restarts and updates and
# is included in Home Assistant backups.
set -e
mkdir -p /data
export DATABASE_URL="sqlite:////data/lifna_energy.db"
export CREDENTIALS_KEY_PATH="/data/credentials.key"
export ENABLED_PLUGINS="${ENABLED_PLUGINS:-org.lifnaenergy.vaillant,org.lifnaenergy.meross,org.lifnaenergy.givenergy}"
export BACKGROUND_WORKERS=true
LEVEL="$(python -c "import json;print(json.load(open('/data/options.json')).get('log_level','info'))" 2>/dev/null || echo info)"
cd /app
alembic upgrade head
# Only Home Assistant's ingress proxy (172.30.32.2) reaches this port.
exec uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000 --log-level "$LEVEL" \
  --proxy-headers --forwarded-allow-ips 172.30.32.2
