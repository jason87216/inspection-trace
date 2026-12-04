"""Application settings, read from environment variables or an optional .env file."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class SettingsError(ValueError):
    """Required runtime configuration is missing or blank."""


class Settings(BaseSettings):
    """Runtime settings for the app, migrations, scenarios, and optional local LLM helper.

    Real environment variables win over .env. Other keys in .env (POSTGRES_*) are ignored.
    DATABASE_URL has no default on purpose and is checked via require_database_url().
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str | None = None
    inspection_scenario_root: Path = Path("out/scenarios")
    inspection_template_model_url: str = ""
    inspection_template_model: str = ""

    def require_database_url(self) -> str:
        """Return DATABASE_URL or fail fast when a database operation has no URL configured."""
        if not self.database_url or not self.database_url.strip():
            raise SettingsError("DATABASE_URL must be set in the environment or .env")
        return self.database_url


def get_settings() -> Settings:
    """Read current runtime settings on demand so test monkeypatching never hits a stale cache.

    Database engine reuse is handled by db.get_engine().
    """
    return Settings()
