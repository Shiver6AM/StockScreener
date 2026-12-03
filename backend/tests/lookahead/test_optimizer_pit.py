"""Look-ahead-bias suite for the optimizer (CLAUDE.md rule 1).

Everything the optimizer chooses (the weighting, the trading rules, the buy/sell cutoffs)
must depend only on the design years. Changing everything published after the last design
session must leave those choices and every design-year number exactly the same; only the
validation-year checks may change.
"""

from datetime import date
from typing import Any

import pytest

from stockscreener.optimize.pipeline import run_offline
from stockscreener.scoring.config import swing_default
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
