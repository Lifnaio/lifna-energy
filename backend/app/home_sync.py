"""Copy readings from a Home Assistant install of lifnaEnergy to a cloud install.

Some integrations only work on the home network (GivEnergy reads GivTCP
locally), so a cloud server can never fetch them itself. Instead the copy
running in Home Assistant sends its new readings out to the cloud over HTTPS
every minute. Nothing is opened on the home router.

Pairing: in the cloud app the owner creates a pairing code, a random token
that is stored only as a SHA-256 hash and maps to one household. The Home
Assistant app saves the code encrypted and sends it as a bearer token. The
cloud accepts readings only for the integrations in SYNCED_PLUGINS and only
for that household. Creating a new code or unpairing revokes the old one.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from ipaddress import ip_address
from secrets import token_urlsafe
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Cookie, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from lifna_energy.sdk import DeviceReading

from .auth import account_for_session
from .config import get_settings
from .db import ReadingRecord, SessionLocal, SettingRecord
from .local_secrets import decrypt, encrypt
from .plugins.store import PluginStore

log = logging.getLogger("lifna.home_sync")

# Integrations that only a home install can read and the cloud may receive.
SYNCED_PLUGINS = ("org.lifnaenergy.givenergy",)
MAX_READINGS = 2000
PUSH_INTERVAL_SECONDS = 60
FIRST_PUSH_HISTORY = timedelta(days=2)

TOKEN_KEY = "home-sync-token:"
HOUSEHOLD_KEY = "home-sync-household:"
UPLOAD_KEY = "home-sync-upload:"

router = APIRouter(prefix="/api/v1/home-sync", tags=["home-sync"])
store = PluginStore()
# Held while battery commands run, so a move from the cloud never changes the controller half-way through one.
command_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def is_home_install() -> bool:
    """The Home Assistant add-on sends readings; every other install receives them."""
    return get_settings().home_assistant_auth


def _get(db, key: str) -> dict | None:
    row = db.get(SettingRecord, key)
    return json.loads(row.value) if row else None


def _put(db, key: str, value: dict) -> None:
    row = db.get(SettingRecord, key)
    if row:
        row.value, row.updated_at = json.dumps(value), _now()
    else:
        db.add(SettingRecord(key=key, value=json.dumps(value)))


def _delete(db, key: str) -> None:
    row = db.get(SettingRecord, key)
    if row:
        db.delete(row)


def _hash(token: str) -> str:
    return sha256(token.encode()).hexdigest()


# Receiving side (cloud) ------------------------------------------------------
def create_pairing(household_id: int) -> str:
    token = token_urlsafe(32)
    with SessionLocal() as db:
        old = _get(db, f"{HOUSEHOLD_KEY}{household_id}")
        if old:
            _delete(db, TOKEN_KEY + old["token_hash"])
        digest = _hash(token)
        _put(db, TOKEN_KEY + digest, {"household_id": household_id, "created_at": _now().isoformat(), "last_seen": None})
        _put(db, f"{HOUSEHOLD_KEY}{household_id}", {"token_hash": digest})
        _delete(db, f"home-moved:{household_id}")  # Pairing again means the cloud account is in use again.
        db.commit()
    return token


def remove_pairing(household_id: int) -> None:
    with SessionLocal() as db:
        old = _get(db, f"{HOUSEHOLD_KEY}{household_id}")
        if old:
            _delete(db, TOKEN_KEY + old["token_hash"])
            _delete(db, f"{HOUSEHOLD_KEY}{household_id}")
            db.commit()


def pairing_status(household_id: int) -> dict:
    with SessionLocal() as db:
        link = _get(db, f"{HOUSEHOLD_KEY}{household_id}")
        record = _get(db, TOKEN_KEY + link["token_hash"]) if link else None
    if not record:
        return {"paired": False, "last_seen": None}
    return {"paired": True, "created_at": record["created_at"], "last_seen": record.get("last_seen")}


def household_for_token(authorization: str | None, received: bool = False) -> int:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not 20 <= len(token) <= 200:
        raise HTTPException(status_code=401, detail="Pairing code missing or not valid.")
    with SessionLocal() as db:
        record = _get(db, TOKEN_KEY + _hash(token))
        if not record:
            raise HTTPException(status_code=401, detail="Pairing code missing or not valid.")
        if received:  # Only real readings count, not the pairing check.
            record["last_seen"] = _now().isoformat()
            _put(db, TOKEN_KEY + _hash(token), record)
            db.commit()
        return int(record["household_id"])


def _parse_time(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if moment.tzinfo is None or moment > _now() + timedelta(days=1):
        return None
    return moment.astimezone(timezone.utc)


def receive(household_id: int, batches: list["PluginBatch"]) -> int:
    if sum(len(batch.readings) for batch in batches) > MAX_READINGS:
        raise HTTPException(status_code=413, detail=f"Send at most {MAX_READINGS} readings at a time.")
    saved = 0
    for batch in batches:
        if batch.plugin_id not in SYNCED_PLUGINS:
            raise HTTPException(status_code=400, detail=f"{batch.plugin_id} cannot be copied from Home Assistant.")
        readings = []
        for item in batch.readings:
            observed = _parse_time(item.observed_at)
            value = item.value
            if observed is None or isinstance(value, str) and len(value) > 200:
                continue
            quality = item.quality if item.quality in ("measured", "estimated", "forecast", "unknown") else "unknown"
            readings.append(DeviceReading(device_id=item.device_id[:200], metric=item.metric, value=value,
                                          observed_at=observed, quality=quality))
        saved += store.save_readings(household_id, batch.plugin_id, readings)
        state = store.state(household_id, batch.plugin_id)
        labels = state.get("device_labels") or {}
        labels.update({str(k)[:200]: str(v)[:200] for k, v in list(batch.device_labels.items())[:50]})
        state.put("device_labels", labels)
        state.put("home_sync", {"last_seen": _now().isoformat()})
    return saved


# Sending side (Home Assistant) ----------------------------------------------
def check_cloud_url(url: str) -> str:
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.username or parts.password or parts.query or parts.fragment or not host:
        raise ValueError("Enter the web address of your cloud lifnaEnergy, for example https://lifna.example.com.")
    loopback = host == "localhost"
    try:
        loopback = loopback or ip_address(host).is_loopback
    except ValueError:
        pass
    if parts.scheme != "https" and not (parts.scheme == "http" and loopback):
        raise ValueError("The cloud address must start with https://.")
    return url


def _post(url: str, token: str, payload: dict, timeout: float = 20) -> dict:
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": "lifnaEnergy-home-sync"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise ConnectionError("The cloud app did not accept the pairing code. Create a new one there.") from None
        raise ConnectionError(f"The cloud app answered with HTTP {error.code}.") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ConnectionError(f"Could not reach the cloud app: {getattr(error, 'reason', error)}.") from None


CODE_PREFIX = "lifna1."


def split_code(code: str, url: str = "") -> tuple[str, str]:
    """A cloud pairing code is "lifna1.<base64url address>.<token>"; a bare token needs the address too."""
    code = code.strip()
    if code.startswith(CODE_PREFIX):
        encoded, _, token = code[len(CODE_PREFIX):].partition(".")
        try:
            url = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
        except (ValueError, UnicodeDecodeError):
            raise ValueError("That pairing code is incomplete. Copy it again from the cloud app.") from None
        code = token
    if not url.strip():
        raise ValueError("Paste the whole pairing code from the cloud app.")
    return url, code


def save_upload(household_id: int, url: str, code: str, post=_post, view_cloud: bool = False) -> dict:
    url, code = split_code(code, url)
    url = check_cloud_url(url)
    if not 20 <= len(code) <= 200:
        raise ValueError("Paste the whole pairing code from the cloud app.")
    post(url + "/api/v1/home-sync/check", code, {})
    key_path = get_settings().credentials_key_path
    with SessionLocal() as db:
        _put(db, f"{UPLOAD_KEY}{household_id}", {"url": url, "token": encrypt(code, key_path), "since": None,
                                                 "last_ok": None, "last_error": None, "view_cloud": view_cloud})
        db.commit()
    return upload_status(household_id)


def remove_upload(household_id: int) -> None:
    with SessionLocal() as db:
        _delete(db, f"{UPLOAD_KEY}{household_id}")
        db.commit()


def upload_status(household_id: int) -> dict:
    with SessionLocal() as db:
        record = _get(db, f"{UPLOAD_KEY}{household_id}")
    if not record:
        return {"connected": False}
    return {"connected": True, "url": record["url"], "last_ok": record.get("last_ok"),
            "last_sent": record.get("last_sent"), "last_error": record.get("last_error"),
            "view_cloud": bool(record.get("view_cloud")), "sending": not record.get("paused")}


def local_status(household_id: int) -> dict:
    """How GivEnergy is doing in this Home Assistant install, for the pairing panel."""
    install = store.install(household_id, SYNCED_PLUGINS[0])
    jobs = store.jobs(household_id, SYNCED_PLUGINS[0])
    errors = [job["last_error"] for job in jobs if job["failures"] and job["last_error"]]
    successes = [job["last_success"] for job in jobs if job["last_success"]]
    return {"enabled": bool(install and install.enabled), "last_error": errors[0] if errors else None,
            "last_success": max(successes) if successes else None,
            "readings": len(store.latest_readings(household_id, SYNCED_PLUGINS[0]))}


def push_once(household_id: int, post=_post) -> int:
    """Send readings newer than the last successful push. Returns how many were sent."""
    with SessionLocal() as db:
        record = _get(db, f"{UPLOAD_KEY}{household_id}")
        if not record or record.get("paused"):
            return 0
        since = datetime.fromisoformat(record["since"]) if record.get("since") else _now() - FIRST_PUSH_HISTORY
        rows = list(db.scalars(select(ReadingRecord).where(
            ReadingRecord.household_id == household_id, ReadingRecord.plugin_id.in_(SYNCED_PLUGINS),
            ReadingRecord.observed_at > since).order_by(ReadingRecord.observed_at).limit(MAX_READINGS)))
    token = decrypt(record["token"], get_settings().credentials_key_path)
    error, newest = None, None
    if token is None:
        error = "The saved pairing code could not be read. Pair with the cloud app again."
    elif rows:
        batches: dict[str, dict] = {}
        for row in rows:
            batch = batches.setdefault(row.plugin_id, {"plugin_id": row.plugin_id, "readings": [],
                                                       "device_labels": store.state(household_id, row.plugin_id).get("device_labels") or {}})
            at = row.observed_at if row.observed_at.tzinfo else row.observed_at.replace(tzinfo=timezone.utc)
            batch["readings"].append({"device_id": row.device_id, "metric": row.metric, "observed_at": at.isoformat(),
                                      "value": row.value if row.value is not None else row.text_value, "quality": row.quality})
            newest = at
        try:
            post(record["url"] + "/api/v1/home-sync/readings", token, {"plugins": list(batches.values())})
        except ConnectionError as failure:
            error = str(failure)
    with SessionLocal() as db:
        current = _get(db, f"{UPLOAD_KEY}{household_id}")
        if current is None:  # Unpaired while sending.
            return 0
        if error:
            current["last_error"] = error
        else:
            current.update(last_ok=_now().isoformat(), last_error=None)
            if newest is not None:
                current["since"] = newest.isoformat()
                current["last_sent"] = _now().isoformat()
        _put(db, f"{UPLOAD_KEY}{household_id}", current)
        db.commit()
    if error:
        log.warning("Copy to the cloud app failed: %s", error)
        return 0
    return len(rows)


NO_GIVTCP_ADDRESS = "GivTCP's REST address isn't known yet. Enter it in the GivEnergy settings."


def givtcp_controller(household_id: int):
    """GivTCP's REST address (the one the GivEnergy plugin reads from) and its optional API key."""
    from .givtcp_control import GivTcpController

    install = store.install(household_id, SYNCED_PLUGINS[0])
    config = json.loads(install.config) if install and install.config else {}
    url = config.get("givtcp_url") or store.state(household_id, SYNCED_PLUGINS[0]).get("givtcp_url_found")
    if not url:
        return None
    return GivTcpController(url, os.environ.get("GIVTCP_API_KEY") or None)


def _execute_all(household_id: int, due_commands: list[dict], snapshot_saved: bool, report, controller_for=None) -> int:
    """Write commands to GivTCP in order and pass each outcome to ``report(command, outcome)``."""
    from .givtcp_control import CommandError, execute

    try:
        controller = (controller_for or givtcp_controller)(household_id)
    except Exception as error:  # noqa: BLE001 - reported as a failed command
        controller, problem = None, str(error)
    else:
        problem = NO_GIVTCP_ADDRESS
    for command in due_commands:
        if controller is None:
            outcome = {"state": "failed", "detail": problem, "readback": None, "snapshot": None}
        else:
            try:
                outcome = execute(controller, command, snapshot_saved)
            except CommandError as error:
                outcome = {"state": "failed", "detail": str(error), "readback": None, "snapshot": None}
        snapshot_saved = snapshot_saved or bool(outcome.get("snapshot"))
        report(command, outcome)
    return len(due_commands)


def run_commands(household_id: int, post=_post, controller_for=None) -> int:
    """Ask the cloud for due battery commands, write them to GivTCP and report back. Returns how many ran."""
    with command_lock:
        return _run_cloud_commands(household_id, post, controller_for)


def _run_cloud_commands(household_id: int, post, controller_for) -> int:
    with SessionLocal() as db:
        record = _get(db, f"{UPLOAD_KEY}{household_id}")
    if not record or record.get("paused"):
        return 0
    token = decrypt(record["token"], get_settings().credentials_key_path)
    if token is None:
        return 0
    try:
        answer = post(record["url"] + "/api/v1/home-sync/commands/next", token, {})
    except ConnectionError as error:
        log.warning("Could not ask the cloud app for commands: %s", error)
        return 0
    due_commands = (answer or {}).get("commands") or []
    if not due_commands:
        return 0

    def report(command: dict, outcome: dict) -> None:
        try:
            post(record["url"] + f"/api/v1/home-sync/commands/{command['id']}/result", token, outcome)
        except ConnectionError as error:
            log.warning("Could not report a command result: %s", error)

    return _execute_all(household_id, due_commands, bool(answer.get("snapshot_saved")), report, controller_for)


def local_control_problem(household_id: int) -> str | None:
    """Why this copy can't control the battery itself, or None when it can.

    Only a Home Assistant copy without a cloud pairing may: while it is paired the cloud account is the controller,
    and a battery must never have two.
    """
    if not is_home_install():
        return "Only lifnaEnergy in Home Assistant can reach the battery."
    with SessionLocal() as db:
        if _get(db, f"{UPLOAD_KEY}{household_id}"):
            return "This copy is paired with a cloud account, which controls the battery."
    try:
        return None if givtcp_controller(household_id) else NO_GIVTCP_ADDRESS
    except Exception as error:  # noqa: BLE001 - an address that isn't local, for example
        return str(error)


def run_local_commands(household_id: int, controller_for=None) -> int:
    """Run this copy's own due battery commands on GivTCP. The safety gate is checked again in ``control.due``."""
    from . import control

    with command_lock:
        if local_control_problem(household_id):
            return 0
        due_commands = control.due(household_id, sessions=SessionLocal)
        if not due_commands:
            return 0

        def report(command: dict, outcome: dict) -> None:
            control.record_result(household_id, command["id"], outcome["state"], outcome.get("detail"),
                                  outcome.get("readback"), outcome.get("snapshot"), sessions=SessionLocal)

        return _execute_all(household_id, due_commands,
                            bool(control.load(household_id, SessionLocal).get("snapshot")), report, controller_for)


def _households_with_control() -> list[int]:
    with SessionLocal() as db:
        keys = db.scalars(select(SettingRecord.key).where(SettingRecord.key.like("control:%")))
        return [int(key.split(":", 1)[1]) for key in keys if key.split(":", 1)[1].isdigit()]


def _households_to_push() -> list[int]:
    with SessionLocal() as db:
        keys = db.scalars(select(SettingRecord.key).where(SettingRecord.key.like(f"{UPLOAD_KEY}%")))
        return [int(key[len(UPLOAD_KEY):]) for key in keys if key[len(UPLOAD_KEY):].isdigit()]


def ensure_givenergy(household_id: int) -> bool:
    """Turn on GivEnergy for a paired Home Assistant install that has never set it up.

    Installs paired before pairing turned GivEnergy on would otherwise never read
    GivTCP. An install the user switched off is left alone. Returns True when it
    was turned on.
    """
    from .plugins.runtime import plugin_registry

    if not is_home_install() or store.install(household_id, SYNCED_PLUGINS[0]) is not None:
        return False
    loaded = plugin_registry().get(SYNCED_PLUGINS[0])
    if loaded is None:
        return False
    store.save_install(household_id, loaded.manifest, enabled=True, config={"source": "homeassistant"})
    store.ensure_jobs(household_id, loaded.manifest)
    log.info("Turned on GivEnergy for household %s", household_id)
    return True


async def push_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        for household_id in await asyncio.to_thread(_households_to_push):
            try:
                await asyncio.to_thread(ensure_givenergy, household_id)
                await asyncio.to_thread(push_once, household_id)
            except Exception:  # Keep the loop alive; the next run retries.
                log.exception("Copy to the cloud app failed")
            try:
                await asyncio.to_thread(run_commands, household_id)
            except Exception:  # noqa: BLE001
                log.exception("Battery commands failed")
        try:
            for household_id in await asyncio.to_thread(_households_with_control):
                await asyncio.to_thread(run_local_commands, household_id)
        except Exception:  # noqa: BLE001
            log.exception("Battery commands failed")
        try:
            await asyncio.wait_for(stop.wait(), PUSH_INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            pass


# Viewing the cloud account from Home Assistant -------------------------------
# Once paired from the first-run screen, the Home Assistant app shows the cloud
# account's dashboard. Its server forwards read requests to the cloud with the
# pairing code; the cloud accepts that code as read access to the paired account.

# API paths the Home Assistant app always answers itself.
LOCAL_PATHS = ("/api/v1/auth/", "/api/v1/home-sync", "/api/v1/onboarding", "/api/v1/health")
# Writes the cloud accepts with a pairing code: asking for fresh readings, nothing else.
VIEW_WRITES = ("/api/v1/integrations/octopus/live/refresh",)
_view_sessions: dict[int, tuple[str, datetime]] = {}


def cloud_view(household_id: int) -> tuple[str, str] | None:
    """The cloud address and pairing code when this Home Assistant install shows the cloud account."""
    with SessionLocal() as db:
        record = _get(db, f"{UPLOAD_KEY}{household_id}")
    if not record or not record.get("view_cloud"):
        return None
    token = decrypt(record["token"], get_settings().credentials_key_path)
    return (record["url"], token) if token else None


def forward(url: str, token: str, method: str, path: str, query: str, timeout: float = 20) -> tuple[int, bytes, str]:
    target = url + path + (f"?{query}" if query else "")
    request = urllib.request.Request(target, method=method, data=b"" if method == "POST" else None, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": "lifnaEnergy-home-sync"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(), response.headers.get("Content-Type", "application/json")
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers.get("Content-Type", "application/json")
    except (urllib.error.URLError, TimeoutError, OSError):
        return 502, json.dumps({"detail": "Could not reach your cloud lifnaEnergy. Check the internet connection."}).encode(), "application/json"


def view_session(authorization: str) -> str | None:
    """A session for the paired account, for a read request that carries a pairing code."""
    from .auth import _new_session

    try:
        household = household_for_token(authorization)
    except HTTPException:
        return None
    cached = _view_sessions.get(household)
    if cached and cached[1] > _now() + timedelta(days=1):
        return cached[0]
    with SessionLocal() as db:
        raw = _new_session(db, household)
    _view_sessions[household] = (raw, _now() + timedelta(days=13))
    return raw


# API ------------------------------------------------------------------------
class ReadingIn(BaseModel):
    device_id: str = Field(min_length=1, max_length=200)
    metric: str = Field(min_length=1, max_length=120)
    value: float | str
    observed_at: str = Field(max_length=64)
    quality: str = "unknown"


class PluginBatch(BaseModel):
    plugin_id: str = Field(max_length=120)
    device_labels: dict[str, str] = Field(default_factory=dict)
    readings: list[ReadingIn] = Field(default_factory=list, max_length=MAX_READINGS)


class ReadingsIn(BaseModel):
    plugins: list[PluginBatch] = Field(default_factory=list, max_length=len(SYNCED_PLUGINS))


class UploadIn(BaseModel):
    url: str = Field(default="", max_length=300)
    code: str = Field(max_length=800)


def _account(session: str | None):
    account = account_for_session(session)
    if account is None:
        raise HTTPException(status_code=401, detail="Sign in first.")
    return account


@router.get("")
def status(lifna_session: str | None = Cookie(default=None)) -> dict:
    account = _account(lifna_session)
    if is_home_install():
        return {"role": "home", **upload_status(account.id), "givenergy": local_status(account.id)}
    return {"role": "cloud", **pairing_status(account.id)}


@router.post("/pairing")
def new_pairing(lifna_session: str | None = Cookie(default=None)) -> dict:
    account = _account(lifna_session)
    if is_home_install():
        raise HTTPException(status_code=400, detail="Create the pairing code in your cloud lifnaEnergy.")
    return {"code": create_pairing(account.id), **pairing_status(account.id)}


@router.delete("/pairing")
def unpair(lifna_session: str | None = Cookie(default=None)) -> dict:
    remove_pairing(_account(lifna_session).id)
    return {"paired": False}


@router.put("/upload")
def connect_upload(body: UploadIn, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = _account(lifna_session)
    if not is_home_install():
        raise HTTPException(status_code=400, detail="Only lifnaEnergy in Home Assistant sends readings to the cloud.")
    try:
        save_upload(account.id, body.url, body.code)
    except (ValueError, ConnectionError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    push_once(account.id)
    return {"role": "home", **upload_status(account.id)}


@router.post("/pair-home")
def pair_home(body: UploadIn, lifna_session: str | None = Cookie(default=None)) -> dict:
    """First run in Home Assistant: pair with the cloud account instead of a full local setup.

    Saves the pairing, turns on GivEnergy from the Home Assistant GivTCP sensors
    and marks setup complete. Everything else stays configured in the cloud app.
    """
    from .plugins.runtime import plugin_registry

    account = _account(lifna_session)
    if not is_home_install():
        raise HTTPException(status_code=400, detail="Only lifnaEnergy in Home Assistant pairs with a cloud account.")
    try:
        save_upload(account.id, body.url, body.code, view_cloud=True)
    except (ValueError, ConnectionError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    loaded = plugin_registry().get(SYNCED_PLUGINS[0])
    if loaded is not None:
        store.save_install(account.id, loaded.manifest, enabled=True, config={"source": "homeassistant"})
        store.ensure_jobs(account.id, loaded.manifest)
    with SessionLocal() as db:
        _put(db, f"onboarding:{account.id}", {"mode": "paired-with-cloud"})
        db.commit()
    push_once(account.id)
    return {"role": "home", **upload_status(account.id), "givenergy": loaded is not None}


class SendingIn(BaseModel):
    enabled: bool


@router.put("/sending")
def set_sending(body: SendingIn, lifna_session: str | None = Cookie(default=None)) -> dict:
    """Pause or resume sending readings without unpairing. Readings wait and are sent on resume."""
    account = _account(lifna_session)
    with SessionLocal() as db:
        record = _get(db, f"{UPLOAD_KEY}{account.id}")
        if not record:
            raise HTTPException(status_code=404, detail="Not paired with a cloud lifnaEnergy.")
        record["paused"] = not body.enabled
        _put(db, f"{UPLOAD_KEY}{account.id}", record)
        db.commit()
    if body.enabled:
        push_once(account.id)
    return {"role": "home", **upload_status(account.id), "givenergy": local_status(account.id)}


@router.delete("/upload")
def disconnect_upload(lifna_session: str | None = Cookie(default=None)) -> dict:
    remove_upload(_account(lifna_session).id)
    return {"role": "home", "connected": False}


@router.post("/check")
def check(authorization: str | None = Header(default=None)) -> dict:
    household_for_token(authorization)
    return {"ok": True}


class CommandResultIn(BaseModel):
    state: str = Field(max_length=32)
    detail: str | None = Field(default=None, max_length=500)
    readback: dict | None = None
    snapshot: dict | None = None


@router.post("/commands/next")
def next_commands(authorization: str | None = Header(default=None)) -> dict:
    """For lifnaEnergy in Home Assistant: battery commands due now. The safety gate is checked again here."""
    from . import control
    household = household_for_token(authorization)
    return {"commands": control.due(household), "snapshot_saved": bool(control.load(household).get("snapshot"))}


@router.post("/commands/{command_id}/result")
def command_result(command_id: str, body: CommandResultIn, authorization: str | None = Header(default=None)) -> dict:
    from . import control
    household = household_for_token(authorization)
    if body.state not in control.RESULT_STATES:
        raise HTTPException(status_code=400, detail="Unknown command state.")
    small = lambda value: value if value is None or len(json.dumps(value)) <= 4000 else None  # noqa: E731
    try:
        updated = control.record_result(household, command_id[:64], body.state, body.detail, small(body.readback),
                                        small(body.snapshot))
    except KeyError:
        raise HTTPException(status_code=404, detail="No such command waiting for a result.") from None
    return {"state": updated["state"]}


@router.post("/readings")
def readings(body: ReadingsIn, authorization: str | None = Header(default=None)) -> dict:
    household = household_for_token(authorization, received=bool(body.plugins))
    return {"saved": receive(household, body.plugins)}
