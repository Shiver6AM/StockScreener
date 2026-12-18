"""Run a saved optimizer run from the database: both scoring passes in worker processes,
then the search and checks (in a thread, so progress keeps updating), then store the
report, summary, suggested model and recommended rules."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.backtest.service import json_safe, load_benchmarks
from stockscreener.config import get_settings
from stockscreener.db.models import ModelProfile, OptimizerRun, ResearchRun
from stockscreener.ingestion.fundamental_signals import load_fx
from stockscreener.ingestion.membership_history import load_coverage
from stockscreener.optimize.config import OptimizerSpec
from stockscreener.optimize.panel import run_pass
from stockscreener.optimize.pipeline import Context, after_pass1, finish, sim_data
from stockscreener.optimize.report import build_report, build_summary
from stockscreener.research.config import ResearchError, ResearchSpec
from stockscreener.research.dataset import date_span, universe
from stockscreener.research.service import count_trials
from stockscreener.scoring.config import ModelConfig
from stockscreener.scoring.data import load_fx_obs, security_ref
from stockscreener.scoring.pit import TORONTO

log = logging.getLogger(__name__)

_LOCK = asyncio.Semaphore(1)
POLL_SECONDS = 5
WARMUP = timedelta(days=400)


async def _suggestion(db: AsyncSession, user_id: int, run_id: int | None) -> ModelConfig | None:
    if run_id is None:
        return None
    rr = await db.get(ResearchRun, run_id)
    if rr is None or rr.user_id != user_id:
        raise ResearchError("That research run wasn't found.")
    if rr.status != "done" or not rr.suggested_config:
        raise ResearchError("That research run hasn't finished.")
    return ModelConfig.model_validate(rr.suggested_config)


async def build_context(db: AsyncSession, run: OptimizerRun) -> tuple[Context, list[Any]]:
    spec = OptimizerSpec.model_validate(run.spec)
    current = ModelConfig.model_validate(run.model_config_snapshot)
    suggested = await _suggestion(db, run.user_id, spec.research_run_id)
    secs, membership = await universe(db, ResearchSpec(universe=spec.universe))
    if not secs:
        raise ResearchError("No stocks in that universe yet.")
    if spec.max_stocks and len(secs) > spec.max_stocks:
        secs = sorted(secs, key=lambda x: x.id)
        secs = secs[:: len(secs) // spec.max_stocks][: spec.max_stocks]
    bench = await load_benchmarks(db)
    spans = [date_span(b) for b in bench.values()]
    if not spans:
        raise ResearchError("No benchmark prices yet: run the price job first.")
    start = min(a for a, _ in spans) + WARMUP
    last = max(b for _, b in spans)
    end = min(date(spec.validation_end, 12, 31), last)
    fx_obs = await load_fx_obs(db, start - WARMUP, datetime.combine(end, time(23), TORONTO))
    ctx = Context(
        spec=spec,
        current=current,
        suggested=suggested,
        start=start,
        end=end,
        markets={s.market for s in secs},
        membership=membership,
        benchmarks=bench,
        fx_frame=await load_fx(db),
        fx_obs=fx_obs,
    )
    design_end = date(ctx.splits.design_end, 12, 31)
    if (end - start).days < 365 or (design_end - start).days < 180 or design_end >= end:
        raise ResearchError(
            "Not enough price history: needs at least half a year of design-period prices "
            "(after a 400-day warm-up) and some validation years after them."
        )
    return ctx, secs


async def _config_name(db: AsyncSession, run: OptimizerRun) -> str:
    if run.profile_id is not None:
        p = await db.get(ModelProfile, run.profile_id)
        if p is not None:
            return p.name
    return run.name


@dataclass
class _State:
    frac: float = 0.0
    stage: str = "Searching"


async def execute(db: AsyncSession, run_id: int) -> None:
    run = await db.get(OptimizerRun, run_id)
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
            workers = get_settings().backtest_workers
            ctx, secs = await build_context(db, run)
            s1 = ctx.pass1()
            frames = await run_pass(
                db,
                secs,
                ctx.membership,
                s1,
                "sample",
                workers,
                progress,
                0.02,
                0.35,
                f"Scoring {len(ctx.cands)} weightings",
            )
            if not frames:
                raise ResearchError("None of these stocks has prices in that period.")
            chosen = await _threaded(
                partial(after_pass1, ctx, frames), progress, 0.35, 0.45, "Judging weightings"
            )
            del frames
            daily = await run_pass(
                db,
                secs,
                ctx.membership,
                chosen.pass2(ctx),
                "daily",
                workers,
                progress,
                0.45,
                0.6,
                "Daily scores",
            )
            refs = {s.id: security_ref(s) for s in secs}
            data = sim_data(ctx, refs, daily, {s.id: s.sector for s in secs})
            del daily
            res = await _threaded(
                lambda cb: finish(ctx, chosen, data, workers, cb), progress, 0.6, 0.99, "Searching"
            )
            if "error" in res:
                raise ResearchError(res["error"])
            res["membership"] = await load_coverage(db, ctx.spec.universe, ctx.start, ctx.end)
            model = await _config_name(db, run)
            total = await count_trials(db, run.user_id) + res["trials"]
            run.summary = json_safe(build_summary(res, run.spec, model, total))
            run.report = build_report(res, model, datetime.now(UTC).date(), total)
            if ctx.spec.max_stocks:
                run.report = run.report.replace(
                    "## Headline findings",
                    f"> **Trial on {len(secs)} stocks**: a check that a full run will work. "
                    "Too few stocks to judge the model; don't save this suggestion.\n\n"
                    "## Headline findings",
                    1,
                )
            run.suggested_config = res["suggested"].model_dump(mode="json")
            run.strategy = res["strategy"].model_dump(mode="json")
            run.trials = res["trials"]
            run.status, run.progress, run.stage = "done", 1.0, "Done"
            run.finished_at = datetime.now(UTC)
            await db.commit()
            return
        except Exception as exc:
            log.exception("optimizer run %s failed", run_id)
            await db.rollback()
            run = await db.get(OptimizerRun, run_id)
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


async def _threaded[T](
    fn: Callable[[Callable[[float, str], None]], T],
    progress: Callable[[float, str], Awaitable[None]],
    lo: float,
    hi: float,
    stage: str,
) -> T:
    """Runs a long, CPU-bound stage in a thread, reporting its progress every few seconds."""
    state = _State(stage=stage)

    def cb(frac: float, stage: str) -> None:
        state.frac, state.stage = frac, stage

    task = asyncio.ensure_future(asyncio.to_thread(fn, cb))
    while not task.done():
        await asyncio.wait({task}, timeout=POLL_SECONDS)
        await progress(lo + (hi - lo) * state.frac, state.stage)
    return task.result()


async def count_running(db: AsyncSession, user_id: int) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(OptimizerRun)
            .where(OptimizerRun.user_id == user_id, OptimizerRun.status.in_(["queued", "running"]))
        )
        or 0
    )


async def requeue_interrupted() -> list[int]:
    from stockscreener.db.session import get_sessionmaker

    async with get_sessionmaker()() as db:
        runs = (
            await db.scalars(
                select(OptimizerRun).where(OptimizerRun.status.in_(["queued", "running"]))
            )
        ).all()
        for r in runs:
            r.status, r.progress, r.stage = "queued", 0.0, "Waiting (restarted)"
        await db.commit()
        return [r.id for r in runs]
