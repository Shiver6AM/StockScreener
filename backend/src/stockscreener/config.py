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
    # Sign-in parked: every request acts as the first admin account (see .env.example).
    # Only safe while the app is reachable just by you (Tailscale).
    auth_disabled: bool = False

    # Oracle Always Free idle-reclamation guard (see docs/ARCHITECTURE.md §3)
    idle_threshold_pct: float = 20.0
    idle_warning_margin_pct: float = 10.0
    resource_sample_retention_days: int = 30

    # Optional: Discord webhook for admin/system warnings (blank = disabled)
    discord_admin_webhook_url: SecretStr | None = None

    # Autopilot review file (ADR 0021): committed to this PRIVATE GitHub repository
    # (owner/name) twice a day, for a scheduled reviewer. Fine-grained token limited to that
    # repository, "Contents: read and write". Blank = off. Never point it at a public repo.
    review_github_repo: str = ""
    review_github_token: SecretStr | None = None
    review_github_branch: str = ""  # blank = the repository's default branch
    review_user_id: int = 1  # whose Autopilot

    # Market data
    tiingo_api_key: SecretStr | None = None  # optional; prices of former index members (R7)
    # Also use Tiingo as the main source of daily US prices. Its free tier can't serve the
    # whole S&P 500 every day (50 requests an hour), so this needs a paid plan.
    tiingo_daily: bool = False
    price_history_years: int = Field(default=20, ge=1, le=30)
    # Former S&P 500 members (R7): Tiingo's free tier allows about 500 different symbols a
    # month and 50 requests an hour. Prices are looked for at most this many symbols a month
    # (and per daily run), spaced this many seconds apart.
    backfill_tiingo_monthly: int = Field(default=400, ge=0)
    backfill_tiingo_per_run: int = Field(default=40, ge=0)
    backfill_tiingo_interval: float = Field(default=75.0, ge=0)
    signal_history_days: int = Field(default=400, ge=30)  # continuous signals kept (calendar)
    # Worker processes a backtest uses to rebuild and score stocks (1 = in the worker itself)
    backtest_workers: int = Field(default=2, ge=1, le=16)
    # Where research datasets (Parquet) are written; a Docker volume in production
    research_dir: str = "/data/research"

    # SEC EDGAR (fundamentals, insider trades). The SEC requires a contact in the
    # User-Agent, e.g. "StockScreener you@example.com". Blank = SEC data disabled.
    sec_user_agent: str = ""
    sec_requests_per_second: float = Field(default=7.0, gt=0, le=10)  # SEC limit is 10
    # 4 years: telling routine insiders from opportunistic ones needs 3 years before (R3)
    insider_history_days: int = Field(default=1461, ge=30)

    # News
    news_sentiment_model: Literal["finbert", "lexicon"] = "finbert"
    news_yahoo_max_tickers: int = Field(default=80, ge=0)

    # Social (Phase 6). Reddit's Data API needs an app approved by Reddit (free for personal,
    # non-commercial use); without keys the public RSS feeds are read (no votes or account
    # details, so fewer spam checks). "off" stops Reddit entirely.
    reddit_mode: Literal["auto", "api", "rss", "off"] = "auto"
    reddit_client_id: str = ""
    reddit_client_secret: SecretStr | None = None
    reddit_user_agent: str = "linux:stockscreener:0.1 (personal research tool)"
    social_posts_per_community: int = Field(default=100, ge=10, le=100)
    social_author_lookups: int = Field(default=30, ge=0)  # account-age checks per run (API)
    # No social signals for companies smaller than this (pump-and-dump territory); 0 = off
    social_min_market_cap_usd: float = Field(default=300_000_000, ge=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
