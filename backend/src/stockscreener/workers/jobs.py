"""Background jobs. Each job takes the ARQ context dict as its first argument."""

import logging
from datetime import UTC, datetime
from typing import Any

import polars as pl
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.constants import (
    BOOTSTRAP_LOCK_KEY,
    BOOTSTRAP_LOCK_SECONDS,
    IDLE_WARNING_SENT_KEY,
    WORKER_HEARTBEAT_KEY,
)
from stockscreener.db.models import NewsItem, PriceBar, Security, UniverseMember
from stockscreener.db.session import get_sessionmaker, rollback_and_reload
from stockscreener.ingestion.fundamental_signals import compute_fundamental_signals
from stockscreener.ingestion.fundamentals import (
    FundReport,
    sync_cik_map,
    update_earnings,
    update_sec,
    update_yahoo,
    update_yahoo_statements,
)
from stockscreener.ingestion.fx import ingest_fx
from stockscreener.ingestion.membership_history import backfill_prices, import_history
from stockscreener.ingestion.news import (
    ingest_news,
    ingest_security_news,
    securities_with_recent_news,
)
from stockscreener.ingestion.news_signals import compute_news_signals
from stockscreener.ingestion.prices import ingest_prices
from stockscreener.ingestion.sector_signals import rebuild_history, store_recent
from stockscreener.ingestion.signals import compute_signals
from stockscreener.ingestion.snapshots import collect_snapshots
from stockscreener.ingestion.social import ingest_social, securities_with_recent_social
from stockscreener.ingestion.social_credibility import update_credibility
from stockscreener.ingestion.social_signals import compute_social_signals
from stockscreener.ingestion.tracking import JobContext, save_usage, track_job
from stockscreener.ingestion.universes import ensure_benchmarks, sync_universe
from stockscreener.markets import Market, display_symbol
from stockscreener.notify import notify_admin
from stockscreener.providers.bankofcanada import BankOfCanadaFx
from stockscreener.providers.base import ProviderError
from stockscreener.providers.index_history import IndexHistory
from stockscreener.providers.router import default_router
from stockscreener.providers.sec import SecClient
from stockscreener.providers.tiingo import TiingoPriceProvider
from stockscreener.providers.wikipedia import WikipediaUniverse
from stockscreener.providers.yahoo import YahooPriceProvider
from stockscreener.providers.yahoo_fundamentals import YahooFundamentals
from stockscreener.resources import record_sample, utilization_summary
from stockscreener.securities import tracked_securities

log = logging.getLogger(__name__)

UNIVERSE_MIN = {"sp500": 480, "tsx60": 55, "tsxcomp": 190}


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
    """Refresh S&P 500, S&P/TSX 60 and S&P/TSX Composite membership (weekly)."""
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


async def membership_history(ctx: dict[str, Any]) -> dict[str, Any]:
    """Rebuild past S&P 500 membership (weekly, R7), then look for former members' prices."""
    async with track_job("membership_history") as job, get_sessionmaker()() as db:
        r = await import_history(db, IndexHistory(), WikipediaUniverse())
        job.details.update(
            tickers=r.tickers,
            former_members_added=r.former_members,
            runs=r.runs,
            renamed=r.renamed,
            first=r.first,
            last=r.last,
        )
    job.details["prices"] = await former_prices(ctx)
    return job.details


async def former_prices(ctx: dict[str, Any]) -> dict[str, Any]:
    """Prices of companies that left the S&P 500 (daily until done, R7): Yahoo, then Tiingo
    within its free tier."""
    st = get_settings()
    key = st.tiingo_api_key.get_secret_value() if st.tiingo_api_key else ""
    tiingo = TiingoPriceProvider(key, st.backfill_tiingo_interval) if key else None
    async with track_job("former_prices") as job, get_sessionmaker()() as db:
        r = await backfill_prices(db, YahooPriceProvider(), tiingo)
        job.details.update(
            looked_for=r.candidates,
            from_yahoo=r.from_yahoo,
            from_tiingo=r.from_tiingo,
            not_found=r.not_found[:200],
            rejected=r.rejected[:100],
            tiingo_left_this_month=r.tiingo_left,
            waiting_for_tiingo=r.remaining,
            rows_written=r.report.rows_written,
        )
        if r.not_found and tiingo is None:
            job.warn(
                f"{len(r.not_found)} former S&P 500 members have no prices on Yahoo. "
                "A free Tiingo key (TIINGO_API_KEY) can fill most of them."
            )
        for w in r.report.warnings[:50]:
            job.warn(w)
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
            history_extended=len(report.history_extended),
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
    """Everything for one security that was just added (e.g. found with the stock search and
    put on a watchlist): prices, technical signals, fundamentals (SEC for US companies that
    file with it, Yahoo otherwise), earnings, recent news and the score. Each step runs even
    if an earlier one fails."""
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
        if not report.rows_written:
            return job.details
        for step in (_new_fundamentals, _new_news, _new_score):
            try:
                await step(db, sec, job)
            except Exception as exc:  # one source failing shouldn't stop the others
                await rollback_and_reload(db, [sec])
                job.warn(f"{step.__name__.removeprefix('_new_')}: {str(exc)[:200]}")
        return job.details


async def _new_fundamentals(db: AsyncSession, sec: Security, job: JobContext) -> None:
    details = job.details
    report = FundReport()
    client = SecClient()
    if client.configured and sec.market == Market.US.value:
        await sync_cik_map(db, client, [sec])
        if sec.fundamentals_source == "sec":
            report = await update_sec(db, client, [sec])
    else:
        sec.fundamentals_source = "yahoo"
        await db.commit()
    yahoo = YahooFundamentals()
    await update_earnings(db, yahoo, sec, report)
    if sec.fundamentals_source != "sec":
        await update_yahoo_statements(db, yahoo, sec, report)
    await db.commit()
    details["fundamentals_source"] = sec.fundamentals_source
    details["facts_updated"] = len(report.facts_updated)
    for w in report.warnings[:20]:
        job.warn(w)
    details["fundamental_signals"] = await compute_fundamental_signals(db, [sec], {sec.id})


async def _new_news(db: AsyncSession, sec: Security, job: JobContext) -> None:
    details = job.details
    report = await ingest_security_news(db, sec)
    details["news_items"] = report.new_items
    details["news_signals"] = await compute_news_signals(db, {sec.id})


async def _new_score(db: AsyncSession, sec: Security, job: JobContext) -> None:
    details = job.details
    from stockscreener.scoring.service import score_universe

    details["scores"] = await score_universe(db, [sec])


async def bootstrap(ctx: dict[str, Any]) -> dict[str, Any]:
    """First-run setup: load whatever is missing (stock lists, FX, prices, fundamentals).
    Runs on every worker start; does nothing once data exists. A Redis lock stops two copies
    running at once (e.g. after quick restarts). From the CLI (no Redis in ctx) it just runs."""
    redis = ctx.get("redis")
    if redis is not None:
        got = await redis.set(BOOTSTRAP_LOCK_KEY, "1", ex=BOOTSTRAP_LOCK_SECONDS, nx=True)
        if not got:
            return {"skipped": "another bootstrap is already running"}
    try:
        return await _bootstrap(ctx)
    finally:
        if redis is not None:
            await redis.delete(BOOTSTRAP_LOCK_KEY)


async def _bootstrap(ctx: dict[str, Any]) -> dict[str, Any]:
    async with get_sessionmaker()() as db:
        members = await db.scalar(select(func.count()).select_from(UniverseMember))
        bars = await db.scalar(select(func.count()).select_from(PriceBar))
    done: dict[str, Any] = {}
    if not members:
        done["sync_universes"] = await sync_universes(ctx)
    if not bars:
        done["daily_fx"] = await daily_fx(ctx)
        done["daily_prices"] = await daily_prices(ctx)
    async with get_sessionmaker()() as db:
        checked = await db.scalar(
            select(func.count())
            .select_from(Security)
            .where(Security.fundamentals_checked_at.is_not(None))
        )
    async with get_sessionmaker()() as db:
        has_news = await db.scalar(select(func.count()).select_from(NewsItem))
    if not has_news:
        done["news_ingest"] = await news_ingest(ctx)
    if not checked:
        done["sec_daily"] = await sec_daily(ctx)
        done["yahoo_fundamentals"] = await yahoo_fundamentals(ctx)
    return done or {"skipped": "data already present"}


def _report_details(job_details: dict[str, Any], report: FundReport) -> None:
    job_details.update(
        companies=report.companies,
        facts_updated=len(report.facts_updated),
        form4_filings=report.form4_filings,
        insider_rows=report.insider_rows,
        earnings_releases=report.earnings_releases,
    )


async def sec_daily(ctx: dict[str, Any]) -> dict[str, Any]:
    """New SEC filings: financial facts, insider trades, earnings releases. Then fundamental
    signals for everything tracked (valuations move with prices every day)."""
    client = SecClient()
    changed: set[int] = set()
    async with track_job("sec_daily") as job, get_sessionmaker()() as db:
        if not client.configured:
            job.warn("SEC_USER_AGENT is not set: SEC data is disabled (add it to .env)")
        else:
            secs = await tracked_securities(db)
            weekly_due = (
                not any(s.fundamentals_source for s in secs) or datetime.now(UTC).weekday() == 6
            )
            if weekly_due:
                job.details["cik_map"] = await sync_cik_map(db, client, secs)
            report = await update_sec(db, client, secs)
            changed = report.changed_ids
            _report_details(job.details, report)
            for w in report.warnings[:100]:
                job.warn(w)
            job.details["sec_requests"] = client.requests
    async with track_job("fundamental_signals") as job, get_sessionmaker()() as db:
        secs = await tracked_securities(db)
        panels: dict[int, pl.DataFrame] = {}
        job.details["signals_written"] = await compute_fundamental_signals(
            db, secs, changed, collect=panels
        )
        job.details["value_vs_sector"] = await store_recent(
            db, panels, secs, datetime.now(UTC).date()
        )
    return job.details


async def sector_history(ctx: dict[str, Any]) -> dict[str, Any]:
    """Weekly: rebuild the full history of valuation vs sector peers (R3) for backtests."""
    async with track_job("sector_history") as job, get_sessionmaker()() as db:
        job.details.update(await rebuild_history(db))
    return job.details


async def yahoo_fundamentals(ctx: dict[str, Any]) -> dict[str, Any]:
    """Weekly: earnings dates/estimates/surprises for all tracked stocks, and financial
    statements for those without SEC data."""
    yahoo = YahooFundamentals()
    async with track_job("yahoo_fundamentals") as job, get_sessionmaker()() as db:
        secs = await tracked_securities(db)
        report = FundReport()
        await update_yahoo(db, yahoo, secs, report)
        job.details.update(
            statements_updated=len(report.facts_updated),
            yahoo_requests=yahoo.requests,
            yahoo_errors=yahoo.errors,
        )
        for w in report.warnings[:100]:
            job.warn(w)
        signals = await compute_fundamental_signals(
            db, [s for s in secs if s.id in report.changed_ids], report.changed_ids
        )
        job.details["signals_written"] = signals
    return job.details


async def analyst_snapshots(ctx: dict[str, Any]) -> dict[str, Any]:
    """Weekday evenings: snapshot analyst estimates, revisions, recommendations, price targets
    and short interest (no free history exists, so the app builds its own)."""
    yahoo = YahooFundamentals(min_interval=1.5)
    async with track_job("analyst_snapshots") as job, get_sessionmaker()() as db:
        secs = await tracked_securities(db)
        report = await collect_snapshots(db, yahoo, secs)
        job.details.update(
            securities=report.securities,
            stored=report.stored,
            with_estimates=report.with_estimates,
            with_short_interest=report.with_short_interest,
            no_data=len(report.empty),
            no_data_examples=report.empty[:50],
            yahoo_requests=yahoo.requests,
            yahoo_errors=yahoo.errors,
        )
        for w in report.warnings[:100]:
            job.warn(w)
        if report.securities and report.stored < report.securities // 2:
            job.warn(
                f"Only {report.stored} of {report.securities} securities returned analyst "
                "data; Yahoo may be blocking requests"
            )
    return job.details


async def news_ingest(ctx: dict[str, Any]) -> dict[str, Any]:
    """Fetch news feeds and per-stock Yahoo news, then refresh news signals."""
    async with track_job("news_ingest") as job, get_sessionmaker()() as db:
        report = await ingest_news(db)
        job.details.update(
            new_items=report.new_items,
            duplicates=report.duplicates,
            links=report.links,
            by_source=dict(report.fetched),
            sentiment_model=report.sentiment_model,
        )
        if report.sentiment_model != get_settings().news_sentiment_model:
            job.warn(
                f"Sentiment model '{get_settings().news_sentiment_model}' unavailable; "
                f"used '{report.sentiment_model}' instead"
            )
        for name, err in list(report.failures.items())[:50]:
            job.warn(f"{name}: {err}")
        ids = await securities_with_recent_news(db)
        job.details["signals_written"] = await compute_news_signals(db, ids)
        job.details["securities_with_news"] = len(ids)
        return job.details


async def social_ingest(ctx: dict[str, Any]) -> dict[str, Any]:
    """Fetch new Reddit posts about tracked stocks, then refresh social signals."""
    async with track_job("social_ingest") as job, get_sessionmaker()() as db:
        try:
            report = await ingest_social(db)
        except ProviderError as exc:  # e.g. REDDIT_MODE=api without keys
            job.warn(str(exc))
            return job.details
        job.details.update(
            mode=report.mode,
            posts_seen=report.seen,
            new_posts=report.new_posts,
            links=report.links,
            flagged=report.flagged,
            account_checks=report.author_lookups,
            by_community=dict(report.fetched),
            sentiment_model=report.sentiment_model,
        )
        if report.mode == "off":
            return job.details
        for name, err in list(report.failures.items())[:50]:
            job.warn(f"{name}: {err}")
        ids = await securities_with_recent_social(db)
        job.details.update(await compute_social_signals(db, ids))
        job.details["securities_with_posts"] = len(ids)
        return job.details


async def social_credibility(ctx: dict[str, Any]) -> dict[str, Any]:
    """Weekly track record of every social account and community (leaderboard, weights)."""
    async with track_job("social_credibility") as job, get_sessionmaker()() as db:
        job.details.update(await update_credibility(db))
        return job.details


async def score_universe_job(ctx: dict[str, Any]) -> dict[str, Any]:
    """Store every active model's score for all tracked stocks (screener, score changes)."""
    from stockscreener.scoring.service import score_universe

    async with track_job("score_universe") as job, get_sessionmaker()() as db:
        job.details.update(await score_universe(db, await tracked_securities(db)))
    # Paper accounts trade on the new scores; that job then queues the alerts
    if ctx.get("redis") is not None:
        await ctx["redis"].enqueue_job("paper_trading")
    return job.details


async def autopilot_review(ctx: dict[str, Any]) -> dict[str, Any]:
    """Commit the compact Autopilot review file to the owner's private GitHub repository
    (ADR 0021), when one is configured and something changed."""
    from stockscreener.autopilot.review import publish
    from stockscreener.providers.github import GitHubFiles

    settings = get_settings()
    async with track_job("autopilot_review") as job:
        if not settings.review_github_repo or settings.review_github_token is None:
            job.details["skipped"] = "REVIEW_GITHUB_REPO / REVIEW_GITHUB_TOKEN not set"
            return job.details
        files = GitHubFiles(
            settings.review_github_repo,
            settings.review_github_token.get_secret_value(),
            settings.review_github_branch or None,
        )
        async with get_sessionmaker()() as db:
            job.details["result"] = await publish(db, settings.review_user_id, files)
    return job.details


async def paper_trading(ctx: dict[str, Any]) -> dict[str, Any]:
    """Bring every paper account up to date: fills, stops, dividends, model decisions."""
    from stockscreener.paper.service import run_paper

    async with track_job("paper_trading") as job, get_sessionmaker()() as db:
        res = await run_paper(db)
        errors = res.pop("errors", {})
        job.details.update(res)
        if isinstance(errors, dict):
            for aid, err in list(errors.items())[:20]:
                job.warn(f"paper account {aid}: {err}")
    # Autopilot judges challengers on today's paper results, then alerts go out right away
    if ctx.get("redis") is not None:
        await ctx["redis"].enqueue_job("autopilot_tick")
    return job.details


async def autopilot_tick(ctx: dict[str, Any]) -> dict[str, Any]:
    """Autopilot (ADR 0016): move challengers through the gates, start the next experiment,
    queue the daily/weekly/monthly summaries."""
    from stockscreener.autopilot.service import run_autopilot

    redis = ctx.get("redis")

    async def enqueue(job: str, *args: object) -> bool:
        if redis is None:  # run from the CLI: queue through the API's connection
            from stockscreener.api.queue import enqueue as queue

            return await queue(job, *args)
        await redis.enqueue_job(job, *args)
        return True

    async with track_job("autopilot_tick") as job, get_sessionmaker()() as db:
        res = await run_autopilot(db, enqueue)
        errors = res.pop("errors", {})
        job.details.update({"users": res.get("users", 0)})
        if isinstance(errors, dict):
            for uid, err in list(errors.items())[:20]:
                job.warn(f"user {uid}: {err}")
    if redis is not None:
        await redis.enqueue_job("evaluate_alerts")
    return job.details


async def evaluate_alerts(ctx: dict[str, Any]) -> dict[str, Any]:
    """Raise new alerts from every user's rules, queue due briefings, deliver to Discord."""
    from stockscreener.alerts.service import run_alerts

    async with track_job("evaluate_alerts") as job, get_sessionmaker()() as db:
        res = await run_alerts(db)
        errors = res.pop("errors", {})
        job.details.update(res)
        if isinstance(errors, dict):
            for uid, err in list(errors.items())[:20]:
                job.warn(f"user {uid}: {err}")
        return job.details


async def backtest_job(ctx: dict[str, Any], run_id: int) -> None:
    """Run one saved backtest (queued from the Backtest Lab)."""
    from stockscreener.backtest.service import execute

    async with get_sessionmaker()() as db:
        await execute(db, run_id)


async def _next_experiment(ctx: dict[str, Any]) -> None:
    """A finished run frees the machine: let Autopilot start its next experiment now rather
    than at the next scheduled tick."""
    try:
        await ctx["redis"].enqueue_job("autopilot_tick")
    except Exception:  # the cron tick picks it up anyway
        log.warning("couldn't queue autopilot_tick", exc_info=True)


async def research_job(ctx: dict[str, Any], run_id: int) -> None:
    """Run one research run (queued from the Research page)."""
    from stockscreener.research.service import execute

    async with get_sessionmaker()() as db:
        await execute(db, run_id)
    await _next_experiment(ctx)


async def optimizer_job(ctx: dict[str, Any], run_id: int) -> None:
    """Run one optimizer run (queued from the Optimizer page)."""
    from stockscreener.optimize.service import execute

    async with get_sessionmaker()() as db:
        await execute(db, run_id)
    await _next_experiment(ctx)
