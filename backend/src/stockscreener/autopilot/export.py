"""Everything needed to review how Autopilot is doing, in one JSON file (GET /autopilot/export).

Made to be read by a person or handed to an assistant for a second opinion:
- `digest`: counts and patterns worked out here (which checks fail most, near misses, the
  best validation result over time, how far candidates move from where they started).
- `champion`: the current champion and every version it has had, with its weights.
- `candidates`: every challenger with its checks, validation and paper record, its weights,
  and the weights its run started from.
- `optimizer_runs` / `research_runs`: each run's settings and stored summary (the compact
  summary.json, already capped in size), what it started from and what it suggested.
- `paper`: the champion's and each challenger's paper record against the benchmarks
  (weekly points).
- `log`: every decision.

No secrets (no webhook URL, no keys) and nothing about other users. Machine-learning trees are
left out (only how they were trained and what they lean on).
"""

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.autopilot import explain, gates
from stockscreener.autopilot import service as ap
from stockscreener.autopilot.plan import SOURCE_LABELS
from stockscreener.backtest.service import json_safe
from stockscreener.db.models import (
    AutopilotCandidate,
    AutopilotLog,
    ModelVersion,
    OptimizerRun,
    PaperAccount,
    PaperPosition,
    PriceBar,
    ResearchRun,
)
from stockscreener.paper import service as paper
from stockscreener.research.service import count_trials
from stockscreener.scoring.config import ModelConfig

EXPORT_VERSION = 1
MAX_RUNS = 40  # most recent optimizer runs (each summary is at most ~30 KB)
MAX_RESEARCH = 10
MAX_LOG = 2000
CURVE_STEP = 5  # sessions between paper points (weekly)
NOT_ADVICE = "Personal research tool, not investment advice."


# ---------------------------------------------------------------- pure helpers


def compact_config(cfg: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """A stored model config without the machine-learning trees (they are large and
    unreadable); everything else as stored."""
    if cfg is None:
        return None
    out = dict(cfg)
    ml = out.get("ml")
    if isinstance(ml, Mapping):
        out["ml"] = {
            **{k: v for k, v in ml.items() if k != "trees"},
            "tree_count": len(ml.get("trees") or []),
        }
    return out


def compact_spec(spec: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """A run's settings with the champion it compared with reduced to its weights."""
    if spec is None:
        return None
    out = dict(spec)
    if isinstance(out.get("champion"), Mapping):
        out["champion"] = weights_of(out["champion"])
    mem = out.get("memory")
    if isinstance(mem, Mapping):  # the remembered weightings themselves are large
        out["memory"] = {
            "points": len(mem.get("points") or []),
            "runs": mem.get("runs"),
            "knobs_with_influence": len(mem.get("influence") or {}),
        }
    return out


def weights_of(cfg: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Category, group and signal weights in a short form: {category: {"weight": w,
    "groups": {group: w or {"weight": w, "signals": {...}, "half_life_days": h}}}}."""
    if not cfg:
        return None
    out: dict[str, Any] = {}
    for cat, cc in (cfg.get("categories") or {}).items():
        groups: dict[str, Any] = {}
        for g, gc in (cc.get("groups") or {}).items():
            extra = {k: gc[k] for k in ("signals", "half_life_days") if gc.get(k) not in (None, {})}
            groups[g] = {"weight": gc.get("weight", 1.0), **extra} if extra else gc.get("weight")
        out[cat] = {"weight": cc.get("weight"), "groups": groups}
    return out


def weight_moves(
    start: Mapping[str, Any] | None, end: Mapping[str, Any] | None, top: int = 12
) -> list[dict[str, Any]]:
    """The biggest changes in each group's share of the whole score, start -> end."""
    if not start or not end:
        return []
    try:
        a = _group_shares(ModelConfig.model_validate(start))
        b = _group_shares(ModelConfig.model_validate(end))
    except ValueError:
        return []
    keys = set(a) | set(b)
    diffs = sorted(
        ((k, a.get(k, 0.0), b.get(k, 0.0)) for k in keys),
        key=lambda t: -abs(t[2] - t[1]),
    )
    return [
        {"group": k, "from": round(x, 4), "to": round(y, 4)}
        for k, x, y in diffs[:top]
        if abs(y - x) >= 0.005
    ]


def _group_shares(cfg: ModelConfig) -> dict[str, float]:
    w = explain.weights(cfg, top=1000)
    return {g["group"]: float(g["share"]) for g in w["groups"]}


def sample_curve(points: Sequence[Mapping[str, Any]], step: int = CURVE_STEP) -> list[Any]:
    """Every `step`-th point, always keeping the last."""
    if not points:
        return []
    picked = list(points[::step])
    if picked[-1] is not points[-1]:
        picked.append(points[-1])
    return picked


def digest(candidates: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Patterns across all challengers: outcomes by source, which checks fail most, near
    misses, and the best validation result as time goes on."""
    by_source: dict[str, Counter[str]] = {}
    fails: Counter[str] = Counter()
    unknown: Counter[str] = Counter()
    judged = 0
    near: list[dict[str, Any]] = []
    best: list[dict[str, Any]] = []
    top: float | None = None
    for c in sorted(candidates, key=lambda x: x["id"]):
        by_source.setdefault(c["source"], Counter())[c["status"]] += 1
        checks = c.get("gates") or []
        if checks:
            judged += 1
            failed = [g["check"] for g in checks if g.get("passed") is False]
            missing = [g["check"] for g in checks if g.get("passed") is None]
            fails.update(failed)
            unknown.update(missing)
            if 0 < len(failed) + len(missing) <= 2:
                near.append(
                    {
                        "id": c["id"],
                        "source": c["source"],
                        "failed": failed,
                        "not_computed": missing,
                        "score": c.get("score"),
                    }
                )
        s = c.get("score")
        if isinstance(s, int | float) and math.isfinite(s) and (top is None or s > top):
            top = float(s)
            best.append({"id": c["id"], "at": c.get("created_at"), "score": round(top, 3)})
    return {
        "candidates": len(candidates),
        "by_source": {k: dict(v) for k, v in by_source.items()},
        "judged_by_checks": judged,
        "check_failures": dict(fails.most_common()),
        "checks_not_computed": dict(unknown.most_common()),
        "near_misses": near,
        "best_validation_excess_over_time": best,
    }


# ---------------------------------------------------------------- database


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _minutes(a: datetime | None, b: datetime | None) -> float | None:
    return round((b - a).total_seconds() / 60, 1) if a and b else None


async def _paper(db: AsyncSession, user_id: int, account_id: int | None) -> dict[str, Any] | None:
    if not account_id:
        return None
    acct = await db.get(PaperAccount, account_id)
    if acct is None or acct.user_id != user_id:
        return None
    perf = await paper.performance(db, user_id, account_id)
    positions = int(
        await db.scalar(
            select(func.count())
            .select_from(PaperPosition)
            .where(PaperPosition.account_id == account_id)
        )
        or 0
    )
    return {
        "account_id": acct.id,
        "name": acct.name,
        "base_currency": acct.base_currency,
        "starting_cash": acct.starting_cash,
        "strategy": acct.strategy,
        "stats": perf["stats"],
        "open_positions": positions,
        "curve": [
            {"date": p["date"], "equity": round(p["equity"], 2)}
            for p in sample_curve(perf["curve"])
        ],
        "benchmarks": {
            k: [{"date": p["date"], "value": round(p["value"], 2)} for p in sample_curve(v)]
            for k, v in perf["benchmarks"].items()
        },
    }


def _run_out(r: OptimizerRun) -> dict[str, Any]:
    return {
        "id": r.id,
        "name": r.name,
        "status": r.status,
        "stage": r.stage,
        "error": r.error,
        "spec": compact_spec(r.spec),
        "trials": r.trials,
        "created_at": _iso(r.created_at),
        "started_at": _iso(r.started_at),
        "finished_at": _iso(r.finished_at),
        "minutes": _minutes(r.started_at, r.finished_at),
        "started_from": weights_of(r.model_config_snapshot),
        "suggested": weights_of(r.suggested_config),
        "suggested_other": {
            k: v
            for k, v in (compact_config(r.suggested_config) or {}).items()
            if k not in ("categories", "news", "description")
        },
        "weight_moves": weight_moves(r.model_config_snapshot, r.suggested_config),
        "strategy": r.strategy,
        "summary": r.summary,
    }


async def build_export(
    db: AsyncSession, user_id: int, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    overview = await ap.overview(db, user_id)
    st = await ap.get_settings(db, user_id)

    cands = (
        await db.scalars(
            select(AutopilotCandidate)
            .where(AutopilotCandidate.user_id == user_id)
            .order_by(AutopilotCandidate.id)
        )
    ).all()
    run_ids = {c.optimizer_run_id for c in cands if c.optimizer_run_id}
    runs = list(
        (
            await db.scalars(
                select(OptimizerRun)
                .where(OptimizerRun.user_id == user_id)
                .order_by(OptimizerRun.id.desc())
                .limit(MAX_RUNS)
            )
        ).all()
    )
    have = {r.id for r in runs}
    missing = run_ids - have
    if missing:  # older runs behind a candidate are always included
        runs += list(
            (await db.scalars(select(OptimizerRun).where(OptimizerRun.id.in_(missing)))).all()
        )
    run_by_id = {r.id: r for r in runs}

    cand_out: list[dict[str, Any]] = []
    for c in cands:
        run = run_by_id.get(c.optimizer_run_id or -1)
        cfg = None
        try:
            cfg = ModelConfig.model_validate(c.config) if c.config else None
        except ValueError:
            cfg = None
        cand_out.append(
            {
                **ap.candidate_out(c),
                "source_words": SOURCE_LABELS.get(c.source, c.source),
                "weights": explain.weights(cfg) if cfg else None,
                "config": compact_config(c.config),
                "strategy": c.strategy,
                "started_from": weights_of(run.model_config_snapshot) if run else None,
                "weight_moves": weight_moves(run.model_config_snapshot if run else None, c.config),
                "paper_record": await _paper(db, user_id, c.paper_account_id),
            }
        )

    champion: dict[str, Any] = {"overview": overview.get("champion"), "versions": []}
    if st.champion_profile_id:
        versions = (
            await db.scalars(
                select(ModelVersion)
                .where(ModelVersion.profile_id == st.champion_profile_id)
                .order_by(ModelVersion.version)
            )
        ).all()
        prev: dict[str, Any] | None = None
        for v in versions:
            try:
                w = explain.weights(ModelConfig.model_validate(v.config))
            except ValueError:
                w = None
            champion["versions"].append(
                {
                    "version": v.version,
                    "saved_at": _iso(v.created_at),
                    "note": v.note,
                    "weights": w,
                    "config": compact_config(v.config),
                    "weight_moves_from_previous": weight_moves(prev, v.config),
                }
            )
            prev = v.config
    champion["paper_record"] = await _paper(db, user_id, st.champion_account_id)

    research = (
        await db.scalars(
            select(ResearchRun)
            .where(ResearchRun.user_id == user_id)
            .order_by(ResearchRun.id.desc())
            .limit(MAX_RESEARCH)
        )
    ).all()
    logs = (
        await db.scalars(
            select(AutopilotLog)
            .where(AutopilotLog.user_id == user_id)
            .order_by(AutopilotLog.id)
            .limit(MAX_LOG)
        )
    ).all()
    last_price = await db.scalar(select(func.max(PriceBar.date)))

    out = {
        "about": {
            "export_version": EXPORT_VERSION,
            "exported_at": now.isoformat(),
            "disclaimer": NOT_ADVICE,
            "sections": __doc__,
            "rules": {
                **overview.get("rules", {}),
                "reject_below": gates.REJECT_BELOW,
                "validation_checks": "the optimizer's acceptance checks + drawdown + whole list",
            },
        },
        "settings": overview.get("settings"),
        "trials_total": await count_trials(db, user_id),
        "data": {"latest_price_date": last_price.isoformat() if last_price else None},
        "digest": digest(cand_out),
        "progress": await ap.progress_report(db, st, now),
        "champion": champion,
        "candidates": cand_out,
        "running": overview.get("running"),
        "optimizer_runs": [_run_out(r) for r in sorted(runs, key=lambda r: r.id)],
        "research_runs": [
            {
                "id": r.id,
                "name": r.name,
                "status": r.status,
                "error": r.error,
                "spec": compact_spec(r.spec),
                "created_at": _iso(r.created_at),
                "minutes": _minutes(r.started_at, r.finished_at),
                "summary": r.summary,
                "suggested": weights_of(r.suggested_config),
            }
            for r in research
        ],
        "log": [
            {
                "at": e.at.isoformat(),
                "kind": e.kind,
                "candidate_id": e.candidate_id,
                "message": e.message,
            }
            for e in logs
        ],
    }
    return json_safe(out)  # type: ignore[no-any-return]
