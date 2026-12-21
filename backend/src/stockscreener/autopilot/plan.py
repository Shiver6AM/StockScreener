"""What Autopilot tries next (pure): which source a new challenger comes from, how big a
run the night allows, and the classic recipes used as starting points."""

import hashlib
import json
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from stockscreener.research.config import all_on
from stockscreener.scoring.catalog import CATEGORIES, GROUPS
from stockscreener.scoring.config import CategoryConfig, GroupConfig, Horizon, ModelConfig

# tweak: deep search from the champion; lessons: from the champion, every weight set to its
# best value moved alone and tested as it is (ADR 0026); fresh: from every indicator at
# weight 1, so the search can't narrow itself; research: a research run's suggestion, then
# the optimizer; classic: well-known recipes as starting points; ml: a machine-learning
# model (A3)
SOURCES = ("tweak", "lessons", "fresh", "ml", "research", "classic")
WEEKEND_ONLY = frozenset({"research"})
SOURCE_LABELS = {
    "tweak": "Fine-tune the champion",
    "lessons": "Apply what the searches learned (each weight at its best)",
    "fresh": "Fresh search over every indicator",
    "ml": "Machine-learning model (decision trees)",
    "research": "Research run, then optimize its suggestion",
    "classic": "Classic recipe as a starting point",
}


def is_weekend(local: datetime) -> bool:
    """Friday evening to Sunday: time for full runs."""
    wd = local.weekday()
    return wd >= 5 or (wd == 4 and local.hour >= 18)


@dataclass(frozen=True)
class Experiment:
    source: str
    size: str  # quick | full
    deep_indicators: bool


def next_experiment(
    history: Sequence[str], local: datetime, skip: frozenset[str] = frozenset()
) -> Experiment | None:
    """The source after the last one launched (in SOURCES order), skipping weekend-only
    sources on weekdays and the sources in `skip` (repeats, see `repeat_of`). Every run is
    full, with indicator settings: the wider search finds more, and runs go back to back
    (see `fits`), so the time is there. None when every source is skipped."""
    weekend = is_weekend(local)
    last = history[-1] if history else None
    i = SOURCES.index(last) + 1 if last in SOURCES else 0
    for k in range(len(SOURCES)):
        src = SOURCES[(i + k) % len(SOURCES)]
        if (weekend or src not in WEEKEND_ONLY) and src not in skip:
            return Experiment(src, "full", True)
    return None


# Repeats (ADR 0025). A run whose result doesn't depend on its seed (a machine-learning run:
# the trees, the trading-rule search and the checks all use fixed seeds; a lessons run, which
# has no random points, ADR 0026) gives the same answer
# again when its inputs are the same, so it is skipped. Left out of the comparison: the seed;
# `prior_trials`, which only raises the deflated-Sharpe bar (a stricter rerun of a rejected
# run can't pass); and `memory`, which machine-learning runs don't use. Deep-search runs use
# their seed, so they always run. Data and code changes aren't in the inputs, so a repeat
# runs again once REPEAT_AFTER has passed.
REPEAT_AFTER = timedelta(days=7)
NOT_INPUTS = frozenset({"seed", "prior_trials", "memory"})


def inputs_key(spec: Mapping[str, object], snapshot: Mapping[str, object]) -> str | None:
    """A fingerprint of what decides a run's result (both as stored, JSON), or None when the
    result also depends on the run's seed."""
    if not spec.get("ml") and spec.get("deep_pick") != "lessons":
        return None
    inputs = {"spec": {k: v for k, v in spec.items() if k not in NOT_INPUTS}, "model": snapshot}
    blob = json.dumps(inputs, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


@dataclass(frozen=True)
class Finished:
    candidate_id: int
    key: str | None
    finished_at: datetime


def repeat_of(key: str | None, earlier: Sequence[Finished], now: datetime) -> Finished | None:
    """The newest finished run with the same inputs in the last REPEAT_AFTER, if any."""
    if key is None:
        return None
    same = [f for f in earlier if f.key == key and now - f.finished_at < REPEAT_AFTER]
    return max(same, key=lambda f: f.finished_at, default=None)


# Experiments run back to back, one at a time, except when they would overlap the app's own
# heavy jobs (Toronto time): the evening prices -> signals -> scores -> paper -> alerts chain
# on weekdays, Saturday's scoring and paper trading, Sunday's index-history rebuild.
# Weekday numbers: Monday 0 ... Sunday 6.
PROTECTED: tuple[tuple[frozenset[int], time, time], ...] = (
    (frozenset(range(5)), time(17, 0), time(23, 30)),
    (frozenset({5}), time(11, 15), time(13, 45)),
    (frozenset({6}), time(10, 45), time(15, 30)),
)
DEFAULT_RUN_MINUTES = 180.0  # a full run until there's a record of its own
RUN_MARGIN = 1.15  # allow for a slower run than usual
MAX_RUNS_PER_DAY = 12  # a safety cap; runs take hours, so it is rarely reached


def expected_minutes(recent: Sequence[float]) -> float:
    """How long the next run will likely take: the median of recent runs, with a margin."""
    ok = [m for m in recent if m > 0]
    base = statistics.median(ok) if ok else DEFAULT_RUN_MINUTES
    return base * RUN_MARGIN


def fits(start: datetime, minutes: float) -> bool:
    """Whether a run starting at `start` (Toronto time) and lasting `minutes` stays clear of
    every protected window."""
    end = start + timedelta(minutes=minutes)
    day = start.date()
    while day <= end.date():
        for days, a, b in PROTECTED:
            if day.weekday() not in days:
                continue
            w0 = datetime.combine(day, a, start.tzinfo)
            w1 = datetime.combine(day, b, start.tzinfo)
            if start < w1 and end > w0:
                return False
        day += timedelta(days=1)
    return True


def _recipe(
    base: ModelConfig,
    horizon: Horizon,
    description: str,
    weights: Mapping[str, Mapping[str, float]],
) -> ModelConfig:
    """`weights` = category -> {"": category weight, group: weight}; anything not named is 0."""
    cats: dict[str, CategoryConfig] = {}
    for cat in CATEGORIES:
        w = weights.get(cat, {})
        cats[cat] = CategoryConfig(
            weight=w.get("", 0.0),
            groups={
                g.key: GroupConfig(
                    weight=w.get(g.key, 0.0), half_life_days=base.group(cat, g.key).half_life_days
                )
                for g in GROUPS
                if g.category == cat
            },
        )
    return all_on(base).model_copy(
        update={"categories": cats, "horizon": horizon, "description": description}
    )


def classic_recipes(base: ModelConfig) -> list[tuple[str, ModelConfig]]:
    """Every recipe is long-term: Autopilot looks for a model to hold for months with few
    trades (costs, and a plan suited to a tax-free account), not a swing trader."""
    return [
        (
            "Momentum",
            _recipe(
                base,
                "long_term",
                "Momentum: buy what has risen most over the past year (skipping the last "
                "month), confirmed by trend and strength against the market.",
                {
                    "technical": {
                        "": 1.0,
                        "longmom": 2.0,
                        "relative": 1.5,
                        "trend": 1.0,
                        "momentum": 0.5,
                    }
                },
            ),
        ),
        (
            "Quality and value",
            _recipe(
                base,
                "long_term",
                "Quality and value: profitable, financially sound companies at reasonable "
                "prices, with a light trend filter.",
                {
                    "fundamental": {
                        "": 0.75,
                        "quality": 1.5,
                        "valuation": 1.5,
                        "growth": 0.5,
                        "balance_sheet": 1.0,
                        "insiders": 0.5,
                    },
                    "technical": {"": 0.25, "trend": 1.0},
                },
            ),
        ),
        (
            "Trend following",
            _recipe(
                base,
                "long_term",
                "Trend following: hold stocks in steady uptrends that are beating the market; "
                "step aside when the trend breaks.",
                {"technical": {"": 1.0, "trend": 2.0, "relative": 1.0, "volatility": 0.5}},
            ),
        ),
    ]


def classic_pick(base: ModelConfig, used: int) -> tuple[str, ModelConfig]:
    """The recipes in turn."""
    recipes = classic_recipes(base)
    return recipes[used % len(recipes)]
