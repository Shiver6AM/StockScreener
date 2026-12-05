"""Scoring models (per user, versioned), live scores, score history and the screener."""

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select

from stockscreener.api.deps import CurrentUser, DbSession
from stockscreener.api.queue import enqueue
from stockscreener.api.routers.securities import get_security_or_404
from stockscreener.db.models import (
    NewsAuthor,
    NewsSource,
    Score,
    Security,
    UniverseList,
    UniverseMember,
    Watchlist,
    WatchlistItem,
)
from stockscreener.markets import display_symbol
from stockscreener.scoring import service
from stockscreener.scoring.catalog import CATEGORIES, GROUPS, signal_catalog
from stockscreener.scoring.config import DEFAULT_PROFILES, RATINGS, ModelConfig
from stockscreener.scoring.engine import ScoreResult
from stockscreener.scoring.pit import TORONTO
from stockscreener.technicals.settings import describe as describe_settings

router = APIRouter(tags=["scoring"])
NOT_ADVICE = "Personal research tool, not investment advice."
PREVIEW_LIMIT = 40


def _bad(exc: Exception) -> HTTPException:
    if isinstance(exc, ValidationError):
        msgs = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        return HTTPException(status_code=422, detail=msgs[:600])
    return HTTPException(status_code=404 if "not found" in str(exc) else 422, detail=str(exc))


def _profile_out(pw: service.ProfileWithVersion) -> dict[str, Any]:
    return {
        "id": pw.profile.id,
        "name": pw.profile.name,
        "horizon": pw.profile.horizon,
        "is_default": pw.profile.is_default,
        "version": pw.version.version,
        "version_id": pw.version.id,
        "note": pw.version.note,
        "saved_at": pw.version.created_at,
        # validated: a model saved before newer signals gets them written in at weight 0
        "config": pw.config.model_dump(mode="json"),
    }


# --- models ----------------------------------------------------------------------------


@router.get("/models/catalog")
async def catalog(db: DbSession, _user: CurrentUser) -> dict[str, Any]:
    """Everything the model editor shows: categories, groups, signals, news sources/authors."""
    sources = (await db.scalars(select(NewsSource).order_by(NewsSource.name))).all()
    authors = (
        await db.execute(
            select(NewsAuthor, NewsSource.name)
            .join(NewsSource, NewsSource.id == NewsAuthor.source_id)
            .order_by(NewsAuthor.name)
        )
    ).all()
    return {
        "categories": [{"key": k, "label": v} for k, v in CATEGORIES.items()],
        "groups": [
            {
                "key": g.key,
                "category": g.category,
                "label": g.label,
                "description": g.description,
                "kind": g.kind,
            }
            for g in GROUPS
        ],
        "signals": [
            {"signal_type": e.signal_type, "label": e.label, "group": e.group, "kind": e.kind}
            for e in signal_catalog()
        ],
        "sources": [
            {"id": s.id, "name": s.name, "weight": s.weight, "enabled": s.enabled} for s in sources
        ],
        "authors": [
            {"id": a.id, "name": a.name, "source": src, "weight": a.weight, "muted": a.muted}
            for a, src in authors
        ],
        "defaults": {
            key: {"name": name, "config": cfg.model_dump(mode="json")}
            for key, (name, cfg) in DEFAULT_PROFILES.items()
        },
        "ratings": list(RATINGS),
        "technical_settings": describe_settings(),
    }


@router.get("/models")
async def list_models(db: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    return [_profile_out(p) for p in await service.list_profiles(db, user.id)]


class ModelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    copy_from_profile_id: int | None = None
    config: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=500)


@router.post("/models", status_code=201)
async def create_model(db: DbSession, user: CurrentUser, body: ModelCreate) -> dict[str, Any]:
    try:
        if body.config is not None:
            cfg = ModelConfig.model_validate(body.config)
        elif body.copy_from_profile_id is not None:
            cfg = (await service.get_profile(db, user.id, body.copy_from_profile_id)).config
        else:
            cfg = (await service.default_profile(db, user.id)).config
        pw = await service.create_profile(db, user.id, body.name, cfg, body.note)
    except (ValidationError, service.ProfileError) as exc:
        raise _bad(exc) from exc
    await enqueue("score_universe_job")
    return _profile_out(pw)


@router.delete("/models/{profile_id}", status_code=204)
async def archive_model(db: DbSession, user: CurrentUser, profile_id: int) -> None:
    try:
        await service.archive_profile(db, user.id, profile_id)
    except service.ProfileError as exc:
        raise _bad(exc) from exc


@router.get("/models/{profile_id}/versions")
async def list_versions(db: DbSession, user: CurrentUser, profile_id: int) -> list[dict[str, Any]]:
    try:
        versions = await service.versions_of(db, user.id, profile_id)
    except service.ProfileError as exc:
        raise _bad(exc) from exc
    return [
        {
            "id": v.id,
            "version": v.version,
            "note": v.note,
            "saved_at": v.created_at,
            "config": ModelConfig.model_validate(v.config).model_dump(mode="json"),
        }
        for v in versions
    ]


class VersionCreate(BaseModel):
    config: dict[str, Any]
    note: str | None = Field(default=None, max_length=500)


@router.post("/models/{profile_id}/versions", status_code=201)
async def save_version(
    db: DbSession, user: CurrentUser, profile_id: int, body: VersionCreate
) -> dict[str, Any]:
    try:
        cfg = ModelConfig.model_validate(body.config)
        await service.save_version(db, user.id, profile_id, cfg, body.note)
        pw = await service.get_profile(db, user.id, profile_id)
    except (ValidationError, service.ProfileError) as exc:
        raise _bad(exc) from exc
    await enqueue("score_universe_job")
    return _profile_out(pw)


class Rollback(BaseModel):
    version_id: int


@router.post("/models/{profile_id}/rollback", status_code=201)
async def rollback(
    db: DbSession, user: CurrentUser, profile_id: int, body: Rollback
) -> dict[str, Any]:
    """Make an old version current again, by saving it as a new version."""
    try:
        old = await service.get_version(db, user.id, body.version_id)
        if old.profile_id != profile_id:
            raise service.ProfileError("That version belongs to another model.")
        cfg = ModelConfig.model_validate(old.config)
        await service.save_version(
            db, user.id, profile_id, cfg, f"Rolled back to version {old.version}"
        )
        pw = await service.get_profile(db, user.id, profile_id)
    except (ValidationError, service.ProfileError) as exc:
        raise _bad(exc) from exc
    await enqueue("score_universe_job")
    return _profile_out(pw)


def _flatten(prefix: str, value: Any, out: dict[str, Any]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten(f"{prefix}.{k}" if prefix else str(k), v, out)
    else:
        out[prefix] = value


@router.get("/models/compare")
async def compare(
    db: DbSession, user: CurrentUser, a: int = Query(...), b: int = Query(...)
) -> dict[str, Any]:
    """Settings that differ between two versions (any of the user's models)."""
    try:
        va = await service.get_version(db, user.id, a)
        vb = await service.get_version(db, user.id, b)
    except service.ProfileError as exc:
        raise _bad(exc) from exc
    # compare fully-filled configs, so "missing = default" doesn't show as a change
    fa: dict[str, Any] = {}
    fb: dict[str, Any] = {}
    _flatten("", ModelConfig.model_validate(va.config).model_dump(mode="json"), fa)
    _flatten("", ModelConfig.model_validate(vb.config).model_dump(mode="json"), fb)
    changes = [
        {"setting": k, "a": fa.get(k), "b": fb.get(k)}
        for k in sorted(set(fa) | set(fb))
        if fa.get(k) != fb.get(k) and k != "description"
    ]
    return {
        "a": {"id": va.id, "version": va.version},
        "b": {"id": vb.id, "version": vb.version},
        "changes": changes,
    }


class PreviewIn(BaseModel):
    config: dict[str, Any]
    symbols: list[str] | None = Field(default=None, max_length=PREVIEW_LIMIT)
    compare_profile_id: int | None = None


async def _watchlist_securities(
    db: DbSession, user_id: int, watchlist_id: int | None = None
) -> list[Security]:
    stmt = (
        select(Security)
        .join(WatchlistItem, WatchlistItem.security_id == Security.id)
        .join(Watchlist, Watchlist.id == WatchlistItem.watchlist_id)
        .where(Watchlist.user_id == user_id)
        .distinct()
    )
    if watchlist_id is not None:
        stmt = stmt.where(Watchlist.id == watchlist_id)
    return list((await db.scalars(stmt)).all())


@router.post("/models/preview")
async def preview(db: DbSession, user: CurrentUser, body: PreviewIn) -> dict[str, Any]:
    """Scores with unsaved settings, next to the saved model's, for a sample of stocks."""
    try:
        cfg = ModelConfig.model_validate(body.config)
        saved = (
            (await service.get_profile(db, user.id, body.compare_profile_id)).config
            if body.compare_profile_id
            else None
        )
    except (ValidationError, service.ProfileError) as exc:
        raise _bad(exc) from exc
    if body.symbols:
        secs = [await get_security_or_404(db, s) for s in body.symbols]
    else:
        secs = (await _watchlist_securities(db, user.id))[:PREVIEW_LIMIT]
    new = await service.score_now(db, secs, cfg)
    old = await service.score_now(db, secs, saved) if saved else {}
    rows = []
    for s in secs:
        r = new[s.id]
        o = old.get(s.id)
        rows.append(
            {
                "symbol": display_symbol(s.symbol, s.market),
                "name": s.name,
                "composite": r.composite,
                "rating": r.rating,
                "confidence": r.confidence,
                "saved_composite": o.composite if o else None,
                "saved_rating": o.rating if o else None,
                "top_driver": r.contributions[0].label if r.contributions else None,
            }
        )
    rows.sort(key=lambda x: x["composite"], reverse=True)  # type: ignore[arg-type, return-value]
    return {"rows": rows, "disclaimer": NOT_ADVICE}


# --- scores ----------------------------------------------------------------------------


def _result_out(res: ScoreResult) -> dict[str, Any]:
    d = res.to_dict()
    d["disclaimer"] = NOT_ADVICE
    return d


@router.get("/securities/{symbol}/score")
async def security_score(
    db: DbSession, user: CurrentUser, symbol: str, profile_id: int | None = None
) -> dict[str, Any]:
    sec = await get_security_or_404(db, symbol)
    try:
        pw = await service.resolve_profile(db, user.id, profile_id)
    except service.ProfileError as exc:
        raise _bad(exc) from exc
    cfg = pw.config
    res = (await service.score_now(db, [sec], cfg))[sec.id]
    changes = (await service.score_changes(db, [sec], cfg))[sec.id]
    out = _result_out(res)
    out["profile"] = {"id": pw.profile.id, "name": pw.profile.name, "version": pw.version.version}
    out["change_1d"] = None if changes["d1"] is None else round(res.composite - changes["d1"], 1)
    out["change_1w"] = None if changes["d5"] is None else round(res.composite - changes["d5"], 1)
    out["thresholds"] = cfg.thresholds.model_dump()
    return out


@router.get("/securities/{symbol}/score-history")
async def security_score_history(
    db: DbSession,
    user: CurrentUser,
    symbol: str,
    profile_id: int | None = None,
    days: int = Query(default=365, ge=30, le=730),
) -> dict[str, Any]:
    sec = await get_security_or_404(db, symbol)
    try:
        pw = await service.resolve_profile(db, user.id, profile_id)
    except service.ProfileError as exc:
        raise _bad(exc) from exc
    hist = await service.score_history(db, sec, pw.config, days)
    return {
        "profile": {"id": pw.profile.id, "name": pw.profile.name, "version": pw.version.version},
        "thresholds": pw.config.thresholds.model_dump(),
        "points": [
            {
                "date": r.as_of.astimezone(TORONTO).date().isoformat(),
                "composite": r.composite,
                "rating": r.rating,
                "confidence": r.confidence,
            }
            for r in hist
        ],
    }


@router.get("/scores/watchlist/{watchlist_id}")
async def watchlist_scores(
    db: DbSession, user: CurrentUser, watchlist_id: int, profile_id: int | None = None
) -> dict[str, Any]:
    owned = await db.scalar(
        select(Watchlist.id).where(Watchlist.id == watchlist_id, Watchlist.user_id == user.id)
    )
    if owned is None:
        raise HTTPException(status_code=404, detail="Watchlist not found.")
    try:
        pw = await service.resolve_profile(db, user.id, profile_id)
    except service.ProfileError as exc:
        raise _bad(exc) from exc
    secs = await _watchlist_securities(db, user.id, watchlist_id)
    cfg = pw.config
    now_scores = await service.score_now(db, secs, cfg)
    changes = await service.score_changes(db, secs, cfg)
    rows = []
    for s in secs:
        r = now_scores[s.id]
        ch = changes[s.id]
        top = r.contributions[0] if r.contributions else None
        rows.append(
            {
                "symbol": display_symbol(s.symbol, s.market),
                "composite": r.composite,
                "rating": r.rating,
                "confidence": r.confidence,
                "change_1d": None if ch["d1"] is None else round(r.composite - ch["d1"], 1),
                "change_1w": None if ch["d5"] is None else round(r.composite - ch["d5"], 1),
                "top_driver": (f"{top.label} ({top.points:+.1f})" if top else None),
                "flags": r.flags,
            }
        )
    return {
        "profile": {"id": pw.profile.id, "name": pw.profile.name, "version": pw.version.version},
        "rows": rows,
        "disclaimer": NOT_ADVICE,
    }


@router.get("/screener")
async def screener(
    db: DbSession,
    user: CurrentUser,
    profile_id: int | None = None,
    universe: str = Query(default="all", pattern="^(all|sp500|tsx60|tsxcomp|watchlist)$"),
    ratings: list[str] | None = Query(default=None),
    min_confidence: int = Query(default=0, ge=0, le=100),
    sector: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict[str, Any]:
    """Latest stored scores (updated each evening, and after a model is saved)."""
    try:
        pw = await service.resolve_profile(db, user.id, profile_id)
    except service.ProfileError as exc:
        raise _bad(exc) from exc
    latest = (
        select(Score.security_id, func.max(Score.date).label("d"))
        .where(Score.model_version_id == pw.version.id)
        .group_by(Score.security_id)
        .subquery()
    )
    stmt = (
        select(Score, Security)
        .join(latest, (Score.security_id == latest.c.security_id) & (Score.date == latest.c.d))
        .join(Security, Security.id == Score.security_id)
        .where(Score.model_version_id == pw.version.id, Score.confidence >= min_confidence)
    )
    if ratings:
        stmt = stmt.where(Score.rating.in_(ratings))
    if sector:
        stmt = stmt.where(Security.sector == sector)
    if universe in ("sp500", "tsx60", "tsxcomp"):
        today = date.today()
        members = (
            select(UniverseMember.security_id)
            .join(UniverseList, UniverseList.id == UniverseMember.list_id)
            .where(
                UniverseList.slug == universe,
                (UniverseMember.valid_to.is_(None)) | (UniverseMember.valid_to > today),
            )
        )
        stmt = stmt.where(Security.id.in_(members))
    elif universe == "watchlist":
        stmt = stmt.where(Security.id.in_([s.id for s in await _watchlist_securities(db, user.id)]))
    rows = (await db.execute(stmt.order_by(Score.composite.desc()).limit(limit))).all()
    out = []
    for sc, sec in rows:
        tops = (sc.summary or {}).get("top")
        top = tops[0] if isinstance(tops, list) and tops else None
        out.append(
            {
                "symbol": display_symbol(sec.symbol, sec.market),
                "name": sec.name,
                "sector": sec.sector,
                "market": sec.market,
                "composite": sc.composite,
                "rating": sc.rating,
                "confidence": sc.confidence,
                "date": sc.date.isoformat(),
                "top_driver": (
                    f"{top['label']} ({top['points']:+.1f})" if isinstance(top, dict) else None
                ),
            }
        )
    pending = False
    if not out:
        has_any = await db.scalar(
            select(func.count()).select_from(Score).where(Score.model_version_id == pw.version.id)
        )
        if not has_any:
            pending = await enqueue("score_universe_job")
    return {
        "profile": {"id": pw.profile.id, "name": pw.profile.name, "version": pw.version.version},
        "rows": out,
        "pending": pending,
        "disclaimer": NOT_ADVICE,
    }
