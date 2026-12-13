from datetime import datetime, timezone


def dashboard() -> dict:
    """Clearly labelled, invented figures used only when demo mode is enabled."""
    return {
        "mode": "demo",
        "label": "Illustrative demo data",
        "freshness": {"updated_at": datetime.now(timezone.utc).isoformat(), "quality": "simulated"},
        "home": {"temperature_c": 19.5, "target_c": 19.5, "net_cost_gbp": 2.84, "battery_percent": 68,
                 "battery_state": "holding for heating", "solar_kw": 0.0, "ev": "Ready by 07:00", "automation": "Monitoring only",
                 "plan": "Tomorrow looks colder. We’ll charge overnight and keep battery energy for heating.",
                 "suggestion": "Wait for the confirmed cheap period before charging the battery."},
        "costs": {"today": {"imported": 3.10, "standing": 0.54, "export": 0.80, "net": 2.84},
                  "forecast": "£3–£4 tomorrow", "rewards_confirmed": 0, "rewards_pending": 0,
                  "bars": [7, 4, 2, 3, 7, 18, 31, 24, 18, 12, 10, 18, 22, 32, 47, 60, 48, 31, 21, 13, 8]},
        "heating": {"status": "On target", "message": "Heating gently", "rooms": [
            {"name": "Living room", "actual": 19.5, "target": 19.5}, {"name": "Kitchen", "actual": 19.2, "target": 19.0},
            {"name": "Bedroom", "actual": 18.1, "target": 18.0}], "cop": 3.8, "spf": 3.5,
            "quality": "Estimated from simulated device data"},
    }
