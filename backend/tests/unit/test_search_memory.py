"""Search memory (ADR 0022): earlier runs' best weightings carried into the next deep
search, and their trials counted by the deflated Sharpe."""

from typing import Any

import numpy as np
import pytest

from stockscreener.optimize import memory
from stockscreener.optimize.checks import deflated_sharpe, expected_max_sharpe
from stockscreener.optimize.config import OptimizerSpec
from stockscreener.optimize.deep import Knob, recall
from stockscreener.optimize.pipeline import run_offline
from stockscreener.optimize.report import build_report, build_summary
from stockscreener.research.report import MAX_SUMMARY_BYTES, size
from stockscreener.scoring.config import swing_default
from tests.optimize_helpers import big_world, context


def _block(points: list[tuple[dict[str, float], float, float]], **influence: float) -> Any:
    return {**memory.pack(points), "influence": influence}


def test_build_keeps_the_best_and_averages_influence() -> None:
    runs = [
        (9, {"memory": _block([({"a": 1.0, "b": 2.0}, 0.05, 0.04)], a=0.02)}),
        (8, {"memory": _block([({"a": 1.0, "b": 2.0}, 0.06, 0.05), ({"a": 0.5}, 0.03, 0.06)])}),
        (7, {"error": "No design-year rows to search on."}),
        (6, {"knobs": []}),  # a run from before the memory existed
        (5, {"memory": _block([], a=0.04, b=0.01)}),
    ]
    mem = memory.build(runs)
    assert mem is not None and mem.runs == [9, 8, 5]
    # duplicates kept once (the better plateau), best plateau first
    assert [(m.point, m.plateau_ic, m.run_id) for m in mem.points] == [
        ({"a": 0.5}, 0.06, 8),
        ({"a": 1.0, "b": 2.0}, 0.05, 8),
    ]
    assert mem.influence == {"a": 0.03, "b": 0.01}
    assert memory.build([]) is None and memory.build([(1, {"knobs": []})]) is None


def test_build_caps_points_and_runs() -> None:
    runs = [(i, {"memory": _block([({"a": float(i)}, 0.01 * i, 0.01 * i)])}) for i in range(30)]
    mem = memory.build(runs)
    assert mem is not None
    assert len(mem.runs) == memory.RUNS and mem.runs == list(range(memory.RUNS))
    assert len(mem.points) == memory.RUNS  # one each from the newest RUNS runs
    big = [(1, {"memory": _block([({"a": float(i)}, 0.01, 0.001 * i) for i in range(30)])})]
    mem = memory.build(big)
    assert mem is not None and len(mem.points) == memory.KEEP
    assert mem.points[0].point == {"a": 29.0}


def test_build_reads_design_numbers_only() -> None:
    """Validation numbers anywhere in a stored summary never change the memory."""
    block = _block([({"a": 1.0}, 0.05, 0.04), ({"a": 2.0}, 0.04, 0.03)], a=0.02)
    noisy = {
        **block,
        "validation_ic": [0.9, -0.9],
        "influence": {"a": 0.02},
    }
    deep = {"memory": block, "top": [{"validation_ic": 0.1}], "peak": {"validation_ic": 0.2}}
    other = {"memory": noisy, "top": [{"validation_ic": -0.5}], "peak": {"validation_ic": -1}}
    assert memory.build([(1, deep)]) == memory.build([(1, other)])


def test_recall_snaps_to_this_runs_grid() -> None:
    ks = [
        Knob("a", "A", "group", (0.0, 0.5, 1.0, 2.0), 1.0),
        Knob("b", "B", "group", (0.0, 1.0), 1.0),
    ]
    base = {"a": 1.0, "b": 1.0}
    assert recall({"a": 0.6, "gone": 3.0}, ks, base) == {"a": 0.5, "b": 1.0}
    assert recall({"a": 9.0, "b": 0.2}, ks, base) == {"a": 2.0, "b": 0.0}


def test_earlier_trials_raise_the_bar_for_luck() -> None:
    rng = np.random.default_rng(1)
    trials = rng.normal(0.02, 0.01, 100)
    assert expected_max_sharpe(trials, 900) > expected_max_sharpe(trials)
    r = rng.normal(0.0008, 0.01, 1500)
    plain, strict = deflated_sharpe(r, trials), deflated_sharpe(r, trials, 5000)
    assert plain is not None and strict is not None and strict < plain
    assert deflated_sharpe(r, trials, 0) == plain


def _spec(**kw: Any) -> OptimizerSpec:
    return OptimizerSpec(
        size="quick",
        design_end=2023,
        validation_end=2024,
        random_portfolios=5,
        sample_step=2,
        horizon=5,
        deep=True,
        **kw,
    )


@pytest.fixture(scope="module")
def first() -> dict[str, Any]:
    w = big_world()
    res = run_offline(context(w, swing_default(), _spec()), w.inputs)
    assert "error" not in res and "error" not in res["deep"]
    return res


def test_a_run_passes_its_memory_on(first: dict[str, Any]) -> None:
    block = first["deep"]["memory"]
    assert 0 < len(block["points"]) <= memory.REMEMBER
    assert all(len(v) == len(block["keys"]) for v in block["points"])
    assert block["influence"] and "validation" not in str(block)
    assert first["deep"]["recalled"]["points"] == 0  # nothing to recall yet
    # stored whole in summary.json, outside the size budget for the rest
    summary = build_summary(first, _spec().model_dump(mode="json"), "Swing", 40)
    assert summary["deep"]["memory"]["keys"] == block["keys"]
    rest = {**summary, "deep": {k: v for k, v in summary["deep"].items() if k != "memory"}}
    assert size(rest) <= MAX_SUMMARY_BYTES


def test_the_next_run_builds_on_it(first: dict[str, Any]) -> None:
    mem = memory.build([(1, first["deep"])])
    assert mem is not None
    w = big_world()
    spec = _spec(seed=11, memory=mem, prior_trials=first["checks"]["trials"])
    res = run_offline(context(w, swing_default(), spec), w.inputs)
    assert "error" not in res and "error" not in res["deep"]
    rc = res["deep"]["recalled"]
    assert rc["runs"] == [1] and rc["points"] == len(mem.points) and rc["starts"] >= 1
    # the remembered best is at least as good here (same data) as it was before
    assert rc["best_recalled_ic"] == pytest.approx(first["deep"]["memory"]["design_ic"][0], 1e-3)
    assert res["checks"]["prior_trials"] == first["checks"]["trials"]
    report = build_report(res, "Swing", __import__("datetime").date(2026, 1, 1), 40)
    assert "Search memory" in report and "in earlier runs on the same data" in report


def test_remembered_points_never_enter_the_walk_forward() -> None:
    """The walk-forward picks from unguided points only, so the same seed gives the same
    walk-forward with or without a memory."""
    w = big_world()
    plain = run_offline(context(w, swing_default(), _spec(seed=3)), w.inputs)
    mem = memory.build([(1, plain["deep"])])
    assert mem is not None
    w = big_world()
    again = run_offline(context(w, swing_default(), _spec(seed=3, memory=mem)), w.inputs)
    assert again["deep"]["walk_forward"] == plain["deep"]["walk_forward"]
    assert again["deep"]["recalled"]["points"] > 0
