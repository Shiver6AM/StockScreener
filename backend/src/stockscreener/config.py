"""Application settings, read from environment variables / `.env`."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"

    database_url: str = (
        "postgresql+asyncpg://stockscreener:stockscreener@localhost:5432/stockscreener"
    )
    redis_url: str = "redis://localhost:6379/0"

    # Login sessions
    session_ttl_hours: int = Field(default=24 * 14, ge=1)
    min_password_length: int = Field(default=12, ge=8)

    # Oracle Always Free idle-reclamation guard (see docs/ARCHITECTURE.md §3)
    idle_threshold_pct: float = 20.0
    idle_warning_margin_pct: float = 10.0
    resource_sample_retention_days: int = 30

    # Optional: Discord webhook for admin/system warnings (blank = disabled)
    discord_admin_webhook_url: SecretStr | None = None

    # Market data
    tiingo_api_key: SecretStr | None = None  # optional; US prices via Tiingo when set
    price_history_years: int = Field(default=10, ge=1, le=30)
    signal_history_days: int = Field(default=400, ge=30)  # continuous signals kept (calendar)


@lru_cache
def get_settings() -> Settings:
    return Settings()
