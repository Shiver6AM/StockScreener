"""A3: machine-learning models in the scoring engine and the optimizer."""

import math
from datetime import date

import numpy as np
import polars as pl
import pytest

from stockscreener.backtest.history import build_pit
from stockscreener.markets import session_close_utc
from stockscreener.optimize import ml as ml_train
from stockscreener.optimize.config import OptimizerSpec
from stockscreener.optimize.panel import sample_rows
from stockscreener.optimize.pipeline import run_offline
from stockscreener.research.config import ResearchError, all_on
from stockscreener.scoring.config import ModelConfig, swing_default, weighted
from stockscreener.scoring.engine import readings, score
from tests.ml_helpers import copied, fitted, ml_config
from tests.optimize_helpers import big_world, context
from tests.scoring_helpers import SEC, close_of, full_data

END = date(2026, 11, 20)


def test_copied_trees_predict_like_sklearn() -> None:
    est, x, feats = fitted()
    m = copied(est, feats)
    assert np.allclose(m.predict(x), est.predict(x), rtol=0, atol=1e-12)
    # missing readings follow sklearn's missing-value branches
    blank = np.full((1, len(feats)), np.nan)
    assert m.predict(blank)[0] == pytest.approx(est.predict(blank)[0], abs=1e-12)


def test_parts_add_up_to_the_prediction() -> None:
    est, x, feats = fitted()
    m = copied(est, feats)
    for row in x[:200].tolist():
        pred, parts = m.attribute(row)
        assert pred == pytest.approx(m.predict_one(row), abs=1e-12)
        assert sum(parts) == pytest.approx(pred - m.expected(), abs=1e-9)


def test_config_round_trip_keeps_the_model() -> None:
    cfg = ml_config()
    again = ModelConfig.model_validate(cfg.model_dump(mode="json"))
    assert again.ml is not None and cfg.ml is not None
    _, x, _ = fitted()
    assert np.array_equal(again.ml.predict(x[:100]), cfg.ml.predict(x[:100]))
    assert all_on(cfg).ml is None and weighted(cfg).ml is None


def test_ml_score_breakdown_adds_up() -> None:
    cfg = ml_config()
    data = full_data(END)
    as_of = close_of(END)
    res = score(SEC, as_of, data.view(as_of), cfg)
    values, _ = readings(SEC, as_of, data.view(as_of), cfg)
    assert cfg.ml is not None
    assert res.composite == cfg.ml.composite(cfg.ml.predict_one(cfg.ml.vector(values)))
    assert sum(c.points for c in res.contributions) == pytest.approx(res.composite - 50, abs=0.05)
    assert sum(c.points for c in res.categories) == pytest.approx(res.composite - 50, abs=0.05)
    assert 0 <= res.confidence <= 100
    assert res.rating == cfg.thresholds.rating(res.composite) or res.flags


def test_trained_composites_match_score() -> None:
    """The composite column the optimizer judges is exactly what score() gives later."""
    w = big_world()
    spec = OptimizerSpec(
        size="quick", design_end=2023, validation_end=2024, sample_step=2, horizon=5, ml=True
    )
    ctx = context(w, swing_default(), spec)
    s1 = ctx.pass1()
    frames = [f for i in w.inputs if (f := sample_rows(i, None, s1)) is not None]
    rows = pl.concat(frames, how="diagonal_relaxed")
    model = ml_train.train(rows, ctx.splits, "fwd5", 5)
    cfg = ml_train.ml_config(ctx.current, model)
    rows = rows.with_columns(ml_train.composites(rows, model).alias("ml"))
    by_id = {i.ref.id: i for i in w.inputs}
    checked = 0
    for r in rows.sample(60, seed=1).iter_rows(named=True):
        inp = by_id[r["security_id"]]
        bench = w.benchmarks.get(inp.ref.market)
        pit, _ = build_pit(inp, bench, s1.fx_frame, w.fx, r["date"], r["date"], all_on(cfg))
        as_of = session_close_utc(inp.ref.market, r["date"])
        assert score(inp.ref, as_of, pit.view(as_of), cfg).composite == r["ml"]
        checked += 1
    assert checked == 60
    assert math.isclose(sum(model.importance.values()), 1.0, abs_tol=0.01)
    assert model.trained["rows"] > 0


def test_ml_spec_turns_deep_search_off() -> None:
    spec = OptimizerSpec(ml=True, deep=True, deep_indicators=True)
    assert not spec.deep and not spec.deep_indicators


def test_weight_search_refuses_an_ml_model() -> None:
    w = big_world(4)
    with pytest.raises(ResearchError, match="machine-learning"):
        run_offline(context(w, ml_config()), w.inputs)


def test_too_few_rows_is_a_clear_error() -> None:
    w = big_world(4)
    spec = OptimizerSpec(design_end=2023, validation_end=2024, ml=True)
    ctx = context(w, swing_default(), spec)
    rows = pl.DataFrame(
        {
            "date": [date(2023, 3, 1)],
            "market": ["US"],
            "security_id": [1],
            "in_universe": [True],
            "fwd5": [0.01],
        }
    )
    with pytest.raises(ml_train.TrainingError, match="too few"):
        ml_train.train(rows, ctx.splits, "fwd5", 5)
