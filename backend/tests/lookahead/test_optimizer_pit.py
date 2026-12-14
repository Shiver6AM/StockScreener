"""Look-ahead-bias suite for the optimizer (CLAUDE.md rule 1).

Everything the optimizer chooses (the weighting, the trading rules, the buy/sell cutoffs)
must depend only on the design years. Changing everything published after the last design
session must leave those choices and every design-year number exactly the same; only the
validation-year checks may change.
"""

from datetime import date
from typing import Any

import pytest

from stockscreener.optimize.config import OptimizerSpec
from stockscreener.optimize.pipeline import run_offline
from stockscreener.scoring.config import long_term_default, swing_default
from tests.backtest_helpers import perturbed
from tests.optimize_helpers import big_world, context

LAST_DESIGN_SESSION = date(2023, 12, 29)


def _design_view(res: dict[str, Any]) -> dict[str, Any]:
    w, rs = res["weights"], res["rules"]
    return {
        "chosen_weights": w["chosen"],
        "best_weights": w["best"],
        "design_ic": {k: v["design"] for k, v in w["candidates"].items()},
        "vs_current": {k: v.get("vs_current") for k, v in w["candidates"].items()},
        "entries": rs["entries"],
        "exits": rs["exits"],
        "chosen_rules": rs["chosen"],
        "design_table": rs["table"],
        "heatmaps": rs["heatmaps"],
        "design_checks": {
            k: res["checks"].get(k)
            for k in ("design", "deflated_sharpe", "pbo", "bootstrap", "current_design")
        },
        "suggested": res["suggested"].model_dump(),
        "strategy": res["strategy"].model_dump(),
    }


@pytest.fixture(scope="module")
def base() -> dict[str, Any]:
    w = big_world()
    res = run_offline(context(w, swing_default()), w.inputs)
    assert "error" not in res
    return res


@pytest.mark.parametrize("seed", [1, 2])
def test_later_data_never_changes_design_choices(base: dict[str, Any], seed: int) -> None:
    w = perturbed(big_world(), LAST_DESIGN_SESSION, seed)
    res = run_offline(context(w, swing_default()), w.inputs)
    assert "error" not in res
    assert _design_view(res) == _design_view(base)
    # the validation years did see the change (otherwise this test proves nothing)
    assert res["checks"].get("validation") != base["checks"].get("validation")


# --- the deep search (R10a) ----------------------------------------------------------


def _deep_spec(indicators: bool = False) -> OptimizerSpec:
    return OptimizerSpec(
        size="quick",
        design_end=2023,
        validation_end=2024,
        random_portfolios=5,
        sample_step=2,
        horizon=5,
        deep=True,
        deep_indicators=indicators,
    )


def _deep_design_view(res: dict[str, Any]) -> dict[str, Any]:
    d = res["deep"]
    return {
        **_design_view(res),
        "knobs": d["knobs"],
        "pairs": d["pairs"],
        "top": [{k: v for k, v in t.items() if k != "validation_ic"} for t in d["top"]],
        "current": d["current"]["design_ic"],
        "peak": [d["peak"]["design_ic"], d["peak"]["plateau_ic"]],
        "chosen": [d["chosen"]["design_ic"], d["chosen"]["changes"]],
        "evaluated": d["evaluated"],
        "walk_forward": [d["walk_forward"], d["supported"]],  # design years only
    }


# with indicators (R10b), the recomputed indicator variants must be causal too
@pytest.fixture(scope="module", params=[False, True], ids=["weights", "indicators"])
def deep_base(request: pytest.FixtureRequest) -> dict[str, Any]:
    w = big_world()
    res = run_offline(context(w, swing_default(), _deep_spec(request.param)), w.inputs)
    res["_indicators"] = request.param
    assert "error" not in res and "error" not in res["deep"]
    return res


def test_later_data_never_changes_the_deep_search(deep_base: dict[str, Any]) -> None:
    w = perturbed(big_world(), LAST_DESIGN_SESSION, 1)
    indicators = deep_base["_indicators"]
    res = run_offline(context(w, swing_default(), _deep_spec(indicators)), w.inputs)
    assert "error" not in res and "error" not in res["deep"]
    if indicators:
        assert any(k["knob"].startswith("ind:") for k in res["deep"]["knobs"])
    assert _deep_design_view(res) == _deep_design_view(deep_base)
    # validation numbers did change
    assert [t["validation_ic"] for t in res["deep"]["top"]] != [
        t["validation_ic"] for t in deep_base["deep"]["top"]
    ]


def _ml_spec() -> OptimizerSpec:
    return OptimizerSpec(
        size="quick",
        design_end=2023,
        validation_end=2024,
        random_portfolios=5,
        sample_step=2,
        horizon=5,
        ml=True,
    )


def test_later_data_never_changes_the_trained_model() -> None:
    """A3: the trees learn from the design years only. Changing everything after the last
    design session leaves the trained model (every tree, the scale, the importance) and every
    design-year choice the same."""
    w = big_world()
    base = run_offline(context(w, swing_default(), _ml_spec()), w.inputs)
    assert "error" not in base
    assert base["suggested"].ml is not None
    w2 = perturbed(big_world(), LAST_DESIGN_SESSION, 1)
    res = run_offline(context(w2, swing_default(), _ml_spec()), w2.inputs)
    assert "error" not in res
    assert res["ml"] == base["ml"]
    assert _design_view(res) == _design_view(base)
    assert res["checks"].get("validation") != base["checks"].get("validation")


def _autopilot_spec() -> OptimizerSpec:
    from stockscreener.backtest.config import StrategyConfig

    return OptimizerSpec(
        size="quick",
        design_end=2023,
        validation_end=2024,
        random_portfolios=5,
        sample_step=2,
        horizon=5,
        deep=True,
        champion=long_term_default(),
        champion_strategy=StrategyConfig(initial_capital=50_000, rebalance_every=21),
        max_trades_per_year=20,
        seed=11,
    )


def test_autopilot_runs_choose_from_design_years_only() -> None:
    """The trading-pace limit (counted on design-year trades), the champion comparison and
    the deep search's year-by-year check never let later data steer a choice."""
    w = big_world()
    base = run_offline(context(w, swing_default(), _autopilot_spec()), w.inputs)
    assert "error" not in base and base["checks"]["baseline"] == "champion"
    assert base["rules"]["max_trades_per_year"] == 20
    w2 = perturbed(big_world(), LAST_DESIGN_SESSION, 2)
    res = run_offline(context(w2, swing_default(), _autopilot_spec()), w2.inputs)
    assert "error" not in res
    assert _deep_design_view(res) == _deep_design_view(base)
    assert res["checks"].get("current_validation") != base["checks"].get("current_validation")


def test_search_memory_never_lets_later_data_steer_a_choice(
    deep_base: dict[str, Any],
) -> None:
    """ADR 0022: a run that starts from an earlier run's memory (broad to narrow) still
    chooses from the design years only, and passes on design-year numbers only."""
    from stockscreener.optimize import memory

    mem = memory.build([(1, deep_base["deep"])])
    assert mem is not None
    spec = _deep_spec(deep_base["_indicators"]).model_copy(update={"memory": mem, "seed": 5})
    w = big_world()
    base = run_offline(context(w, swing_default(), spec), w.inputs)
    assert "error" not in base and base["deep"]["recalled"]["local"] > 0
    w2 = perturbed(big_world(), LAST_DESIGN_SESSION, 3)
    res = run_offline(context(w2, swing_default(), spec), w2.inputs)
    assert "error" not in res
    assert _deep_design_view(res) == _deep_design_view(base)
    assert res["deep"]["recalled"] == base["deep"]["recalled"]
    assert res["deep"]["memory"] == base["deep"]["memory"]
    # the validation years did see the change
    assert res["checks"].get("validation") != base["checks"].get("validation")
