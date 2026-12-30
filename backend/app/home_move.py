"""Move a cloud household to the copy of lifnaEnergy running in Home Assistant.

The owner creates a move code in the cloud app: a random token, stored only as a
SHA-256 hash, that works for two hours and only until the move finishes. It is a
separate code because it can do what a pairing code never can: read the whole
household, saved provider logins included. Logins travel encrypted with a key
derived from the code, inside HTTPS.

The Home Assistant app pulls everything with that code (nothing connects into the
home):

1. history (readings, Octopus records), copied in pages. Copying the same rows
   twice is harmless, so a move that stops half-way can simply be started again;
2. a check that every reading arrived;
3. the switch, in one database transaction: settings, integrations and logins are
   saved and the pairing with the cloud is removed.

Removing the pairing is what keeps one controller per battery: the cloud only ever
reaches the battery through the pairing, and this copy only controls it when there
is none. Battery control always starts switched off after a move.

The cloud copy is kept, with its integrations and battery control turned off.
"""
from __future__ import annotations

import base64
import gzip
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import token_urlsafe
from typing import Literal

from cryptography.fernet import Fernet
from fastapi import APIRouter, Cookie, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, tuple_

from . import home_sync
from .config import get_settings
from .db import PluginCredential, PluginInstall, PluginStateRecord, ProviderRecord, ReadingRecord, SettingRecord
from .local_secrets import decrypt, encrypt

log = logging.getLogger("lifna.home_move")
router = APIRouter(prefix="/api/v1/home-sync/move", tags=["home-move"])

CODE_PREFIX = "lifnamove1."
CODE_VALID = timedelta(hours=2)
TOKEN_KEY = "home-move-token:"
HOUSEHOLD_KEY = "home-move-household:"
MOVED_KEY = "home-moved:"          # cloud: this household moved out
DONE_KEY = "home-move-done:"       # home: when this copy took over
PAGE = 5000

# Household settings that move, as "<name>:<household id>". Sessions, pairings, caches and running jobs do not.
SETTINGS = ("onboarding", "comfort", "optimiser", "assistant_notes", "plan_adjustments", "household_setup",
            "assistant_insights", "control")
OCTOPUS_LOGIN, MET_OFFICE_LOGIN = "octopus_credentials", "met-office"
GIVENERGY = home_sync.SYNCED_PLUGINS[0]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sessions():
    return home_sync.SessionLocal()


def _hash(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def _sealer(token: str) -> Fernet:
    return Fernet(base64.urlsafe_b64encode(sha256(b"lifna-move-logins:" + token.encode()).digest()))


# Sending side (cloud) --------------------------------------------------------
def create_code(household_id: int) -> str:
    token = token_urlsafe(32)
    with _sessions() as db:
        _drop_code(db, household_id)
        home_sync._put(db, TOKEN_KEY + _hash(token), {"household_id": household_id,
                                                      "expires_at": (_now() + CODE_VALID).isoformat()})
        home_sync._put(db, f"{HOUSEHOLD_KEY}{household_id}", {"token_hash": _hash(token)})
        db.commit()
    return token


def _drop_code(db, household_id: int) -> None:
    old = home_sync._get(db, f"{HOUSEHOLD_KEY}{household_id}")
    if old:
        home_sync._delete(db, TOKEN_KEY + old["token_hash"])
        home_sync._delete(db, f"{HOUSEHOLD_KEY}{household_id}")


def household_for_code(authorization: str | None) -> tuple[int, str]:
    scheme, _, token = (authorization or "").partition(" ")
    record = None
    if scheme.lower() == "bearer" and 20 <= len(token) <= 200:
        with _sessions() as db:
            record = home_sync._get(db, TOKEN_KEY + _hash(token))
    if not record or datetime.fromisoformat(record["expires_at"]) <= _now():
        raise HTTPException(status_code=401, detail="Move code missing, used or expired.")
    return int(record["household_id"]), token


def moved_at(household_id: int) -> str | None:
    with _sessions() as db:
        record = home_sync._get(db, f"{MOVED_KEY}{household_id}")
    return record["at"] if record else None


def export_account(household_id: int, token: str) -> dict:
    """Everything except the long history: settings, integrations, sealed logins, commands and row counts."""
    from .control import commands

    key_path, sealer = get_settings().credentials_key_path, _sealer(token)
    unreadable: list[str] = []

    def reseal(name: str, ciphertext: str) -> str | None:
        plain = decrypt(ciphertext, key_path)
        if plain is None:
            unreadable.append(name)
            return None
        return sealer.encrypt(plain.encode()).decode()

    with _sessions() as db:
        settings = {}
        for name in SETTINGS:
            row = db.get(SettingRecord, f"{name}:{household_id}")
            if row:
                settings[name] = row.value
        logins: dict = {"plugins": []}
        row = db.get(SettingRecord, f"{OCTOPUS_LOGIN}:{household_id}")
        if row and (sealed := reseal("Octopus", row.value)):
            logins["octopus"] = sealed
        row = db.get(SettingRecord, f"{MET_OFFICE_LOGIN}:{household_id}")
        if row:
            record = json.loads(row.value)
            if sealed := reseal("Met Office", record["api_key"]):
                logins["met_office"] = {**record, "api_key": sealed}
        for row in db.scalars(select(PluginCredential).where(PluginCredential.household_id == household_id)):
            if sealed := reseal(row.plugin_id, row.ciphertext):
                logins["plugins"].append([row.plugin_id, row.field, sealed])
        installs = [{"plugin_id": row.plugin_id, "enabled": row.enabled, "config": row.config, "version": row.plugin_version}
                    for row in db.scalars(select(PluginInstall).where(PluginInstall.household_id == household_id))]
        state = [[row.plugin_id, row.key, row.value] for row in
                 db.scalars(select(PluginStateRecord).where(PluginStateRecord.household_id == household_id))]
        readings = db.scalar(select(func.count()).select_from(ReadingRecord).where(ReadingRecord.household_id == household_id))
        records = db.scalar(select(func.count()).select_from(ProviderRecord).where(
            ProviderRecord.household_id == household_id, ProviderRecord.kind != "command"))
        identity = db.get(ProviderRecord, (household_id, "connection_identity", "current"))
        identity = json.loads(identity.value) if identity else None
    return {"settings": settings, "logins": logins, "installs": installs, "state": state, "readings": readings,
            "records": records, "octopus_identity": identity, "commands": commands(household_id, home_sync.SessionLocal),
            "unreadable": sorted(set(unreadable))}


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def export_rows(household_id: int, table: str, after: list[str] | None, limit: int = PAGE) -> dict:
    """One page of history in key order, and the key to continue from (None at the end)."""
    with _sessions() as db:
        if table == "readings":
            key = (ReadingRecord.plugin_id, ReadingRecord.device_id, ReadingRecord.metric, ReadingRecord.observed_at)
            query = select(ReadingRecord).where(ReadingRecord.household_id == household_id)
            if after:
                query = query.where(tuple_(*key) > (after[0], after[1], after[2], datetime.fromisoformat(after[3])))
            rows = [[r.plugin_id, r.device_id, r.metric, _utc(r.observed_at).isoformat(), r.value, r.text_value, r.quality]
                    for r in db.scalars(query.order_by(*key).limit(limit))]
            return {"rows": rows, "next": rows[-1][:4] if len(rows) == limit else None}
        key = (ProviderRecord.kind, ProviderRecord.key)
        query = select(ProviderRecord).where(ProviderRecord.household_id == household_id, ProviderRecord.kind != "command")
        if after:
            query = query.where(tuple_(*key) > (after[0], after[1]))
        rows = [[r.kind, r.key, r.value] for r in db.scalars(query.order_by(*key).limit(limit))]
        return {"rows": rows, "next": rows[-1][:2] if len(rows) == limit else None}


def finish_in_cloud(household_id: int) -> None:
    """The household now runs at home: stop controlling, polling and accepting codes. Its data is kept."""
    from .control import set_enabled

    set_enabled(household_id, False, home_sync.SessionLocal)
    home_sync.remove_pairing(household_id)
    with _sessions() as db:
        for row in db.scalars(select(PluginInstall).where(PluginInstall.household_id == household_id)):
            row.enabled = False
        home_sync._put(db, f"{MOVED_KEY}{household_id}", {"at": _now().isoformat()})
        _drop_code(db, household_id)
        db.commit()


# Receiving side (Home Assistant) --------------------------------------------
def split_code(code: str) -> tuple[str, str]:
    """A move code is "lifnamove1.<base64url address>.<token>"."""
    code = code.strip()
    if code.startswith(home_sync.CODE_PREFIX):
        raise ValueError("That is a pairing code. In the cloud app choose Create move code and paste that one.")
    if not code.startswith(CODE_PREFIX):
        raise ValueError("Paste the whole move code from the cloud app.")
    encoded, _, token = code[len(CODE_PREFIX):].partition(".")
    try:
        url = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
    except (ValueError, UnicodeDecodeError):
        url = ""
    if not url or not 20 <= len(token) <= 200:
        raise ValueError("That move code is incomplete. Copy it again from the cloud app.")
    return home_sync.check_cloud_url(url), token


class MoveRefused(Exception):
    """The cloud answered and said no; trying again will not help."""


def _post(url: str, token: str, payload: dict, timeout: float = 60) -> dict:
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept-Encoding": "gzip",
        "User-Agent": "lifnaEnergy-home-move"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return json.loads(body)
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise MoveRefused("The cloud app did not accept the move code. Codes work for two hours; create a new one there.") from None
        if error.code in (404, 405):
            raise MoveRefused("Your cloud lifnaEnergy is an older version that can't be moved yet. Update it first.") from None
        raise ConnectionError(f"The cloud app answered with HTTP {error.code}.") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise ConnectionError(f"Could not reach the cloud app: {getattr(error, 'reason', error)}.") from None


def _retrying(post, url: str, token: str, payload: dict, attempts: int = 4) -> dict:
    for attempt in range(1, attempts + 1):
        try:
            return post(url, token, payload)
        except ConnectionError:
            if attempt == attempts:
                raise
            time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


def _insert(db, model):
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert(model)


def import_rows(household_id: int, table: str, rows: list[list]) -> None:
    if not rows:
        return
    with _sessions() as db:
        if table == "readings":
            db.execute(_insert(db, ReadingRecord).on_conflict_do_nothing(), [
                {"household_id": household_id, "plugin_id": r[0], "device_id": r[1], "metric": r[2],
                 "observed_at": _utc(datetime.fromisoformat(r[3])), "value": r[4], "text_value": r[5], "quality": r[6]} for r in rows])
        else:
            statement = _insert(db, ProviderRecord)
            statement = statement.on_conflict_do_update(index_elements=["household_id", "kind", "key"],
                                                        set_={"value": statement.excluded.value})
            db.execute(statement, [{"household_id": household_id, "kind": r[0], "key": r[1], "value": r[2]} for r in rows])
        db.commit()


def import_account(household_id: int, token: str, account: dict, state: list[list], url: str, readings: int) -> None:
    """The switch: save settings, integrations and logins and remove the pairing, all or nothing."""
    key_path, sealer = get_settings().credentials_key_path, _sealer(token)
    now = _now()

    def seal(value: str) -> str:
        return encrypt(sealer.decrypt(value.encode()).decode(), key_path)

    def put(db, name: str, value: str) -> None:
        db.merge(SettingRecord(key=f"{name}:{household_id}", value=value, updated_at=now))

    with _sessions() as db:
        for name, value in account["settings"].items():
            if name not in SETTINGS:
                continue
            if name == "control":
                # Keep the snapshot and history, but controlling the battery from here is a new choice to make.
                control = json.loads(value)
                control.update(battery_enabled=False, paused=False, pause_reason=None, current_plan_id=None, dispatch_note=None)
                value = json.dumps(control)
            put(db, name, value)
        logins = account["logins"]
        if logins.get("octopus"):
            put(db, OCTOPUS_LOGIN, seal(logins["octopus"]))
        if logins.get("met_office"):
            put(db, MET_OFFICE_LOGIN, json.dumps({**logins["met_office"], "api_key": seal(logins["met_office"]["api_key"])}))
        # GivEnergy is already read here from GivTCP, so this copy's own setup for it stays.
        for item in account["installs"]:
            if item["plugin_id"] != GIVENERGY:
                db.merge(PluginInstall(household_id=household_id, plugin_id=item["plugin_id"], enabled=bool(item["enabled"]),
                                       config=item["config"], plugin_version=item["version"], status="{}", updated_at=now))
        for plugin_id, field, sealed in logins["plugins"]:
            if plugin_id != GIVENERGY:
                db.merge(PluginCredential(household_id=household_id, plugin_id=plugin_id, field=field,
                                          ciphertext=seal(sealed), updated_at=now))
        for plugin_id, key, value in state:
            if plugin_id != GIVENERGY:
                db.merge(PluginStateRecord(household_id=household_id, plugin_id=plugin_id, key=key, value=value))
        for command in account["commands"]:
            if command["state"] in ("queued", "sent"):
                command = {**command, "state": "cancelled", "detail": "Moved to Home Assistant.", "finished_at": now.isoformat()}
            db.merge(ProviderRecord(household_id=household_id, kind="command", key=command["id"], value=json.dumps(command)))
        home_sync._put(db, f"{DONE_KEY}{household_id}", {"at": now.isoformat(), "url": url, "readings": readings,
                                                         "unreadable": account["unreadable"]})
        home_sync._delete(db, f"{home_sync.UPLOAD_KEY}{household_id}")
        db.commit()


def _check_same_octopus_account(household_id: int, identity: str | None) -> None:
    with _sessions() as db:
        row = db.get(ProviderRecord, (household_id, "connection_identity", "current"))
    if row and identity and json.loads(row.value) != identity:
        raise ValueError("This copy already has history for a different Octopus account, and the two can't be mixed. "
                         "Nothing was changed.")


def move(household_id: int, url: str, token: str, post=_post, progress=lambda **_: None) -> dict:
    """Copy the cloud household here, then switch over. Safe to run again if it stops before the switch."""
    base = url + "/api/v1/home-sync/move"
    first = _retrying(post, base + "/account", token, {})
    _check_same_octopus_account(household_id, first["octopus_identity"])
    total, copied, arrived = first["readings"] + first["records"], 0, 0
    progress(step="history", copied=0, total=total)
    for table in ("readings", "records"):
        after = None
        while True:
            page = _retrying(post, base + "/rows", token, {"table": table, "after": after})
            import_rows(household_id, table, page["rows"])
            copied += len(page["rows"])
            arrived += len(page["rows"]) if table == "readings" else 0
            progress(step="history", copied=copied, total=max(total, copied))
            after = page["next"]
            if after is None:
                break
    if arrived < first["readings"]:
        raise ValueError("Not every reading arrived, so nothing was switched over. Start the move again.")
    progress(step="switch", copied=copied, total=copied)
    # No battery command may be running while the controller changes hands.
    with home_sync.command_lock:
        # Settings as they are now, but the integrations' own bookmarks from before the history was copied, so
        # they pick up anything the cloud read in the meantime.
        latest = _retrying(post, base + "/account", token, {})
        import_account(household_id, token, latest, first["state"], url, first["readings"])
    home_sync.ensure_givenergy(household_id)
    note = None
    try:
        _retrying(post, base + "/finish", token, {})
    except (ConnectionError, MoveRefused) as error:
        log.warning("The move finished here but the cloud was not told: %s", error)
        note = ("This copy has taken over, but the cloud app could not be told. Turn off its integrations there, "
                "or shut it down.")
        with _sessions() as db:
            done = home_sync._get(db, f"{DONE_KEY}{household_id}")
            home_sync._put(db, f"{DONE_KEY}{household_id}", {**done, "note": note})
            db.commit()
    return {"readings": first["readings"], "note": note}


_running: dict[int, dict] = {}
_running_lock = threading.Lock()


def start(household_id: int, code: str, post=_post) -> None:
    url, token = split_code(code)
    with _running_lock:
        if (_running.get(household_id) or {}).get("state") == "running":
            raise ValueError("A move is already running.")
        _running[household_id] = {"state": "running", "step": "connect", "copied": 0, "total": None}

    def run() -> None:
        def progress(**values):
            _running[household_id] = {**_running[household_id], **values}
        try:
            move(household_id, url, token, post, progress)
            _running.pop(household_id, None)
        except (ConnectionError, MoveRefused, ValueError) as error:
            _running[household_id] = {"state": "failed", "error": str(error)}
        except Exception:
            log.exception("Moving from the cloud failed")
            _running[household_id] = {"state": "failed", "error": "The move stopped unexpectedly. Nothing was switched over; "
                                      "try again, and see the add-on's log if it happens again."}

    threading.Thread(target=run, name="lifna-home-move", daemon=True).start()


def status_here(household_id: int) -> dict:
    current = _running.get(household_id)
    if current:
        return current
    with _sessions() as db:
        done = home_sync._get(db, f"{DONE_KEY}{household_id}")
    return {"state": "done", **done} if done else {"state": "none"}


# API ------------------------------------------------------------------------
class RowsIn(BaseModel):
    table: Literal["readings", "records"]
    after: list[str] | None = Field(default=None, min_length=2, max_length=4)


class StartIn(BaseModel):
    code: str = Field(max_length=800)


def _packed(payload: dict) -> Response:
    return Response(gzip.compress(json.dumps(payload).encode(), 5), media_type="application/json",
                    headers={"Content-Encoding": "gzip", "Cache-Control": "no-store"})


@router.get("")
def move_status(lifna_session: str | None = Cookie(default=None)) -> dict:
    account = home_sync._account(lifna_session)
    if home_sync.is_home_install():
        return {"role": "home", **status_here(account.id)}
    return {"role": "cloud", "moved_at": moved_at(account.id)}


@router.post("/code")
def new_code(lifna_session: str | None = Cookie(default=None)) -> dict:
    account = home_sync._account(lifna_session)
    if home_sync.is_home_install():
        raise HTTPException(status_code=400, detail="Create the move code in your cloud lifnaEnergy.")
    return {"code": create_code(account.id)}


@router.post("/start", status_code=202)
def start_move(body: StartIn, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = home_sync._account(lifna_session)
    if not home_sync.is_home_install():
        raise HTTPException(status_code=400, detail="Only lifnaEnergy in Home Assistant can take over a cloud account.")
    try:
        start(account.id, body.code)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return {"role": "home", **status_here(account.id)}


@router.post("/account")
def read_account(authorization: str | None = Header(default=None)) -> Response:
    household, token = household_for_code(authorization)
    return _packed(export_account(household, token))


@router.post("/rows")
def read_rows(body: RowsIn, authorization: str | None = Header(default=None)) -> Response:
    household, _token = household_for_code(authorization)
    if body.after is not None and len(body.after) != (4 if body.table == "readings" else 2):
        raise HTTPException(status_code=400, detail="Unknown place to continue from.")
    try:
        return _packed(export_rows(household, body.table, body.after))
    except ValueError:
        raise HTTPException(status_code=400, detail="Unknown place to continue from.") from None


@router.post("/finish")
def finish(authorization: str | None = Header(default=None)) -> dict:
    household, _token = household_for_code(authorization)
    finish_in_cloud(household)
    return {"ok": True}
