"""Enqueue background jobs from the API (best effort: if Redis is down, the nightly job
picks the work up instead)."""

import logging

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from stockscreener.config import get_settings

log = logging.getLogger(__name__)

_pool: ArqRedis | None = None


async def enqueue(job: str, *args: object, job_id: str | None = None) -> bool:
    global _pool
    try:
        if _pool is None:
            _pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
        await _pool.enqueue_job(job, *args, _job_id=job_id)
        return True
    except Exception:
        log.warning("Could not enqueue %s; it will run with the next scheduled job", job)
        _pool = None
        return False
