from pathlib import Path
import json
import re
from contextlib import asynccontextmanager
import asyncio
import logging
from fastapi import Cookie, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import Literal
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from .integrations.octopus_platform import service as octopus_service
from .integrations.octopus_platform.transport import ProviderError
from .integrations.octopus_platform.extension import OctopusExtension
from .config import get_settings
from .demo import dashboard
from .domain.automation import AutomationMode
from .integrations.home_assistant import HomeAssistantIntegration
from .integrations.weather import WeatherIntegration
from .integrations.octopus import OctopusIntegration
from .local_secrets import decrypt, encrypt
from .db import Base, engine, SessionLocal, SettingRecord
from .scheduler import observation_loop
from .auth import RegistrationClosed, TooManyAttempts, account_for_session, create_account, home_assistant_account_id, home_assistant_login, login, revoke_session
from .extensions import ExtensionRegistry
from .integrations.catalog import bundled_plugin_manifests
from .plugins.api import router as plugins_router
from .home_sync import is_home_install, push_loop, router as home_sync_router
from . import home_move, home_sync
from .plugins.runtime import plugin_registry
from .plugins.scheduler import plugin_worker

settings = get_settings()
extension_registry = ExtensionRegistry(settings.extensions_dir)
extension_registry.register_bundled(HomeAssistantIntegration())


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Migrations are run by deployment; this keeps a fresh demo usable locally.
    Base.metadata.create_all(engine)
    stop = asyncio.Event()
    tasks = []
    if settings.background_workers:
        tasks = [asyncio.create_task(observation_loop(stop)), asyncio.create_task(octopus_service.worker(stop)),
                 asyncio.create_task(plugin_worker(stop, plugin_registry()))]
        if is_home_install():
            tasks.append(asyncio.create_task(push_loop(stop)))
        from types import SimpleNamespace
        from .automation_plan import planner_loop
        from .assistant_insights import insights_loop
        tasks.append(asyncio.create_task(insights_loop(stop, assistant_briefing_data, assistant_config)))
        tasks.append(asyncio.create_task(planner_loop(
            stop, lambda household_id: weather_integration_for_account(SimpleNamespace(id=household_id)))))
    yield
    stop.set()
    for task in tasks:
        await task


app = FastAPI(title="lifnaEnergy", version="0.1.0", description="A comfortable home. Smarter energy.", lifespan=lifespan)

app.include_router(plugins_router)
app.include_router(home_sync_router)
app.include_router(home_move.router)

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@app.middleware("http")
async def paired_home_assistant(request: Request, call_next):
    """Connect a Home Assistant app paired from its first-run screen with the cloud account.

    In Home Assistant: answer API reads by fetching them from the cloud with the
    pairing code, and refuse changes, which belong in the cloud app.
    In the cloud: a read that carries a valid pairing code is treated as signed
    in to the paired account.
    """
    path = request.url.path
    if not path.startswith("/api/v1/") or path.startswith(home_sync.LOCAL_PATHS):
        return await call_next(request)
    readonly = request.method == "GET" or (request.method == "POST" and path in home_sync.VIEW_WRITES)
    if is_home_install():
        account = await asyncio.to_thread(account_for_session, request.cookies.get("lifna_session"))
        view = await asyncio.to_thread(home_sync.cloud_view, account.id) if account else None
        if view is None:
            return await call_next(request)
        if not readonly:
            return JSONResponse(status_code=403, content={"detail": "Change this in your cloud lifnaEnergy. This Home Assistant app shows your cloud account."})
        status, body, content_type = await asyncio.to_thread(
            home_sync.forward, view[0], view[1], request.method, path, request.url.query)
        if status == 401:  # Not this app's sign-in: the pairing code stopped working.
            status, body = 502, json.dumps({"detail": "Your cloud lifnaEnergy no longer accepts this pairing. Pair again in Settings."}).encode()
        return Response(content=body, status_code=status, media_type=content_type.split(";")[0])
    authorization = request.headers.get("authorization", "")
    if readonly and authorization.lower().startswith("bearer ") and "lifna_session" not in request.cookies:
        raw = await asyncio.to_thread(home_sync.view_session, authorization)
        if raw:
            headers = [(k, v) for k, v in request.scope["headers"] if k != b"cookie"]
            request.scope["headers"] = [*headers, (b"cookie", f"lifna_session={raw}".encode())]
    return await call_next(request)


@app.middleware("http")
async def reject_cross_site_writes(request: Request, call_next):
    """Refuse state-changing API calls that a browser marks as coming from another site.

    The session cookie is SameSite=Lax, which still sends it from sibling
    subdomains of a shared hosting domain. Sec-Fetch-Site is set by the browser
    and cannot be forged by a page; clients that omit it (curl, scripts) pass.
    """
    if request.method in UNSAFE_METHODS and request.url.path.startswith("/api/"):
        if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            return JSONResponse(status_code=403, content={"detail": "Cross-site requests are not allowed."})
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def safe_validation_error(_request, error):
    # Pydantic's default errors include rejected input, which may be an API key.
    return JSONResponse(status_code=422, content={"detail": "Check the required fields and allowed values.", "fields": [str(item['loc'][-1]) for item in error.errors()]})


class Credentials(BaseModel):
    email: str
    password: str


class OnboardingLocation(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    timezone: str | None = Field(default=None, max_length=64, pattern=r'^[A-Za-z0-9_+\-/]+$')
    name: str | None = Field(default=None, max_length=200)
    admin1: str | None = Field(default=None, max_length=200)
    country: str | None = Field(default=None, max_length=200)
    provider: str | None = Field(default=None, max_length=60)


class OnboardingSelection(BaseModel):
    weather_plugin_ids: list[str] = Field(default_factory=list, max_length=20)
    weather_plugin_id: str | None = None  # backwards-compatible with earlier local setup records
    energy_plugin_id: str | None = None
    location: OnboardingLocation | None = None


TIME = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class HouseholdAnswers(BaseModel):
    """Optional questions from setup. All can be left out; none of them change the plan or a device."""
    model_config = {"extra": "forbid"}
    home_daytime: Literal['usually_home', 'out_weekdays', 'varies'] | None = None
    out_from: str | None = TIME
    out_to: str | None = TIME
    wake_time: str | None = TIME
    bed_time: str | None = TIME
    secondary_heat: Literal['none', 'log_burner', 'open_fire', 'other'] | None = None
    secondary_heat_room: str | None = Field(default=None, max_length=60)
    secondary_heat_from: str | None = TIME
    secondary_heat_to: str | None = TIME
    cold_rooms: str | None = Field(default=None, max_length=200)
    feels: Literal['cold', 'heat', 'neither'] | None = None
    showers_per_day: int | None = Field(default=None, ge=0, le=20)
    baths_per_week: int | None = Field(default=None, ge=0, le=30)
    hot_water_busy: Literal['morning', 'evening', 'both', 'spread'] | None = None
    cooling: Literal['none', 'heat_pump', 'air_con', 'would_like'] | None = None
    thermostats: list[Literal['vaillant', 'meross', 'hive', 'nest', 'tado', 'trvs']] = Field(default_factory=list, max_length=6)
    thermostats_held_open: bool | None = None
    devices: list[Literal['ev_charger', 'home_battery', 'solar', 'cylinder']] = Field(default_factory=list, max_length=4)
    other_devices: str | None = Field(default=None, max_length=120)
    anything_else: str | None = Field(default=None, max_length=280)


class OctopusCredentials(BaseModel):
    account_number: str = Field(min_length=1, max_length=120)
    api_key: str = Field(min_length=1, max_length=512)


class TariffFallback(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    tariff_code: str = Field(min_length=1, max_length=120)
    direction: Literal['import','export']
    start: str = Field(max_length=10)
    end: str = Field(max_length=10)
    unit_pence: str = Field(max_length=30)
    night_pence: str | None = Field(default=None, max_length=30)
    standing_pence: str | None = Field(default=None, max_length=30)
    night_start: str | None = Field(default=None, max_length=5)
    night_end: str | None = Field(default=None, max_length=5)


class OctopusConfiguration(BaseModel):
    property_id: str
    tariff_fallbacks: list[TariffFallback] = Field(default_factory=list, max_length=50)
    device_id: str | None = None
    backfill_days: int = Field(default=90, ge=1, le=365)
    overlap_days: int = Field(default=7, ge=1, le=30)
    sync_minutes: int = Field(default=60, ge=15, le=1440)
    payment_method: Literal['unknown', 'DIRECT_DEBIT', 'NON_DIRECT_DEBIT'] = 'unknown'
    billing_policy: Literal['unknown', 'published-meter', 'intelligent-unallocated'] = 'unknown'
    off_peak_start: str | None = Field(default=None, pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    off_peak_end: str | None = Field(default=None, pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    policy_effective_from: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')
    ev_charger_kw: float | None = Field(default=None, ge=1, le=22)
    solar_kwp: float | None = Field(default=None, gt=0, le=50)


class OctopusHistoryRequest(BaseModel):
    prices_only: bool = False
    mode: Literal['3months','12months','custom','all'] = '12months'
    start: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')
    end: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')


@app.get('/api/v1/integrations/octopus/events')
def octopus_events(lifna_session: str | None = Cookie(default=None)):
    """Saving Sessions, Power Downs and Happy Hours the household has joined, read from Octopus."""
    return octopus_service.events_view(require_account(lifna_session).id)


@app.get('/api/v1/integrations/octopus/history')
def octopus_history(lifna_session: str | None = Cookie(default=None)):
    from .integrations.octopus_platform.history import report
    return report(octopus_service.Store(require_account(lifna_session).id))


@app.post('/api/v1/integrations/octopus/history')
def start_octopus_history(request: OctopusHistoryRequest, lifna_session: str | None = Cookie(default=None)):
    from .integrations.octopus_platform.history import start_import
    return octopus_action(lambda: start_import(require_account(lifna_session).id,**request.model_dump()))


@app.post('/api/v1/integrations/octopus/history/{action}')
def control_octopus_history(action: Literal['pause','cancel','resume','retry'], lifna_session: str | None = Cookie(default=None)):
    from .integrations.octopus_platform.history import control
    return octopus_action(lambda: control(require_account(lifna_session).id,action))


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie("lifna_session", token, httponly=True, samesite="lax", secure=settings.secure_cookies, max_age=14 * 24 * 60 * 60, path="/")


@app.post("/api/v1/auth/register")
def register(credentials: Credentials, response: Response) -> dict:
    try:
        account_id, token = create_account(credentials.email, credentials.password)
    except RegistrationClosed:
        raise HTTPException(status_code=403, detail="Registration is closed on this installation. Ask the owner for access.") from None
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    set_session_cookie(response, token)
    return {"id": account_id, "email": credentials.email.strip().lower()}


@app.post("/api/v1/auth/login")
def sign_in(credentials: Credentials, response: Response) -> dict:
    try:
        account_id, token = login(credentials.email, credentials.password)
    except TooManyAttempts:
        raise HTTPException(status_code=429, detail="Too many failed sign-in attempts. Wait 15 minutes and try again.") from None
    except ValueError as error:
        raise HTTPException(status_code=401, detail=str(error)) from error
    set_session_cookie(response, token)
    return {"id": account_id, "email": credentials.email.strip().lower()}


@app.post("/api/v1/auth/logout")
def sign_out(response: Response, lifna_session: str | None = Cookie(default=None)) -> dict:
    revoke_session(lifna_session)
    response.delete_cookie("lifna_session", path="/")
    return {"ok": True}


# The Home Assistant Supervisor's ingress proxy. It strips any X-Remote-User-*
# headers a browser sends and sets its own for the signed-in user.
HOME_ASSISTANT_INGRESS_PROXY = "172.30.32.2"
auth_log = logging.getLogger("lifna.auth")


def signed_in_by_home_assistant(request: Request, account_id: int) -> bool:
    """Whether Home Assistant would sign this visitor straight back in after logging out."""
    client = request.client.host if request.client else None
    user_id = request.headers.get("x-remote-user-id")
    if not settings.home_assistant_auth or client != HOME_ASSISTANT_INGRESS_PROXY or not user_id:
        return False
    return home_assistant_account_id(user_id) == account_id


def home_assistant_session(request: Request, response: Response) -> dict | None:
    if not settings.home_assistant_auth:
        return None
    client = request.client.host if request.client else None
    user_id = request.headers.get("x-remote-user-id")
    if client != HOME_ASSISTANT_INGRESS_PROXY:
        auth_log.warning("Home Assistant sign-in skipped: request came from %s, not the ingress proxy", client)
        return None
    if not user_id:
        auth_log.warning("Home Assistant sign-in skipped: the ingress proxy sent no Home Assistant user")
        return None
    groups = {group.strip() for group in request.headers.get("x-remote-user-groups", "").split(",")}
    signed_in = home_assistant_login(user_id, request.headers.get("x-remote-user-name"), "system-admin" in groups)
    if signed_in is None:
        auth_log.warning("Home Assistant sign-in skipped: this Home Assistant user is not an administrator")
        return None
    account_id, token = signed_in
    set_session_cookie(response, token)
    account = account_for_session(token)
    return {"id": account_id, "email": account.email if account else "", "home_assistant": True}


@app.get("/api/v1/auth/me")
def current_account(request: Request, response: Response, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = account_for_session(lifna_session)
    if account is None:
        signed_in = home_assistant_session(request, response)
        if signed_in is not None:
            return signed_in
        raise HTTPException(status_code=401, detail="Sign in to access Admin.")
    return {"id": account.id, "email": account.email, "home_assistant": signed_in_by_home_assistant(request, account.id)}


def require_account(lifna_session: str | None):
    account = account_for_session(lifna_session)
    if account is None:
        raise HTTPException(status_code=401, detail="Sign in first.")
    return account


@app.get("/api/v1/onboarding")
def onboarding_status(lifna_session: str | None = Cookie(default=None)) -> dict:
    account = require_account(lifna_session)
    with SessionLocal() as db:
        record = db.get(SettingRecord, f"onboarding:{account.id}")
        return {"complete": record is not None, "selection": record.value if record else None}


@app.post("/api/v1/onboarding")
def complete_onboarding(selection: OnboardingSelection, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = require_account(lifna_session)
    value = selection.model_dump_json()
    with SessionLocal() as db:
        key = f"onboarding:{account.id}"
        record = db.get(SettingRecord, key)
        if record is None:
            db.add(SettingRecord(key=key, value=value))
        else:
            record.value = value
        db.commit()
    return {"complete": True}


@app.get("/api/v1/onboarding/household")
def household_questions(lifna_session: str | None = Cookie(default=None)) -> dict:
    from . import household_profile
    account = require_account(lifna_session)
    return {"answers": household_profile.setup_answers(account.id)}


@app.post("/api/v1/onboarding/household")
def save_household_questions(answers: HouseholdAnswers, lifna_session: str | None = Cookie(default=None)) -> dict:
    """Save the optional setup questions as household notes for the assistant. Nothing else changes."""
    from . import household_profile
    account = require_account(lifna_session)
    return household_profile.save_setup_answers(account.id, answers.model_dump(exclude_none=True))


@app.post("/api/v1/onboarding/reset")
def reset_onboarding(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Return to setup without deleting locally encrypted provider credentials."""
    account = require_account(lifna_session)
    with SessionLocal() as db:
        record = db.get(SettingRecord, f"onboarding:{account.id}")
        if record:
            db.delete(record)
            db.commit()
    return {"complete": False}


@app.get("/api/v1/health")
def health() -> dict:
    return {"ok": True, "app": "lifnaEnergy", "demo_mode": settings.demo_mode}


@app.get("/api/v1/dashboard")
def get_dashboard(lifna_session: str | None = Cookie(default=None)) -> dict:
    account = require_account(lifna_session)
    result = octopus_service.overview(account.id)
    costs = result["costs"]
    return {"mode": "live", "label": "Your connected household",
            "freshness": {"quality": "historical", "updated_at": result["status"]["last_success"]},
            "home": {"octopus": result}, "heating": {},
            "costs": {"available": costs["available"], "message": "Waiting for supplier intervals." if not costs["available"] else "Published meter-rate estimate.",
                      "today": {"imported": float(costs["import_gbp"]), "standing": float(costs["standing_gbp"]), "export": float(costs["export_gbp"]), "net": float(costs["net_gbp"])},
                      "interval_count": costs["received_intervals"], "summary": costs}}



@app.get("/api/v1/demo/dashboard")
def demo_dashboard() -> dict:
    """Explicit fictional example, separate from the household dashboard."""
    if not settings.demo_mode:
        raise HTTPException(status_code=404, detail="Demo is disabled on this installation.")
    return dashboard()


def _open_meteo_for_account(account) -> WeatherIntegration:
    """Use the confirmed onboarding location without returning its coordinates."""
    with SessionLocal() as db:
        record = db.get(SettingRecord, f"onboarding:{account.id}")
    if record:
        try:
            location = json.loads(record.value).get("location") or {}
            if location.get("latitude") is not None and location.get("longitude") is not None:
                return WeatherIntegration(location["latitude"], location["longitude"], location.get("timezone") or settings.timezone)
        except (ValueError, TypeError):
            pass
    return WeatherIntegration(settings.weather_latitude, settings.weather_longitude, settings.timezone)


class WeatherWithFallback:
    """Open-Meteo first; the household's Met Office key when Open-Meteo has nothing fresh."""

    def __init__(self, primary: WeatherIntegration, household_id: int):
        self.primary, self.household_id = primary, household_id

    def _backup(self):
        from .integrations.met_office import MetOffice, saved_key
        key = saved_key(self.household_id)
        return MetOffice(self.primary.latitude, self.primary.longitude, key) if key else None

    def current(self) -> dict:
        from .integrations.met_office import MetOfficeError
        result = self.primary.current()
        if result.get("connected") and not result.get("stale"):
            return result
        backup = self._backup()
        if backup is None:
            return result
        try:
            return {**backup.current(), "fallback_from": self.primary.name}
        except MetOfficeError as error:
            logging.getLogger("lifna.weather").warning("Met Office fallback failed: %s", error)
            return result

    def daily_forecast(self) -> dict:
        from .integrations.met_office import MetOfficeError
        result = self.primary.daily_forecast()
        if result.get("available") and not result.get("stale"):
            return result
        backup = self._backup()
        if backup is None:
            return result
        try:
            forecast = backup.daily_forecast()
        except MetOfficeError as error:
            logging.getLogger("lifna.weather").warning("Met Office fallback failed: %s", error)
            return result
        # Keep any recent days Open-Meteo still has saved; the Met Office forecast covers the days ahead.
        ahead = {day["date"] for day in forecast["days"]}
        past = [day for day in result.get("days") or [] if day["date"] not in ahead]
        return {**forecast, "days": [*past, *forecast["days"]], "fallback_from": self.primary.name}


def weather_integration_for_account(account) -> WeatherWithFallback:
    return WeatherWithFallback(_open_meteo_for_account(account), account.id)


def weather_for_account(account) -> dict:
    return weather_integration_for_account(account).current()


@app.get("/api/v1/integrations")
async def integrations(lifna_session: str | None = Cookie(default=None)) -> list[dict]:
    account = require_account(lifna_session)
    result = []
    for extension in [*extension_registry.bundled(), OctopusExtension(account.id)]:
        health = await extension.health()
        result.append({"id": extension.manifest.id, "name": extension.manifest.name,
                       "trusted": True, "capabilities": extension.manifest.capabilities,
                       "health": health.__dict__})
    for manifest in extension_registry.manifests():
        if manifest.id not in {item["id"] for item in result}:
            result.append({"id": manifest.id, "name": manifest.name, "trusted": False,
                           "capabilities": manifest.capabilities, "health": None})
    return result


@app.get("/api/v1/extensions")
def extensions() -> list[dict]:
    """Declarative inventory only; custom code is never executed by this API."""
    manifests = {manifest.id: manifest for manifest in [*bundled_plugin_manifests(), *extension_registry.manifests()]
                 # The example extension in this repository is for local development only.
                 if settings.demo_mode or not manifest.id.startswith("local.example.")}
    def category(manifest_id: str) -> str:
        if ".weather." in manifest_id:
            return "Weather"
        if "octopus" in manifest_id:
            return "Energy supplier"
        if any(name in manifest_id for name in ("givenergy", "vaillant", "meross")):
            return "Devices and controls"
        return "Integration bridge"
    return [{"id": manifest.id, "name": manifest.name, "version": manifest.version,
             "api_version": manifest.api_version, "trusted": manifest.trusted,
             "capabilities": manifest.capabilities, "supported_devices": manifest.supported_devices,
             "required_permissions": manifest.required_permissions, "secret_fields": manifest.secret_fields,
             "execution_location": manifest.execution_location, "documentation": manifest.documentation,
             "category": category(manifest.id)}
            for manifest in manifests.values()]


def octopus_action(action):
    try:
        return action()
    except ProviderError as error:
        message = "A sync is running. Please try again shortly." if error.code == "sync_running" else "Octopus did not accept the connection or is temporarily unavailable. Check the account number and API key; your previous configuration is unchanged."
        raise HTTPException(status_code=409 if error.code == "sync_running" else 400, detail=message) from None
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None


@app.get("/api/v1/integrations/octopus/status")
def octopus_status(lifna_session: str | None = Cookie(default=None)) -> dict:
    return octopus_service.status(require_account(lifna_session).id)


@app.get('/api/v1/integrations/octopus/live')
def octopus_live(lifna_session: str | None = Cookie(default=None)):
    from .integrations.octopus_platform.telemetry import snapshot
    account=require_account(lifna_session)
    return snapshot(octopus_service.Store(account.id),bool(octopus_service.credentials(account.id)))


@app.post('/api/v1/integrations/octopus/live/refresh')
def octopus_live_refresh(lifna_session: str | None = Cookie(default=None)):
    import time
    account=require_account(lifna_session);store=octopus_service.Store(account.id)
    if octopus_service.credentials(account.id):
        store.put('telemetry_interest',{'until':time.time()+180})
        # Never advance due time: manual refresh and many tabs share the same budget.
        store.schedule('telemetry')
    return octopus_live(lifna_session)


@app.get("/api/v1/integrations/octopus/data")
def octopus_data(period: Literal['today', 'week', 'month', 'year', 'custom'] = 'today', date: str | None = None, start: str | None = None, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = require_account(lifna_session)
    if date:
        from datetime import date as Date, datetime as DateTime
        from .integrations.octopus_platform.policy import LONDON
        try:
            chosen = Date.fromisoformat(date)
            # Compare with the household's date, not the server's (UTC on most hosts).
            if chosen > DateTime.now(LONDON).date(): raise ValueError()
        except ValueError:
            raise HTTPException(status_code=400, detail="Choose a valid date, no later than today.") from None
    if period=='custom' and (not start or not date):
        raise HTTPException(status_code=400,detail='Choose both dates for a custom range.')
    return octopus_action(lambda: octopus_service.overview(account.id, period, date, start))


@app.get("/api/v1/integrations/octopus/tariff-history")
def octopus_tariff_history(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Every tariff agreement on the selected property with its dated price changes."""
    account = require_account(lifna_session)
    from .integrations.octopus_platform.discovery import selected_points
    from .integrations.octopus_platform.tariff_history import tariff_history
    store = octopus_service.Store(account.id)
    config = store.get('config', default={})
    return tariff_history(selected_points(store.get('properties', default=[]), config), store.rows('rate'), config)


@app.get("/api/v1/energy/usage")
def energy_usage(period: Literal['day', 'week', 'month', 'year'] = 'day', date: str | None = None,
                 direction: Literal['import', 'export'] = 'import', lifna_session: str | None = Cookie(default=None)) -> dict:
    """Octopus-style usage: half-hours or daily/monthly bars split into peak and off-peak, with an EV estimate."""
    account = require_account(lifna_session)
    if date:
        from datetime import date as Date
        try:
            Date.fromisoformat(date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Choose a valid date.") from None
    try:
        return octopus_service.usage_view(account.id, period, date, direction)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None


@app.get("/api/v1/energy/forecast")
def energy_forecast(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Week ahead from the weather forecast: heat pump running cost and sunny days for solar."""
    account = require_account(lifna_session)
    from .integrations.octopus_platform.forecast import energy_forecast as build
    weather_daily = weather_integration_for_account(account).daily_forecast()
    return build(account.id, weather_daily)


@app.post("/api/v1/integrations/octopus/test")
def octopus_test(credentials: OctopusCredentials, lifna_session: str | None = Cookie(default=None)) -> dict:
    require_account(lifna_session)
    def check():
        properties = octopus_service.test_credentials(credentials.account_number.strip(), credentials.api_key.strip())
        return {"connected": True, "property_count": len(properties), "message": "API key verified. Save to discover devices and begin sync."}
    return octopus_action(check)


@app.post("/api/v1/integrations/octopus/credentials")
def save_octopus_credentials(credentials: OctopusCredentials, lifna_session: str | None = Cookie(default=None)) -> dict:
    account = require_account(lifna_session)
    return octopus_action(lambda: octopus_service.connect(account.id, credentials.account_number.strip(), credentials.api_key.strip()))


@app.put("/api/v1/integrations/octopus/config")
def configure_octopus(configuration: OctopusConfiguration, lifna_session: str | None = Cookie(default=None)) -> dict:
    return octopus_action(lambda: octopus_service.configure(require_account(lifna_session).id, configuration.model_dump()))


@app.post("/api/v1/integrations/octopus/sync")
def queue_octopus(lifna_session: str | None = Cookie(default=None)) -> dict:
    account = require_account(lifna_session)
    store = octopus_service.Store(account.id)
    store.schedule('meter', True)
    return {"queued": True, "message": "Sync requested. Existing rate-limit backoff is respected."}


@app.delete("/api/v1/integrations/octopus/credentials")
def disconnect_octopus(lifna_session: str | None = Cookie(default=None)) -> dict:
    return octopus_action(lambda: octopus_service.disconnect(require_account(lifna_session).id))


@app.get("/api/v1/integrations/octopus/consumption")
def octopus_consumption(days: int = 3, lifna_session: str | None = Cookie(default=None)) -> dict:
    # Compatibility endpoint: persisted data only; no widget-level provider polling.
    result = octopus_service.overview(require_account(lifna_session).id)
    return {"connected": result["status"]["connected"], "total_kwh": result["costs"]["import_kwh"],
            "interval_count": result["costs"]["received_intervals"], "message": "Historical supplier intervals for today."}


@app.get("/api/v1/automation")
def automation() -> dict:
    return {"mode": AutomationMode.OBSERVE, "live_commands_allowed": settings.allow_live_commands,
            "message": "Monitoring only until supported controls are configured and explicitly enabled."}


@app.get("/api/v1/heating")
def heating_summary(lifna_session: str | None = Cookie(default=None)) -> dict:
    from .heating import summary
    return summary(require_account(lifna_session).id)


@app.get("/api/v1/heating/costs")
def heating_costs(period: str = "today", date: str | None = None, start: str | None = None,
                  lifna_session: str | None = Cookie(default=None)) -> dict:
    from .heating import costs_between
    from .integrations.octopus_platform.policy import bounds
    account = require_account(lifna_session)
    try:
        begin, end = bounds(period, date, from_date=start)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return costs_between(account.id, begin, end)


@app.get("/api/v1/weather")
def weather(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Returns real forecast data only when private coordinates are configured."""
    account = account_for_session(lifna_session)
    return weather_for_account(account) if account else WeatherIntegration(settings.weather_latitude, settings.weather_longitude, settings.timezone).current()


@app.get("/api/v1/today")
def today_connections(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Small, privacy-safe view of the real integrations used alongside demo UI."""
    account = require_account(lifna_session)
    weather_data = weather_for_account(account)
    snapshot = octopus_service.overview(account.id)
    summary = snapshot["costs"]
    return {
        "weather": {key: weather_data.get(key) for key in ("provider", "connected", "state", "message", "updated_at", "temperature_c", "weather_code", "tomorrow_high_c", "tomorrow_low_c")},
        "octopus": {"connected": snapshot["status"]["connected"], "total_kwh": float(summary["import_kwh"]) if summary["import_kwh"] is not None else None, "message": snapshot["status"]["message"]},
        "tariff": {**snapshot["tariff"], "connected": snapshot["tariff"]["unit_rate_pence"] is not None},
    }



SOLAR_BATTERY_METRICS = ("solar_power_w", "battery_power_w", "battery_soc_pct", "grid_power_w", "home_power_w",
                         "x-givenergy-solar_today_kwh", "x-givenergy-import_today_kwh", "x-givenergy-export_today_kwh",
                         "x-givenergy-home_today_kwh", "x-givenergy-battery_charge_today_kwh",
                         "x-givenergy-battery_discharge_today_kwh")


@app.get("/api/v1/solar-battery")
def solar_battery(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Newest solar, battery and grid readings from any plugin (GivEnergy, locally or copied from Home Assistant)."""
    return solar_battery_values(require_account(lifna_session).id)


def solar_battery_values(household_id: int) -> dict:
    from datetime import datetime, timezone
    from .plugins.api import store as plugin_store

    rows = [row for row in plugin_store.latest_for_household(household_id)
            if row["metric"] in SOLAR_BATTERY_METRICS and isinstance(row["value"], (int, float))]
    if not rows:
        return {"connected": False}
    newest = max(row["observed_at"] for row in rows)
    values = {}
    for row in sorted(rows, key=lambda r: r["observed_at"]):
        values[row["metric"].removeprefix("x-givenergy-")] = row["value"]
    return {"connected": True, "observed_at": newest.isoformat(),
            "stale": (datetime.now(timezone.utc) - newest).total_seconds() > 30 * 60, "values": values}


@app.get("/api/v1/solar-battery/day")
def solar_battery_day(date: str | None = None, lifna_session: str | None = Cookie(default=None)) -> dict:
    """GivEnergy power and battery charge through one London day, in five-minute steps."""
    from datetime import date as Date, datetime, timezone
    from .solar import LONDON, day_series

    account = require_account(lifna_session)
    try:
        day = Date.fromisoformat(date) if date else datetime.now(timezone.utc).astimezone(LONDON).date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Choose a valid date.") from None
    return day_series(account.id, day)


@app.get("/api/v1/costs/sources")
def cost_sources(period: str = "today", date: str | None = None, start: str | None = None,
                 lifna_session: str | None = Cookie(default=None)) -> dict:
    """Heat pump and solar figures for the Costs page's Cost by source panel."""
    from .heating import OctopusPricer, costs_between
    from .integrations.octopus_platform.policy import bounds
    from .solar import solar_between

    account = require_account(lifna_session)
    try:
        begin, end = bounds(period, date, from_date=start)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    pricer = OctopusPricer(account.id)
    return {"heat_pump": costs_between(account.id, begin, end, pricer=pricer),
            "solar": solar_between(account.id, begin, end, pricer=pricer)}


class MetOfficeKey(BaseModel):
    api_key: str = Field(min_length=20, max_length=2000)


@app.get("/api/v1/integrations/met-office")
def met_office_status(lifna_session: str | None = Cookie(default=None)) -> dict:
    from .integrations.met_office import status
    return status(require_account(lifna_session).id)


@app.put("/api/v1/integrations/met-office")
def met_office_save(body: MetOfficeKey, lifna_session: str | None = Cookie(default=None)) -> dict:
    """Check the key with a forecast for the saved location, then keep it encrypted."""
    from .integrations.met_office import MetOffice, MetOfficeError, save_key, status
    account = require_account(lifna_session)
    place = _open_meteo_for_account(account)
    key = body.api_key.strip()
    try:
        forecast = save_key(account.id, key, MetOffice(place.latitude, place.longitude, key))
    except MetOfficeError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return {**status(account.id), "temperature_c": forecast.get("temperature_c")}


@app.delete("/api/v1/integrations/met-office")
def met_office_remove(lifna_session: str | None = Cookie(default=None)) -> dict:
    from .integrations.met_office import remove_key, status
    account = require_account(lifna_session)
    remove_key(account.id)
    return status(account.id)


def today_so_far(household_id: int) -> dict:
    """Today's cost so far: smart meter readings, then Home Mini or GivEnergy for the hours not yet published."""
    from datetime import datetime, timezone
    from .integrations.octopus_platform.today import today
    from .solar import grid_halfhours, local_midnight, LONDON
    now = datetime.now(timezone.utc)
    try:
        grid = grid_halfhours(household_id, local_midnight(now.astimezone(LONDON).date()), now)
    except Exception:  # noqa: BLE001 - GivEnergy is optional here
        logging.getLogger(__name__).exception("GivEnergy grid half-hours failed")
        grid = {}
    return today(octopus_service.Store(household_id), now, grid)


@app.get("/api/v1/advice")
def advice(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Comfort, today's cost, the price now and advisory suggestions for the Home page."""
    return advice_for(require_account(lifna_session))


def advice_for(account) -> dict:
    from .advice import build
    from .heating import summary as heating_summary_for

    def attempt(load, fallback):
        # One provider failing must not hide the rest of the answer.
        try:
            return load()
        except Exception:  # noqa: BLE001 - logged, then the section shows as unavailable
            logging.getLogger(__name__).exception("advice input failed")
            return fallback
    weather_source = weather_integration_for_account(account)
    from .automation_plan import load_settings
    comfort_settings_saved, saved = load_settings(account.id)
    return build(settings=asdict(comfort_settings_saved) if saved else None, heating=attempt(lambda: heating_summary_for(account.id), {"connected": False}),
                 battery=attempt(lambda: solar_battery_values(account.id), {"connected": False}),
                 overview=attempt(lambda: octopus_service.overview(account.id), {}),
                 today=attempt(lambda: today_so_far(account.id), None),
                 weather=attempt(weather_source.current, {}),
                 daily=attempt(weather_source.daily_forecast, {"available": False}))


class OctopusEvent(BaseModel):
    kind: Literal["saving_session", "happy_hour"]
    start: datetime
    end: datetime


class ComfortSettingsBody(BaseModel):
    target_c: float = Field(ge=15, le=25)
    band_c: float = Field(default=0.5, ge=0.2, le=1.5)
    season: Literal["auto", "heating", "cooling", "off"] = "auto"
    cooling_enabled: bool = True
    cooling_target_c: float = Field(default=23.0, ge=20, le=28)
    setback_enabled: bool = False
    setback_start: str = Field(default="22:30", pattern=r"^([01]\d|2[0-3]):[03]0$")
    setback_end: str = Field(default="06:30", pattern=r"^([01]\d|2[0-3]):[03]0$")
    setback_c: float = Field(default=18.5, ge=12, le=22)
    battery_capacity_kwh: float = Field(default=9.5, ge=1, le=60)
    battery_max_kw: float = Field(default=3.0, ge=0.5, le=12)
    battery_reserve_pct: float = Field(default=10, ge=4, le=100)
    hot_water_kwh: float = Field(default=2.5, ge=0, le=10)
    events: list[OctopusEvent] = Field(default_factory=list, max_length=30)


@app.get("/api/v1/comfort/settings")
def comfort_settings(lifna_session: str | None = Cookie(default=None)) -> dict:
    """The household's comfort target and planner settings, or the defaults if none are saved."""
    from .automation_plan import load_settings, settings_view
    return settings_view(*load_settings(require_account(lifna_session).id))


@app.put("/api/v1/comfort/settings")
def save_comfort_settings(body: ComfortSettingsBody, lifna_session: str | None = Cookie(default=None)) -> dict:
    from .automation_plan import ComfortSettings, load_settings, save_settings, settings_view
    account = require_account(lifna_session)
    if body.cooling_target_c < body.target_c + 1:
        raise HTTPException(status_code=400, detail="Set the cooling target at least 1° above the heating target.")
    events = []
    for event in body.events:
        start, end = (event.start if event.start.tzinfo else event.start.replace(tzinfo=timezone.utc)), \
            (event.end if event.end.tzinfo else event.end.replace(tzinfo=timezone.utc))
        if end <= start or end - start > timedelta(hours=6):
            raise HTTPException(status_code=400, detail="Each Octopus event must end after it starts and last at most 6 hours.")
        events.append({"kind": event.kind, "start": start.astimezone(timezone.utc).isoformat(),
                       "end": end.astimezone(timezone.utc).isoformat()})
    save_settings(account.id, ComfortSettings(**{**body.model_dump(exclude={"events"}), "events": tuple(events)}))
    return settings_view(*load_settings(account.id))


@app.get("/api/v1/plan")
def automation_plan(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Practice mode: what lifnaEnergy would do over the next 24 hours, and why. Sends nothing."""
    from .automation_plan import load_settings, plan_for
    account = require_account(lifna_session)
    _, saved = load_settings(account.id)
    plan = plan_for(account.id, weather_integration_for_account(account))
    return {**plan, "settings_saved": saved}


class OptimiserSettingsBody(BaseModel):
    engine: Literal["v2", "legacy"] = "v2"
    heating_system: Literal["ufh", "radiators", "mixed"] = "ufh"
    thermal_mass: Literal["high", "medium", "low"] = "medium"
    heating_zones: int | None = Field(default=None, ge=1, le=30)
    max_preheat_uplift_c: float = Field(default=1.0, ge=0, le=2)
    adjustment_step_c: float = Field(default=0.5, ge=0.5, le=1)
    min_target_duration_min: int = Field(default=120, ge=60, le=480)
    preferred_block_min: int = Field(default=180, ge=60, le=720)
    preferred_block_max: int = Field(default=360, ge=60, le=1440)
    preferred_compressor_runtime_min: int = Field(default=30, ge=5, le=240)
    short_cycle_threshold_min: int = Field(default=10, ge=3, le=60)
    cycling_investigation_starts_per_hour: float = Field(default=3.0, ge=0.5, le=12)
    cycling_sensitivity: Literal["low", "normal", "high"] = "normal"
    max_efficient_flow_c: float = Field(default=40.0, ge=25, le=65)
    min_saving_gbp: float = Field(default=0.10, ge=0, le=5)
    priority: Literal["cost", "balanced", "comfort"] = "balanced"
    heat_pump_min_output_kw: float | None = Field(default=None, gt=0, le=20)
    heat_pump_max_output_kw: float | None = Field(default=None, gt=0, le=30)
    heating_curve: float | None = Field(default=None, gt=0, le=4)
    min_flow_c: float | None = Field(default=None, ge=15, le=50)
    max_flow_c: float | None = Field(default=None, ge=25, le=75)
    room_influence: Literal["auto", "inactive", "active"] = "auto"
    optimise_weather_compensation: bool = False
    battery_discharge_kw: float | None = Field(default=None, gt=0, le=15)
    inverter_kw: float | None = Field(default=None, gt=0, le=15)
    battery_charge_efficiency: float = Field(default=0.95, ge=0.7, le=1)
    battery_discharge_efficiency: float = Field(default=0.95, ge=0.7, le=1)
    battery_taper_from_pct: float = Field(default=90, ge=50, le=100)
    battery_to_ev: bool = False
    grid_import_limit_kw: float | None = Field(default=None, gt=0, le=100)
    export_limit_kw: float | None = Field(default=None, ge=0, le=50)
    solar_conservatism: float = Field(default=0.7, ge=0.2, le=1)
    solar_tilt_deg: float | None = Field(default=None, ge=0, le=90)
    solar_azimuth_deg: float | None = Field(default=None, ge=0, le=360)
    min_forecast_confidence: float = Field(default=0.3, ge=0, le=1)
    need_margin_pct: float = Field(default=10, ge=0, le=50)
    hot_water_target_c: float | None = Field(default=None, ge=40, le=60)
    hot_water_min_c: float = Field(default=40, ge=30, le=55)
    cylinder_litres: float = Field(default=200, ge=50, le=500)
    dhw_boost_heat_pump_only: bool = False
    ev_charger_kw: float = Field(default=7.0, ge=1, le=22)
    dispatch_household_rate: bool = True


@app.get("/api/v1/optimiser/settings")
def optimiser_settings(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Advanced optimisation preferences for the household, with the defaults where none are saved."""
    from .domain.optimiser.settings import to_dict
    from .optimiser_service import load_settings
    settings, saved = load_settings(require_account(lifna_session).id)
    return {**to_dict(settings), "saved": saved}


@app.put("/api/v1/optimiser/settings")
def save_optimiser_settings(body: OptimiserSettingsBody, lifna_session: str | None = Cookie(default=None)) -> dict:
    from .domain.optimiser.settings import from_dict, to_dict
    from .optimiser_service import load_settings, save_settings
    account = require_account(lifna_session)
    if body.preferred_block_max < body.preferred_block_min:
        raise HTTPException(status_code=400, detail="The longest preferred heating block must be at least the shortest.")
    if body.min_flow_c is not None and body.max_flow_c is not None and body.max_flow_c <= body.min_flow_c:
        raise HTTPException(status_code=400, detail="The maximum flow temperature must be above the minimum.")
    save_settings(account.id, from_dict(body.model_dump()))
    settings, saved = load_settings(account.id)
    return {**to_dict(settings), "saved": saved}


@app.get("/api/v1/heat-pump/performance")
def heat_pump_performance(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Observed compressor cycling and COP. Metrics the telemetry can't support are listed as unavailable."""
    from .optimiser_service import performance
    return performance(require_account(lifna_session).id)


@app.get("/api/v1/plan/history")
def plan_history(lifna_session: str | None = Cookie(default=None)) -> dict:
    """The auditable decision history, and predicted against actual cost for completed days."""
    from .optimiser_service import actual_vs_predicted, decision_history
    account = require_account(lifna_session)
    return {"decisions": decision_history(account.id), "actual_vs_predicted": actual_vs_predicted(account.id)}


class BatteryControlBody(BaseModel):
    enabled: bool
    # Turning control on must say so explicitly; a stray request can't switch it on.
    confirm: bool = False


class PauseBody(BaseModel):
    paused: bool


@app.get("/api/v1/control")
def control_status(lifna_session: str | None = Cookie(default=None)) -> dict:
    """Battery control: the safety gate, the household's switch and recent commands."""
    from . import control
    return control.view(require_account(lifna_session).id)


@app.put("/api/v1/control/battery")
def control_battery(body: BatteryControlBody, lifna_session: str | None = Cookie(default=None)) -> dict:
    from . import control
    account = require_account(lifna_session)
    if body.enabled:
        if not settings.allow_live_commands:
            raise HTTPException(status_code=400, detail="Live control is turned off on the server (ALLOW_LIVE_COMMANDS).")
        if not body.confirm:
            raise HTTPException(status_code=400, detail="Confirm that lifnaEnergy may change the battery's charge settings.")
        if is_home_install():
            problem = home_sync.local_control_problem(account.id)
            if problem:
                raise HTTPException(status_code=400, detail=problem)
        elif not home_sync.pairing_status(account.id).get("paired"):
            raise HTTPException(status_code=400, detail="Pair lifnaEnergy in Home Assistant first; it carries the commands to GivTCP.")
    control.set_enabled(account.id, body.enabled)
    return control.view(account.id)


@app.put("/api/v1/control/pause")
def control_pause(body: PauseBody, lifna_session: str | None = Cookie(default=None)) -> dict:
    from . import control
    account = require_account(lifna_session)
    control.set_paused(account.id, body.paused)
    return control.view(account.id)


@app.post("/api/v1/control/restore")
def control_restore(lifna_session: str | None = Cookie(default=None)) -> dict:
    from . import control
    account = require_account(lifna_session)
    if not settings.allow_live_commands:
        raise HTTPException(status_code=400, detail="Live control is turned off on the server (ALLOW_LIVE_COMMANDS).")
    if control.request_restore(account.id) is None:
        raise HTTPException(status_code=400, detail="No saved battery settings yet. They are saved before lifnaEnergy's first change.")
    return control.view(account.id)


class AssistantTurn(BaseModel):
    role: Literal["user", "assistant"]
    # Earlier answers can be long; the assistant trims old turns itself rather than refusing the question.
    content: str = Field(min_length=1, max_length=40000)


class AssistantChat(BaseModel):
    messages: list[AssistantTurn] = Field(min_length=1, max_length=40)


def assistant_config():
    from .assistant import AssistantConfig
    return AssistantConfig(enabled=settings.assistant_enabled, api_key=settings.anthropic_api_key,
                           model=settings.assistant_model, effort=settings.assistant_effort,
                           requests_per_hour=settings.assistant_requests_per_hour,
                           daily_insights=settings.assistant_daily_insights)


def _clock(text: str):
    from datetime import time as clock
    try:
        hour, minute = (int(part) for part in str(text).split(":"))
        return clock(hour, minute)
    except (TypeError, ValueError):
        raise ValueError(f"{text!r} is not a time like 00:30") from None


def assistant_loaders(account) -> dict:
    """The assistant's tools: the same read functions behind the app's pages, plus its own household notes.
    Nothing here changes a setting or sends a device command."""
    from .heating import summary as heating_summary_for
    from .heating import OctopusPricer, costs_between
    from .integrations.octopus_platform.policy import bounds
    from .solar import solar_between
    from . import control
    from .automation_plan import load_settings as load_comfort, plan_for, settings_view
    from .optimiser_service import actual_vs_predicted, decision_history, load_settings as load_optimiser, performance
    from .domain.optimiser.settings import to_dict
    from . import assistant_insights, household_profile, plan_adjustments

    household = account.id

    def costs(period: str, date: str | None = None) -> dict:
        begin, end = bounds(period, date)
        pricer = OctopusPricer(household)
        snapshot = octopus_service.overview(household, period, date)
        return {"costs": snapshot.get("costs"), "tariff": snapshot.get("tariff"),
                "tariff_details": snapshot.get("tariff_details"),
                "heat_pump": costs_between(household, begin, end, pricer=pricer),
                "solar": solar_between(household, begin, end, pricer=pricer)}

    def forecast() -> dict:
        from .integrations.octopus_platform.forecast import energy_forecast as build
        source = weather_integration_for_account(account)
        daily = source.daily_forecast()
        return {"weather_now": source.current(), "daily": daily, "energy": build(household, daily)}

    def night_export(export_from: str | None = None, export_until: str | None = None,
                     wear_pence: float | None = None) -> dict:
        from dataclasses import replace
        from .domain.optimiser.arbitrage import DEFAULT_WEAR_PENCE, ExportHours
        from .domain.optimiser.engine import optimise
        from .optimiser_service import gather
        hours = None
        if export_from or export_until:
            if not (export_from and export_until):
                raise ValueError("give both export_from and export_until, or neither")
            hours = ExportHours(_clock(export_from), _clock(export_until))
        wear = DEFAULT_WEAR_PENCE if wear_pence is None else max(0.0, min(20.0, float(wear_pence)))
        inputs = replace(gather(household, weather_integration_for_account(account)),
                         night_export_hours=hours, battery_wear_pence=wear)
        result = optimise(inputs)
        if not result.get("available"):
            return {"available": False, "reason": result.get("message")}
        check = result.get("night_export") or {"available": False, "reason": "No battery reading, so this can't be checked."}
        return {**check, "tariff_tonight": [
            {"start": s_["start"], "import_pence": s_.get("import_pence"), "export_pence": s_.get("export_pence")}
            for s_ in result.get("slots", [])[:48]]}

    def all_settings() -> dict:
        optimiser, optimiser_saved = load_optimiser(household)
        return {"comfort": settings_view(*load_comfort(household)), "optimiser": {**to_dict(optimiser), "saved": optimiser_saved},
                "automation_mode": automation(), "battery_control": control.view(household)}

    return {
        "get_home_overview": lambda: advice_for(account),
        "get_costs": costs,
        "get_energy_usage": lambda period, direction, date=None: octopus_service.usage_view(household, period, date, direction),
        "get_heating": lambda: heating_summary_for(household),
        "get_heat_pump_performance": lambda: performance(household),
        "get_solar_battery": lambda: solar_battery_values(household),
        "get_plan": lambda: plan_for(household, weather_integration_for_account(account)),
        "get_night_export_check": night_export,
        "get_plan_history": lambda: {"decisions": decision_history(household), "actual_vs_predicted": actual_vs_predicted(household)},
        "get_forecast": forecast,
        "get_settings": all_settings,
        "get_daily_insights": lambda: assistant_insights.latest(household) or {"available": False, "message": "No briefing yet; one is written each morning."},
        "get_household_profile": lambda: household_profile.build(household, weather_integration_for_account(account)),
        "save_household_note": lambda note: household_profile.add_note(household, note),
        "forget_household_note": lambda number: household_profile.remove_note(household, number),
        "set_thermostats_held_open": lambda source, note: plan_adjustments.add(
            household, "thermostats_held_open", {"source": source}, note),
        "set_secondary_heat": lambda heat_source, room, note, **times: plan_adjustments.add(
            household, "secondary_heat", {"heat_source": heat_source, "room": room, **times}, note),
        "set_priority_room": lambda room, note: plan_adjustments.add(household, "priority_room", {"room": room}, note),
        "withdraw_plan_suggestion": lambda id: plan_adjustments.withdraw(household, id),
    }


def assistant_briefing_data(household_id: int) -> dict | None:
    """Everything the overnight briefing needs, from the assistant's read-only tools. None when nothing is connected."""
    from types import SimpleNamespace
    loaders = assistant_loaders(SimpleNamespace(id=household_id))
    context = {}
    for name in ("get_home_overview", "get_heating", "get_heat_pump_performance", "get_household_profile", "get_solar_battery",
                 "get_plan", "get_plan_history", "get_forecast", "get_settings", "get_night_export_check"):
        try:
            context[name.removeprefix("get_")] = loaders[name]()
        except Exception:  # noqa: BLE001 - leave out what failed
            logging.getLogger(__name__).exception("briefing data %s failed", name)
    for period in ("today", "week"):
        try:
            context[f"costs_{period}"] = loaders["get_costs"](period)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("briefing costs failed")
    connected = (context.get("heating") or {}).get("connected") or (context.get("solar_battery") or {}).get("connected") \
        or ((context.get("costs_week") or {}).get("costs") or {}).get("available")
    return context if connected else None


@app.get("/api/v1/plan/adjustments")
def plan_adjustments_view(lifna_session: str | None = Cookie(default=None)) -> dict:
    """The assistant's plan suggestions waiting for approval, and the approved adjustments in use."""
    from . import plan_adjustments
    return plan_adjustments.view(require_account(lifna_session).id)


@app.post("/api/v1/plan/adjustments/{adjustment_id}/{action}")
def plan_adjustment_action(adjustment_id: str, action: Literal["approve", "dismiss", "close"],
                           lifna_session: str | None = Cookie(default=None)) -> dict:
    """Only the household, signed in, approves a suggestion or dismisses/removes an adjustment. The assistant can't.
    Close hides an approved adjustment's card; it stays in use and is listed under "Adjustments in use"."""
    from . import plan_adjustments
    household = require_account(lifna_session).id
    try:
        if action == "approve":
            plan_adjustments.approve(household, adjustment_id)
        elif action == "close":
            plan_adjustments.close(household, adjustment_id)
        else:
            plan_adjustments.remove(household, adjustment_id)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from None
    return plan_adjustments.view(household)


@app.get("/api/v1/assistant/insights")
def assistant_insights_view(lifna_session: str | None = Cookie(default=None)) -> dict:
    from .assistant_insights import latest
    account = require_account(lifna_session)
    if not assistant_config().available:
        return {"available": False}
    found = latest(account.id)
    return {"available": bool(found), **(found or {})}


@app.get("/api/v1/assistant")
def assistant_status(lifna_session: str | None = Cookie(default=None)) -> dict:
    require_account(lifna_session)
    config = assistant_config()
    return {"available": config.available, "model": config.model if config.available else None}


ASSISTANT_WAIT_S = 20.0


def _assistant_job_reply(account_id: int, job_id: str, response: Response) -> dict:
    from . import assistant_jobs
    try:
        outcome = assistant_jobs.result(account_id, job_id)
    except assistant_jobs.Failed as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from None
    if outcome is None:
        raise HTTPException(status_code=404, detail="That answer is no longer available. Please ask again.")
    if outcome.get("status") == "running":
        response.status_code = 202
        return {"status": "running", "job": job_id}
    return outcome


@app.post("/api/v1/assistant/chat")
def assistant_chat(body: AssistantChat, response: Response, lifna_session: str | None = Cookie(default=None)) -> dict:
    """Answer a question about the household's energy.

    The answer runs in the background. If it is ready within a few seconds it comes back here;
    otherwise this returns 202 with a job id to fetch from GET /api/v1/assistant/chat/{job}.
    The assistant reads data and can only *suggest* plan changes, which wait for the household's approval.
    """
    from . import assistant_jobs
    from .assistant import AssistantUnavailable, RateLimited, answer
    account = require_account(lifna_session)
    messages = [turn.model_dump() for turn in body.messages]
    loaders, config = assistant_loaders(account), assistant_config()
    job_id = assistant_jobs.start(account.id, lambda: answer(messages, loaders, config, account.id),
                                  errors={RateLimited: 429, AssistantUnavailable: 503})
    assistant_jobs.wait(job_id, ASSISTANT_WAIT_S)
    return _assistant_job_reply(account.id, job_id, response)


@app.get("/api/v1/assistant/chat/{job_id}")
def assistant_chat_job(job_id: str, response: Response, lifna_session: str | None = Cookie(default=None)) -> dict:
    """The answer to a question asked with POST /api/v1/assistant/chat, or 202 while it is still being worked out."""
    from . import assistant_jobs
    account = require_account(lifna_session)
    assistant_jobs.wait(job_id, ASSISTANT_WAIT_S)
    return _assistant_job_reply(account.id, job_id, response)


@app.get("/api/v1/weather/location")
def weather_location(query: str, lifna_session: str | None = Cookie(default=None)) -> dict:
    """Location lookup only; the caller must ask the household to confirm a result."""
    # Signed-in only: setup runs after sign-in, and this should not be an open geocoding proxy.
    require_account(lifna_session)
    results = WeatherIntegration(None, None, settings.timezone).resolve_location(query)
    provider = results[0].get("provider") if results else "Open-Meteo"
    return {"results": results,
            "privacy": f"The entered location is sent to {provider} only to resolve a candidate."}

static_dir = Path(__file__).parents[1] / "static"
# Unhashed files (logo, icons, favicon) keep their URL across deploys, so make
# browsers revalidate them; the ETag keeps an unchanged file to a 304.
REVALIDATE = {"Cache-Control": "no-cache"}


class RevalidatedStaticFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(REVALIDATE)
        return response


# Home Assistant's ingress proxy serves the app under /api/hassio_ingress/<token>
# and names that prefix in this header. Only that exact shape is accepted, since
# the value is written into the page.
INGRESS_PATH = re.compile(r"^/api/hassio_ingress/[A-Za-z0-9_-]{1,200}$")


def index_page(request: Request) -> HTMLResponse:
    """The app page with a <base> for its path prefix (empty unless behind Home Assistant ingress)."""
    prefix = request.headers.get("x-ingress-path", "")
    prefix = prefix if INGRESS_PATH.match(prefix) else ""
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    head = f'<base href="{prefix}/" />' + (f'<script>window.__LIFNA_BASE__="{prefix}"</script>' if prefix else "")
    return HTMLResponse(html.replace("<head>", "<head>" + head, 1), headers={"Cache-Control": "no-cache"})


def client_route(client_path: str, request: Request) -> HTMLResponse:
    """SPA fallback, excluding API namespaces and missing file requests."""
    if client_path.split('/')[0] in {"api", "assets", "ui", "brand"} or '.' in client_path:
        raise HTTPException(status_code=404, detail="Not found")
    return index_page(request)

if static_dir.exists():
    app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")
    app.mount("/brand", RevalidatedStaticFiles(directory=static_dir / "brand"), name="brand")
    app.mount("/ui", RevalidatedStaticFiles(directory=static_dir / "ui"), name="ui")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest() -> FileResponse:
        return FileResponse(static_dir / "manifest.webmanifest", media_type="application/manifest+json", headers=REVALIDATE)

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon() -> FileResponse:
        return FileResponse(static_dir / "favicon.svg", media_type="image/svg+xml", headers=REVALIDATE)

    @app.get("/lifnaEnergy-favicon.ico", include_in_schema=False)
    def ico_favicon() -> FileResponse:
        return FileResponse(static_dir / "lifnaEnergy-favicon.ico", media_type="image/x-icon", headers=REVALIDATE)

    @app.get("/")
    def root(request: Request) -> HTMLResponse:
        return index_page(request)

    app.add_api_route("/{client_path:path}", client_route, methods=["GET"], include_in_schema=False)
