"""Background jobs. Each job takes the ARQ context dict as its first argument."""

import logging
from datetime import UTC, datetime
from typing import Any

from stockscreener.config import get_settings
from stockscreener.constants import IDLE_WARNING_SENT_KEY, WORKER_HEARTBEAT_KEY
from stockscreener.db.session import get_sessionmaker
from stockscreener.notify import notify_admin
from stockscreener.resources import record_sample, utilization_summary

log = logging.getLogger(__name__)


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
