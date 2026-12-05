"""Alert rules, delivery planning, the Discord channel and the daily briefing (pure)."""

import json
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from stockscreener.alerts.briefing import BriefingData, Mover, build_briefing
from stockscreener.alerts.channels import (
    ChannelError,
    DiscordWebhookChannel,
    mask_webhook,
    valid_discord_webhook,
)
from stockscreener.alerts.delivery import (
    DISCLAIMER,
    MAX_PER_DELIVERY,
    DeliveryRules,
    PendingAlert,
    chunk,
    compose,
    in_quiet_hours,
    plan_delivery,
)
from stockscreener.alerts.rules import (
    AlertInputs,
    EarningsParams,
    EarningsSoon,
    InsiderBuy,
    InsiderParams,
    NewsHit,
    NewsParams,
    PatternHit,
    PatternParams,
    PumpHit,
    PumpParams,
    RatingChangeParams,
    RuleSpec,
    ScoreCrossParams,
    ScorePair,
    ScorePoint,
    describe,
    evaluate,
    evaluate_all,
    parse_params,
)

NOW = datetime(2026, 12, 4, 23, 0, tzinfo=UTC)  # Friday evening
TODAY = date(2026, 12, 4)
CLOSE = datetime(2026, 12, 4, 21, 0, tzinfo=UTC)
PREV_CLOSE = datetime(2026, 12, 3, 21, 0, tzinfo=UTC)
TZ = ZoneInfo("America/Toronto")
HOOK = "https://discord.com/api/webhooks/123456789012/abcDEF-ghi_jkl"


def _pair(sid: int, prev: tuple[float, str], cur: tuple[float, str], at: datetime = CLOSE):
    return ScorePair(
        sid,
        f"S{sid}",
        ScorePoint(at.date(), cur[0], cur[1], at),
        ScorePoint(PREV_CLOSE.date(), prev[0], prev[1], PREV_CLOSE),
    )


def _rule(kind: str, params: object, ids=(1, 2, 3), rid: int = 1) -> RuleSpec:
    return RuleSpec(rid, kind, params, frozenset(ids))  # type: ignore[arg-type]


# --- rules ------------------------------------------------------------------------------


def test_rating_change_alerts_once_per_change_and_respects_filter() -> None:
    inp = AlertInputs(
        scores={
            7: [
                _pair(1, (55, "Hold"), (66, "Buy")),
                _pair(2, (60, "Hold"), (61, "Hold")),
                _pair(3, (40, "Hold"), (30, "Strong Sell")),
                _pair(9, (40, "Hold"), (70, "Buy")),  # not watched by the rule
            ]
        },
        profile_names={7: "Swing"},
    )
    out = evaluate(_rule("rating_change", RatingChangeParams(profile_id=7)), inp, NOW, TODAY)
    assert [c.security_id for c in out] == [1, 3]
    assert out[0].title == "**S1** Hold → Buy (Swing)"
    assert out[0].key == "rating:7:1:2026-12-04"
    only_buys = RatingChangeParams(profile_id=7, to_ratings=["Buy", "Strong Buy"])
    assert [
        c.security_id for c in evaluate(_rule("rating_change", only_buys), inp, NOW, TODAY)
    ] == [1]


def test_old_or_future_scores_never_alert() -> None:
    old = NOW - timedelta(days=6)
    future = NOW + timedelta(hours=1)
    inp = AlertInputs(
        scores={
            7: [
                _pair(1, (55, "Hold"), (66, "Buy"), at=old),
                _pair(2, (55, "Hold"), (66, "Buy"), at=future),
            ]
        }
    )
    assert evaluate(_rule("rating_change", RatingChangeParams(profile_id=7)), inp, NOW, TODAY) == []


def test_score_cross_both_directions() -> None:
    inp = AlertInputs(
        scores={
            7: [
                _pair(1, (68, "Hold"), (72, "Buy")),
                _pair(2, (72, "Buy"), (68, "Hold")),
                _pair(3, (70, "Buy"), (75, "Buy")),  # already above: no cross
            ]
        }
    )
    up = evaluate(
        _rule("score_cross", ScoreCrossParams(profile_id=7, threshold=70)), inp, NOW, TODAY
    )
    down = evaluate(
        _rule("score_cross", ScoreCrossParams(profile_id=7, threshold=70, direction="below")),
        inp,
        NOW,
        TODAY,
    )
    assert [c.security_id for c in up] == [1]
    assert [c.security_id for c in down] == [2]
    assert up[0].key != down[0].key


def test_pattern_insider_news_pump_earnings() -> None:
    inp = AlertInputs(
        patterns=[
            PatternHit(1, "S1", "golden_cross", TODAY, CLOSE),
            PatternHit(1, "S1", "gap_up", TODAY, CLOSE),  # not in the default list
        ],
        insider_buys=[
            InsiderBuy(2, "S2", "acc-1", "Jane Doe", "CEO", 1000, 80.0, CLOSE),
            InsiderBuy(2, "S2", "acc-1", "Jane Doe", "CEO", 500, 80.0, CLOSE),
            InsiderBuy(3, "S3", "acc-2", "Bob", "Director", 10, 50.0, CLOSE),  # $500
        ],
        news=[
            NewsHit(
                1, "S1", 11, "S1 beats estimates", "https://x/1", ("earnings_beat",), 0.9, CLOSE
            ),
            NewsHit(
                2, "S2", 11, "S1 beats estimates", "https://x/1", ("earnings_beat",), 0.6, CLOSE
            ),
            NewsHit(3, "S3", 12, "Target raised", "https://x/2", ("price_target_raise",), 1, CLOSE),
            NewsHit(3, "S3", 13, "S3 misses", "https://x/3", ("earnings_miss",), 0.2, CLOSE),
        ],
        pumps=[
            PumpHit(1, "S1", TODAY, 0.7, 0.1, CLOSE),
            PumpHit(2, "S2", TODAY, 0.8, 0.6, CLOSE),  # already warned yesterday
        ],
        earnings=[
            EarningsSoon(1, "S1", TODAY + timedelta(days=1)),
            EarningsSoon(2, "S2", TODAY + timedelta(days=10)),
        ],
    )
    pat = evaluate(_rule("pattern", PatternParams()), inp, NOW, TODAY)
    assert [c.title for c in pat] == ["**S1** Golden cross"]
    ins = evaluate(_rule("insider_buying", InsiderParams()), inp, NOW, TODAY)
    assert len(ins) == 1 and ins[0].title == "**S2** insider bought $120K"
    news = evaluate(_rule("news_event", NewsParams()), inp, NOW, TODAY)
    assert len(news) == 1 and news[0].key == "news:11"
    assert news[0].title.startswith("**S1**, **S2** Earnings beat")
    pump = evaluate(_rule("pump_warning", PumpParams()), inp, NOW, TODAY)
    assert [c.security_id for c in pump] == [1]
    earn = evaluate(_rule("earnings_soon", EarningsParams(days_ahead=3)), inp, NOW, TODAY)
    assert [c.title for c in earn] == ["**S1** reports earnings tomorrow"]


def test_same_fact_through_two_rules_alerts_once() -> None:
    inp = AlertInputs(patterns=[PatternHit(1, "S1", "golden_cross", TODAY, CLOSE)])
    rules = [_rule("pattern", PatternParams(), rid=1), _rule("pattern", PatternParams(), rid=2)]
    out = evaluate_all(rules, inp, NOW, TODAY)
    assert len(out) == 1 and out[0].rule_id == 1


def test_params_validation_and_description() -> None:
    with pytest.raises(ValueError):
        parse_params("pattern", {"events": ["moon_landing"]})
    with pytest.raises(ValueError):
        parse_params("rating_change", {"to_ratings": ["Maybe"]})
    with pytest.raises(ValueError):
        parse_params("nope", {})
    with pytest.raises(ValueError):
        parse_params("score_cross", {"threshold": 150})
    p = parse_params("score_cross", {"threshold": 75})
    assert describe("score_cross", p, "Swing") == "Score moves above 75 (Swing)"
    assert describe("insider_buying", InsiderParams()) == "Insider purchases of at least $100K"


# --- delivery ---------------------------------------------------------------------------


def test_quiet_hours_wrap_midnight() -> None:
    start, end = time(22, 0), time(7, 0)
    at = lambda h, m=0: datetime(2026, 12, 4, h, m, tzinfo=TZ)  # noqa: E731
    assert in_quiet_hours(at(23), TZ, start, end)
    assert in_quiet_hours(at(3), TZ, start, end)
    assert not in_quiet_hours(at(7), TZ, start, end)
    assert not in_quiet_hours(at(12), TZ, start, end)
    assert in_quiet_hours(at(12, 30), TZ, time(12), time(13))
    assert not in_quiet_hours(at(12), TZ, None, end)


def _rules(**kw: object) -> DeliveryRules:
    base: dict[str, object] = {
        "enabled": True,
        "has_channel": True,
        "tz": TZ,
        "quiet_start": None,
        "quiet_end": None,
        "max_per_hour": 6,
    }
    base.update(kw)
    return DeliveryRules(**base)  # type: ignore[arg-type]


def _pending(i: int, age_h: float = 0.1, kind: str = "pattern", attempts: int = 0):
    return PendingAlert(i, kind, f"alert {i}", None, None, NOW - timedelta(hours=age_h), attempts)


def test_plan_delivery_holds_expires_and_limits() -> None:
    fresh = [_pending(1), _pending(2)]
    assert [a.id for a in plan_delivery(fresh, NOW, _rules(), 0).send] == [1, 2]
    quiet = _rules(quiet_start=time(17), quiet_end=time(19))  # NOW is 18:00 in Toronto
    p = plan_delivery(fresh, NOW, quiet, 0)
    assert p.send == [] and p.held == "quiet hours"
    assert plan_delivery(fresh, NOW, _rules(), 6).held == "hourly message limit reached"
    assert plan_delivery(fresh, NOW, _rules(has_channel=False), 0).held == "no Discord webhook set"
    old = [_pending(3, age_h=30), _pending(4, kind="briefing", age_h=13), _pending(5, attempts=5)]
    p = plan_delivery(old + fresh, NOW, _rules(), 0)
    assert sorted(a.id for a in p.expire) == [3, 4, 5]
    many = [_pending(i) for i in range(40)]
    assert len(plan_delivery(many, NOW, _rules(), 0).send) == MAX_PER_DELIVERY


def test_compose_chunks_under_discord_limit_with_disclaimer() -> None:
    alerts = [
        PendingAlert(i, "news_event", f"**S{i}** Earnings beat", "x" * 300, "https://e/1", NOW)
        for i in range(20)
    ]
    msgs = compose(alerts)
    assert len(msgs) > 1
    assert all(len(m) <= 2000 and m.endswith(DISCLAIMER) for m in msgs)
    assert "<https://e/1>" in msgs[0]
    assert chunk(["y" * 5000])[0].count("…") == 1


# --- channel ----------------------------------------------------------------------------


def test_webhook_validation_and_mask() -> None:
    assert valid_discord_webhook(HOOK)
    assert valid_discord_webhook("https://discordapp.com/api/webhooks/1/x")
    assert valid_discord_webhook("https://ptb.discord.com/api/v10/webhooks/1/x")
    assert not valid_discord_webhook("http://discord.com/api/webhooks/1/x")
    assert not valid_discord_webhook("https://evil.example/api/webhooks/1/x")
    assert not valid_discord_webhook("https://discord.com.evil.example/api/webhooks/1/x")
    assert mask_webhook(HOOK) == "Discord webhook …9012"
    assert "abcDEF" not in (mask_webhook(HOOK) or "")
    assert mask_webhook(None) is None


async def test_discord_channel_posts_retries_429_and_reports_dead_hook() -> None:
    calls: list[dict[str, object]] = []
    replies = [httpx.Response(429, json={"retry_after": 0.01}), httpx.Response(204)]

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(json.loads(req.content))
        return replies.pop(0) if replies else httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ch = DiscordWebhookChannel(HOOK, client=client, pause=0)
        await ch.send(["one", "two"])
    assert [c["content"] for c in calls] == ["one", "one", "two"]
    assert calls[0]["allowed_mentions"] == {"parse": []}

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(404))
    ) as client:
        with pytest.raises(ChannelError, match="deleted"):
            await DiscordWebhookChannel(HOOK, client=client).send(["x"])
    with pytest.raises(ChannelError):
        DiscordWebhookChannel("https://example.com/hook")


# --- briefing ---------------------------------------------------------------------------


def test_briefing_sections() -> None:
    data = BriefingData(
        profile_name="Swing",
        score_date=TODAY,
        watched=3,
        movers=[
            Mover("AAA", 72, "Buy", 8, 15, "Hold"),
            Mover("BBB", 40, "Hold", -3, None, "Hold"),
            Mover("CCC", 50, "Hold", 0.2, 0.4, "Hold"),
        ],
        earnings=[EarningsSoon(1, "AAA", TODAY + timedelta(days=2))],
        news=[
            NewsHit(1, "AAA", 5, "AAA beats estimates", "u", ("earnings_beat",), 1, CLOSE),
            NewsHit(2, "BBB", 6, "Old news", "u", ("earnings_beat",), 1, NOW - timedelta(days=2)),
        ],
        insider_buys=[InsiderBuy(2, "BBB", "a", "Jane", "CFO", 1000, 50.0, CLOSE)],
        pumps=[PumpHit(3, "CCC", TODAY, 0.6, 0.0, CLOSE)],
    )
    text = build_briefing(data, NOW, TODAY)
    assert "Daily briefing**, Friday December 4" in text
    assert "**AAA** Hold → Buy" in text
    assert "**AAA** +8 to 72" in text and "**BBB** -3 to 40" in text
    assert "CCC** +0" not in text  # too small to list
    assert "AAA beats estimates" in text and "Old news" not in text
    assert "$50K by Jane" in text
    assert "Pump warnings" in text
    empty = build_briefing(BriefingData("Swing", None, 2), NOW, TODAY)
    assert "A quiet day" in empty
    assert "empty" in build_briefing(BriefingData("Swing", None, 0), NOW, TODAY)


def test_briefing_only_chosen_sections() -> None:
    data = BriefingData(
        profile_name="Swing",
        score_date=TODAY,
        watched=1,
        movers=[Mover("AAA", 72, "Buy", 8, 15, "Hold")],
        earnings=[EarningsSoon(1, "AAA", TODAY + timedelta(days=2))],
        sections=frozenset({"earnings"}),
    )
    text = build_briefing(data, NOW, TODAY)
    assert "Earnings in the next" in text
    assert "Rating changes" not in text and "Biggest score moves" not in text
    quiet = build_briefing(
        BriefingData("Swing", TODAY, 1, movers=data.movers, sections=frozenset({"pumps"})),
        NOW,
        TODAY,
    )
    assert "nothing to report" in quiet


def test_briefing_weekdays_only() -> None:
    from stockscreener.alerts.service import briefing_due
    from stockscreener.db.models import AlertSettings

    s = AlertSettings(
        briefing_enabled=True,
        briefing_hour=8,
        timezone="America/Toronto",
        briefing_weekdays_only=True,
    )
    saturday = datetime(2026, 12, 5, 13, 30, tzinfo=UTC)  # 08:30 Toronto
    friday = saturday - timedelta(days=1)
    assert briefing_due(s, friday) and not briefing_due(s, saturday)
    assert not briefing_due(s, friday - timedelta(hours=2))  # 06:30, too early
    s.briefing_weekdays_only = False
    assert briefing_due(s, saturday)
