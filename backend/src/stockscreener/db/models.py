"""ORM models. Keep in sync with Alembic migrations (`alembic check` runs in tests)."""

from datetime import date, datetime, time

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from stockscreener.db.base import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class UserSession(Base):
    """Login session. Only a SHA-256 hash of the bearer token is stored."""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="sessions")


class Security(Base):
    """A listed security. `symbol` excludes the market suffix: AAPL (US), RY (TSX).

    Use `stockscreener.markets.display_symbol` for user-facing text (e.g. RY.TO).
    """

    __tablename__ = "securities"
    __table_args__ = (UniqueConstraint("symbol", "market", name="uq_securities_symbol_market"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    market: Mapped[str] = mapped_column(String(8))  # stockscreener.markets.Market: US, TSX
    currency: Mapped[str] = mapped_column(String(3))  # ISO 4217, e.g. USD, CAD
    country: Mapped[str] = mapped_column(String(2))  # ISO 3166-1 alpha-2, e.g. US, CA
    name: Mapped[str] = mapped_column(String(255))
    sector: Mapped[str | None] = mapped_column(String(100))
    industry: Mapped[str | None] = mapped_column(String(150))
    cik: Mapped[str | None] = mapped_column(String(10))  # SEC CIK, if it files with the SEC
    # Where fundamentals come from: "sec" (EDGAR filings), "yahoo" (fallback), or None
    fundamentals_source: Mapped[str | None] = mapped_column(String(16))
    fundamentals_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    listed_on: Mapped[date | None] = mapped_column(Date)
    delisted_on: Mapped[date | None] = mapped_column(Date)
    # Earliest date daily prices were requested from. When PRICE_HISTORY_YEARS reaches further
    # back, the history is downloaded again once.
    history_from: Mapped[date | None] = mapped_column(Date)
    # Former index members (R7): when their prices were last looked for, and where
    # ("yahoo" or "yahoo,tiingo"). Not used for securities the daily jobs track.
    backfill_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    backfill_tried: Mapped[str | None] = mapped_column(String(32))
    # R3: how far back Form 4 filings were requested (INSIDER_HISTORY_DAYS)
    insider_history_from: Mapped[date | None] = mapped_column(Date)


class UniverseList(Base):
    """A named list of securities, e.g. S&P 500 or S&P/TSX 60."""

    __tablename__ = "universe_lists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(150))
    description: Mapped[str | None] = mapped_column(Text)


class UniverseMember(Base):
    """Point-in-time list membership: member from `valid_from` until `valid_to` (exclusive)."""

    __tablename__ = "universe_members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    list_id: Mapped[int] = mapped_column(
        ForeignKey("universe_lists.id", ondelete="CASCADE"), index=True
    )
    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), index=True
    )
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    # "sync": the weekly list sync; "history": rebuilt from past membership (R7, closed runs
    # only; replaced on each import)
    source: Mapped[str] = mapped_column(String(16), default="sync", server_default="sync")


class ResourceSample(Base):
    """Host CPU/memory utilization samples (TimescaleDB hypertable)."""

    __tablename__ = "resource_samples"

    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    cpu_pct: Mapped[float] = mapped_column(Float)
    mem_pct: Mapped[float] = mapped_column(Float)


class PriceBar(Base):
    """Daily bar (TimescaleDB hypertable). Prices are split-adjusted, not dividend-adjusted;
    dividend-adjusted closes are computed on read (stockscreener.prices)."""

    __tablename__ = "price_bars"

    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[int] = mapped_column(BigInteger)
    dividend: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    split_ratio: Mapped[float] = mapped_column(Float, default=1.0, server_default="1")
    source: Mapped[str] = mapped_column(String(32))
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FxRate(Base):
    """Daily exchange rate, e.g. pair USDCAD = CAD per 1 USD (Bank of Canada)."""

    __tablename__ = "fx_rates"

    pair: Mapped[str] = mapped_column(String(6), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    rate: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32))
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Signal(Base):
    """A computed signal for a security on a trading day (TimescaleDB hypertable).

    `score` is normalized to -1 (bearish) .. +1 (bullish). `available_at` is when the
    signal could first have been known (the session close); scoring must filter on it.
    """

    __tablename__ = "signals"
    __table_args__ = (Index("ix_signals_security_id_date", "security_id", "date"),)

    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    signal_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    value: Mapped[float | None] = mapped_column(Float)
    score: Mapped[float] = mapped_column(Float)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    details: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Watchlist(Base):
    __tablename__ = "watchlists"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_watchlists_user_id_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    items: Mapped[list["WatchlistItem"]] = relationship(
        back_populates="watchlist", cascade="all, delete-orphan"
    )


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"
    __table_args__ = (
        UniqueConstraint(
            "watchlist_id", "security_id", name="uq_watchlist_items_watchlist_id_security_id"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    watchlist_id: Mapped[int] = mapped_column(
        ForeignKey("watchlists.id", ondelete="CASCADE"), index=True
    )
    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), index=True
    )
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    note: Mapped[str | None] = mapped_column(String(500))

    watchlist: Mapped[Watchlist] = relationship(back_populates="items")
    security: Mapped[Security] = relationship()


class JobRun(Base):
    """One execution of a background job, for the status page."""

    __tablename__ = "job_runs"
    __table_args__ = (Index("ix_job_runs_job_name_started_at", "job_name", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_name: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))  # running | ok | partial | failed
    details: Mapped[dict[str, object] | None] = mapped_column(JSONB)


class ProviderUsage(Base):
    """Requests per data provider per day, to stay within free-tier quotas."""

    __tablename__ = "provider_usage"

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    requests: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    errors: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class FundamentalFact(Base):
    """One reported value for a metric and period, as it was first published.

    Restatements are kept as additional rows with a later `available_at`, so a reader can
    see exactly what was known at any moment (point-in-time).
    period_type: "Q" (3-month), "FY" (annual), "I" (instant/balance sheet).
    """

    __tablename__ = "fundamental_facts"
    __table_args__ = (
        Index("ix_fundamental_facts_security_id_available_at", "security_id", "available_at"),
    )

    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    metric: Mapped[str] = mapped_column(String(40), primary_key=True)
    period_type: Mapped[str] = mapped_column(String(2), primary_key=True)
    period_end: Mapped[date] = mapped_column(Date, primary_key=True)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    period_start: Mapped[date | None] = mapped_column(Date)
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(16))
    form: Mapped[str | None] = mapped_column(String(16))
    accession: Mapped[str | None] = mapped_column(String(25))
    source: Mapped[str] = mapped_column(String(16))
    date_estimated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class EarningsEvent(Base):
    """Earnings announcements: reported (with EPS actual/estimate) and upcoming."""

    __tablename__ = "earnings_events"

    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    event_date: Mapped[date] = mapped_column(Date, primary_key=True)
    status: Mapped[str] = mapped_column(String(10))  # reported | upcoming
    period_end: Mapped[date | None] = mapped_column(Date)
    announced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    eps_estimate: Mapped[float | None] = mapped_column(Float)
    eps_actual: Mapped[float | None] = mapped_column(Float)
    surprise_pct: Mapped[float | None] = mapped_column(Float)
    revenue_estimate: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AnalystSnapshot(Base):
    """What Yahoo showed for a stock on one day: recommendation counts, price targets and short
    interest. Yahoo has no history for these, so the app keeps its own (one row per day;
    `fetched_at` is when it became known)."""

    __tablename__ = "analyst_snapshots"

    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    snapshot_date: Mapped[date] = mapped_column(Date, primary_key=True)  # market-local date
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    strong_buy: Mapped[int | None] = mapped_column(Integer)
    buy: Mapped[int | None] = mapped_column(Integer)
    hold: Mapped[int | None] = mapped_column(Integer)
    sell: Mapped[int | None] = mapped_column(Integer)
    strong_sell: Mapped[int | None] = mapped_column(Integer)
    recommendation_mean: Mapped[float | None] = mapped_column(Float)
    analysts: Mapped[int | None] = mapped_column(Integer)
    target_mean: Mapped[float | None] = mapped_column(Float)
    target_median: Mapped[float | None] = mapped_column(Float)
    target_high: Mapped[float | None] = mapped_column(Float)
    target_low: Mapped[float | None] = mapped_column(Float)
    quote_currency: Mapped[str | None] = mapped_column(String(3))
    shares_short: Mapped[float | None] = mapped_column(Float)
    shares_short_prior: Mapped[float | None] = mapped_column(Float)
    short_date: Mapped[date | None] = mapped_column(Date)
    short_ratio: Mapped[float | None] = mapped_column(Float)
    short_pct_float: Mapped[float | None] = mapped_column(Float)
    short_pct_outstanding: Mapped[float | None] = mapped_column(Float)
    float_shares: Mapped[float | None] = mapped_column(Float)
    most_recent_quarter: Mapped[date | None] = mapped_column(Date)
    next_fiscal_year_end: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(16))


class EstimateSnapshot(Base):
    """Daily snapshot of the consensus estimates for one forecast period ("0q" current
    quarter, "+1q", "0y" current fiscal year, "+1y"), with the revision trend Yahoo shows."""

    __tablename__ = "estimate_snapshots"

    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    snapshot_date: Mapped[date] = mapped_column(Date, primary_key=True)
    period: Mapped[str] = mapped_column(String(4), primary_key=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    eps_avg: Mapped[float | None] = mapped_column(Float)
    eps_low: Mapped[float | None] = mapped_column(Float)
    eps_high: Mapped[float | None] = mapped_column(Float)
    eps_year_ago: Mapped[float | None] = mapped_column(Float)
    eps_analysts: Mapped[int | None] = mapped_column(Integer)
    eps_growth: Mapped[float | None] = mapped_column(Float)
    revenue_avg: Mapped[float | None] = mapped_column(Float)
    revenue_low: Mapped[float | None] = mapped_column(Float)
    revenue_high: Mapped[float | None] = mapped_column(Float)
    revenue_analysts: Mapped[int | None] = mapped_column(Integer)
    revenue_growth: Mapped[float | None] = mapped_column(Float)
    eps_current: Mapped[float | None] = mapped_column(Float)
    eps_7d_ago: Mapped[float | None] = mapped_column(Float)
    eps_30d_ago: Mapped[float | None] = mapped_column(Float)
    eps_60d_ago: Mapped[float | None] = mapped_column(Float)
    eps_90d_ago: Mapped[float | None] = mapped_column(Float)
    up_7d: Mapped[int | None] = mapped_column(Integer)
    up_30d: Mapped[int | None] = mapped_column(Integer)
    down_7d: Mapped[int | None] = mapped_column(Integer)
    down_30d: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str | None] = mapped_column(String(3))


class InsiderTransaction(Base):
    """A non-derivative transaction from an SEC Form 4 filing."""

    __tablename__ = "insider_transactions"
    __table_args__ = (
        Index(
            "ix_insider_transactions_security_id_transaction_date",
            "security_id",
            "transaction_date",
        ),
    )

    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    accession: Mapped[str] = mapped_column(String(25), primary_key=True)
    line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    insider_name: Mapped[str] = mapped_column(String(200))
    insider_cik: Mapped[str | None] = mapped_column(String(10))
    role: Mapped[str] = mapped_column(String(200))
    is_director: Mapped[bool] = mapped_column(Boolean, default=False)
    is_officer: Mapped[bool] = mapped_column(Boolean, default=False)
    is_ten_pct_owner: Mapped[bool] = mapped_column(Boolean, default=False)
    transaction_date: Mapped[date] = mapped_column(Date)
    code: Mapped[str] = mapped_column(String(2))  # P buy, S sale, A award, M exercise, F tax...
    acquired: Mapped[bool] = mapped_column(Boolean)  # True = acquired (A), False = disposed (D)
    shares: Mapped[float] = mapped_column(Float)
    price: Mapped[float | None] = mapped_column(Float)
    shares_after: Mapped[float | None] = mapped_column(Float)
    direct: Mapped[bool] = mapped_column(Boolean, default=True)
    planned_10b5_1: Mapped[bool] = mapped_column(Boolean, default=False)


class SecFiling(Base):
    """Filings seen for a company (so each one is processed once)."""

    __tablename__ = "sec_filings"
    __table_args__ = (Index("ix_sec_filings_security_id_form", "security_id", "form"),)

    accession: Mapped[str] = mapped_column(String(25), primary_key=True)
    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    form: Mapped[str] = mapped_column(String(16))
    filing_date: Mapped[date] = mapped_column(Date)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    report_date: Mapped[date | None] = mapped_column(Date)
    items: Mapped[str | None] = mapped_column(String(100))
    primary_document: Mapped[str | None] = mapped_column(String(200))
    processed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class NewsSource(Base):
    """A news feed or outlet. Shared by all users; admins edit it in the Sources page."""

    __tablename__ = "news_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))  # rss | yahoo_ticker
    name: Mapped[str] = mapped_column(String(120), unique=True)
    url: Mapped[str | None] = mapped_column(String(500))
    category: Mapped[str] = mapped_column(String(20), default="news")  # news|press|analysis|blog
    region: Mapped[str] = mapped_column(String(8), default="US")  # US | CA | GLOBAL
    weight: Mapped[float] = mapped_column(Float, default=1.0, server_default="1")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String(300))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    items_total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NewsAuthor(Base):
    __tablename__ = "news_authors"
    __table_args__ = (UniqueConstraint("source_id", "name", name="uq_news_authors_source_id_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("news_sources.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    weight: Mapped[float] = mapped_column(Float, default=1.0, server_default="1")
    muted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class NewsItem(Base):
    """An article/headline. `available_at` = when it was published (or first seen, if the
    feed gave no time); `dup_of` points at the first item of a near-duplicate group."""

    __tablename__ = "news_items"
    __table_args__ = (Index("ix_news_items_available_at", "available_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("news_sources.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[int | None] = mapped_column(
        ForeignKey("news_authors.id", ondelete="SET NULL")
    )
    url: Mapped[str] = mapped_column(String(1000), unique=True)
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    simhash: Mapped[int] = mapped_column(BigInteger)
    dup_of: Mapped[int | None] = mapped_column(ForeignKey("news_items.id", ondelete="SET NULL"))
    sentiment: Mapped[float | None] = mapped_column(Float)  # -1..1
    sentiment_confidence: Mapped[float | None] = mapped_column(Float)
    sentiment_model: Mapped[str | None] = mapped_column(String(20))
    event_types: Mapped[list[str] | None] = mapped_column(JSONB)


class NewsItemLink(Base):
    """Which securities an item is about, and how strongly."""

    __tablename__ = "news_item_links"
    __table_args__ = (Index("ix_news_item_links_security_id", "security_id"),)

    item_id: Mapped[int] = mapped_column(
        ForeignKey("news_items.id", ondelete="CASCADE"), primary_key=True
    )
    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    relevance: Mapped[float] = mapped_column(Float)  # 0..1
    method: Mapped[str] = mapped_column(String(16))  # provider|cashtag|exchange|name


class SocialSource(Base):
    """A community on a social platform (e.g. r/stocks). Shared; admins edit it."""

    __tablename__ = "social_sources"
    __table_args__ = (
        UniqueConstraint("platform", "community", name="uq_social_sources_platform_community"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    platform: Mapped[str] = mapped_column(String(20))  # reddit
    community: Mapped[str] = mapped_column(String(100))  # subreddit name, without r/
    region: Mapped[str] = mapped_column(String(8), default="US")  # US | CA | GLOBAL
    weight: Mapped[float] = mapped_column(Float, default=1.0, server_default="1")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    credibility: Mapped[float | None] = mapped_column(Float)  # latest weekly score (0..1)
    credibility_weight: Mapped[float | None] = mapped_column(Float)
    calls: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String(300))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    items_total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SocialAuthor(Base):
    """A social account. `credibility*` = latest weekly track record; `weight_override`
    (admin) replaces the credibility weight; `muted` drops the account's posts."""

    __tablename__ = "social_authors"
    __table_args__ = (
        UniqueConstraint("platform", "handle", name="uq_social_authors_platform_handle"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    platform: Mapped[str] = mapped_column(String(20))
    handle: Mapped[str] = mapped_column(String(100))
    account_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    karma: Mapped[int | None] = mapped_column(Integer)
    info_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    posts_total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    flagged_total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    credibility: Mapped[float | None] = mapped_column(Float)
    credibility_weight: Mapped[float | None] = mapped_column(Float)
    calls: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    weight_override: Mapped[float | None] = mapped_column(Float)
    muted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class SocialPost(Base):
    """A post. `available_at` = when it was posted (never after we first saw it)."""

    __tablename__ = "social_posts"
    __table_args__ = (
        UniqueConstraint("platform", "external_id", name="uq_social_posts_platform_external_id"),
        Index("ix_social_posts_available_at", "available_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    platform: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[int] = mapped_column(
        ForeignKey("social_sources.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[int | None] = mapped_column(
        ForeignKey("social_authors.id", ondelete="SET NULL"), index=True
    )
    url: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    votes: Mapped[int | None] = mapped_column(Integer)
    comments: Mapped[int | None] = mapped_column(Integer)
    simhash: Mapped[int] = mapped_column(BigInteger)
    sentiment: Mapped[float | None] = mapped_column(Float)
    sentiment_confidence: Mapped[float | None] = mapped_column(Float)
    sentiment_model: Mapped[str | None] = mapped_column(String(20))
    spam_score: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    spam_flags: Mapped[list[str] | None] = mapped_column(JSONB)


class SocialPostLink(Base):
    __tablename__ = "social_post_links"
    __table_args__ = (Index("ix_social_post_links_security_id", "security_id"),)

    post_id: Mapped[int] = mapped_column(
        ForeignKey("social_posts.id", ondelete="CASCADE"), primary_key=True
    )
    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    relevance: Mapped[float] = mapped_column(Float)
    method: Mapped[str] = mapped_column(String(16))  # cashtag|ticker|exchange|name


class SocialCredibility(Base):
    """Weekly credibility snapshots (kept, so signals for a past day use the weights known
    then: no look-ahead)."""

    __tablename__ = "social_credibility"
    __table_args__ = (
        Index("ix_social_credibility_kind_entity_id", "kind", "entity_id", "computed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # author | source
    entity_id: Mapped[int] = mapped_column(Integer)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    calls: Mapped[int] = mapped_column(Integer)
    right: Mapped[int] = mapped_column(Integer)
    hit_rate: Mapped[float] = mapped_column(Float)
    score: Mapped[float] = mapped_column(Float)
    avg_excess: Mapped[float] = mapped_column(Float)
    weight: Mapped[float] = mapped_column(Float)


class ModelProfile(Base):
    """A user's named scoring model. Its settings live in versions (never overwritten)."""

    __tablename__ = "model_profiles"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_model_profiles_user_id_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    horizon: Mapped[str] = mapped_column(String(16))  # swing | long_term | custom
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ModelVersion(Base):
    """One saved version of a profile's ModelConfig. Rows are only ever added."""

    __tablename__ = "model_versions"
    __table_args__ = (
        UniqueConstraint("profile_id", "version", name="uq_model_versions_profile_id_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        ForeignKey("model_profiles.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    config: Mapped[dict[str, object]] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Score(Base):
    """A stored composite score for (model version, security, session) (hypertable)."""

    __tablename__ = "scores"
    __table_args__ = (Index("ix_scores_model_version_id_date", "model_version_id", "date"),)

    model_version_id: Mapped[int] = mapped_column(
        ForeignKey("model_versions.id", ondelete="CASCADE"), primary_key=True
    )
    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    composite: Mapped[float] = mapped_column(Float)
    rating: Mapped[str] = mapped_column(String(12))
    confidence: Mapped[int] = mapped_column(Integer)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    summary: Mapped[dict[str, object] | None] = mapped_column(JSONB)  # categories, top drivers
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class BacktestRun(Base):
    """A saved backtest (portfolio, event study or time machine). The model config and all
    settings are copied in, so a run can always be explained even after the model changes."""

    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_profiles.id", ondelete="SET NULL")
    )
    model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL")
    )
    mode: Mapped[str] = mapped_column(String(16))  # portfolio | event_study | time_machine
    name: Mapped[str] = mapped_column(String(120))
    spec: Mapped[dict[str, object]] = mapped_column(JSONB)  # BacktestSpec
    model_config_snapshot: Mapped[dict[str, object]] = mapped_column(JSONB)  # ModelConfig
    status: Mapped[str] = mapped_column(String(12), server_default="queued")
    progress: Mapped[float] = mapped_column(Float, server_default="0")
    stage: Mapped[str | None] = mapped_column(String(200))
    error: Mapped[str | None] = mapped_column(Text)
    results: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResearchRun(Base):
    """A research run (R2/R4/R8): dataset of every signal's reading and the returns that
    followed, then the signal scorecard and the walk-forward model comparison. The dataset
    file stays on disk (`dataset_path`); the report, summary and suggestion are stored here."""

    __tablename__ = "research_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_profiles.id", ondelete="SET NULL")
    )
    model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(120))
    spec: Mapped[dict[str, object]] = mapped_column(JSONB)  # ResearchSpec
    model_config_snapshot: Mapped[dict[str, object]] = mapped_column(JSONB)  # ModelConfig
    status: Mapped[str] = mapped_column(String(12), server_default="queued")
    progress: Mapped[float] = mapped_column(Float, server_default="0")
    stage: Mapped[str | None] = mapped_column(String(200))
    error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    report: Mapped[str | None] = mapped_column(Text)
    suggested_config: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    dataset_path: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OptimizerRun(Base):
    """An optimizer run (R5): weightings and trading rules searched on the design years,
    checked for overfitting. Stores the report, summary, suggested model and rules."""

    __tablename__ = "optimizer_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_profiles.id", ondelete="SET NULL")
    )
    model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(120))
    spec: Mapped[dict[str, object]] = mapped_column(JSONB)  # OptimizerSpec
    model_config_snapshot: Mapped[dict[str, object]] = mapped_column(JSONB)  # ModelConfig
    status: Mapped[str] = mapped_column(String(12), server_default="queued")
    progress: Mapped[float] = mapped_column(Float, server_default="0")
    stage: Mapped[str | None] = mapped_column(String(200))
    error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    report: Mapped[str | None] = mapped_column(Text)
    suggested_config: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    strategy: Mapped[dict[str, object] | None] = mapped_column(JSONB)  # StrategyConfig
    trials: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AlertSettings(Base):
    """A user's alert delivery settings (Phase 7). The webhook URL is a secret: the API only
    ever shows a masked form of it."""

    __tablename__ = "alert_settings"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    discord_webhook_url: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str] = mapped_column(String(64), server_default="America/Toronto")
    quiet_start: Mapped[time | None] = mapped_column(Time)
    quiet_end: Mapped[time | None] = mapped_column(Time)
    max_per_hour: Mapped[int] = mapped_column(Integer, server_default="6")
    briefing_enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    briefing_hour: Mapped[int] = mapped_column(Integer, server_default="8")  # local time
    briefing_weekdays_only: Mapped[bool] = mapped_column(Boolean, server_default="true")
    # Sections to include (keys of alerts.briefing.SECTIONS); None = all of them
    briefing_sections: Mapped[list[str] | None] = mapped_column(JSONB)
    # Model used by the briefing (None = the user's default model)
    briefing_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_profiles.id", ondelete="SET NULL")
    )
    last_error: Mapped[str | None] = mapped_column(String(300))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AlertRule(Base):
    """One alert rule. `params` follows the kind's model in `alerts/rules.py`; the rule
    watches one watchlist, or all of the user's watchlists when `watchlist_id` is empty."""

    __tablename__ = "alert_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    params: Mapped[dict[str, object]] = mapped_column(JSONB)
    watchlist_id: Mapped[int | None] = mapped_column(
        ForeignKey("watchlists.id", ondelete="CASCADE")
    )
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AlertEvent(Base):
    """An alert raised for a user (also the daily briefing). `key` names the fact it is about;
    it is unique per user, so a fact alerts once. Status: pending -> sent | expired | failed."""

    __tablename__ = "alert_events"
    __table_args__ = (
        UniqueConstraint("user_id", "key", name="uq_alert_events_user_id_key"),
        Index("ix_alert_events_user_id_status", "user_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("alert_rules.id", ondelete="SET NULL"))
    security_id: Mapped[int | None] = mapped_column(ForeignKey("securities.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))
    key: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(500))
    body: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(1000))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # fact known at
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status: Mapped[str] = mapped_column(String(10), server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(300))


class PaperAccount(Base):
    """A simulated trading account (Phase 7). `mode` manual = the user places orders;
    auto = a model trades it forward with `strategy` (a Backtest Lab `StrategyConfig`).
    Never connected to a broker (rule 8)."""

    __tablename__ = "paper_accounts"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_paper_accounts_user_id_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    base_currency: Mapped[str] = mapped_column(String(3))
    starting_cash: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    mode: Mapped[str] = mapped_column(String(8), server_default="manual")
    profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_profiles.id", ondelete="SET NULL")
    )
    strategy: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    universe: Mapped[str | None] = mapped_column(String(16))  # sp500 | tsx60 | tsxcomp | watchlist
    watchlist_id: Mapped[int | None] = mapped_column(
        ForeignKey("watchlists.id", ondelete="SET NULL")
    )
    commission: Mapped[float] = mapped_column(Float, server_default="0")
    slippage_bps: Mapped[float] = mapped_column(Float, server_default="10")
    fx_fee_pct: Mapped[float] = mapped_column(Float, server_default="0")
    fractional: Mapped[bool] = mapped_column(Boolean, server_default="false")
    paused: Mapped[bool] = mapped_column(Boolean, server_default="false")
    sessions_done: Mapped[int] = mapped_column(Integer, server_default="0")
    last_exit: Mapped[dict[str, int] | None] = mapped_column(JSONB)  # security id -> session
    started_on: Mapped[date] = mapped_column(Date)
    processed_through: Mapped[date | None] = mapped_column(Date)
    last_error: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaperPosition(Base):
    __tablename__ = "paper_positions"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("paper_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    security_id: Mapped[int] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), primary_key=True
    )
    shares: Mapped[float] = mapped_column(Float)
    cost_base: Mapped[float] = mapped_column(Float)  # base currency, fees included
    entry_price: Mapped[float] = mapped_column(Float)  # stock currency
    opened_on: Mapped[date] = mapped_column(Date)
    peak: Mapped[float] = mapped_column(Float)
    held_sessions: Mapped[int] = mapped_column(Integer, server_default="0")
    last_close: Mapped[float | None] = mapped_column(Float)


class PaperOrder(Base):
    """An order or account event. side: buy | sell | dividend. status: pending -> filled |
    rejected | cancelled. source: manual | auto (auto = model decisions, stops, dividends)."""

    __tablename__ = "paper_orders"
    __table_args__ = (Index("ix_paper_orders_account_id_status", "account_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("paper_accounts.id", ondelete="CASCADE"))
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="CASCADE"))
    side: Mapped[str] = mapped_column(String(8))
    quantity: Mapped[float | None] = mapped_column(Float)  # None = one slot / everything
    status: Mapped[str] = mapped_column(String(10), server_default="pending")
    source: Mapped[str] = mapped_column(String(8), server_default="manual")
    reason: Mapped[str | None] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    filled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fill_price: Mapped[float | None] = mapped_column(Float)
    fill_shares: Mapped[float | None] = mapped_column(Float)
    cash_change: Mapped[float | None] = mapped_column(Float)
    commission: Mapped[float | None] = mapped_column(Float)
    fx_rate: Mapped[float | None] = mapped_column(Float)
    realized: Mapped[float | None] = mapped_column(Float)
    message: Mapped[str | None] = mapped_column(String(300))


class PaperEquity(Base):
    """End-of-session value of a paper account, in its base currency."""

    __tablename__ = "paper_equity"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("paper_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    equity: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    invested: Mapped[float] = mapped_column(Float)


class JournalEntry(Base):
    """Trade journal: the user's notes, plus automatic entries for model trades (why the
    model bought or sold)."""

    __tablename__ = "journal_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("paper_accounts.id", ondelete="CASCADE")
    )
    security_id: Mapped[int | None] = mapped_column(
        ForeignKey("securities.id", ondelete="SET NULL")
    )
    order_id: Mapped[int | None] = mapped_column(ForeignKey("paper_orders.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(8), server_default="note")  # note | trade | auto
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AutopilotSettings(Base):
    """One row per user (ADR 0016): the on/off switch, what the champion trades, and the
    champion's model profile and paper account."""

    __tablename__ = "autopilot_settings"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    universe: Mapped[str] = mapped_column(String(16), server_default="sp500")
    base_currency: Mapped[str] = mapped_column(String(3), server_default="CAD")
    starting_cash: Mapped[float] = mapped_column(Float, server_default="50000")
    commission: Mapped[float] = mapped_column(Float, server_default="0")
    slippage_bps: Mapped[float] = mapped_column(Float, server_default="10")
    fx_fee_pct: Mapped[float] = mapped_column(Float, server_default="1.5")
    max_paper: Mapped[int] = mapped_column(Integer, server_default="3")
    start_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_profiles.id", ondelete="SET NULL")
    )
    champion_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_profiles.id", ondelete="SET NULL")
    )
    champion_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("paper_accounts.id", ondelete="SET NULL")
    )
    champion_candidate_id: Mapped[int | None] = mapped_column(Integer)  # the last promoted
    enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_tick_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(300))


class AutopilotCandidate(Base):
    """A challenger: where it came from, the runs that made it, its settings, every gate's
    result, and the profile and paper account it trades in. Status: researching ->
    optimizing -> validated -> paper -> promoted, or rejected | retired."""

    __tablename__ = "autopilot_candidates"
    __table_args__ = (Index("ix_autopilot_candidates_user_id_status", "user_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(16))  # tweak | fresh | research | classic
    label: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(12))
    research_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_runs.id", ondelete="SET NULL")
    )
    optimizer_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("optimizer_runs.id", ondelete="SET NULL")
    )
    config: Mapped[dict[str, object] | None] = mapped_column(JSONB)  # ModelConfig
    strategy: Mapped[dict[str, object] | None] = mapped_column(JSONB)  # StrategyConfig
    gates: Mapped[list[dict[str, object]] | None] = mapped_column(JSONB)
    validation: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    score: Mapped[float | None] = mapped_column(Float)  # validation excess vs the index
    paper: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_profiles.id", ondelete="SET NULL")
    )
    paper_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("paper_accounts.id", ondelete="SET NULL")
    )
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AutopilotLog(Base):
    """Every Autopilot decision, in plain words."""

    __tablename__ = "autopilot_log"
    __table_args__ = (Index("ix_autopilot_log_user_id_at", "user_id", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str] = mapped_column(String(16))  # start | launch | reject | paper | promote ...
    candidate_id: Mapped[int | None] = mapped_column(
        ForeignKey("autopilot_candidates.id", ondelete="SET NULL")
    )
    message: Mapped[str] = mapped_column(Text)
