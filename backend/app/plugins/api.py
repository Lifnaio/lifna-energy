"""Household-facing plugin endpoints. Credentials go in; they never come back out."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Cookie, HTTPException
from pydantic import BaseModel, Field

from ..auth import account_for_session
from .runtime import plugin_registry
from .store import PluginStore

router = APIRouter(prefix="/api/v1/plugins", tags=["plugins"])
store = PluginStore()

_TYPES = {"string": str, "boolean": bool, "integer": int, "number": (int, float)}


class InstallChange(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] | None = None


class SecretValues(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)


def _account(session: str | None):
    account = account_for_session(session)
    if account is None:
        raise HTTPException(status_code=401, detail="Sign in first.")
    return account


def _loaded(plugin_id: str):
    loaded = plugin_registry().get(plugin_id)
    if loaded is None:
        raise HTTPException(status_code=404, detail="That plugin is not installed on this server.")
    return loaded


def validate_config(manifest, config: dict[str, Any]) -> dict[str, Any]:
    """Accept only keys the manifest's schema declares, with matching simple types."""
    properties = (manifest.configuration_schema or {}).get("properties", {})
    clean: dict[str, Any] = {}
    for key, value in config.items():
        if key == "job_intervals":
            if not isinstance(value, dict) or not set(value) <= {job.name for job in manifest.jobs}:
                raise HTTPException(status_code=400, detail="job_intervals may only name this plugin's jobs.")
            if not all(isinstance(seconds, int) and not isinstance(seconds, bool) for seconds in value.values()):
                raise HTTPException(status_code=400, detail="job_intervals values must be whole seconds.")
            clean[key] = value
            continue
        if key in manifest.secret_fields:
            raise HTTPException(status_code=400, detail="Send credentials to the credentials endpoint, not config.")
        spec = properties.get(key)
        if spec is None:
            raise HTTPException(status_code=400, detail=f"Unknown setting: {key}")
        expected = _TYPES.get(spec.get("type", "string"))
        if expected and (not isinstance(value, expected) or (expected is not bool and isinstance(value, bool))):
            raise HTTPException(status_code=400, detail=f"{key} must be a {spec.get('type', 'string')}.")
        if "enum" in spec and value not in spec["enum"]:
            raise HTTPException(status_code=400, detail=f"{key} is not one of the allowed values.")
        clean[key] = value
    return clean


def describe(household_id: int, loaded) -> dict:
    manifest = loaded.manifest
    install = store.install(household_id, manifest.id)
    return {
        "id": manifest.id, "name": manifest.name, "version": manifest.version,
        "package": loaded.distribution, "package_version": loaded.distribution_version,
        "capabilities": manifest.capabilities, "supported_devices": manifest.supported_devices,
        "execution_location": manifest.execution_location, "required_permissions": manifest.required_permissions,
        "documentation": manifest.documentation, "license": manifest.license,
        "configuration_schema": manifest.configuration_schema, "secret_fields": manifest.secret_fields,
        "jobs": [{"name": job.name, "default_seconds": job.default_seconds, "minimum_seconds": job.minimum_seconds}
                 for job in manifest.jobs],
        "controls": [control.__dict__ for control in manifest.controls],
        "enabled": bool(install and install.enabled),
        "config": json.loads(install.config) if install else {},
        "status": json.loads(install.status) if install else {},
        "credentials_saved": store.secret_fields_saved(household_id, manifest.id),
        "job_state": store.jobs(household_id, manifest.id),
        # Set when a Home Assistant install copies this plugin's readings here.
        "home_sync": store.state(household_id, manifest.id).get("home_sync"),
    }


@router.get("")
def list_plugins(lifna_session: str | None = Cookie(default=None)) -> dict:
    account = _account(lifna_session)
    registry = plugin_registry()
    return {"plugins": [describe(account.id, loaded) for loaded in registry.all()],
            "unavailable": [{"entry_point": error.entry_point, "package": error.distribution, "reason": error.reason,
                             "missing": error.missing}
                            for error in registry.errors],
            # Installed on this server but not listed in ENABLED_PLUGINS.
            "installed_not_enabled": sorted(registry.available - {loaded.manifest.id for loaded in registry.all()}
                                            - {error.entry_point for error in registry.errors})}


@router.put("/{plugin_id}")
async def change_install(plugin_id: str, change: InstallChange, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = _account(lifna_session)
    loaded = _loaded(plugin_id)
    config = validate_config(loaded.manifest, change.config) if change.config is not None else None
    if change.enabled:
        saved = store.secret_fields_saved(account.id, plugin_id)
        missing = [field for field in loaded.manifest.secret_fields if field not in saved]
        if missing:
            raise HTTPException(status_code=400, detail="Save the plugin's login details before turning it on.")
    store.save_install(account.id, loaded.manifest, enabled=change.enabled, config=config)
    if change.enabled:
        store.ensure_jobs(account.id, loaded.manifest)
    return describe(account.id, loaded)


@router.put("/{plugin_id}/credentials")
def save_credentials(plugin_id: str, secrets: SecretValues, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = _account(lifna_session)
    loaded = _loaded(plugin_id)
    try:
        store.save_install(account.id, loaded.manifest)
        store.save_secrets(account.id, loaded.manifest, {key: value.strip() for key, value in secrets.values.items()})
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return {"credentials_saved": store.secret_fields_saved(account.id, plugin_id)}


@router.delete("/{plugin_id}/credentials")
def clear_credentials(plugin_id: str, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = _account(lifna_session)
    _loaded(plugin_id)
    store.clear_secrets(account.id, plugin_id)
    return {"credentials_saved": {}}


@router.delete("/{plugin_id}")
def remove_plugin(plugin_id: str, lifna_session: str | None = Cookie(default=None)) -> dict:
    """Disconnect: deletes this household's settings, credentials, state, jobs and readings for the plugin."""
    account = _account(lifna_session)
    store.remove(account.id, plugin_id)
    return {"removed": True}


@router.post("/{plugin_id}/refresh")
def refresh(plugin_id: str, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = _account(lifna_session)
    loaded = _loaded(plugin_id)
    store.request_refresh(account.id, plugin_id, loaded.manifest)
    return {"queued": True, "message": "Refresh requested. Minimum intervals and backoff still apply."}


@router.get("/{plugin_id}/readings")
def readings(plugin_id: str, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = _account(lifna_session)
    _loaded(plugin_id)
    labels = store.state(account.id, plugin_id).get("device_labels") or {}
    rows = store.latest_readings(account.id, plugin_id)
    for row in rows:
        row["device_name"] = labels.get(row["device_id"]) if isinstance(labels, dict) else None
    return {"readings": rows}
