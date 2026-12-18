"""A run queued twice (a restart re-queues interrupted runs, and the job queue may retry the
same job): the second copy waits for the per-worker lock while the first runs, and once the
first has finished it must leave the run alone instead of running it again from scratch."""

import asyncio
from datetime import UTC, datetime
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.backtest import service as backtests
from stockscreener.db.models import BacktestRun, OptimizerRun, ResearchRun
from stockscreener.db.session import get_sessionmaker
from stockscreener.optimize import service as optimizer
from stockscreener.research import service as research

FINISHED = datetime(2026, 12, 18, 8, 47, tzinfo=UTC)


@pytest.mark.parametrize(
    ("module", "model", "extra"),
    [
        (optimizer, OptimizerRun, {}),
        (research, ResearchRun, {}),
        (backtests, BacktestRun, {"mode": "portfolio"}),
    ],
)
async def test_a_second_copy_does_not_rerun_a_finished_run(
    db: AsyncSession, module: ModuleType, model: Any, extra: dict[str, Any]
) -> None:
    u = await auth.create_user(
        db, email=f"dup-{model.__tablename__}@example.com", display_name="d", password="x" * 12
    )
    run = model(
        user_id=u.id,
        name="duplicate",
        spec={},
        model_config_snapshot={},
        status="running",
        started_at=FINISHED,
        **extra,
    )
    db.add(run)
    await db.commit()
    run_id = run.id

    async with get_sessionmaker()() as second:
        await module._LOCK.acquire()  # the first copy is running
        try:
            task = asyncio.create_task(module.execute(second, run_id))
            await asyncio.sleep(0.2)  # the second copy has passed its first check and waits
            assert not task.done()
            row = await db.get(model, run_id)
            assert row is not None
            row.status = "done"  # the first copy finishes
            await db.commit()
        finally:
            module._LOCK.release()
        await asyncio.wait_for(task, 10)

    db.expire_all()
    row = await db.get(model, run_id)
    assert row is not None and row.status == "done" and row.started_at == FINISHED
