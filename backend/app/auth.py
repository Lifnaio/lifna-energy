"""Local account and session primitives for a self-hosted installation."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import scrypt, sha256
from hmac import compare_digest
from secrets import token_urlsafe

from sqlalchemy import select
from .db import Account, LoginSession, SessionLocal


def _password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or token_urlsafe(24).encode()
    derived = scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"{salt.hex()}:{derived.hex()}"


def _valid_password(password: str, stored: str) -> bool:
    salt_hex, expected = stored.split(":", 1)
    return compare_digest(_password_hash(password, bytes.fromhex(salt_hex)).split(":", 1)[1], expected)


def create_account(email: str, password: str) -> tuple[int, str]:
    normalized = email.strip().lower()
    if "@" not in normalized or len(normalized) > 320:
        raise ValueError("Enter a valid email address.")
    if len(password) < 12:
        raise ValueError("Use a password with at least 12 characters.")
    with SessionLocal() as db:
        if db.scalar(select(Account).where(Account.email == normalized)):
            raise ValueError("An account with that email already exists.")
        account = Account(email=normalized, password_hash=_password_hash(password))
        db.add(account)
        db.commit()
        db.refresh(account)
        return account.id, _new_session(db, account.id)


def login(email: str, password: str) -> tuple[int, str]:
    with SessionLocal() as db:
        account = db.scalar(select(Account).where(Account.email == email.strip().lower()))
        if account is None or not _valid_password(password, account.password_hash):
            raise ValueError("Email or password is incorrect.")
        return account.id, _new_session(db, account.id)


def _new_session(db, account_id: int) -> str:
    raw = token_urlsafe(32)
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
