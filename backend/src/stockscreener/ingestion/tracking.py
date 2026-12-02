"""Job-run bookkeeping and provider usage counters (shown on the status page)."""

import logging
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import JobRun, ProviderUsage
from stockscreener.db.session import get_sessionmaker

log = logging.getLogger(__name__)


class JobContext:
    def __init__(self) -> None:
        self.details: dict[str, Any] = {}
        self.status = "ok"

    def warn(self, message: str) -> None:
        self.details.setdefault("warnings", []).append(message)
        if len(self.details["warnings"]) > 200:  # keep job rows small
            self.details["warnings"] = self.details["warnings"][-200:]
        self.status = "partial"


@asynccontextmanager
async def track_job(name: str) -> AsyncIterator[JobContext]:
    """Record a job_runs row (in its own session) around a block of work."""
    ctx = JobContext()
    async with get_sessionmaker()() as db:
        run = JobRun(job_name=name, started_at=datetime.now(UTC), status="running")
        db.add(run)
        await db.commit()
        try:
            yield ctx
        except Exception as exc:
            ctx.status = "failed"
            ctx.details["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            run.status = ctx.status
            run.finished_at = datetime.now(UTC)
            run.details = ctx.details
            await db.commit()


async def save_usage(db: AsyncSession, requests: Counter[str], errors: Counter[str]) -> None:
    today = datetime.now(UTC).date()
    for provider in set(requests) | set(errors):
        stmt = insert(ProviderUsage).values(
            provider=provider, day=today, requests=requests[provider], errors=errors[provider]
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["provider", "day"],
            set_={
                "requests": ProviderUsage.requests + stmt.excluded.requests,
                "errors": ProviderUsage.errors + stmt.excluded.errors,
            },
        )
        await db.execute(stmt)
    await db.commit()
