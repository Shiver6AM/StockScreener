from datetime import UTC, date, datetime, timedelta

import pytest

from stockscreener.markets import Market
from stockscreener.news.dedup import distance, is_near_duplicate, simhash
from stockscreener.news.events import classify
from stockscreener.news.feeds import parse_feed, parse_yahoo_news
from stockscreener.news.linking import Candidate, Linker, core_name
from stockscreener.news.sentiment import FinBertModel, LexiconModel
from stockscreener.news.signals import NewsObs, daily_news_signals, news_event_rows

from ..helpers import FIXTURES

CANDS = [
    Candidate(1, "AAPL", Market.US, "Apple Inc."),
    Candidate(2, "RY", Market.TSX, "Royal Bank of Canada"),
    Candidate(3, "SHOP", Market.TSX, "Shopify Inc."),
    Candidate(4, "NVDA", Market.US, "Nvidia"),
    Candidate(5, "T", Market.US, "AT&T Inc."),
    Candidate(6, "TGT", Market.US, "Target Corporation"),
    Candidate(7, "ATD", Market.TSX, "Alimentation Couche-Tard Inc."),
]


def test_parse_rss_and_atom() -> None:
    items = parse_feed((FIXTURES / "news_rss.xml").read_bytes())
    assert len(items) == 4  # item without a link skipped
    a = items[0]
    assert a.title.startswith("Apple Inc.") and a.author == "Jane Reporter"
    assert a.summary == "Apple reported record revenue, topping analyst expectations."
    assert a.published_at == datetime(2026, 11, 30, 21, 5, tzinfo=UTC)
    assert items[1].published_at == datetime(2026, 11, 30, 19, 0, tzinfo=UTC)  # -0500
    assert items[1].author == "Bank Desk"  # "email (Name)" -> name only
    atom = parse_feed((FIXTURES / "news_atom.xml").read_text())
    assert atom[0].url == "https://atom.example.com/shop-upgrade"
    assert atom[0].author == "Analyst Team"


def test_parse_yahoo_news_both_layouts() -> None:
    import json

    items = parse_yahoo_news(json.loads((FIXTURES / "yahoo_news.json").read_text()), "NVDA")
    assert len(items) == 2
    assert items[0].tickers == ("NVDA",) and items[0].author == "Reuters"
    assert items[1].tickers == ("NVDA", "AMD") and items[1].published_at is not None


def test_linking_methods_and_ambiguity() -> None:
    linker = Linker(CANDS)
    links = {
        lk.security_id: lk for lk in linker.link("Apple Inc. (NASDAQ: AAPL) beats estimates", None)
    }
    assert links[1].method == "exchange" and links[1].relevance == 1.0
    ry = linker.link("Royal Bank of Canada cuts outlook", "RBC (TSX: RY) lowered guidance")
    assert [(lk.security_id, lk.method) for lk in ry] == [(2, "name")]
    assert linker.link("Analysts like $SHOP", None)[0].security_id == 3
    # single-word everyday names never match by name; plain dollar amounts aren't cashtags
    assert linker.link("Target date funds and apple pie cost $5 today", None) == []
    # "Apple" alone is too common a word: a roundup naming it links the others only
    assert {lk.security_id for lk in linker.link("Apple and Nvidia rally", None)} == {4}
    assert linker.link("Nvidia's new chip", None)[0].security_id == 4
    assert linker.link("Big story", None, ("NVDA",))[0].method == "provider"
    assert linker.link("RY.TO news", None, ("RY.TO",))[0].security_id == 2
    assert core_name("Shopify Inc.") == "Shopify" and core_name("AT&T Inc.") == "AT&T"


def test_roundups_dilute_relevance() -> None:
    linker = Linker(CANDS)
    links = linker.link(
        "Alimentation Couche-Tard, Nvidia, Shopify and Royal Bank of Canada lead markets", None
    )
    assert len(links) == 4 and all(lk.relevance < 0.9 for lk in links)


def test_simhash_near_duplicates() -> None:
    a = simhash("Apple beats estimates as iPhone sales surge")
    b = simhash("Apple beats estimates as iPhone sales surge, shares rise")
    c = simhash("Royal Bank of Canada cuts outlook amid weaker lending")
    assert is_near_duplicate(a, b) or distance(a, b) <= 12
    assert not is_near_duplicate(a, c)
    assert -(2**63) <= a < 2**63  # fits BIGINT
    from stockscreener.news.dedup import same_story

    t1 = "Apple Inc. (NASDAQ: AAPL) beats estimates as iPhone sales surge"
    t2 = "Apple beats estimates as iPhone sales surge, shares rise"
    t3 = "Apple misses estimates as Mac sales slump"
    assert same_story(t1, simhash(t1), t2, simhash(t2))
    assert not same_story(t1, simhash(t1), t3, simhash(t3))


def test_event_rules() -> None:
    assert classify("Apple beats estimates on strong iPhone demand") == ["earnings_beat"]
    assert "guidance_cut" in classify("Nvidia lowers its outlook for next quarter")
    assert classify("Shopify upgraded to buy; price target raised") == [
        "upgrade",
        "price_target_raise",
    ]
    assert classify("Five stocks: two upgrades and a downgrade") == []  # contradictory roundup
    assert "lawsuit" in classify("Bank faces class action over fees")


def test_lexicon_sentiment() -> None:
    m = LexiconModel()
    pos, neg, neutral, negated = m.score(
        [
            "Apple beats estimates as sales surge",
            "Shares plunge after guidance cut",
            "Company holds annual meeting",
            "Results did not disappoint",
        ]
    )
    assert pos.score > 0.3 and neg.score < -0.3 and neutral.score == 0 and neutral.confidence == 0
    assert negated.score > 0


def test_finbert_adapter_maps_probabilities() -> None:
    def fake_pipe(texts, batch_size):  # type: ignore[no-untyped-def]
        return [
            [
                {"label": "positive", "score": 0.8},
                {"label": "negative", "score": 0.1},
                {"label": "neutral", "score": 0.1},
            ]
            for _ in texts
        ]

    r = FinBertModel(pipeline=fake_pipe).score(["good news"])[0]
    assert r.score == pytest.approx(0.7) and r.confidence == pytest.approx(0.8)


def _obs(hours_ago: float, sent: float, events: tuple[str, ...] = (), rel: float = 1.0) -> NewsObs:
    t = datetime(2026, 11, 30, 21, 0, tzinfo=UTC) - timedelta(hours=hours_ago)
    return NewsObs(t, sent, 0.9, rel, events, rel)


def test_daily_signals_are_point_in_time() -> None:
    close = datetime(2026, 11, 30, 21, 0, tzinfo=UTC)
    obs = [_obs(2, 0.8), _obs(30, 0.4), _obs(-1, -0.9)]  # last one is after the close
    rows = {r["signal_type"]: r for r in daily_news_signals(obs, [(date(2026, 11, 30), close)])}
    assert rows["news.sentiment_3d"]["value"] == pytest.approx(0.6)  # later item excluded
    assert rows["news.sentiment_3d"]["details"] == {"items": 2}
    assert rows["news.buzz"]["value"] > 1 and rows["news.buzz"]["score"] > 0


def test_news_event_rows() -> None:
    obs = [
        _obs(2, 0.8, ("earnings_beat", "acquisition")),
        _obs(3, 0.5, ("earnings_beat",)),
        _obs(4, -0.5, ("downgrade",), rel=0.3),
    ]
    rows = news_event_rows(obs, {date(2026, 11, 30): date(2026, 11, 30)})
    keys = {r["signal_type"] for r in rows}
    assert keys == {"event.news_earnings_beat"}  # M&A is directionless; low relevance skipped
    assert rows[0]["score"] == pytest.approx(0.6)
