from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from stockscreener.scoring.config import (
    DEFAULT_PROFILES,
    ModelConfig,
    Thresholds,
    long_term_default,
    swing_default,
)
from stockscreener.scoring.engine import score
from stockscreener.scoring.pit import EarningsObs, FxObs, PitData
from tests.scoring_helpers import (
    CAD_SEC,
    SEC,
    bars,
    close_of,
    days,
    event,
    full_data,
    news,
)

END = date(2026, 11, 27)  # a Friday
AS_OF = close_of(END)


def run(data: PitData, config: ModelConfig | None = None, as_of=AS_OF):  # type: ignore[no-untyped-def]
    return score(data.security, as_of, data.view(as_of), config or swing_default())


def test_contributions_add_up_and_bullish_is_mirror_of_bearish() -> None:
    up = run(full_data(END, bullish=True))
    down = run(full_data(END, bullish=False))
    assert up.composite > 58 and down.composite < 42
    assert up.composite + down.composite == pytest.approx(100, abs=0.2)
    total = sum(c.points for c in up.contributions)
    assert total == pytest.approx(up.composite - 50, abs=0.3)
    assert up.rating in ("Buy", "Strong Buy")
    assert up.contributions[0].points >= up.contributions[-1].points  # sorted by size


def test_category_and_signal_weights_switch_things_off() -> None:
    cfg = swing_default()
    cfg.categories["technical"].weight = 0
    res = run(full_data(END), cfg)
    assert not any(c.category == "technical" for c in res.contributions)
    cfg = swing_default()
    cfg.categories["technical"].groups["momentum"].signals["momentum.rsi14"] = 0
    res = run(full_data(END), cfg)
    assert "momentum.rsi14" not in {c.signal_type for c in res.contributions}


def test_missing_news_lowers_coverage_not_score() -> None:
    data = full_data(END)
    res = run(data)
    news_cat = next(c for c in res.categories if c.key == "news")
    assert news_cat.score is None and res.coverage < 1
    cfg = swing_default()
    cfg.categories["news"].weight = 0
    assert run(data, cfg).composite == res.composite


def test_events_fade_with_half_life_and_expire() -> None:
    ds = days(END, 30)
    base = full_data(END)

    def with_event(d: date) -> float:
        data = PitData(
            SEC, signals=[*base.signals, event("event.golden_cross", d, 1.0)], bars=base.bars
        )
        c = [x for x in run(data).contributions if x.signal_type == "event.golden_cross"]
        return c[0].points if c else 0.0

    fresh, older = with_event(ds[-1]), with_event(ds[-8])
    assert fresh > older > 0
    assert with_event(END - timedelta(days=60)) == 0.0  # older than 4 half-lives (5d)


def test_news_weights_and_muting() -> None:
    base = full_data(END)
    items = [
        news(i, AS_OF - timedelta(hours=5 + i), 0.8, author_id=7, author_name="A") for i in range(4)
    ]
    data = PitData(SEC, signals=base.signals, bars=base.bars, news=items)
    res = run(data)
    news_cat = next(c for c in res.categories if c.key == "news")
    assert news_cat.score is not None and news_cat.score > 0
    assert any(
        c.evidence and "url" in c.evidence[0] for c in res.contributions if c.category == "news"
    )
    cfg = swing_default()
    cfg.news.source_weights["1"] = 0  # mute the source in this model only
    assert next(c for c in run(data, cfg).categories if c.key == "news").score is None
    muted = PitData(
        SEC,
        signals=base.signals,
        bars=base.bars,
        news=[news(1, AS_OF - timedelta(hours=2), 0.8, author_id=7, author_muted=True)],
    )
    assert next(c for c in run(muted).categories if c.key == "news").score is None
    cfg = swing_default()
    cfg.news.author_weights["7"] = 2.0  # this model un-mutes the author
    assert next(c for c in run(muted, cfg).categories if c.key == "news").score is not None


def test_rules_earnings_blackout_liquidity_confidence() -> None:
    base = full_data(END)
    soon = PitData(
        SEC,
        signals=base.signals,
        bars=base.bars,
        earnings=[EarningsObs(END + timedelta(days=2), AS_OF - timedelta(days=20))],
    )
    res = run(soon)
    assert res.raw_rating in ("Buy", "Strong Buy") and res.rating == "Hold"
    assert any("Earnings" in f for f in res.flags)
    # long-term profile has no blackout
    assert run(soon, long_term_default()).rating == run(soon, long_term_default()).raw_rating

    ds = days(END, 30)
    cad = PitData(
        CAD_SEC,
        signals=base.signals,
        bars=bars(ds, close=15.0, volume=100_000),
        fx=[FxObs(d, 1.4, close_of(d)) for d in ds],
    )
    res = run(cad)  # 1.5M CAD/day = ~1.07M USD < 2M
    assert res.rating == "Hold" and any("Thinly traded" in f for f in res.flags)

    cfg = swing_default()
    cfg.rules.min_confidence = 100
    res = run(base, cfg)
    assert res.rating == "Hold" and any("Low confidence" in f for f in res.flags)


def test_no_data_is_hold() -> None:
    res = run(PitData(SEC))
    assert res.rating == "Hold" and res.composite == 50 and res.confidence == 0


def test_config_validation_and_defaults_round_trip() -> None:
    for _name, cfg in DEFAULT_PROFILES.values():
        assert ModelConfig.model_validate_json(cfg.model_dump_json()) == cfg
    with pytest.raises(ValidationError):
        Thresholds(strong_buy=50, buy=60, sell=40, strong_sell=30)
    with pytest.raises(ValidationError):
        ModelConfig.model_validate({"categories": {"technical": {"groups": {"growth": {}}}}})
    with pytest.raises(ValidationError):
        ModelConfig.model_validate({"categories": {}, "news": {"source_weights": {"x": 1}}})
    assert Thresholds().rating(70) == "Strong Buy" and Thresholds().rating(50) == "Hold"
