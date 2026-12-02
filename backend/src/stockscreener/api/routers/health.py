import logging
from datetime import UTC, datetime, timedelta

import redis.asyncio as aioredis
from fastapi import APIRouter
from sqlalchemy import text

from stockscreener import DISCLAIMER, __version__
from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.api.schemas import HealthResponse, ResourceStatus
from stockscreener.config import get_settings
from stockscreener.constants import WORKER_HEARTBEAT_KEY
from stockscreener.resources import utilization_summary

log = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

HEARTBEAT_STALE_AFTER = timedelta(minutes=3)


async def _redis_heartbeat() -> tuple[bool, datetime | None]:
    client = aioredis.Redis.from_url(get_settings().redis_url, socket_timeout=2)
    try:
        await client.ping()
        raw = await client.get(WORKER_HEARTBEAT_KEY)
    except aioredis.RedisError:
        log.warning("Redis unreachable for health check")
        return False, None
    finally:
        await client.aclose()
    if raw is None:
        return True, None
    return True, datetime.fromisoformat(raw.decode())


@router.get("/health")
async def health(db: DbSession) -> HealthResponse:
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        log.exception("Database unreachable for health check")
        db_ok = False
    redis_ok, heartbeat = await _redis_heartbeat()
    worker_alive = heartbeat is not None and datetime.now(UTC) - heartbeat < HEARTBEAT_STALE_AFTER
    return HealthResponse(
        status="ok" if db_ok and redis_ok and worker_alive else "degraded",
        version=__version__,
        disclaimer=DISCLAIMER,
        database=db_ok,
        redis=redis_ok,
        worker_last_heartbeat=heartbeat,
        worker_alive=worker_alive,
    )


@router.get("/system/resources")
async def resources(db: DbSession, _user: CurrentUser) -> ResourceStatus:
    s = await utilization_summary(db)
    return ResourceStatus(
        samples=s.samples,
        window_start=s.window_start,
        cpu_p95=s.cpu_p95,
        mem_p95=s.mem_p95,
        mem_avg=s.mem_avg,
        enough_data=s.enough_data,
        at_risk=s.at_risk,
    )
