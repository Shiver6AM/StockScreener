"""What Autopilot tries next (pure): which source a new challenger comes from, how big a
run the night allows, and the classic recipes used as starting points."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from stockscreener.research.config import all_on
from stockscreener.scoring.catalog import CATEGORIES, GROUPS
from stockscreener.scoring.config import CategoryConfig, GroupConfig, Horizon, ModelConfig

# tweak: deep search from the champion; fresh: from every indicator at weight 1, so the
# search can't narrow itself; research: a research run's suggestion, then the optimizer;
# classic: well-known recipes as starting points; ml: a machine-learning model (A3)
SOURCES = ("tweak", "fresh", "ml", "research", "classic")
WEEKEND_ONLY = frozenset({"research"})
SOURCE_LABELS = {
    "tweak": "Fine-tune the champion",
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


def next_experiment(history: Sequence[str], local: datetime) -> Experiment:
    """The source after the last one launched (in SOURCES order), skipping weekend-only
    sources on weeknights. Weeknights: quick deep runs; weekends: full runs with indicator
    settings."""
    weekend = is_weekend(local)
    last = history[-1] if history else None
    i = SOURCES.index(last) + 1 if last in SOURCES else 0
    for k in range(len(SOURCES)):
        src = SOURCES[(i + k) % len(SOURCES)]
        if weekend or src not in WEEKEND_ONLY:
            return Experiment(src, "full" if weekend else "quick", weekend)
    return Experiment("tweak", "quick", False)  # unreachable: tweak is never weekend-only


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
