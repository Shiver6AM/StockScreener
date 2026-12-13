"""Walk-forward judge (ADR 0023): scores per year, verdict, gate."""

from datetime import date
from typing import Any

import numpy as np
import pytest

from stockscreener.autopilot.gates import validation_gate
from stockscreener.autopilot.service import failed_list
from stockscreener.backtest.history import ScoreSeries
from stockscreener.optimize import deep, judge
from stockscreener.optimize.config import OptimizerSpec
from stockscreener.optimize.pipeline import run_offline
from stockscreener.optimize.report import build_report, build_summary
from stockscreener.scoring.config import swing_default
from tests.optimize_helpers import big_world, context


def _series(comp: list[float], ratings: list[str]) -> ScoreSeries:
    n = len(comp)
    dates = [date(2020, 1, 1 + i) for i in range(n)]
    return ScoreSeries(
        dates,
        np.array(comp),
        np.full(n, 80),
        ratings,
        np.zeros((n, 1)),
        np.zeros((n, 1)),
        [None] * n,
    )


def test_fold_scores_carry_the_latest_sample_and_keep_buys_held_back() -> None:
    sc = _series([70, 70, 40, 70, 70], ["Buy", "Buy", "Hold", "Hold", "Buy"])
    # samples on day 2 and day 4; day 1 has none yet
    out = judge.fold_scores(
        sc, [date(2020, 1, 2), date(2020, 1, 4)], np.array([65.0, 55.0]), 60.0, 60.0
    )
    assert np.isnan(out.composite[0])
    assert out.composite[1:].tolist() == [65.0, 65.0, 55.0, 55.0]
    # day 4: the run's own series was at 70 but rated Hold (a rule held it back): no buy
    assert out.ratings == ["Hold", "Buy", "Buy", "Hold", "Hold"]
    assert out.dates == sc.dates


def _years(excess: list[float]) -> list[dict[str, Any]]:
    return [{"year": 2010 + i, "excess": e} for i, e in enumerate(excess)]


def test_verdict_and_checks() -> None:
    rules = judge.RULES["long_term"]
    good = judge.verdict(_years([3, -1, 2, 4, 1, 2]), rules)
    assert good["mean_excess"] == pytest.approx(1.83, abs=0.01)
    assert good["beat_years"] == 5 and good["enough"]
    assert [c["passed"] for c in judge.checks(good)] == [True, True, True]
    lucky = judge.verdict(_years([25, -3, -2, -4, -1, -2]), rules)  # one big year
    assert [c["passed"] for c in judge.checks(lucky)] == [True, False, False]
    few = judge.verdict(_years([3, 2]), rules)
    assert [c["passed"] for c in judge.checks(few)] == [None, None, None]
    assert "in0.0" not in good["rules"]


def _summary(judge_excess: list[float] | None, val_excess: float) -> dict[str, Any]:
    acc = [
        {"check": "Validation excess return vs the index (after costs)", "passed": val_excess > 0},
        {"check": "Validation excess return vs equal-weighted stocks", "passed": val_excess > 0},
        {"check": "Validation Sharpe at least the index's", "passed": val_excess > 0},
        {"check": "With costs doubled, Sharpe still at least the index's", "passed": False},
        {"check": "Probability of overfitting (PBO) below 0.2", "passed": True},
    ]
    wf = None
    if judge_excess is not None:
        wf = judge.verdict(_years(judge_excess), judge.RULES["swing"])
        acc += judge.checks(wf)
    val = {"excess_cagr": val_excess, "max_drawdown": -10.0, "bench_max_drawdown": -12.0}
    val["trades_per_year"] = 10.0
    return {"acceptance": acc, "checks": {"validation": val}, "judge": wf, "spec": {}}


def test_with_a_judge_the_track_record_decides() -> None:
    # 1 point behind the index on validation, but beat it in most of 12 years
    g = validation_gate(_summary([3, -1, 2, 4, 1, 2, 3, 1, -2, 2, 1, 2], -1.0))
    assert g.passed and g.tier == "index"
    info = [c for c in g.checks if c["group"] == "info"]
    assert len(info) == 4  # the validation-only goal checks are shown, not deciding
    assert g.metrics["judge_beat_years"] == "10 of 12"
    assert all(c["passed"] for c in g.checks if c["group"] != "info")
    assert "Doesn't beat the index" not in failed_list(g.checks)
    # too far behind recently
    far = validation_gate(_summary([3, -1, 2, 4, 1, 2, 3, 1, -2, 2, 1, 2], -3.0))
    assert not far.passed
    # a poor track record fails even with good validation years
    poor = validation_gate(_summary([-3, -1, 2, -4, -1, -2, 3, -1], 2.0))
    assert not poor.passed and "Doesn't beat the index" in failed_list(poor.checks)


def test_without_a_judge_the_old_goal_applies() -> None:
    g = validation_gate(_summary(None, 2.0))
    assert not g.passed  # costs doubled failed
    few = validation_gate(_summary([3, 2], 2.0))  # too few years: judge not used
    assert [c["group"] for c in few.checks if c["check"].startswith("Year by year")] == ["info"] * 3
    assert not few.passed


def test_judge_runs_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    """The small test world has one design year; with no lead-in years required it gets
    one test year (2024), enough to run the whole path."""
    monkeypatch.setattr(deep, "WF_MIN_YEARS", 0)
    spec = OptimizerSpec(
        size="quick",
        design_end=2023,
        validation_end=2024,
        random_portfolios=5,
        sample_step=2,
        horizon=5,
        deep=True,
    )
    w = big_world()
    res = run_offline(context(w, swing_default(), spec), w.inputs)
    assert "error" not in res
    wf = res["judge"]
    assert [y["year"] for y in wf["years"]] == [2024]
    assert not wf["enough"]
    assert sum(1 for a in res["acceptance"] if a["check"].startswith("Year by year")) == 3
    summ = build_summary(res, spec.model_dump(), "m", 10)
    assert summ["judge"]["years"][0]["year"] == 2024
    assert "Year by year (walk-forward judge)" in build_report(res, "m", date(2025, 1, 1), 10)
