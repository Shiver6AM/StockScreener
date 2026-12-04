"""Research kit on synthetic data with planted signals (tests/research_helpers.py)."""

import json
import math
from datetime import date

import numpy as np
import polars as pl
import pytest

from stockscreener.research.analyze import Meta, analyze, analyze_files, now
from stockscreener.research.config import ResearchSpec, Splits, all_on
from stockscreener.research.dataset import fwd_col
from stockscreener.research.models import interactions, walk_forward
from stockscreener.research.report import MAX_SUMMARY_BYTES, build_summary, size
from stockscreener.research.scorecard import judge, kept, scorecard, with_period
from stockscreener.research.stats import ic_series, monotonic, quintiles, turnover
from stockscreener.research.suggest import suggest
from stockscreener.scoring.config import ModelConfig, swing_default
from tests.research_helpers import BACK, GOOD, INTER_A, INTER_B, NOISE, synthetic


@pytest.fixture(scope="module")
def data() -> tuple[pl.DataFrame, Splits]:
    df = synthetic()
    splits = Splits(date(2008, 1, 2), date(2025, 12, 31), ResearchSpec(), 21)
    d = with_period(df, splits)
    return d.filter(pl.col("period") != "holdout"), splits


@pytest.fixture(scope="module")
def card(data: tuple[pl.DataFrame, Splits]) -> dict:  # type: ignore[type-arg]
    d, splits = data
    return scorecard(d, splits, 21, 1)


def test_ic_is_one_for_a_perfect_ranking() -> None:
    df = pl.DataFrame(
        {
            "date": [date(2020, 1, 1)] * 10,
            "market": ["US"] * 10,
            "s": list(range(10)),
            "r": [x * 2.0 for x in range(10)],
        }
    )
    ics = ic_series(df, "s", "r")
    assert ics.height == 1
    assert ics["ic"][0] == pytest.approx(1.0)


def test_quintiles_and_monotonic(data: tuple[pl.DataFrame, Splits]) -> None:
    d, _ = data
    q = quintiles(d, GOOD, fwd_col(21))
    assert all(v is not None for v in q)
    assert monotonic(q) is True
    assert q[4] > 0 > q[0]  # type: ignore[operator]
    assert monotonic([0.1, -0.1, 0.2, 0.0, 0.3]) is False


def test_turnover_of_random_readings_is_high(data: tuple[pl.DataFrame, Splits]) -> None:
    t = turnover(data[0], NOISE)
    assert t is not None and t > 0.8


def test_splits_and_embargo() -> None:
    s = Splits(date(2007, 1, 3), date(2026, 6, 1), ResearchSpec(), 21)
    assert s.design_end == 2019
    assert s.period(date(2015, 6, 1)) == "design"
    assert s.period(date(2019, 12, 20)) == "gap"  # its 21-session return reaches 2020
    assert s.period(date(2021, 3, 1)) == "validation"
    assert s.period(date(2023, 12, 28)) == "gap"
    assert s.period(date(2024, 2, 1)) == "holdout"
    short = Splits(date(2016, 1, 4), date(2026, 6, 1), ResearchSpec(), 21)
    assert short.design_end == 2021


def test_scorecard_finds_the_planted_signals(card: dict) -> None:  # type: ignore[type-arg]
    sig = card["signals"]
    assert sig["momentum.rsi14"]["verdict"] == "keep"
    assert sig["trend.macd_hist"]["verdict"] == "flip"
    assert sig["volume.obv_trend"]["verdict"] == "drop"
    assert sig["momentum.rsi14"]["validation"]["same_sign"] is True
    assert sig["momentum.rsi14"]["sector_neutral_ic"] > 0.05
    assert set(sig["momentum.rsi14"]["decay"]) == {"5", "10", "21", "63", "126", "252"}
    assert kept(card) == {GOOD: 1, BACK: -1, INTER_A: 1}
    assert card["model"]["composite"]["ic"] > 0


def test_signals_that_disagree_between_markets_are_dropped() -> None:
    by_market = {
        "US": {"ic": 0.05, "t": 4.0, "dates": 100},
        "TSX": {"ic": -0.04, "t": -3.0, "dates": 100},
    }
    v = judge("momentum", {"ic": 0.03, "t": 3.5, "dates": 200}, by_market, 1.0)
    assert v.action == "drop"
    # documented groups need |t| > 2, others |t| > 3
    one = {"US": {"ic": 0.02, "t": 2.5, "dates": 100}}
    assert judge("momentum", {"ic": 0.02, "t": 2.5, "dates": 100}, one, 1.0).action == "keep"
    assert judge("volume", {"ic": 0.02, "t": 2.5, "dates": 100}, one, 1.0).action == "drop"


def test_walk_forward_is_honest_and_finds_the_interaction(
    data: tuple[pl.DataFrame, Splits],
) -> None:
    d, splits = data
    wf = walk_forward(
        d.filter(pl.col("period") != "gap"), 21, 1, splits.embargo, 2023, splits.design_end
    )
    m = wf["models"]
    assert m["ic_weighted"]["all"]["ic"] > m["current"]["all"]["ic"]
    assert m["ic_weighted"]["vs_current"]["t"] > 2
    # the planted interaction can only be found by trees that may combine signals
    assert wf["interactions_add"]["diff"] > 0
    assert wf["folds"][0]["year"] == 2012  # 4 training years first
    assert "momentum.rsi14" in wf["importance"]
    assert all(r["year"] <= 2023 for r in wf["folds"])


def test_interactions(data: tuple[pl.DataFrame, Splits]) -> None:
    d, _ = data
    out = interactions(d.filter(pl.col("period") == "design"), {INTER_A: 1.0, GOOD: 1.0}, 21, 1)
    top = out[0]
    assert (top["signal"], top["when"]) == ("range.pos52w", INTER_B.removeprefix("sig:"))
    assert top["ic_high"] > top["ic_low"]


def test_suggestion_is_a_valid_new_config(card: dict) -> None:  # type: ignore[type-arg]
    cfg = swing_default()
    new, changes = suggest(cfg, card)
    ModelConfig.model_validate(new.model_dump())
    tech = new.categories["technical"]
    assert tech.groups["momentum"].signals["momentum.rsi14"] > 0
    assert tech.groups["trend"].signals["trend.macd_hist"] == 0  # flipped: can't go negative
    assert tech.groups["volume"].signals["volume.obv_trend"] == 0
    assert new.categories["news"] == cfg.categories["news"]  # too little history: unchanged
    assert new.categories["fundamental"] == cfg.categories["fundamental"]  # no data: unchanged
    assert new.thresholds == cfg.thresholds and new.rules == cfg.rules
    assert any("momentum.rsi14" in c for c in changes)
    for g in tech.groups.values():
        assert 0 <= g.weight <= 10
        assert all(0 <= w <= 10 for w in g.signals.values())


def test_suggestion_never_empties_a_category(card: dict) -> None:  # type: ignore[type-arg]
    """Regression: when nothing passed, every judged group used to get weight 0, leaving a
    model that scored exactly 50 on every past day (only news, which has no history)."""
    cfg = swing_default()
    none_kept = {
        **card,
        "signals": {
            k: {**v, "verdict": "drop" if v["verdict"] == "keep" else v["verdict"]}
            for k, v in card["signals"].items()
        },
    }
    new, changes = suggest(cfg, none_kept)
    assert new == cfg and changes == ["No signal passed the scorecard: the model is unchanged."]
    # technical passes something, fundamentals judged but nothing passed: left as they are
    mixed = {**card, "signals": {**card["signals"], "fundamental.roe": {"verdict": "drop"}}}
    new, changes = suggest(cfg, mixed)
    assert new.categories["fundamental"] == cfg.categories["fundamental"]
    assert any("category fundamental" in c for c in changes)
    assert new.categories["technical"] != cfg.categories["technical"]


def test_all_on_switches_everything_on_but_keeps_half_lives() -> None:
    cfg = swing_default()
    on = all_on(cfg)
    assert on.categories["technical"].groups["candles"].weight == 1
    assert on.categories["news"].groups["sentiment"].half_life_days == 2
    assert on.categories["fundamental"].weight == 1


def test_summary_stays_small_and_json_safe(card: dict) -> None:  # type: ignore[type-arg]
    big = {
        **card,
        "signals": {f"x{i}.{k}": v for i in range(30) for k, v in card["signals"].items()},
    }
    s = build_summary(
        spec={},
        config_name="t",
        horizon=21,
        splits={"design": "2008-2019"},
        profile={"rows": 1},
        card=big,
        wf={"models": {}, "folds": [{"year": 2020, "x": math.nan}]},
        inter=[],
        changes=[],
        flips=[],
        trials=1,
        warnings=[],
    )
    assert size(s) <= MAX_SUMMARY_BYTES
    text = json.dumps(s, allow_nan=False)
    assert "NaN" not in text


def test_analyze_end_to_end(tmp_path) -> None:  # type: ignore[no-untyped-def]
    df = synthetic(n_stocks=40, start=2010, end=2024)
    meta = Meta(ResearchSpec(step=1, ml=False), swing_default(), "Swing", 4, now())
    out = analyze(df, meta)
    assert out.summary["counts"]["keep"] >= 1
    assert "not investment advice" in out.report
    assert "Trials so far" in out.report
    assert out.summary["trials"] == 4
    # the same from files, as on a home PC
    path = tmp_path / "run_1.parquet"
    df.write_parquet(path)
    path.with_suffix(".json").write_text(meta.dump())
    analyze_files(path, tmp_path / "out")
    for name in ("report.md", "summary.json", "suggested_model.json"):
        assert (tmp_path / "out" / name).stat().st_size > 0
    ModelConfig.model_validate_json((tmp_path / "out" / "suggested_model.json").read_text())


def test_holdout_is_left_out_unless_asked() -> None:
    df = synthetic(n_stocks=30, start=2012, end=2025)
    meta = Meta(ResearchSpec(step=1, ml=False), swing_default(), "Swing", 1, now())
    out = analyze(df, meta)
    assert str(out.summary["data"]["last"]) < "2024-01-01"
    meta_h = Meta(
        ResearchSpec(step=1, ml=False, include_holdout=True), swing_default(), "S", 1, now()
    )
    out_h = analyze(df, meta_h)
    assert str(out_h.summary["data"]["last"]) >= "2025-01-01"
    assert any("holdout" in w for w in out_h.summary["warnings"])


def test_rows_are_ranked_per_date_not_across_time() -> None:
    from stockscreener.research.models import ranked_features

    df = pl.DataFrame(
        {
            "date": [date(2020, 1, 1)] * 3 + [date(2020, 1, 8)] * 3,
            "market": ["US"] * 6,
            "s": [1.0, 2.0, 3.0, 100.0, 200.0, None],
        }
    )
    r = ranked_features(df, ["s"]).get_column("s").to_list()
    assert r[:3] == [-0.5, 0.0, 0.5]
    assert r[3:] == [-0.5, 0.5, 0.0]
    assert np.isfinite(r).all()
