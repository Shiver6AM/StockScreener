"""ARQ worker configuration. Run with: arq stockscreener.workers.settings.WorkerSettings

Cron times are in Toronto time (same as New York), after the 16:00 close.
"""

import logging
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from arq import cron
from arq.connections import RedisSettings

from stockscreener.config import get_settings
from stockscreener.workers.jobs import (
    backfill_security,
    bootstrap,
    daily_fx,
    daily_prices,
    heartbeat,
    resource_monitor,
    signals_all,
    sync_universes,
)

logging.basicConfig(level=get_settings().log_level)

WEEKDAYS = {0, 1, 2, 3, 4}


async def on_startup(ctx: dict[str, Any]) -> None:
    # Fixed job id: a restart while bootstrap is queued/running doesn't start a second one.
    await ctx["redis"].enqueue_job("bootstrap", _job_id="bootstrap")


class WorkerSettings:
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    timezone = ZoneInfo("America/Toronto")
    functions: ClassVar[list[Any]] = [
        heartbeat,
        resource_monitor,
        sync_universes,
        daily_prices,
        signals_all,
        daily_fx,
        backfill_security,
        bootstrap,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(heartbeat, second=0, run_at_startup=True),  # every minute
        cron(resource_monitor, minute=set(range(0, 60, 5)), second=30, run_at_startup=True),
        cron(sync_universes, weekday=6, hour=6, minute=10, timeout=1800),  # Sundays
        cron(daily_fx, weekday=WEEKDAYS, hour=17, minute=15, timeout=600),
        cron(daily_prices, weekday=WEEKDAYS, hour=18, minute=15, timeout=4 * 3600),
    ]
    on_startup = on_startup
    max_jobs = 4
    job_timeout = 4 * 3600
