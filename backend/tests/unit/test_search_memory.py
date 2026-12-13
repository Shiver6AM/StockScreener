"""Search memory (ADR 0022): earlier runs' best weightings carried into the next deep
search, and their trials counted by the deflated Sharpe."""

import random
from typing import Any

import numpy as np
import pytest

from stockscreener.optimize import memory
from stockscreener.optimize.checks import deflated_sharpe, expected_max_sharpe
from stockscreener.optimize.config import OptimizerSpec
from stockscreener.optimize.deep import EFFORT, EXPLORE_FLOOR, Knob, nearby, recall, schedule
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


def _mem(runs: int) -> memory.SearchMemory:
    return memory.SearchMemory(
        points=[memory.Remembered(point={"a": 1.0}, design_ic=0.05, plateau_ic=0.04)],
        runs=list(range(runs)),
    )


def test_broad_to_narrow_schedule() -> None:
    eff = EFFORT["full"]
    assert (
        schedule(eff, None)
        == schedule(eff, memory.SearchMemory())
        == (schedule(eff, None).__class__(0.0, eff.random, 0, 0))
    )
    plans = [schedule(eff, _mem(n)) for n in (1, 5, 10, 40)]
    assert [p.maturity for p in plans] == [0.1, 0.5, 1.0, 1.0]
    assert all(p.random + p.local == eff.random for p in plans)
    assert [p.local for p in plans] == sorted(p.local for p in plans)  # narrower over time
    assert plans[-1].random == round(eff.random * EXPLORE_FLOOR)  # always some exploring
    assert plans[0].memory_starts < plans[-1].memory_starts


def test_nearby_moves_one_to_three_knobs_one_step() -> None:
    ks = [Knob(k, k, "group", (0.0, 0.5, 1.0, 2.0), 1.0) for k in "abcde"]
    centre = {k: 1.0 for k in "abcde"}
    pts = nearby([centre], ks, {"a": 0.05}, 300, random.Random(1))  # noqa: S311
    assert len(pts) == 300
    moved = {k: 0 for k in "abcde"}
    for p in pts:
        diff = [k for k in p if p[k] != centre[k]]
        assert len(diff) <= 3
        for k in diff:
            assert p[k] in (0.5, 2.0)  # one step either way
            moved[k] += 1
    assert moved["a"] > max(moved[k] for k in "bcde")  # the knob that mattered moves most
    assert nearby([], ks, {}, 10, random.Random(1)) == []  # noqa: S311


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
    # one earlier run: a little of the random budget goes near its best weightings
    assert rc["maturity"] == 0.1 and rc["local"] > 0
    assert rc["random"] + rc["local"] == EFFORT["quick"].random
    # the remembered best is at least as good here (same data) as it was before
    assert rc["best_recalled_ic"] == pytest.approx(first["deep"]["memory"]["design_ic"][0], 1e-3)
    assert res["checks"]["prior_trials"] == first["checks"]["trials"]
    report = build_report(res, "Swing", __import__("datetime").date(2026, 1, 1), 40)
    assert "Search memory" in report and "in earlier runs on the same data" in report


def test_remembered_points_never_enter_the_walk_forward(first: dict[str, Any]) -> None:
    """The walk-forward picks from unguided points only: two memories with the same number
    of runs (so the same schedule) but different weightings give the same walk-forward."""
    good = memory.build([(1, first["deep"])])
    assert good is not None
    other = memory.SearchMemory(
        points=[memory.Remembered(point={"split": 0.1}, design_ic=0.0, plateau_ic=0.0)],
        runs=[1],
    )
    out = []
    for mem in (good, other):
        w = big_world()
        res = run_offline(context(w, swing_default(), _spec(seed=3, memory=mem)), w.inputs)
        assert res["deep"]["recalled"]["local"] > 0
        out.append(res["deep"])
    assert out[0]["walk_forward"] == out[1]["walk_forward"]
    assert out[0]["recalled"]["best_recalled_ic"] != out[1]["recalled"]["best_recalled_ic"]
