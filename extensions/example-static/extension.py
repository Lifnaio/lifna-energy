#!/usr/bin/env python3
"""Non-production example of the local extension stdio protocol."""
import json
import sys
from datetime import datetime, timezone

for line in sys.stdin:
    request = json.loads(line)
    if request.get("operation") == "health":
        print(json.dumps({"state": "healthy", "checked_at": datetime.now(timezone.utc).isoformat()}))
    elif request.get("operation") == "readings":
        print(json.dumps({"readings": []}))
    else:
        print(json.dumps({"error": "unsupported operation"}))
