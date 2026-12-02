"""ARQ worker configuration. Run with: arq stockscreener.workers.settings.WorkerSettings"""

import logging
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings

from stockscreener.config import get_settings
from stockscreener.workers.jobs import heartbeat, resource_monitor

logging.basicConfig(level=get_settings().log_level)


class WorkerSettings:
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    functions: ClassVar[list[Any]] = [heartbeat, resource_monitor]
    cron_jobs: ClassVar[list[Any]] = [
        cron(heartbeat, second=0, run_at_startup=True),  # every minute
        cron(resource_monitor, minute=set(range(0, 60, 5)), second=30, run_at_startup=True),
    ]
    max_jobs = 4
