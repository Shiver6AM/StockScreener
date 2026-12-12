"""ARQ worker configuration. Run with: arq stockscreener.workers.settings.WorkerSettings

Cron times are in Toronto time (same as New York), after the 16:00 close.
"""

import logging
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from arq import cron, func
from arq.connections import RedisSettings

from stockscreener.config import get_settings
from stockscreener.workers.jobs import (
    analyst_snapshots,
    autopilot_review,
    autopilot_tick,
    backfill_security,
    backtest_job,
    bootstrap,
    daily_fx,
    daily_prices,
    evaluate_alerts,
    former_prices,
    heartbeat,
    membership_history,
    news_ingest,
    optimizer_job,
    paper_trading,
    research_job,
    resource_monitor,
    score_universe_job,
    sec_daily,
    sector_history,
    signals_all,
    social_credibility,
    social_ingest,
    sync_universes,
    yahoo_fundamentals,
)

logging.basicConfig(level=get_settings().log_level)

WEEKDAYS = {0, 1, 2, 3, 4}


async def on_startup(ctx: dict[str, Any]) -> None:
    # No fixed job id: ARQ remembers finished job ids for an hour, which silently dropped the
    # bootstrap after quick successive restarts. Duplicates are prevented by a lock instead.
    await ctx["redis"].enqueue_job("bootstrap")
    # Backtests cut off by a restart (e.g. an automatic deploy) start again from scratch
    from stockscreener.backtest.service import requeue_interrupted

    for run_id in await requeue_interrupted():
        await ctx["redis"].enqueue_job("backtest_job", run_id)
    from stockscreener.research.service import requeue_interrupted as requeue_research

    for run_id in await requeue_research():
        await ctx["redis"].enqueue_job("research_job", run_id)
    from stockscreener.optimize.service import requeue_interrupted as requeue_optimizer

    for run_id in await requeue_optimizer():
        await ctx["redis"].enqueue_job("optimizer_job", run_id)


class WorkerSettings:
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    timezone = ZoneInfo("America/Toronto")
    functions: ClassVar[list[Any]] = [
        heartbeat,
        resource_monitor,
        sync_universes,
        func(membership_history, timeout=4 * 3600),
        func(former_prices, timeout=3 * 3600),
        func(sector_history, timeout=4 * 3600),
        daily_prices,
        signals_all,
        daily_fx,
        backfill_security,
        bootstrap,
        news_ingest,
        social_ingest,
        social_credibility,
        sec_daily,
        yahoo_fundamentals,
        analyst_snapshots,
        score_universe_job,
        evaluate_alerts,
        paper_trading,
        autopilot_tick,
        autopilot_review,
        func(backtest_job, timeout=6 * 3600),
        func(research_job, timeout=12 * 3600),
        func(optimizer_job, timeout=24 * 3600),
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(heartbeat, second=0, run_at_startup=True),  # every minute
        cron(resource_monitor, minute=set(range(0, 60, 5)), second=30, run_at_startup=True),
        cron(sync_universes, weekday=6, hour=6, minute=10, timeout=1800),  # Sundays
        # Past S&P 500 members (R7): Sundays after the sync; their prices nightly until done
        cron(membership_history, weekday=6, hour=6, minute=50, timeout=4 * 3600),
        cron(former_prices, hour=2, minute=25, timeout=3 * 3600),
        cron(sector_history, weekday=6, hour=11, minute=5, timeout=4 * 3600),  # Sundays
        cron(daily_fx, weekday=WEEKDAYS, hour=17, minute=15, timeout=600),
        cron(daily_prices, weekday=WEEKDAYS, hour=18, minute=15, timeout=4 * 3600),
        # SEC runs every day: filings and Form 4s also arrive on weekends' Monday backlog,
        # and Sundays refresh the ticker->CIK mapping.
        cron(sec_daily, hour=19, minute=30, timeout=6 * 3600),
        # News every 30 minutes, 06:05-22:35 Toronto time
        cron(news_ingest, hour=set(range(6, 23)), minute={5, 35}, timeout=1800),
        # Reddit hourly, around the clock (posts arrive at night too); credibility on Sundays
        cron(social_ingest, minute=50, timeout=1800),
        cron(social_credibility, weekday=6, hour=12, minute=15, timeout=1800),
        cron(yahoo_fundamentals, weekday=5, hour=7, minute=20, timeout=4 * 3600),  # Saturdays
        # Scores after the evening price/signal/SEC updates, and after Saturday's fundamentals
        cron(score_universe_job, weekday=WEEKDAYS, hour=21, minute=45, timeout=2 * 3600),
        cron(score_universe_job, weekday=5, hour=11, minute=40, timeout=2 * 3600),
        # Alerts and daily briefings every 15 minutes (also queued right after the scores)
        cron(evaluate_alerts, minute={2, 17, 32, 47}, timeout=900),
        # Paper trading (also queued right after the scores); this catches up after a miss
        cron(paper_trading, weekday=WEEKDAYS, hour=23, minute=5, timeout=1800),
        cron(paper_trading, weekday=5, hour=12, minute=35, timeout=1800),
        # Autopilot, every half hour (also queued after paper trading and after each run):
        # judge challengers, start the next experiment when the machine is free (back to
        # back, clear of the jobs above), summaries
        cron(autopilot_tick, minute={10, 40}, timeout=1800),
        cron(autopilot_tick, weekday=5, hour=13, minute=5, timeout=1800),
        # Autopilot review file to the owner's private GitHub repo (off unless configured)
        cron(autopilot_review, hour={6, 18}, minute=52, timeout=900),
        # Analyst/short-interest snapshots, after the scores (Yahoo, ~5 s per stock)
        cron(analyst_snapshots, weekday=WEEKDAYS, hour=22, minute=20, timeout=3 * 3600),
    ]
    on_startup = on_startup
    max_jobs = 4
    job_timeout = 4 * 3600
