"""Host utilization tracking to stay clear of Oracle Always Free idle reclamation.

Oracle treats an Always Free VM as idle when, over 7 days, 95th-percentile CPU, network
and (A1 shapes) memory utilization are all below ~20%. We record CPU and memory and warn
when *both* are near the threshold. See docs/ARCHITECTURE.md §3.
"""

import asyncio
import contextlib
import math
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psutil
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.config import get_settings
from stockscreener.db.models import ResourceSample

WINDOW = timedelta(days=7)
BACKGROUND_NICE = 10


def background_priority() -> None:
    """Lower this process's CPU priority: for the worker processes of long research and
    optimizer runs, so the app's own jobs and pages stay quick while they run."""
    # not on this platform / not allowed: run as is
    with contextlib.suppress(AttributeError, OSError):
        os.nice(BACKGROUND_NICE)


MIN_SAMPLES = 288  # ~1 day of 5-minute samples before judging idle risk


@dataclass(frozen=True)
class UtilizationSummary:
    samples: int
    window_start: datetime | None
    cpu_p95: float | None
    mem_p95: float | None
    mem_avg: float | None
    enough_data: bool
    at_risk: bool


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile (pct in 0-100). `values` must be non-empty."""
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[rank - 1]


def summarize(
    cpu: list[float],
    mem: list[float],
    window_start: datetime | None,
    min_samples: int = MIN_SAMPLES,
) -> UtilizationSummary:
    if not cpu or not mem:
        return UtilizationSummary(0, None, None, None, None, enough_data=False, at_risk=False)
    enough = len(cpu) >= min_samples
    settings = get_settings()
    warn_below = settings.idle_threshold_pct + settings.idle_warning_margin_pct
    cpu_p95 = percentile(cpu, 95)
    mem_p95 = percentile(mem, 95)
    return UtilizationSummary(
        samples=len(cpu),
        window_start=window_start,
        cpu_p95=round(cpu_p95, 1),
        mem_p95=round(mem_p95, 1),
        mem_avg=round(sum(mem) / len(mem), 1),
        enough_data=enough,
        # Oracle needs *all* metrics low to call it idle, so warn only when both are low.
        at_risk=enough and cpu_p95 < warn_below and mem_p95 < warn_below,
    )


def _measure() -> tuple[float, float]:
    cpu = psutil.cpu_percent(interval=2.0)
    mem = psutil.virtual_memory().percent
    return float(cpu), float(mem)


async def record_sample(db: AsyncSession, now: datetime | None = None) -> ResourceSample:
    cpu, mem = await asyncio.to_thread(_measure)
    sample = ResourceSample(ts=now or datetime.now(UTC), cpu_pct=cpu, mem_pct=mem)
    db.add(sample)
    retention = timedelta(days=get_settings().resource_sample_retention_days)
    await db.execute(delete(ResourceSample).where(ResourceSample.ts < sample.ts - retention))
    await db.commit()
    return sample


async def utilization_summary(db: AsyncSession, now: datetime | None = None) -> UtilizationSummary:
    start = (now or datetime.now(UTC)) - WINDOW
    rows = (
        await db.execute(
            select(ResourceSample.cpu_pct, ResourceSample.mem_pct, ResourceSample.ts)
            .where(ResourceSample.ts >= start)
            .order_by(ResourceSample.ts)
        )
    ).all()
    cpu = [r.cpu_pct for r in rows]
    mem = [r.mem_pct for r in rows]
    return summarize(cpu, mem, rows[0].ts if rows else None)
