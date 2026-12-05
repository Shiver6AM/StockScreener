"""Research run settings, and the time splits that keep tuning, validation and the final
holdout apart."""

from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stockscreener.scoring.catalog import CATEGORIES, GROUPS
from stockscreener.scoring.config import CategoryConfig, GroupConfig, ModelConfig

Universe = Literal["sp500", "tsx60", "tsxcomp", "both"]
HORIZONS: tuple[int, ...] = (5, 10, 21, 63, 126, 252)
# What each model is judged on (sessions): swing on weeks, long-term on months
MAIN_HORIZON = {"swing": 21, "long_term": 126, "custom": 21}
Period = Literal["design", "validation", "holdout", "gap"]


class ResearchError(ValueError):
    """A problem the user can fix (shown as is)."""


class ResearchSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    universe: Universe = "sp500"
    start: date | None = None  # None = from the first price
    end: date | None = None  # None = latest data
    step: int = Field(default=5, ge=1, le=21)  # sample every `step` sessions
    horizon: int | None = Field(default=None, ge=5, le=252)  # None = by the model's horizon
    design_end: int | None = None  # last year of the tuning period (None = automatic)
    validation_end: int = 2023  # last validation year; later years are the holdout
    include_holdout: bool = False  # look at the final holdout (only once, at the very end)
    ml: bool = True  # gradient-boosted trees (slower)

    @model_validator(mode="after")
    def _check(self) -> "ResearchSpec":
        if self.start and self.end and self.start >= self.end:
            raise ValueError("start must be before end")
        if self.horizon is not None and self.horizon not in HORIZONS:
            raise ValueError(f"horizon must be one of {HORIZONS}")
        return self

    def main_horizon(self, config: ModelConfig) -> int:
        return self.horizon or MAIN_HORIZON[config.horizon]


def all_on(config: ModelConfig) -> ModelConfig:
    """The model with every category, group and signal switched on at weight 1, keeping its
    half-lives and freshness, so score() reports a reading for every signal that has data."""
    cats: dict[str, CategoryConfig] = {}
    for cat in CATEGORIES:
        groups = {
            g.key: GroupConfig(weight=1.0, half_life_days=config.group(cat, g.key).half_life_days)
            for g in GROUPS
            if g.category == cat
        }
        cats[cat] = CategoryConfig(weight=1.0, groups=groups)
    return config.model_copy(update={"categories": cats})


class Splits:
    """design (tune freely) | validation (look a few times) | holdout (look once).

    Rows within `embargo` calendar days before a boundary are marked "gap": their forward
    returns would reach into the next period (purging, López de Prado)."""

    def __init__(self, first: date, last: date, spec: ResearchSpec, embargo_sessions: int) -> None:
        self.validation_end = spec.validation_end
        if spec.design_end is not None:
            self.design_end = spec.design_end
        else:
            # 20 years of prices: tune on 2007-2019; only ~10 years: tune up to 2021
            self.design_end = 2019 if first.year <= 2010 else 2021
        self.design_end = min(self.design_end, self.validation_end - 1)
        self.embargo = timedelta(days=int(embargo_sessions * 7 / 5) + 3)
        self.first, self.last = first, last
        self.include_holdout = spec.include_holdout

    def period(self, d: date) -> Period:
        y = d.year
        if y <= self.design_end:
            return "gap" if d > date(self.design_end, 12, 31) - self.embargo else "design"
        if y <= self.validation_end:
            return "gap" if d > date(self.validation_end, 12, 31) - self.embargo else "validation"
        return "holdout"

    def describe(self) -> dict[str, object]:
        return {
            "design": f"{self.first.year}-{self.design_end}",
            "validation": f"{self.design_end + 1}-{self.validation_end}",
            "holdout": f"{self.validation_end + 1}-{self.last.year}",
            "holdout_used": self.include_holdout,
            "embargo_days": self.embargo.days,
        }
