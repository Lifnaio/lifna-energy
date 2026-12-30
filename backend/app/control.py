"""Battery control behind a safety gate.

The planner decides when the GivEnergy battery should charge from the grid and
when it should export in an Octopus saving event. This module turns those
decisions into commands, but only when every part of the gate is open:

1. the server allows live commands (``ALLOW_LIVE_COMMANDS=true``);
2. the household turned battery control on in the app;
3. battery control is not paused (by the household, or because someone changed
   the inverter outside lifnaEnergy);
4. the Home Assistant add-on is paired and sent readings in the last few
   minutes, and the battery reading is fresh. When lifnaEnergy runs only in
   Home Assistant it writes to GivTCP itself instead, and must not be paired.

Commands are written to the store before anything is sent, with an
idempotency key and an expiry. The cloud never reaches into the home: the Home
Assistant add-on asks for due commands over HTTPS, writes them to GivTCP on the
home network, reads the settings back and reports the result
(``home_sync.run_commands``). Before its first write the add-on saves a snapshot
of the inverter's settings so they can be restored with one tap.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

from .config import get_settings
from .db import SessionLocal, SettingRecord
from .domain.planner import LONDON

logger = logging.getLogger(__name__)
DEVICE = "givenergy:battery"
AGENT_FRESH = timedelta(minutes=5)
BATTERY_FRESH = timedelta(minutes=10)
KEEP_COMMANDS = 200
NO_RESULT_AFTER = timedelta(minutes=10)
ACTIONS = ("set_charge_slot", "force_export", "restore_snapshot")
OPEN_STATES = ("queued", "sent")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _key(household_id: int) -> str:
    return f"control:{household_id}"


def load(household_id: int, sessions=SessionLocal) -> dict:
    with sessions() as db:
        row = db.get(SettingRecord, _key(household_id))
    value = json.loads(row.value) if row else {}
    return {"battery_enabled": False, "paused": False, "pause_reason": None, "snapshot": None, **value}


def save(household_id: int, value: dict, sessions=SessionLocal) -> None:
    with sessions() as db:
        row = db.get(SettingRecord, _key(household_id))
        if row:
            row.value, row.updated_at = json.dumps(value), _now()
        else:
            db.add(SettingRecord(key=_key(household_id), value=json.dumps(value), updated_at=_now()))
        db.commit()


def _store(household_id: int, sessions=SessionLocal):
    from .integrations.octopus_platform.store import Store
    return Store(household_id, sessions)


def commands(household_id: int, sessions=SessionLocal) -> list[dict]:
    return sorted(_store(household_id, sessions).rows("command"), key=lambda c: c["created_at"], reverse=True)


def _put_command(household_id: int, command: dict, sessions=SessionLocal) -> None:
    _store(household_id, sessions).put("command", command, key=command["id"])


def _agent_seen(household_id: int, sessions=SessionLocal) -> datetime | None:
    from .home_sync import pairing_status
    status = pairing_status(household_id)
    if not status.get("paired") or not status.get("last_seen"):
        return None
    return datetime.fromisoformat(status["last_seen"])


def _battery_seen(household_id: int, sessions=SessionLocal) -> datetime | None:
    from .plugins.store import PluginStore
    rows = [r for r in PluginStore(sessions).latest_for_household(household_id) if r["metric"] == "battery_soc_pct"]
    return max((r["observed_at"] for r in rows), default=None)


def gate(household_id: int, now: datetime | None = None, sessions=SessionLocal) -> dict:
    """Whether battery commands may be sent now, and if not, the first reason why not."""
    now = now or _now()
    state = load(household_id, sessions)
    battery = _battery_seen(household_id, sessions)
    from .home_sync import is_home_install, local_control_problem
    local = is_home_install()
    server_why = ("Live control is turned off on the server. Set ALLOW_LIVE_COMMANDS=true in the hosting settings to allow it.")
    agent_why = "lifnaEnergy in Home Assistant hasn't checked in for a few minutes, so commands can't reach the battery."
    if local:
        # This copy writes to GivTCP itself, so there is no other app to hear from.
        problem = local_control_problem(household_id)
        agent, agent_why = (None if problem else now), problem or ""
        server_why = "Live control is turned off. Turn on Allow battery control in the app's Configuration tab in Home Assistant, then restart it."
    else:
        agent = _agent_seen(household_id, sessions)
    checks = [
        ("server", get_settings().allow_live_commands, server_why),
        ("enabled", state["battery_enabled"], "Battery control is off. Turn it on below when you're ready."),
        ("not_paused", not state["paused"], state.get("pause_reason") or "Battery control is paused."),
        ("agent", agent is not None and now - agent <= AGENT_FRESH, agent_why),
        ("battery", battery is not None and now - battery <= BATTERY_FRESH, "The battery reading is out of date."),
    ]
    failing = next(((name, why) for name, ok, why in checks if not ok), None)
    return {"open": failing is None, "blocked_by": failing[0] if failing else None,
            "reason": failing[1] if failing else None, "local": local, "checks": {name: bool(ok) for name, ok, _ in checks},
            "agent_last_seen": agent.isoformat() if agent else None, "battery_last_seen": battery.isoformat() if battery else None}


def _local_hm(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(LONDON).strftime("%H:%M")


def desired(plan: dict, now: datetime) -> list[dict]:
    """Battery commands the plan calls for: the next grid charge window, and exports in saving events."""
    if not plan.get("available"):
        return []
    out = []
    # Only windows still to come: one already running was set up before it started, and the plan's view of it
    # starts at "now", which would rewrite the slot every half-hour.
    charge = next((a for a in plan.get("actions") or [] if a["kind"] == "battery" and a["mode"] == "charge"
                   and datetime.fromisoformat(a["start"]) > now), None)
    if charge:
        params = {"start": _local_hm(charge["start"]), "finish": _local_hm(charge["end"]),
                  "target_pct": int(charge["target_pct"])}
        out.append({"action": "set_charge_slot", "params": params, "not_before": now.isoformat(),
                    "expires_at": charge["end"], "reason": charge["reason"],
                    "key": f"{DEVICE}:set_charge_slot:{charge['start'][:10]}:{params['start']}-{params['finish']}:{params['target_pct']}"})
    for action in plan.get("actions") or []:
        if action["kind"] == "battery" and action["mode"] == "export" and datetime.fromisoformat(action["start"]) > now:
            start, end = datetime.fromisoformat(action["start"]), datetime.fromisoformat(action["end"])
            minutes = max(1, min(360, int((end - start).total_seconds() // 60)))
            out.append({"action": "force_export", "params": {"minutes": minutes}, "not_before": start.isoformat(),
                        "expires_at": action["end"], "reason": action["reason"],
                        "key": f"{DEVICE}:force_export:{action['start']}"})
    return out


def queue(household_id: int, action: str, params: dict, *, key: str, expires_at: str, not_before: str | None = None,
          reason: str = "", now: datetime | None = None, plan_id: str | None = None, sessions=SessionLocal) -> dict | None:
    """Write a command before it is sent. Returns None when the same command already exists (idempotent)."""
    now = now or _now()
    existing = {c["key"]: c for c in reversed(commands(household_id, sessions))}
    if key in existing and existing[key]["state"] in ("queued", "sent", "acknowledged", "not_confirmed"):
        if plan_id and existing[key]["state"] == "queued" and existing[key].get("plan_id") != plan_id:
            # The same command is still wanted by the newer plan: carry it over rather than queue it twice.
            _put_command(household_id, {**existing[key], "plan_id": plan_id}, sessions)
        return None
    if action == "set_charge_slot":
        # A newer charge slot replaces one that has not gone out yet.
        for command in existing.values():
            if command["action"] == action and command["state"] == "queued":
                _put_command(household_id, {**command, "state": "superseded", "finished_at": now.isoformat()}, sessions)
        last = next((c for c in commands(household_id, sessions) if c["action"] in ("set_charge_slot", "restore_snapshot")
                     and c["state"] in ("acknowledged", "not_confirmed")), None)
        if last and last["action"] == "set_charge_slot":
            # What the inverter should still be set to; if it isn't, someone changed it outside lifnaEnergy.
            params = {**params, "expect_current": {k: last["params"][k] for k in ("start", "finish", "target_pct")}}
    command = {"id": uuid.uuid4().hex, "key": key, "device": DEVICE, "action": action, "params": params, "state": "queued",
               "plan_id": plan_id,
               "reason": reason, "created_at": now.isoformat(), "not_before": not_before or now.isoformat(),
               "expires_at": expires_at, "sent_at": None, "finished_at": None, "detail": None, "readback": None}
    _put_command(household_id, command, sessions)
    _prune(household_id, sessions)
    return command


def _prune(household_id: int, sessions=SessionLocal) -> None:
    from sqlalchemy import delete

    from .db import ProviderRecord
    old = commands(household_id, sessions)[KEEP_COMMANDS:]
    if not old:
        return
    with sessions() as db:
        db.execute(delete(ProviderRecord).where(ProviderRecord.household_id == household_id, ProviderRecord.kind == "command",
                                                ProviderRecord.key.in_([c["id"] for c in old])))
        db.commit()


def live_engine(plan: dict) -> str:
    """Which planner's battery decisions may go live. New optimiser behaviour needs OPTIMISER_V2_LIVE=true."""
    if plan.get("engine") == "v2" and get_settings().optimiser_v2_live_commands:
        return "v2"
    return "legacy"


def _plan_id(items: list[dict]) -> str:
    return hashlib.sha1("|".join(sorted(i["key"] for i in items)).encode()).hexdigest()[:12]


def last_dispatch_note(household_id: int, sessions=SessionLocal) -> str | None:
    return load(household_id, sessions).get("dispatch_note")


def sync_battery(household_id: int, plan: dict, now: datetime | None = None, sessions=SessionLocal) -> list[dict]:
    """Queue the battery commands the plan needs, if the gate is open and the plan passed validation.

    A plan with blocking validation errors is never dispatched: the commands already queued from the last valid
    plan stay as they are. Commands queued for an older plan that the new plan no longer wants are superseded
    before they can be sent.
    """
    now = now or _now()
    if not gate(household_id, now, sessions)["open"]:
        return []
    state = load(household_id, sessions)
    validation = plan.get("validation")
    if validation is not None and not validation.get("eligible", False):
        first = next((f["message"] for f in validation.get("findings", []) if f["severity"] == "blocking"), "validation failed")
        state["dispatch_note"] = f"Plan not dispatched: {first} The last valid battery settings stay in place."
        save(household_id, state, sessions)
        logger.warning("plan for household %s not dispatched: %s", household_id, first)
        return []
    items = desired(plan, now)
    plan_id = _plan_id(items)
    state["current_plan_id"], state["dispatch_note"] = plan_id, None
    save(household_id, state, sessions)
    created = []
    for item in items:
        command = queue(household_id, item["action"], item["params"], key=item["key"], expires_at=item["expires_at"],
                        not_before=item["not_before"], reason=item["reason"], now=now, plan_id=plan_id, sessions=sessions)
        if command:
            created.append(command)
    wanted = {i["key"] for i in items}
    for command in commands(household_id, sessions):
        if command["state"] == "queued" and command["action"] != "restore_snapshot" and command["key"] not in wanted:
            _put_command(household_id, {**command, "state": "superseded", "finished_at": now.isoformat(),
                                        "detail": "Replaced by a newer plan."}, sessions)
    return created


def cancel_open(household_id: int, why: str, now: datetime | None = None, sessions=SessionLocal) -> None:
    now = now or _now()
    for command in commands(household_id, sessions):
        if command["state"] == "queued":
            _put_command(household_id, {**command, "state": "cancelled", "detail": why, "finished_at": now.isoformat()}, sessions)


# Called by the Home Assistant add-on with its pairing code --------------------

def due(household_id: int, now: datetime | None = None, sessions=SessionLocal) -> list[dict]:
    """Commands to send now. Re-checks the gate; marks them sent. A restore is allowed whenever the server allows control."""
    now = now or _now()
    open_now = gate(household_id, now, sessions)["open"]
    out = []
    for command in sorted(commands(household_id, sessions), key=lambda c: c["created_at"]):
        if command["state"] == "sent" and now - datetime.fromisoformat(command["sent_at"]) > NO_RESULT_AFTER:
            _put_command(household_id, {**command, "state": "failed", "finished_at": now.isoformat(),
                                        "detail": "Home Assistant did not report a result."}, sessions)
            continue
        if command["state"] != "queued":
            continue
        if datetime.fromisoformat(command["expires_at"]) <= now:
            _put_command(household_id, {**command, "state": "expired", "finished_at": now.isoformat()}, sessions)
            continue
        if datetime.fromisoformat(command["not_before"]) > now:
            continue
        current_plan = load(household_id, sessions).get("current_plan_id")
        if command.get("plan_id") and current_plan and command["plan_id"] != current_plan:
            _put_command(household_id, {**command, "state": "superseded", "finished_at": now.isoformat(),
                                        "detail": "The plan changed before this was sent."}, sessions)
            continue
        allowed = open_now or (command["action"] == "restore_snapshot" and get_settings().allow_live_commands)
        if not allowed:
            continue
        sent = {**command, "state": "sent", "sent_at": now.isoformat()}
        _put_command(household_id, sent, sessions)
        out.append({k: sent[k] for k in ("id", "action", "params", "expires_at")})
    return out


RESULT_STATES = ("acknowledged", "not_confirmed", "failed", "manual_change", "expired")


def record_result(household_id: int, command_id: str, state: str, detail: str | None, readback: dict | None,
                  snapshot: dict | None, now: datetime | None = None, sessions=SessionLocal) -> dict:
    now = now or _now()
    command = _store(household_id, sessions).get("command", key=command_id)
    if command is None or command["state"] != "sent":
        raise KeyError(command_id)
    updated = {**command, "state": state, "detail": (detail or "")[:500] or None, "readback": readback,
               "finished_at": now.isoformat()}
    _put_command(household_id, updated, sessions)
    control = load(household_id, sessions)
    if snapshot and not control.get("snapshot"):
        control["snapshot"] = {"taken_at": now.isoformat(), "settings": snapshot}
    if state == "manual_change":
        control.update(paused=True, pause_reason="Paused: the battery's charge settings were changed outside lifnaEnergy "
                       "(for example in the GivEnergy app). Your change was kept. Resume when you're ready.")
        cancel_open(household_id, "Paused after a change outside lifnaEnergy.", now, sessions)
    save(household_id, control, sessions)
    return updated


# Household actions -----------------------------------------------------------

def set_enabled(household_id: int, enabled: bool, sessions=SessionLocal) -> dict:
    control = load(household_id, sessions)
    control["battery_enabled"] = enabled
    if enabled:
        control.update(paused=False, pause_reason=None, enabled_at=_now().isoformat())
    else:
        cancel_open(household_id, "Battery control turned off.", sessions=sessions)
    save(household_id, control, sessions)
    return control


def set_paused(household_id: int, paused: bool, sessions=SessionLocal) -> dict:
    control = load(household_id, sessions)
    control.update(paused=paused, pause_reason="Paused by you." if paused else None)
    if paused:
        cancel_open(household_id, "Paused.", sessions=sessions)
    save(household_id, control, sessions)
    return control


def request_restore(household_id: int, sessions=SessionLocal) -> dict | None:
    """Queue putting the inverter back to the snapshot taken before lifnaEnergy's first change."""
    control = load(household_id, sessions)
    if not control.get("snapshot"):
        return None
    cancel_open(household_id, "Replaced by restoring your settings.", sessions=sessions)
    now = _now()
    return queue(household_id, "restore_snapshot", {"settings": control["snapshot"]["settings"]},
                 key=f"{DEVICE}:restore:{now.isoformat()}", expires_at=(now + timedelta(hours=1)).isoformat(),
                 reason="You asked to restore the battery settings saved before lifnaEnergy's first change.",
                 now=now, sessions=sessions)


def view(household_id: int, sessions=SessionLocal) -> dict:
    control = load(household_id, sessions)
    return {"live_commands_allowed": get_settings().allow_live_commands, "battery_enabled": control["battery_enabled"],
            "paused": control["paused"], "pause_reason": control.get("pause_reason"),
            "snapshot_taken_at": (control.get("snapshot") or {}).get("taken_at"),
            "gate": gate(household_id, sessions=sessions),
            "commands": [{k: c.get(k) for k in ("id", "action", "params", "state", "reason", "created_at", "sent_at",
                                                 "finished_at", "detail", "expires_at")}
                         for c in commands(household_id, sessions)[:20]]}
