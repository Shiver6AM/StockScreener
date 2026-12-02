"""Background jobs. Each job takes the ARQ context dict as its first argument."""

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from stockscreener.config import get_settings
from stockscreener.constants import IDLE_WARNING_SENT_KEY, WORKER_HEARTBEAT_KEY
from stockscreener.db.models import PriceBar, Security, UniverseMember
from stockscreener.db.session import get_sessionmaker
from stockscreener.ingestion.fx import ingest_fx
from stockscreener.ingestion.prices import ingest_prices
from stockscreener.ingestion.signals import compute_signals
from stockscreener.ingestion.tracking import save_usage, track_job
from stockscreener.ingestion.universes import ensure_benchmarks, sync_universe
from stockscreener.markets import display_symbol
from stockscreener.notify import notify_admin
from stockscreener.providers.bankofcanada import BankOfCanadaFx
from stockscreener.providers.router import default_router
from stockscreener.providers.wikipedia import WikipediaUniverse
from stockscreener.resources import record_sample, utilization_summary
from stockscreener.securities import tracked_securities

log = logging.getLogger(__name__)

UNIVERSE_MIN = {"sp500": 480, "tsx60": 55}


async def heartbeat(ctx: dict[str, Any]) -> str:
    now = datetime.now(UTC).isoformat()
    await ctx["redis"].set(WORKER_HEARTBEAT_KEY, now, ex=600)
    return now


async def resource_monitor(ctx: dict[str, Any]) -> dict[str, Any]:
    """Record CPU/memory and warn (once a day) if the VM risks looking idle to Oracle."""
    async with get_sessionmaker()() as db:
        sample = await record_sample(db)
        summary = await utilization_summary(db)
    if summary.at_risk:
        first = await ctx["redis"].set(IDLE_WARNING_SENT_KEY, "1", ex=86_400, nx=True)
        if first:
            threshold = get_settings().idle_threshold_pct
            await notify_admin(
                "StockScreener: the server may look idle to Oracle "
                f"(7-day p95 CPU {summary.cpu_p95}%, memory {summary.mem_p95}%; "
                f"Oracle's idle threshold is about {threshold}%). "
                "Check the status page in the dashboard."
            )
    return {"cpu": sample.cpu_pct, "mem": sample.mem_pct, "at_risk": summary.at_risk}


async def sync_universes(ctx: dict[str, Any]) -> dict[str, Any]:
    """Refresh S&P 500 and S&P/TSX 60 membership (weekly)."""
    provider = WikipediaUniverse()
    async with track_job("sync_universes") as job, get_sessionmaker()() as db:
        await ensure_benchmarks(db)
        for slug, minimum in UNIVERSE_MIN.items():
            try:
                r = await sync_universe(db, provider, slug, minimum)
                job.details[slug] = {"members": r.members, "added": r.added, "removed": r.removed}
            except Exception as exc:
                await db.rollback()
                job.warn(f"{slug}: {exc}")
        return job.details


async def daily_prices(ctx: dict[str, Any]) -> dict[str, Any]:
    """Fetch new daily bars for all tracked securities, then recompute their signals."""
    router = default_router()
    async with track_job("daily_prices") as job, get_sessionmaker()() as db:
        await ensure_benchmarks(db)
        secs = await tracked_securities(db)
        report = await ingest_prices(db, router, secs)
        await save_usage(db, router.requests, router.errors)
        job.details.update(
            securities=report.securities,
            rows_written=report.rows_written,
            full_refetches=report.full_refetches,
            missing=report.missing[:100],
            notes=report.notes[:200],
        )
        for w in report.warnings:
            job.warn(w)
        if report.missing:
            job.warn(f"{len(report.missing)} securities returned no data")
    await signals_all(ctx, full_ids=sorted(report.refetched_ids))
    return job.details


async def signals_all(ctx: dict[str, Any], full_ids: list[int] | None = None) -> dict[str, Any]:
    async with track_job("compute_signals") as job, get_sessionmaker()() as db:
        secs = await tracked_securities(db)
        job.details["signals_written"] = await compute_signals(db, secs, set(full_ids or []))
        job.details["securities"] = len(secs)
        return job.details


async def daily_fx(ctx: dict[str, Any]) -> dict[str, Any]:
    async with track_job("daily_fx") as job, get_sessionmaker()() as db:
        job.details["rows"] = await ingest_fx(db, BankOfCanadaFx())
        return job.details


async def backfill_security(ctx: dict[str, Any], security_id: int) -> dict[str, Any]:
    """Fetch history and signals for one security (e.g. just added to a watchlist)."""
    router = default_router()
    async with track_job("backfill_security") as job, get_sessionmaker()() as db:
        sec = await db.scalar(select(Security).where(Security.id == security_id))
        if sec is None:
            job.warn(f"security {security_id} not found")
            return job.details
        job.details["symbol"] = display_symbol(sec.symbol, sec.market)
        report = await ingest_prices(db, router, [sec])
        await save_usage(db, router.requests, router.errors)
        job.details["rows_written"] = report.rows_written
        for w in report.warnings + [f"no data for {m}" for m in report.missing]:
            job.warn(w)
        job.details["signals_written"] = await compute_signals(db, [sec])
        return job.details


async def bootstrap(ctx: dict[str, Any]) -> dict[str, Any]:
    """First-run setup: load stock lists, FX and price history if the database is empty.
    Safe to run any time; it does nothing once data exists."""
    async with get_sessionmaker()() as db:
        members = await db.scalar(select(func.count()).select_from(UniverseMember))
        bars = await db.scalar(select(func.count()).select_from(PriceBar))
    done: dict[str, Any] = {}
    if not members:
        done["sync_universes"] = await sync_universes(ctx)
    if not bars:
        done["daily_fx"] = await daily_fx(ctx)
        done["daily_prices"] = await daily_prices(ctx)
    return done or {"skipped": "data already present"}
