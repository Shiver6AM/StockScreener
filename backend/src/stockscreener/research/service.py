"""Run a saved research run: build the dataset from the database, save it as Parquet (with
its settings next to it), analyze it, and store the report, summary and suggestion."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import polars as pl
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.backtest.service import json_safe
from stockscreener.config import get_settings
from stockscreener.db.models import BacktestRun, ModelProfile, OptimizerRun, ResearchRun
from stockscreener.ingestion.membership_history import load_coverage
from stockscreener.research.analyze import Meta, Outcome, analyze
from stockscreener.research.config import ResearchError, ResearchSpec
from stockscreener.research.dataset import build_dataset
from stockscreener.scoring.config import ModelConfig

log = logging.getLogger(__name__)

_LOCK = asyncio.Semaphore(1)  # one research run at a time per worker: CPU and memory heavy
POLL_SECONDS = 5


def research_dir() -> Path:
    return Path(get_settings().research_dir)


def dataset_file(run_id: int) -> Path:
    return research_dir() / f"run_{run_id}.parquet"


async def count_trials(db: AsyncSession, user_id: int) -> int:
    """Every look at the data is a 'trial': each finished backtest and research run, and every
    variant an optimizer run tried."""
    total = 0
    for model in (BacktestRun, ResearchRun):
        total += int(
            await db.scalar(
                select(func.count())
                .select_from(model)
                .where(model.user_id == user_id, model.status == "done")
            )
            or 0
        )
    total += int(
        await db.scalar(
            select(func.coalesce(func.sum(OptimizerRun.trials), 0)).where(
                OptimizerRun.user_id == user_id, OptimizerRun.status == "done"
            )
        )
        or 0
    )
    return total


async def _config_name(db: AsyncSession, run: ResearchRun) -> str:
    if run.profile_id is not None:
        profile = await db.get(ModelProfile, run.profile_id)
        if profile is not None:
            return profile.name
    return run.name


async def execute(db: AsyncSession, run_id: int) -> None:
    run = await db.get(ResearchRun, run_id)
    if run is None or run.status not in ("queued", "running"):
        return
    async with _LOCK:
        # A run can be queued twice (a restart re-queues it, and the job queue may retry it
        # too); the second copy waits here while the first runs and must not run it again.
        await db.refresh(run)
        if run.status not in ("queued", "running"):
            return
        run.status, run.started_at, run.stage = "running", datetime.now(UTC), "Loading data"
        await db.commit()
        live = run

        async def progress(frac: float, stage: str) -> None:
            live.progress, live.stage = round(frac, 3), stage[:200]
            await db.commit()

        try:
            spec = ResearchSpec.model_validate(run.spec)
            config = ModelConfig.model_validate(run.model_config_snapshot)
            meta = Meta(
                spec=spec,
                config=config,
                config_name=await _config_name(db, run),
                trials=await count_trials(db, run.user_id) + 1,
                created=datetime.now(UTC),
            )
            df = await build_dataset(db, spec, config, progress)
            if df.height:
                d0, d1 = df.get_column("date").min(), df.get_column("date").max()
                if isinstance(d0, date) and isinstance(d1, date):
                    meta.membership = await load_coverage(db, spec.universe, d0, d1)
            await progress(0.63, "Saving the dataset")
            path = dataset_file(run_id)
            await asyncio.to_thread(_save, df, meta, path)
            run.dataset_path = str(path)
            outcome = await _analyze(df, meta, progress)
            run.summary = json_safe(outcome.summary)
            run.report = outcome.report
            run.suggested_config = outcome.suggested.model_dump(mode="json")
            run.status, run.progress, run.stage = "done", 1.0, "Done"
            run.finished_at = datetime.now(UTC)
            await db.commit()
            return
        except Exception as exc:
            log.exception("research run %s failed", run_id)
            await db.rollback()
            run = await db.get(ResearchRun, run_id)
            if run is None:
                return
            run.status = "failed"
            run.error = (
                str(exc)[:2000]
                if isinstance(exc, ResearchError)
                else f"Something went wrong ({type(exc).__name__}). Details are in the worker log."
            )
            run.stage = "Failed"
        run.finished_at = datetime.now(UTC)
        await db.commit()


def _save(df: pl.DataFrame, meta: Meta, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(path, compression="zstd")
    path.with_suffix(".json").write_text(meta.dump())


@dataclass
class _State:
    frac: float = 0.0
    stage: str = "Analyzing"


async def _analyze(
    df: pl.DataFrame, meta: Meta, progress: Callable[[float, str], Awaitable[None]]
) -> Outcome:
    """Runs the (synchronous, CPU-heavy) analysis in a thread, reporting progress."""
    state = _State()

    def cb(frac: float, stage: str) -> None:
        state.frac, state.stage = frac, stage

    task = asyncio.ensure_future(asyncio.to_thread(analyze, df, meta, cb))
    while not task.done():
        await asyncio.wait({task}, timeout=POLL_SECONDS)
        await progress(0.65 + 0.34 * state.frac, state.stage)
    return task.result()


async def count_running(db: AsyncSession, user_id: int) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(ResearchRun)
            .where(ResearchRun.user_id == user_id, ResearchRun.status.in_(["queued", "running"]))
        )
        or 0
    )


async def requeue_interrupted() -> list[int]:
    """Runs left 'queued' or 'running' when the worker stopped: reset them to queued."""
    from stockscreener.db.session import get_sessionmaker

    async with get_sessionmaker()() as db:
        runs = (
            await db.scalars(
                select(ResearchRun).where(ResearchRun.status.in_(["queued", "running"]))
            )
        ).all()
        for r in runs:
            r.status, r.progress, r.stage = "queued", 0.0, "Waiting (restarted)"
        await db.commit()
        return [r.id for r in runs]


def delete_dataset(run: ResearchRun) -> None:
    if not run.dataset_path:
        return
    p = Path(run.dataset_path)
    for f in (p, p.with_suffix(".json")):
        f.unlink(missing_ok=True)
