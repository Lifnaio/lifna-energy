from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "lifnaEnergy"
    demo_mode: bool = True
    database_url: str = "sqlite:///./data/lifna_energy.db"
    timezone: str = "Europe/London"
    allow_live_commands: bool = False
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
    extensions_dir: Path = Path("./extensions")
    deployment_mode: str = "local"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
