import json
from datetime import UTC, date, datetime, timedelta

import pytest

from stockscreener.markets import Market
from stockscreener.news.dedup import simhash
from stockscreener.news.linking import Candidate
from stockscreener.social.credibility import (
    Call,
    Outcome,
    credibility,
    direction_of,
    outcomes,
    weight_for,
)
from stockscreener.social.linking import SocialLinker
from stockscreener.social.posts import parse_reddit_listing, parse_reddit_rss, parse_user_about
from stockscreener.social.signals import SocialObs, daily_social_signals
from stockscreener.social.spam import check_post, is_coordinated

from ..helpers import FIXTURES

CANDS = [
    Candidate(1, "NVDA", Market.US, "Nvidia"),
    Candidate(2, "RY", Market.TSX, "Royal Bank of Canada"),
    Candidate(3, "RY", Market.US, "Royal Bank of Canada (NYSE)"),
    Candidate(4, "F", Market.US, "Ford Motor Company"),
    Candidate(5, "ALL", Market.US, "Allstate Corporation"),
    Candidate(6, "IT", Market.US, "Gartner, Inc."),
    Candidate(7, "SHOP", Market.TSX, "Shopify Inc."),
    Candidate(8, "TSLA", Market.US, "Tesla, Inc."),
]
T0 = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)


def test_parse_reddit_rss() -> None:
    posts = parse_reddit_rss((FIXTURES / "reddit_new.rss").read_bytes(), "stocks")
    assert [p.external_id for p in posts] == ["t3_1abc23", "t3_1abc24"]
    p = posts[0]
    assert p.author == "value_hunter" and p.community == "stocks"
    assert p.title == "NVDA earnings beat, guidance raised"
    assert p.body == "Margins keep expanding and the buyback is huge. Strong quarter for $NVDA."
    assert p.created_at == datetime(2026, 12, 1, 15, 30, tzinfo=UTC)
    assert p.score is None  # the feed has no votes
    assert posts[1].author is None  # deleted account


def test_parse_reddit_listing_and_user() -> None:
    payload = json.loads((FIXTURES / "reddit_listing.json").read_text())
    posts = parse_reddit_listing(payload, "canadianinvestor")
    assert len(posts) == 2  # the comment is skipped
    p = posts[0]
    assert p.external_id == "t3_2xyz01" and p.community == "CanadianInvestor"
    assert p.url == "https://www.reddit.com/r/CanadianInvestor/comments/2xyz01/is_ry_still_a_buy/"
    assert p.score == 154 and p.num_comments == 61 and not p.pinned
    assert posts[1].author is None and posts[1].pinned  # AutoModerator, pinned thread
    info = parse_user_about(json.loads((FIXTURES / "reddit_user_about.json").read_text()))
    assert info.karma == 10000 and info.created_at == datetime(2018, 1, 1, tzinfo=UTC)


def test_social_linking() -> None:
    lk = SocialLinker(CANDS)
    ids = lambda links: {x.security_id for x in links}  # noqa: E731
    assert ids(lk.link("NVDA to 200?", None)) == {1}  # bare ticker
    assert ids(lk.link("Thinking about $TSLA", None)) == {8}
    # ambiguous tickers only with a cashtag or the company's name
    assert ids(lk.link("ALL IT takes is patience. F this market", None)) == set()
    assert ids(lk.link("$F and $ALL look cheap", None)) == {4, 5}
    assert ids(lk.link("Royal Bank of Canada results", None, "CanadianInvestor")) >= {2}
    # RY on both markets: US in general communities, TSX in Canadian ones
    assert ids(lk.link("$RY earnings", None, "stocks")) == {3}
    assert ids(lk.link("$RY earnings", None, "CanadianInvestor")) == {2}
    # many names: each counts less
    many = lk.link("$NVDA $TSLA $SHOP $F $ALL", None)
    assert len(many) == 5 and all(x.relevance < 0.6 for x in many)


def test_spam_checks() -> None:
    clean = check_post("Thoughts on NVDA margins", None, T0, T0 - timedelta(days=900), 5000, 1)
    assert clean.flags == () and clean.score == 0
    pump = check_post(
        "THIS STOCK IS GOING TO THE MOON 🚀🚀",
        "Load up before it explodes, 50x easy",
        T0,
        T0 - timedelta(days=3),
        12,
        1,
    )
    assert set(pump.flags) == {"new_account", "low_karma", "promo", "shouting"}
    assert pump.score == 1.0
    rss = check_post("Normal title", None, T0, None, None, 6)  # no account info from RSS
    assert rss.flags == ("many_tickers",)
    h = simhash("Buy XYZ now, it will double by Friday, trust me friends")
    recent = [(h, "bot1", T0 - timedelta(hours=5))]
    assert is_coordinated(h, "bot2", T0, recent)
    assert not is_coordinated(h, "bot1", T0, recent)  # same account re-posting
    assert not is_coordinated(h, "bot2", T0 + timedelta(days=3), recent)


def _series(start: datetime, prices: list[float]) -> list[tuple[datetime, float]]:
    return [(start + timedelta(days=i), p) for i, p in enumerate(prices)]


def test_outcomes_and_credibility() -> None:
    day0 = datetime(2026, 1, 5, 21, tzinfo=UTC)
    stock = _series(day0, [100, 101, 102, 103, 104, 110, 111, 112])  # +10% over 5 sessions
    market = _series(day0, [100] * 8)
    calls = [
        Call(("author", 1), 1, day0 - timedelta(hours=2), 1),  # bullish: right
        Call(("author", 2), 1, day0 - timedelta(hours=2), -1),  # bearish: wrong
        Call(("author", 1), 1, day0 + timedelta(days=5), 1),  # horizon not complete
    ]
    outs = outcomes(calls, {1: stock}, {1: market})
    assert len(outs) == 2
    assert abs(outs[0].excess - 0.10) < 1e-9
    assert outs[0].resolved_at == day0 + timedelta(days=5)
    cred = credibility(outs, as_of=day0 + timedelta(days=6))
    assert cred[("author", 1)].right == 1 and cred[("author", 1)].score == round(6 / 11, 4)
    assert cred[("author", 2)].right == 0
    # not yet known before the horizon closes
    assert credibility(outs, as_of=day0 + timedelta(days=4)) == {}
    many = [Outcome("a", 1, 0.02, day0) for _ in range(40)]
    assert credibility(many, day0)["a"].weight == 2.0
    assert weight_for(0.5) == 1.0 and weight_for(0.0) == 0.25
    assert direction_of(0.5) == 1 and direction_of(-0.3) == -1 and direction_of(0.1) == 0


def _obs(hours_ago: float, sent: float, spam: float = 0.0, acct: float = 1.0) -> SocialObs:
    return SocialObs(T0 - timedelta(hours=hours_ago), sent, 0.9, 1.0, spam, acct)


def test_daily_social_signals() -> None:
    close = T0 + timedelta(hours=6)
    obs = [_obs(2, 0.8), _obs(30, 0.4), _obs(100, -0.5), _obs(1, -0.9, spam=0.8)]
    obs.append(SocialObs(close + timedelta(minutes=1), -1.0, 1.0, 1.0, 0.0, 1.0))  # after close
    rows = {r["signal_type"]: r for r in daily_social_signals(obs, [(date(2026, 12, 1), close)])}
    assert rows["social.sentiment_3d"]["value"] == round((0.8 + 0.4) / 2, 4)  # spam ignored
    assert rows["social.sentiment_7d"]["details"] == {"posts": 4}
    assert rows["social.buzz"]["score"] > 0
    assert rows["social.pump_risk"]["score"] == 0  # too few posts to call it a pump


def test_pump_risk() -> None:
    close = T0 + timedelta(hours=6)
    hype = [_obs(h, 0.7, spam=0.35, acct=0.5) for h in range(1, 13)]
    normal = [_obs(24 * 10, 0.1)]
    rows = {
        r["signal_type"]: r
        for r in daily_social_signals(hype + normal, [(date(2026, 12, 1), close)])
    }
    assert rows["social.pump_risk"]["score"] == -1.0
    # the same burst from good accounts with clean posts is not a pump
    good = [_obs(h, 0.7) for h in range(1, 13)]
    rows = {
        r["signal_type"]: r
        for r in daily_social_signals(good + normal, [(date(2026, 12, 1), close)])
    }
    assert rows["social.pump_risk"]["score"] == 0


def test_models_saved_before_social_keep_scoring_as_before() -> None:
    from stockscreener.scoring.config import (
        SCHEMA_VERSION,
        ModelConfig,
        long_term_default,
        swing_default,
    )

    old = {
        "schema_version": 2,
        "categories": {"technical": {"weight": 1, "groups": {"trend": {"weight": 1}}}},
    }
    cfg = ModelConfig.model_validate(old)
    assert cfg.schema_version == SCHEMA_VERSION == 3
    assert cfg.category_weight("social") == 0
    assert cfg.group("social", "social_sentiment").weight == 1  # ready if switched on
    assert ModelConfig.model_validate(cfg.model_dump(mode="json")) == cfg
    # a current model without the category simply doesn't use it
    assert ModelConfig.model_validate({**old, "schema_version": 3}).category_weight("social") == 0
    lt, sw = long_term_default(), swing_default()
    assert 0 < lt.category_weight("social") < sw.category_weight("social") <= 0.1
    assert lt.freshness.for_category("social") == 5


def test_for_history_leaves_out_social() -> None:
    from stockscreener.optimize.search import for_history
    from stockscreener.scoring.config import swing_default

    h = for_history(swing_default())
    assert h.category_weight("social") == 0 and h.category_weight("news") == 0
    assert h.category_weight("technical") == swing_default().category_weight("technical")


def test_reddit_provider_api_and_rss(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    import httpx

    from stockscreener.config import get_settings
    from stockscreener.providers.base import ProviderError
    from stockscreener.providers.social.reddit import RedditProvider, resolve_mode

    mp = monkeypatch
    listing = (FIXTURES / "reddit_listing.json").read_text()
    about = (FIXTURES / "reddit_user_about.json").read_text()
    rss = (FIXTURES / "reddit_new.rss").read_bytes()
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(f"{req.method} {req.url.host}{req.url.path}")
        assert req.headers["user-agent"].startswith("linux:stockscreener")
        if req.url.path == "/api/v1/access_token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if req.url.host == "oauth.reddit.com":
            assert req.headers["authorization"] == "bearer tok"
            body = about if req.url.path.startswith("/user/") else listing
            return httpx.Response(200, text=body)
        return httpx.Response(200, content=rss)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    mp.setenv("REDDIT_CLIENT_ID", "id")
    mp.setenv("REDDIT_CLIENT_SECRET", "secret")
    get_settings.cache_clear()
    try:
        assert resolve_mode() == "api"
        api = RedditProvider(client=client)
        api._limiter.min_interval = 0

        async def run_api() -> None:
            posts = await api.community_posts("CanadianInvestor", 100)
            assert posts[0].score == 154
            again = await api.community_posts("CanadianInvestor", 100)  # cached
            assert again == posts
            info = await api.author_info("maple_saver")
            assert info is not None and info.karma == 10000
            with pytest.raises(ProviderError):
                await api.community_posts("bad name!", 10)

        asyncio.run(run_api())
        assert seen.count("POST www.reddit.com/api/v1/access_token") == 1
        assert seen.count("GET oauth.reddit.com/r/CanadianInvestor/new") == 1

        mp.setenv("REDDIT_CLIENT_ID", "")
        get_settings.cache_clear()
        assert resolve_mode() == "rss"
        feed = RedditProvider(client=client)
        feed._limiter.min_interval = 0

        async def run_rss() -> None:
            posts = await feed.community_posts("stocks", 50)
            assert posts[0].external_id == "t3_1abc23"
            assert await feed.author_info("value_hunter") is None  # RSS can't tell

        asyncio.run(run_rss())
        assert "GET www.reddit.com/r/stocks/new/.rss" in seen
        with pytest.raises(ProviderError):
            RedditProvider(mode="api")  # no keys
        mp.setenv("REDDIT_MODE", "off")
        get_settings.cache_clear()
        assert resolve_mode() == "off"
    finally:
        get_settings.cache_clear()
