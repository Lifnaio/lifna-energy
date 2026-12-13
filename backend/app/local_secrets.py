"""Encrypted local secret storage for self-hosted integrations.

The encryption key lives in the installation's persistent data directory, not
in the SQLite database. Hosts without a persistent disk set CREDENTIALS_KEY
(a Fernet key) instead, which takes precedence over the key file. To rotate it,
set CREDENTIALS_KEY to "new-key,old-key": new values are sealed with the first
key and existing values still decrypt with any listed key. A deployment may instead set provider values in its
environment; those always take precedence and are never copied into the DB.
"""
from __future__ import annotations

import os
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from .config import get_settings


def _fernet(key_path) -> Fernet | MultiFernet:
    configured = get_settings().credentials_key
    if configured:
        keys = [key.strip() for key in configured.split(",") if key.strip()]
        if len(keys) == 1:
            return Fernet(keys[0].encode())
        return MultiFernet([Fernet(key.encode()) for key in keys])
    key_path.parent.mkdir(parents=True, exist_ok=True)
    if not key_path.exists():
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(Fernet.generate_key())
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return Fernet(key_path.read_bytes())


def encrypt(value: str, key_path) -> str:
    return _fernet(key_path).encrypt(value.encode()).decode()


def decrypt(value: str, key_path) -> str | None:
    try:
        return _fernet(key_path).decrypt(value.encode()).decode()
    except (InvalidToken, OSError, ValueError):
        return None
