"""Local account and session primitives for a self-hosted installation."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from hashlib import scrypt, sha256
from hmac import compare_digest
from secrets import token_urlsafe

import re

from sqlalchemy import delete, exists, select
from .config import get_settings
from .db import Account, LoginSession, SessionLocal, SettingRecord

# Failed sign-ins per email inside a sliding window. The web process runs with
# WEB_CONCURRENCY=1, so an in-process counter is enough to slow guessing.
MAX_FAILED_LOGINS = 10
FAILED_LOGIN_WINDOW_SECONDS = 15 * 60
_failed_logins: dict[str, list[float]] = {}
_failed_lock = threading.Lock()


class TooManyAttempts(Exception):
    pass


class RegistrationClosed(Exception):
    pass


def _password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or token_urlsafe(24).encode()
    derived = scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"{salt.hex()}:{derived.hex()}"


def _valid_password(password: str, stored: str) -> bool:
    salt_hex, expected = stored.split(":", 1)
    return compare_digest(_password_hash(password, bytes.fromhex(salt_hex)).split(":", 1)[1], expected)


# Compared against when the email is unknown, so a missing account costs the
# same scrypt work as a wrong password and response time does not reveal it.
_DUMMY_HASH = _password_hash(token_urlsafe(16))


def registration_open(db) -> bool:
    """Open when ALLOW_REGISTRATION says so; by default only until the first account exists."""
    allowed = get_settings().allow_registration
    if allowed is not None:
        return allowed
    return not db.scalar(select(exists().where(Account.id.isnot(None))))


def create_account(email: str, password: str) -> tuple[int, str]:
    normalized = email.strip().lower()
    if "@" not in normalized or len(normalized) > 320:
        raise ValueError("Enter a valid email address.")
    if len(password) < 12:
        raise ValueError("Use a password with at least 12 characters.")
    if len(password) > 1024:
        raise ValueError("Use a password with at most 1024 characters.")
    with SessionLocal() as db:
        if not registration_open(db):
            raise RegistrationClosed()
        if db.scalar(select(Account).where(Account.email == normalized)):
            raise ValueError("An account with that email already exists.")
        account = Account(email=normalized, password_hash=_password_hash(password))
        db.add(account)
        db.commit()
        db.refresh(account)
        return account.id, _new_session(db, account.id)


HOME_ASSISTANT_USER_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def home_assistant_account_id(user_id: str) -> int | None:
    """The account a Home Assistant user is linked to, if any."""
    with SessionLocal() as db:
        link = db.get(SettingRecord, f"home-assistant-user:{user_id}")
        return int(link.value) if link else None


def home_assistant_login(user_id: str, username: str | None, is_admin: bool) -> tuple[int, str] | None:
    """Sign in a Home Assistant user that the Supervisor's ingress proxy vouched for.

    A user already linked to an account gets a session. Otherwise only a Home
    Assistant administrator is linked, to the installation's first account (the
    owner), or to a new owner account when there is none yet. Anyone else uses
    the normal sign-in form.
    """
    if not HOME_ASSISTANT_USER_ID.match(user_id or ""):
        return None
    key = f"home-assistant-user:{user_id}"
    with SessionLocal() as db:
        link = db.get(SettingRecord, key)
        account = db.get(Account, int(link.value)) if link else None
        if account is None:
            if not is_admin:
                return None
            account = db.scalar(select(Account).order_by(Account.id).limit(1))
            if account is None:
                name = re.sub(r"[^a-z0-9._-]", "", (username or "").lower())[:60] or "owner"
                # A random password nobody knows: this account signs in through Home Assistant.
                account = Account(email=f"{name}@homeassistant.local", password_hash=_password_hash(token_urlsafe(32)))
                db.add(account)
                db.flush()
            if link:
                link.value = str(account.id)
            else:
                db.add(SettingRecord(key=key, value=str(account.id)))
            db.commit()
            db.refresh(account)
        return account.id, _new_session(db, account.id)


def reset_password(email: str, password: str) -> bool:
    """Set a new password and end every session of the account. False if no such account."""
    normalized = email.strip().lower()
    with SessionLocal() as db:
        account = db.scalar(select(Account).where(Account.email == normalized))
        if account is None:
            return False
        account.password_hash = _password_hash(password)
        db.execute(delete(LoginSession).where(LoginSession.account_id == account.id))
        db.commit()
    with _failed_lock:
        _failed_logins.pop(normalized, None)
    return True


def _recent_failures(email: str, now: float) -> list[float]:
    attempts = [at for at in _failed_logins.get(email, []) if now - at < FAILED_LOGIN_WINDOW_SECONDS]
    if attempts:
        _failed_logins[email] = attempts
    else:
        _failed_logins.pop(email, None)
    return attempts


def login(email: str, password: str) -> tuple[int, str]:
    normalized = email.strip().lower()
    with _failed_lock:
        if len(_recent_failures(normalized, time.time())) >= MAX_FAILED_LOGINS:
            raise TooManyAttempts()
    with SessionLocal() as db:
        account = db.scalar(select(Account).where(Account.email == normalized))
        valid = _valid_password(password[:1024], account.password_hash if account else _DUMMY_HASH)
        if account is None or not valid:
            with _failed_lock:
                _failed_logins.setdefault(normalized, []).append(time.time())
            raise ValueError("Email or password is incorrect.")
        with _failed_lock:
            _failed_logins.pop(normalized, None)
        return account.id, _new_session(db, account.id)


def _new_session(db, account_id: int) -> str:
    raw = token_urlsafe(32)
    # Expired sessions are never usable; prune them so the table stays small.
    db.execute(delete(LoginSession).where(LoginSession.expires_at <= datetime.now(timezone.utc)))
    db.add(LoginSession(token_hash=sha256(raw.encode()).hexdigest(), account_id=account_id, expires_at=datetime.now(timezone.utc) + timedelta(days=14)))
    db.commit()
    return raw


def account_for_session(raw_token: str | None) -> Account | None:
    if not raw_token:
        return None
    with SessionLocal() as db:
        session = db.scalar(select(LoginSession).where(LoginSession.token_hash == sha256(raw_token.encode()).hexdigest()))
        if session is None or session.expires_at.replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc):
            return None
        return db.get(Account, session.account_id)


def revoke_session(raw_token: str | None) -> None:
    if not raw_token:
        return
    with SessionLocal() as db:
        session = db.scalar(select(LoginSession).where(LoginSession.token_hash == sha256(raw_token.encode()).hexdigest()))
        if session:
            db.delete(session)
            db.commit()
