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
export DEMO_MODE=false
# Sign in Home Assistant administrators automatically when they open lifnaEnergy
# from the sidebar. Only requests from the ingress proxy are trusted for this.
export HOME_ASSISTANT_AUTH=true
# The choices on the app's Configuration tab. Missing ones stay off.
option() {
  python -c "import json,sys;v=json.load(open('/data/options.json')).get(sys.argv[1]);print('' if v is None else str(v).lower() if isinstance(v,bool) else v)" "$1" 2>/dev/null || true
}
ALLOW_LIVE_COMMANDS="$(option allow_battery_control)"
export ALLOW_LIVE_COMMANDS="${ALLOW_LIVE_COMMANDS:-false}"
OPTIMISER_V2_LIVE="$(option use_new_optimiser)"
export OPTIMISER_V2_LIVE="${OPTIMISER_V2_LIVE:-false}"
ASSISTANT_ENABLED="$(option assistant_enabled)"
export ASSISTANT_ENABLED="${ASSISTANT_ENABLED:-false}"
ANTHROPIC_API_KEY="$(option anthropic_api_key)"
export ANTHROPIC_API_KEY
ASSISTANT_MODEL="$(option assistant_model)"
export ASSISTANT_MODEL="${ASSISTANT_MODEL:-claude-sonnet-5-5}"
LEVEL="$(python -c "import json;print(json.load(open('/data/options.json')).get('log_level','info'))" 2>/dev/null || echo info)"
# Optional GivTCP REST API key, for battery commands when GivTCP has one set.
GIVTCP_API_KEY="$(python -c "import json;print(json.load(open('/data/options.json')).get('givtcp_api_key') or '')" 2>/dev/null || true)"
export GIVTCP_API_KEY
cd /app
alembic upgrade head
# Home Assistant's ingress proxy (172.30.32.2) reaches this port. Proxy headers
# stay off so the server sees the proxy's own address, which is what
# automatic sign-in checks before trusting the Home Assistant user headers.
exec uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000 --log-level "$LEVEL" \
  --no-proxy-headers
