"""Social ingestion, credibility, signals and API against a real database (fake provider)."""

from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.api.main import create_app
from stockscreener.db.models import (
    PriceBar,
    Security,
    Signal,
    SocialAuthor,
    SocialCredibility,
    SocialPost,
    SocialSource,
)
from stockscreener.ingestion.social import ingest_social, securities_with_recent_social
from stockscreener.ingestion.social_credibility import update_credibility
from stockscreener.ingestion.social_signals import compute_social_signals, load_observations
from stockscreener.ingestion.universes import apply_membership, ensure_benchmarks
from stockscreener.markets import Market
from stockscreener.news.sentiment import LexiconModel
from stockscreener.providers.base import ProviderError, UniverseEntry
from stockscreener.social.posts import AuthorInfo, RawPost

DAYS = [date(2026, 11, 2) + timedelta(days=i) for i in range(5)]  # Mon-Fri


def _post(i: int, community: str, author: str, title: str, day: date, **kw: object) -> RawPost:
    return RawPost(
        platform="reddit",
        community=community,
        external_id=f"t3_{community[:3]}{i}",
        url=f"https://www.reddit.com/r/{community}/comments/{i}/x/",
        title=title,
        body=None,
        author=author,
        created_at=datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=15),
        score=10,
        num_comments=2,
        **kw,  # type: ignore[arg-type]
    )


class FakeReddit:
    platform = "reddit"
    mode = "api"

    def __init__(self) -> None:
        self.requests = 0

    async def community_posts(self, community: str, limit: int) -> list[RawPost]:
        self.requests += 1
        if community == "SecurityAnalysis":
            raise ProviderError("HTTP 503")
        if community == "stocks":
            posts = [
                _post(i, community, "bull_good", "NVDA surges on record growth, strong beat", d)
                for i, d in enumerate(DAYS)
            ]
            posts += [
                _post(10 + i, community, "bear_bad", "NVDA plunge coming, weak demand, losses", d)
                for i, d in enumerate(DAYS)
            ]
            posts.append(
                _post(20, community, "someone", "What is a good savings account?", DAYS[0])
            )
            posts.append(
                _post(21, community, "mods", "Daily thread $NVDA $TSLA", DAYS[0], pinned=True)
            )
            return posts
        if community == "wallstreetbets":
            return [
                _post(30, community, "pumper1", "$TSLA to the moon, load up now", DAYS[4]),
                _post(31, community, "pumper2", "$TSLA to the moon, load up now", DAYS[4]),
            ]
        if community == "CanadianInvestor":
            return [_post(40, community, "maple", "$RY earnings beat, dividend raised", DAYS[1])]
        return []

    async def author_info(self, handle: str) -> AuthorInfo | None:
        if handle.startswith("pumper"):
            return AuthorInfo(datetime(2026, 11, 1, tzinfo=UTC), 5)
        return AuthorInfo(datetime(2015, 1, 1, tzinfo=UTC), 20_000)


def _e(sym: str, m: Market, name: str) -> UniverseEntry:
    return UniverseEntry(sym, m, name, None, None, None, None)


async def _setup(db: AsyncSession) -> dict[str, int]:
    await ensure_benchmarks(db)
    await apply_membership(
        db, "sp500", [_e("NVDA", Market.US, "Nvidia"), _e("TSLA", Market.US, "Tesla, Inc.")]
    )
    await apply_membership(db, "tsx60", [_e("RY", Market.TSX, "Royal Bank of Canada")])
    ids = {
        s.symbol: s.id
        for s in (await db.scalars(select(Security))).all()
        if s.symbol in ("NVDA", "SPY", "TSLA", "RY")
    }
    # NVDA climbs 1% a session while the market is flat: bulls right, bears wrong
    d, i = date(2026, 10, 26), 0
    while d <= date(2026, 11, 27):
        if d.weekday() < 5:
            for sym, px in (("NVDA", 100 * 1.01**i), ("SPY", 100.0)):
                db.add(
                    PriceBar(
                        security_id=ids[sym],
                        date=d,
                        open=px,
                        high=px,
                        low=px,
                        close=px,
                        volume=1_000_000,
                        source="test",
                    )
                )
            i += 1
        d += timedelta(days=1)
    await db.commit()
    return ids


async def test_ingest_credibility_signals(db: AsyncSession) -> None:
    ids = await _setup(db)
    now = datetime(2026, 11, 6, 22, tzinfo=UTC)
    fake = FakeReddit()
    report = await ingest_social(db, provider=fake, model=LexiconModel())  # type: ignore[arg-type]
    assert report.mode == "api"
    # 10 NVDA + 2 TSLA + 1 RY; the savings question (no stock) and the pinned thread skipped
    assert report.new_posts == 13
    assert "r/SecurityAnalysis" in report.failures
    assert len((await db.scalars(select(SocialSource))).all()) == 5
    again = await ingest_social(db, provider=FakeReddit(), model=LexiconModel())  # type: ignore[arg-type]
    assert again.new_posts == 0

    pumps = (
        await db.scalars(select(SocialPost).where(SocialPost.external_id.like("t3_wal%")))
    ).all()
    assert all({"new_account", "low_karma", "promo"} <= set(p.spam_flags or []) for p in pumps)
    # the second account's copy is flagged as coordinated
    assert any("coordinated" in (p.spam_flags or []) for p in pumps)
    ry = await db.scalar(select(Security).where(Security.symbol == "RY", Security.market == "TSX"))
    assert ry is not None and ry.id in report.affected_security_ids

    # credibility: needs 5 sessions after each call; run when all are complete
    result = await update_credibility(db, now=datetime(2026, 11, 20, 23, tzinfo=UTC))
    assert result["authors_scored"] >= 2
    authors = {a.handle: a for a in (await db.scalars(select(SocialAuthor))).all()}
    assert authors["bull_good"].calls == 5 and authors["bull_good"].credibility == round(10 / 15, 4)
    assert authors["bear_bad"].credibility == round(5 / 15, 4)
    assert (
        (authors["bull_good"].credibility_weight or 0)
        > 1
        > (authors["bear_bad"].credibility_weight or 2)
    )
    assert await db.scalar(select(func.count()).select_from(SocialCredibility)) >= 3

    # posts made before that snapshot keep weight 1 (no look-ahead)
    obs = await load_observations(db, ids["NVDA"], datetime(2026, 10, 1, tzinfo=UTC))
    assert {o.account_weight for o in obs} == {1.0}

    stats = await compute_social_signals(
        db, await securities_with_recent_social(db, days=10_000), now=now
    )
    assert stats["signals_written"] > 0
    sig = await db.scalar(
        select(Signal).where(
            Signal.security_id == ids["NVDA"],
            Signal.signal_type == "social.sentiment_3d",
            Signal.date == DAYS[4],
        )
    )
    assert sig is not None and sig.details == {"posts": 6}  # 3 days of bull + bear posts


async def _login(c: httpx.AsyncClient, db: AsyncSession, email: str, admin: bool) -> dict[str, str]:
    await auth.create_user(db, email=email, display_name=email, password="x" * 12, is_admin=admin)
    t = (await c.post("/auth/login", json={"email": email, "password": "x" * 12})).json()["token"]
    return {"Authorization": f"Bearer {t}"}


async def test_social_api(db: AsyncSession) -> None:
    await _setup(db)
    await ingest_social(db, provider=FakeReddit(), model=LexiconModel())  # type: ignore[arg-type]
    await update_credibility(db, now=datetime(2026, 11, 20, 23, tzinfo=UTC))
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        admin = await _login(c, db, "admin@example.com", True)
        user = await _login(c, db, "user@example.com", False)
        r = await c.get("/social/sources", headers=user)
        assert r.status_code == 200 and len(r.json()["sources"]) == 5
        assert r.json()["mode"] in ("api", "rss", "off")
        assert (
            await c.post("/social/sources", json={"community": "x"}, headers=user)
        ).status_code == 403
        r = await c.post(
            "/social/sources", json={"community": "r/baystreetbets", "region": "CA"}, headers=admin
        )
        assert r.status_code == 201 and r.json()["name"] == "r/baystreetbets"
        assert (
            await c.post("/social/sources", json={"community": "baystreetbets"}, headers=admin)
        ).status_code == 409
        bad = await c.post("/social/sources", json={"community": "no spaces!"}, headers=admin)
        assert bad.status_code == 422
        sid = r.json()["id"]
        r = await c.patch(f"/social/sources/{sid}", json={"enabled": False}, headers=admin)
        assert r.json()["enabled"] is False
        assert (await c.delete(f"/social/sources/{sid}", headers=admin)).status_code == 204

        board = (await c.get("/social/leaderboard", headers=user)).json()
        assert [a["handle"] for a in board["authors"]][:2] == ["bull_good", "bear_bad"]
        flagged = (await c.get("/social/leaderboard?order=flagged", headers=user)).json()
        assert {a["handle"] for a in flagged["authors"]} == {"pumper1", "pumper2"}

        bear = next(a for a in board["authors"] if a["handle"] == "bear_bad")
        r = await c.patch(
            f"/social/authors/{bear['id']}",
            json={"muted": True, "weight_override": 0.5},
            headers=admin,
        )
        assert r.json()["muted"] and r.json()["weight_used"] == 0.5
        r = await c.patch(
            f"/social/authors/{bear['id']}", json={"clear_override": True}, headers=admin
        )
        assert r.json()["weight_override"] is None

        r = await c.get("/securities/NVDA/social?days=365", headers=user)
        assert r.status_code == 200 and r.json()["symbol"] == "NVDA"
        assert len(r.json()["posts"]) == 10
        feed = (await c.get("/social/posts?days=90&flagged=true", headers=user)).json()
        assert feed and all(p["flags"] for p in feed)
