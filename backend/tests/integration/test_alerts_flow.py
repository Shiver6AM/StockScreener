"""Alerts end to end against a real database: settings and rules through the API, raising
alerts from stored scores/signals/filings/news, dedup, quiet hours, briefings, delivery."""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener import auth
from stockscreener.alerts.channels import ChannelError
from stockscreener.alerts.service import run_alerts
from stockscreener.db.models import (
    AlertEvent,
    AlertSettings,
    EarningsEvent,
    InsiderTransaction,
    ModelProfile,
    ModelVersion,
    NewsItem,
    NewsItemLink,
    NewsSource,
    Score,
    Security,
    Signal,
    WatchlistItem,
)
from stockscreener.scoring.service import ensure_default_profiles

HOOK = "https://discord.com/api/webhooks/123456789012/secretTOKEN_abc"
NOW = datetime(2026, 12, 4, 22, 30, tzinfo=UTC)  # Friday 17:30 Toronto
CLOSE = datetime(2026, 12, 4, 21, 0, tzinfo=UTC)
PREV = datetime(2026, 12, 3, 21, 0, tzinfo=UTC)


class FakeChannel:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.fail = False

    def __call__(self, url: str) -> "FakeChannel":
        assert url == HOOK
        return self

    async def send(self, messages: Sequence[str]) -> None:
        if self.fail:
            raise ChannelError("Discord error HTTP 500")
        self.sent.extend(messages)


async def _login(c: httpx.AsyncClient, db: AsyncSession, email: str) -> tuple[int, dict[str, str]]:
    u = await auth.create_user(db, email=email, display_name=email, password="x" * 12)
    t = (await c.post("/auth/login", json={"email": email, "password": "x" * 12})).json()["token"]
    return u.id, {"Authorization": f"Bearer {t}"}


async def _seed(db: AsyncSession, user_id: int) -> tuple[Security, Security, int]:
    aaa = Security(symbol="AAA", market="US", currency="USD", country="US", name="Aaa Corp")
    ry = Security(symbol="RY", market="TSX", currency="CAD", country="CA", name="Royal Bank")
    db.add_all([aaa, ry])
    await db.flush()
    await ensure_default_profiles(db, user_id)
    prof = await db.scalar(
        select(ModelProfile).where(ModelProfile.user_id == user_id).order_by(ModelProfile.id)
    )
    assert prof is not None
    vid = await db.scalar(select(ModelVersion.id).where(ModelVersion.profile_id == prof.id))
    assert vid is not None
    for sec, (p, c) in ((aaa, ((60, "Hold"), (72, "Buy"))), (ry, ((50, "Hold"), (52, "Hold")))):
        for at, (comp, rating) in ((PREV, p), (CLOSE, c)):
            db.add(
                Score(
                    model_version_id=vid,
                    security_id=sec.id,
                    date=at.date(),
                    composite=comp,
                    rating=rating,
                    confidence=80,
                    available_at=at,
                )
            )
    # A future score (not public at NOW) must be ignored
    db.add(
        Score(
            model_version_id=vid,
            security_id=ry.id,
            date=date(2026, 12, 7),
            composite=90,
            rating="Strong Buy",
            confidence=80,
            available_at=datetime(2026, 12, 7, 21, 0, tzinfo=UTC),
        )
    )
    db.add(
        Signal(
            security_id=ry.id,
            signal_type="event.golden_cross",
            date=CLOSE.date(),
            score=0.5,
            available_at=CLOSE,
        )
    )
    db.add(
        InsiderTransaction(
            security_id=aaa.id,
            accession="0001-26-000001",
            line_no=1,
            available_at=CLOSE - timedelta(hours=2),
            insider_name="Jane Doe",
            role="CEO",
            transaction_date=CLOSE.date(),
            code="P",
            acquired=True,
            shares=2000,
            price=100.0,
        )
    )
    src = NewsSource(kind="rss", name="Wire", url="https://wire.example/rss")
    db.add(src)
    await db.flush()
    item = NewsItem(
        source_id=src.id,
        url="https://wire.example/aaa-beats",
        title="AAA beats estimates on strong demand",
        available_at=CLOSE - timedelta(hours=1),
        simhash=1,
        event_types=["earnings_beat"],
    )
    db.add(item)
    await db.flush()
    db.add(NewsItemLink(item_id=item.id, security_id=aaa.id, relevance=0.9, method="provider"))
    db.add(
        EarningsEvent(
            security_id=ry.id,
            event_date=date(2026, 12, 7),
            status="upcoming",
            source="yahoo",
        )
    )
    await db.commit()
    return aaa, ry, prof.id


async def test_alerts_flow(client: httpx.AsyncClient, db: AsyncSession) -> None:
    uid, h = await _login(client, db, "a@example.com")
    _, h2 = await _login(client, db, "b@example.com")
    aaa, ry, _ = await _seed(db, uid)
    wl = (await client.get("/watchlists", headers=h)).json()[0]["id"]
    db.add_all([WatchlistItem(watchlist_id=wl, security_id=s.id) for s in (aaa, ry)])
    await db.commit()

    # Settings: the webhook is validated and never shown back in full
    bad = await client.put("/alerts/settings", headers=h, json={"webhook_url": "https://x.io/h"})
    assert bad.status_code == 422
    r = await client.put(
        "/alerts/settings",
        headers=h,
        json={"webhook_url": HOOK, "timezone": "America/Toronto", "max_per_hour": 5},
    )
    assert r.status_code == 200, r.text
    assert r.json()["webhook"] == "Discord webhook …9012" and r.json()["has_webhook"]
    assert "secretTOKEN" not in (await client.get("/alerts/settings", headers=h)).text
    mars = await client.put("/alerts/settings", headers=h, json={"timezone": "Mars/Base"})
    assert mars.status_code == 422

    # Rules
    kinds = (await client.get("/alerts/kinds", headers=h)).json()
    assert {k["kind"] for k in kinds["kinds"]} >= {"rating_change", "pump_warning"}
    for kind, params in (
        ("rating_change", {}),
        ("score_cross", {"threshold": 70}),
        ("pattern", {}),
        ("insider_buying", {"min_value_usd": 50_000}),
        ("news_event", {}),
        ("earnings_soon", {"days_ahead": 3}),
    ):
        r = await client.post("/alerts/rules", headers=h, json={"kind": kind, "params": params})
        assert r.status_code == 201, r.text
    bad_rule = await client.post(
        "/alerts/rules", headers=h, json={"kind": "pattern", "params": {"events": ["nope"]}}
    )
    assert bad_rule.status_code == 422
    other_wl = await client.post(
        "/alerts/rules", headers=h, json={"kind": "pattern", "watchlist_id": 99999}
    )
    assert other_wl.status_code == 404
    rules = (await client.get("/alerts/rules", headers=h)).json()
    assert len(rules) == 6 and rules[1]["summary"] == "Score moves above 70 (default model)"
    # Another user can't see or delete them
    assert (await client.get("/alerts/rules", headers=h2)).json() == []
    assert (await client.delete(f"/alerts/rules/{rules[0]['id']}", headers=h2)).status_code == 404
    assert (await client.post("/alerts/test", headers=h2)).status_code == 400

    # Raise and deliver
    ch = FakeChannel()
    res = await run_alerts(db, NOW, ch, user_ids=[uid])
    assert res["raised"] == 6, res
    assert res["sent"] == 6
    text = "\n".join(ch.sent)
    assert "**AAA** Hold → Buy" in text
    assert "**AAA** score rose above 70" in text
    assert "**RY.TO** Golden cross" in text
    assert "**AAA** insider bought $200K" in text
    assert "AAA beats estimates" in text
    assert "**RY.TO** reports earnings in 3 days" in text
    assert "Strong Buy" not in text  # the future score
    assert "not investment advice" in text

    # Same facts again: nothing new
    ch.sent.clear()
    res = await run_alerts(db, NOW + timedelta(minutes=15), ch, user_ids=[uid])
    assert res["raised"] == 0 and ch.sent == []

    # Quiet hours hold new alerts until they end
    settings = await db.get(AlertSettings, uid)
    assert settings is not None
    settings.quiet_start, settings.quiet_end = time(17), time(19)
    await db.commit()
    db.add(
        Signal(
            security_id=aaa.id,
            signal_type="event.new_52w_high",
            date=CLOSE.date(),
            score=0.5,
            available_at=CLOSE,
        )
    )
    await db.commit()
    res = await run_alerts(db, NOW + timedelta(minutes=30), ch, user_ids=[uid])
    assert res["raised"] == 1 and res["sent"] == 0
    hist = (await client.get("/alerts/history", headers=h)).json()
    assert hist[0]["status"] == "pending"
    res = await run_alerts(db, NOW + timedelta(hours=2), ch, user_ids=[uid])  # 19:30 Toronto
    assert res["sent"] == 1 and "New 52-week high" in ch.sent[-1]

    # A failing webhook keeps the alert pending and records the error
    db.add(
        Signal(
            security_id=aaa.id,
            signal_type="event.breakout_20d",
            date=CLOSE.date(),
            score=0.5,
            available_at=CLOSE,
        )
    )
    await db.commit()
    ch.fail = True
    res = await run_alerts(db, NOW + timedelta(hours=2, minutes=15), ch, user_ids=[uid])
    assert res["sent"] == 0 and res["errors"]
    db.expire_all()
    ev = await db.scalar(select(AlertEvent).where(AlertEvent.key.like("pattern:%breakout_20d%")))
    assert ev is not None and ev.status == "pending" and ev.attempts == 1
    assert (await client.get("/alerts/settings", headers=h)).json()["last_error"]
    ch.fail = False
    res = await run_alerts(db, NOW + timedelta(hours=2, minutes=30), ch, user_ids=[uid])
    assert res["sent"] == 1

    # Daily briefing: queued once in the chosen hour, sent, and previewable
    r = await client.put(
        "/alerts/settings",
        headers=h,
        json={"briefing_enabled": True, "briefing_hour": 8, "clear_quiet_hours": True},
    )
    assert r.status_code == 200
    assert r.json()["briefing_weekdays_only"] is True
    assert len(r.json()["briefing_sections"]) == 7  # all by default
    bad = await client.put("/alerts/settings", headers=h, json={"briefing_sections": ["x"]})
    assert bad.status_code == 422
    r = await client.put(
        "/alerts/settings",
        headers=h,
        json={
            "briefing_weekdays_only": False,  # the test morning is a Saturday
            "briefing_sections": ["ratings", "earnings"],
        },
    )
    assert r.json()["briefing_sections"] == ["ratings", "earnings"]
    morning = datetime(2026, 12, 5, 13, 5, tzinfo=UTC)  # Saturday 08:05 Toronto
    ch.sent.clear()
    db.expire_all()  # the API changed the settings in its own session
    res = await run_alerts(db, morning, ch, user_ids=[uid])
    assert res["briefings"] == 1
    brief = "\n".join(ch.sent)
    assert "Daily briefing" in brief and "2 stocks watched" in brief
    assert "**AAA** Hold → Buy" in brief
    assert "Biggest score moves" not in brief  # section switched off
    res = await run_alerts(db, morning + timedelta(minutes=15), ch, user_ids=[uid])
    assert res["briefings"] == 0
    preview = await client.get("/alerts/briefing", headers=h)
    assert preview.status_code == 200 and "Daily briefing" in preview.json()["text"]

    # Turning alerts off holds them; clearing drops them
    await client.put("/alerts/settings", headers=h, json={"enabled": False})
    db.add(
        Signal(
            security_id=ry.id,
            signal_type="event.death_cross",
            date=CLOSE.date(),
            score=-0.5,
            available_at=CLOSE,
        )
    )
    await db.commit()
    db.expire_all()
    res = await run_alerts(db, morning + timedelta(minutes=30), ch, user_ids=[uid])
    assert res["raised"] == 1 and res["sent"] == 0
    assert (await client.post("/alerts/clear", headers=h)).json() == {"cleared": 1}

    # Deleting a rule
    assert (await client.delete(f"/alerts/rules/{rules[0]['id']}", headers=h)).status_code == 204
    assert len((await client.get("/alerts/rules", headers=h)).json()) == 5
