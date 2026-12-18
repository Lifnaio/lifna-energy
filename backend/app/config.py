from functools import lru_cache
from urllib.parse import urlsplit
from pathlib import Path
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "lifnaEnergy"
    demo_mode: bool = True
    database_url: str = "sqlite:///./data/lifna_energy.db"
    timezone: str = "Europe/London"
    allow_live_commands: bool = False
    # The v2 optimiser plans in practice mode; its battery decisions go live only when this is also true.
    optimiser_v2_live_commands: bool = Field(default=False, validation_alias=AliasChoices('OPTIMISER_V2_LIVE', 'OPTIMISER_V2_LIVE_COMMANDS'))
    config_path: Path | None = None
    weather_latitude: float | None = None
    weather_longitude: float | None = None
    weather_provider: str = "open-meteo"
    weather_api_key: str | None = None
    # Read-only Octopus Energy trial. Keep these values in the ignored .env
    # file (or an ignored DDEV override), never in browser storage or source.
    octopus_account_number: str | None = None
    octopus_api_key: str | None = None
    credentials_key_path: Path = Path("./data/credentials.key")
    # Fernet key for stored provider credentials. Required on hosts whose disk
    # is wiped between deploys; when unset, a key file is created locally.
    credentials_key: str | None = None
    extensions_dir: Path = Path("./extensions")
    # Comma-separated plugin ids (or "*") to load from installed packages that
    # register a `lifna_energy.plugins` entry point. Installing a package never
    # loads it by itself; the operator lists it here first.
    enabled_plugins: str = ""
    # How many plugin jobs the background worker runs at once.
    plugin_concurrency: int = 4
    deployment_mode: str = "local"
    # Run the observation scheduler and provider sync inside the web process.
    # Set to false when a separate `python -m app.worker` process runs them.
    background_workers: bool = True
    # Send the session cookie only over HTTPS. Enable behind a TLS proxy.
    secure_cookies: bool = False
    # Allow new accounts to register. Unset means registration is open only
    # until the first account exists, so a public deployment is not open to
    # anyone who finds it. Set true to let more households sign up.
    allow_registration: bool | None = None
    # Inside the Home Assistant add-on only: sign in Home Assistant
    # administrators automatically from the user headers that the Supervisor's
    # ingress proxy adds. Never enable this anywhere else.
    home_assistant_auth: bool = False
    # Optional energy assistant (read-only). Off unless enabled and given an
    # Anthropic API key; questions and the household data its tools read are
    # sent to the Anthropic API.
    assistant_enabled: bool = False
    anthropic_api_key: str | None = None
    assistant_model: str = "claude-sonnet-5-5"  # claude-opus-5-5 also works
    assistant_effort: str = "medium"
    assistant_requests_per_hour: int = 30
    # Write each household's morning suggestions overnight with the Message Batches API (half price).
    assistant_daily_insights: bool = True
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


def normalize_database_url(url: str) -> str:
    """Select the installed psycopg 3 driver for plain PostgreSQL URLs.

    Hosts such as Laravel Cloud inject `postgresql://` or `postgres://` URLs,
    which SQLAlchemy would otherwise map to the psycopg2 driver.
    """
    scheme = urlsplit(url).scheme
    if scheme in ("postgres", "postgresql"):
        return "postgresql+psycopg" + url[len(scheme):]
    return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
