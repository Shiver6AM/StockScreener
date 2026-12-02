"""Profiles, versions, live scores, score history and the daily score_universe job."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.db.models import ModelProfile, ModelVersion, Score, Security
from stockscreener.markets import (
    MARKETS,
    Market,
    last_completed_session,
    session_close_utc,
    sessions,
)
from stockscreener.scoring.config import DEFAULT_PROFILES, ModelConfig
from stockscreener.scoring.data import load_pit_data, security_ref
from stockscreener.scoring.engine import ScoreResult, score


class ProfileError(ValueError):
    pass


@dataclass
class ProfileWithVersion:
    profile: ModelProfile
    version: ModelVersion

    @property
    def config(self) -> ModelConfig:
        return ModelConfig.model_validate(self.version.config)


async def ensure_default_profiles(db: AsyncSession, user_id: int) -> None:
    """Give a user the Swing and Long-term profiles the first time they need a model."""
    count = await db.scalar(
        select(func.count()).select_from(ModelProfile).where(ModelProfile.user_id == user_id)
    )
    if count:
        return
    for name, cfg in DEFAULT_PROFILES.values():
        p = ModelProfile(user_id=user_id, name=name, horizon=cfg.horizon, is_default=True)
        db.add(p)
        await db.flush()
        db.add(
            ModelVersion(
                profile_id=p.id,
                version=1,
                config=cfg.model_dump(mode="json"),
                note="Starting settings",
            )
        )
    await db.commit()


async def _latest_versions(db: AsyncSession, profile_ids: Sequence[int]) -> dict[int, ModelVersion]:
    if not profile_ids:
        return {}
    latest = (
        select(ModelVersion.profile_id, func.max(ModelVersion.version).label("v"))
        .where(ModelVersion.profile_id.in_(profile_ids))
        .group_by(ModelVersion.profile_id)
        .subquery()
    )
    rows = await db.scalars(
        select(ModelVersion).join(
            latest,
            (ModelVersion.profile_id == latest.c.profile_id) & (ModelVersion.version == latest.c.v),
        )
    )
    return {v.profile_id: v for v in rows.all()}


async def list_profiles(db: AsyncSession, user_id: int) -> list[ProfileWithVersion]:
    await ensure_default_profiles(db, user_id)
    profiles = (
        await db.scalars(
            select(ModelProfile)
            .where(ModelProfile.user_id == user_id, ModelProfile.archived.is_(False))
            .order_by(ModelProfile.is_default.desc(), ModelProfile.id)
        )
    ).all()
    versions = await _latest_versions(db, [p.id for p in profiles])
    return [ProfileWithVersion(p, versions[p.id]) for p in profiles if p.id in versions]


async def get_profile(db: AsyncSession, user_id: int, profile_id: int) -> ProfileWithVersion:
    p = await db.get(ModelProfile, profile_id)
    if p is None or p.user_id != user_id:
        raise ProfileError("Model not found.")
    versions = await _latest_versions(db, [p.id])
    return ProfileWithVersion(p, versions[p.id])


async def default_profile(db: AsyncSession, user_id: int) -> ProfileWithVersion:
    return (await list_profiles(db, user_id))[0]


async def resolve_profile(
    db: AsyncSession, user_id: int, profile_id: int | None
) -> ProfileWithVersion:
    if profile_id is None:
        return await default_profile(db, user_id)
    return await get_profile(db, user_id, profile_id)


async def versions_of(db: AsyncSession, user_id: int, profile_id: int) -> list[ModelVersion]:
    await get_profile(db, user_id, profile_id)
    return list(
        (
            await db.scalars(
                select(ModelVersion)
                .where(ModelVersion.profile_id == profile_id)
                .order_by(ModelVersion.version.desc())
            )
        ).all()
    )


async def get_version(db: AsyncSession, user_id: int, version_id: int) -> ModelVersion:
    v = await db.get(ModelVersion, version_id)
    if v is None:
        raise ProfileError("Version not found.")
    await get_profile(db, user_id, v.profile_id)
    return v


async def save_version(
    db: AsyncSession, user_id: int, profile_id: int, config: ModelConfig, note: str | None
) -> ModelVersion:
    """Add a new version (never edits an old one)."""
    current = await get_profile(db, user_id, profile_id)
    v = ModelVersion(
        profile_id=profile_id,
        version=current.version.version + 1,
        config=config.model_dump(mode="json"),
        note=(note or "").strip()[:500] or None,
    )
    db.add(v)
    await db.commit()
    await db.refresh(v)
    return v


async def create_profile(
    db: AsyncSession, user_id: int, name: str, config: ModelConfig, note: str | None = None
) -> ProfileWithVersion:
    name = name.strip()
    if not name:
        raise ProfileError("Give the model a name.")
    exists = await db.scalar(
        select(ModelProfile.id).where(ModelProfile.user_id == user_id, ModelProfile.name == name)
    )
    if exists:
        raise ProfileError(f"You already have a model called {name!r}.")
    p = ModelProfile(user_id=user_id, name=name[:100], horizon=config.horizon)
    db.add(p)
    await db.flush()
    v = ModelVersion(
        profile_id=p.id, version=1, config=config.model_dump(mode="json"), note=note or "Created"
    )
    db.add(v)
    await db.commit()
    await db.refresh(p)
    await db.refresh(v)
    return ProfileWithVersion(p, v)


async def archive_profile(db: AsyncSession, user_id: int, profile_id: int) -> None:
    pw = await get_profile(db, user_id, profile_id)
    others = [p for p in await list_profiles(db, user_id) if p.profile.id != profile_id]
    if not others:
        raise ProfileError("Keep at least one model.")
    pw.profile.archived = True
    await db.commit()


# --- scoring ---------------------------------------------------------------------------


async def score_now(
    db: AsyncSession,
    securities: Sequence[Security],
    config: ModelConfig,
    now: datetime | None = None,
) -> dict[int, ScoreResult]:
    """Live scores: everything public right now (including news since the last close)."""
    now = now or datetime.now(UTC)
    data = await load_pit_data(db, securities, now, now, [config])
    return {s.id: score(security_ref(s), now, data[s.id].view(now), config) for s in securities}


async def score_changes(
    db: AsyncSession,
    securities: Sequence[Security],
    config: ModelConfig,
    now: datetime | None = None,
) -> dict[int, dict[str, float | None]]:
    """Composite now and 1 / 5 sessions ago (at those sessions' closes)."""
    now = now or datetime.now(UTC)
    start = now - timedelta(days=14)
    data = await load_pit_data(db, securities, start, now, [config])
    out: dict[int, dict[str, float | None]] = {}
    for s in securities:
        days = sessions(s.market, (now - timedelta(days=14)).date(), now.date())
        days = [d for d in days if session_close_utc(s.market, d) <= now]
        ref = security_ref(s)
        res: dict[str, float | None] = {"d1": None, "d5": None}
        for key, back in (("d1", 1), ("d5", 5)):
            if len(days) > back:
                as_of = session_close_utc(s.market, days[-1 - back])
                res[key] = score(ref, as_of, data[s.id].view(as_of), config).composite
        out[s.id] = res
    return out


async def score_history(
    db: AsyncSession,
    security: Security,
    config: ModelConfig,
    days: int = 365,
    now: datetime | None = None,
) -> list[ScoreResult]:
    """The score at each session close over the last `days` calendar days."""
    now = now or datetime.now(UTC)
    end = last_completed_session(security.market, now)
    day_list = sessions(security.market, end - timedelta(days=days), end)
    if not day_list:
        return []
    first = session_close_utc(security.market, day_list[0])
    last = session_close_utc(security.market, day_list[-1])
    data = (await load_pit_data(db, [security], first, last, [config]))[security.id]
    ref = security_ref(security)
    out = []
    for d in day_list:
        as_of = session_close_utc(security.market, d)
        out.append(score(ref, as_of, data.view(as_of), config))
    return out


def summary_of(res: ScoreResult, top: int = 5) -> dict[str, object]:
    return {
        "categories": [
            {"key": c.key, "score": c.score, "points": c.points, "coverage": c.coverage}
            for c in res.categories
        ],
        "top": [
            {"signal_type": c.signal_type, "label": c.label, "points": c.points}
            for c in res.contributions[:top]
        ],
        "flags": res.flags,
        "raw_rating": res.raw_rating,
    }


async def score_universe(
    db: AsyncSession,
    securities: Sequence[Security],
    now: datetime | None = None,
    batch: int = 60,
    backfill_sessions: int = 10,
) -> dict[str, int]:
    """Store each active model version's score for every tracked security at the last
    completed session (plus recent sessions a version hasn't scored yet)."""
    now = now or datetime.now(UTC)
    profiles = (
        await db.scalars(select(ModelProfile).where(ModelProfile.archived.is_(False)))
    ).all()
    versions = list((await _latest_versions(db, [p.id for p in profiles])).values())
    written = 0
    for v in versions:
        config = ModelConfig.model_validate(v.config)
        has_any = await db.scalar(
            select(func.count()).select_from(Score).where(Score.model_version_id == v.id)
        )
        n_back = 1 if has_any else backfill_sessions
        for i in range(0, len(securities), batch):
            chunk = securities[i : i + batch]
            plans: dict[int, list[datetime]] = {}
            for s in chunk:
                end = last_completed_session(s.market, now)
                days = sessions(s.market, end - timedelta(days=n_back * 2 + 7), end)[-n_back:]
                plans[s.id] = [session_close_utc(s.market, d) for d in days]
            all_times = [t for ts in plans.values() for t in ts]
            if not all_times:
                continue
            data = await load_pit_data(db, chunk, min(all_times), max(all_times), [config])
            rows = []
            for s in chunk:
                ref = security_ref(s)
                for as_of in plans[s.id]:
                    res = score(ref, as_of, data[s.id].view(as_of), config)
                    rows.append(
                        {
                            "model_version_id": v.id,
                            "security_id": s.id,
                            "date": as_of.astimezone(MARKETS[Market(s.market)].timezone).date(),
                            "composite": res.composite,
                            "rating": res.rating,
                            "confidence": res.confidence,
                            "available_at": as_of,
                            "summary": summary_of(res),
                        }
                    )
            if rows:
                stmt = insert(Score).values(rows)
                stmt = stmt.on_conflict_do_update(
                    index_elements=["model_version_id", "security_id", "date"],
                    set_={
                        "composite": stmt.excluded.composite,
                        "rating": stmt.excluded.rating,
                        "confidence": stmt.excluded.confidence,
                        "summary": stmt.excluded.summary,
                        "computed_at": func.now(),
                    },
                )
                await db.execute(stmt)
                await db.commit()
                written += len(rows)
    return {"versions": len(versions), "scores_written": written}
