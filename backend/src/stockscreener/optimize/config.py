"""Optimizer settings and the search grids."""

import itertools
from dataclasses import dataclass, replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stockscreener.backtest.config import StrategyConfig, default_strategy
from stockscreener.optimize.memory import SearchMemory
from stockscreener.research.config import HORIZONS, MAIN_HORIZON, ResearchSpec
from stockscreener.scoring.config import ModelConfig

Universe = Literal["sp500", "tsx60", "tsxcomp"]
Size = Literal["quick", "full"]


class OptimizerSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    universe: Universe = "sp500"
    size: Size = "full"  # quick: 16 grid + cutoff settings, full: 108 + cutoffs
    base_currency: Literal["CAD", "USD"] = "CAD"
    research_run_id: int | None = None  # include that run's suggested weights as a candidate
    horizon: int | None = Field(default=None, ge=5, le=252)  # IC horizon; None = by the model
    design_end: int | None = None
    validation_end: int = 2023
    sample_step: int = Field(default=5, ge=1, le=21)
    commission: float = Field(default=0.0, ge=0, le=100)
    slippage_bps: float = Field(default=10.0, ge=0, le=500)
    fx_fee_pct: float = Field(default=0.0, ge=0, le=5)
    random_portfolios: int = Field(default=100, ge=0, le=1000)
    # a trial on a spread of this many stocks (minutes instead of hours); None = all
    max_stocks: int | None = Field(default=None, ge=10, le=1000)
    # R10a: also search thousands of weightings inside technical and fundamental
    # (docs/MODEL_OPTIMIZATION.md §12); `size` sets how many
    deep: bool = False
    # R10b: also try other indicator settings (RSI length, MACD lengths, ...) in the deep
    # search; turns the deep search on
    deep_indicators: bool = False
    # tax withheld on US dividends in the simulations (15 = a TFSA; A2)
    us_dividend_withholding_pct: float = Field(default=0.0, ge=0, le=50)
    # A3: train a machine-learning model (gradient-boosted trees) on the design years and
    # test it instead of searching weights (the deep search is then off)
    ml: bool = False
    # Autopilot: the champion (model and its trading rules) the checks compare with, instead
    # of the starting model with the default rules
    champion: ModelConfig | None = None
    champion_strategy: StrategyConfig | None = None
    # trading pace: rules that make more round trips (a buy and its sale) a year than this on
    # the design years aren't chosen; None = no limit
    max_trades_per_year: float | None = Field(default=None, ge=1, le=1000)
    # how the deep search chooses: "plateau" = search widely, then move part of the way;
    # "lessons" = every knob at its best value moved alone, tested as it is (ADR 0026)
    deep_pick: Literal["plateau", "lessons"] = "plateau"
    # the deep search's random points (Autopilot varies it so no two runs are the same)
    seed: int = Field(default=7, ge=0)
    # Autopilot's search memory (ADR 0022): the best weightings earlier runs on the same data
    # found, and how much each knob moved results there (design years only)
    memory: SearchMemory | None = None
    # strategy backtests earlier runs compared on the same data: the deflated-Sharpe check
    # counts them with this run's, so the bar for luck rises as the search tries more
    prior_trials: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check(self) -> "OptimizerSpec":
        if self.horizon is not None and self.horizon not in HORIZONS:
            raise ValueError(f"horizon must be one of {HORIZONS}")
        if self.ml:
            self.deep = self.deep_indicators = False
        if self.deep_indicators:
            self.deep = True
        return self

    def main_horizon(self, config: ModelConfig) -> int:
        return self.horizon or MAIN_HORIZON[config.horizon]

    def research_spec(self) -> ResearchSpec:
        """For the shared time splits (the holdout is never used here: R6 is not built)."""
        return ResearchSpec(design_end=self.design_end, validation_end=self.validation_end)


@dataclass(frozen=True)
class Rules:
    """One point of the trading-rules grid."""

    positions: int
    rebalance: int
    stop: float | None
    max_hold: int
    entry: float  # buy when the score is at least this (the Buy cutoff)
    exit: float  # sell when the score falls below this (the Sell cutoff)
    # risk rules tried after the cutoffs (A2, ADR 0017); off = None / 0
    market_filter: int | None = None  # bad-market rule: index below its N-session average
    sector_cap: int | None = None  # at most this many holdings per sector
    min_hold: int = 0  # score sells wait this many sessions

    def key(self) -> str:
        stop = "none" if self.stop is None else f"{self.stop:g}"
        key = (
            f"pos{self.positions}_reb{self.rebalance}_stop{stop}_hold{self.max_hold}"
            f"_in{self.entry:.1f}_out{self.exit:.1f}"
        )
        if self.market_filter:
            key += f"_mkt{self.market_filter}"
        if self.sector_cap:
            key += f"_sec{self.sector_cap}"
        if self.min_hold:
            key += f"_min{self.min_hold}"
        return key

    def overlays(self) -> list[str]:
        out = []
        if self.market_filter:
            out.append(f"bad-market rule ({self.market_filter}-day average)")
        if self.sector_cap:
            out.append(f"at most {self.sector_cap} per sector")
        if self.min_hold:
            out.append(f"hold at least {self.min_hold} days before a score sell")
        return out

    def strategy(
        self, spec: OptimizerSpec, horizon: str, cost_factor: float = 1.0
    ) -> StrategyConfig:
        return StrategyConfig.model_validate(
            {
                **default_strategy(horizon).model_dump(),
                "entry_ratings": ["Buy", "Strong Buy"],
                "min_entry_score": self.entry,
                "exit_ratings": [],
                "exit_below_score": self.exit,
                "min_confidence": 0,  # the model's own confidence rule already applies
                "max_positions": self.positions,
                "rebalance_every": self.rebalance,
                "stop_loss_pct": self.stop,
                "trailing_stop_pct": None,
                "take_profit_pct": None,
                "max_hold_sessions": self.max_hold,
                "market_filter_days": self.market_filter,
                "max_per_sector": self.sector_cap,
                "min_hold_sessions": self.min_hold,
                "us_dividend_withholding_pct": spec.us_dividend_withholding_pct,
                "initial_capital": _capital(spec),
                # (capped at StrategyConfig's limits when costs are doubled)
                "commission": min(spec.commission * cost_factor, 100.0),
                "slippage_bps": min(spec.slippage_bps * cost_factor, 500.0),
                "fx_fee_pct": min(spec.fx_fee_pct * cost_factor, 5.0),
            }
        )


def _capital(spec: OptimizerSpec) -> float:
    """The champion's cash when comparing with it (a fixed commission weighs more on a small
    account), else the default."""
    if spec.champion_strategy is not None:
        return spec.champion_strategy.initial_capital
    return float(StrategyConfig.model_fields["initial_capital"].default)


# Each axis in order, so "neighbours" are one step apart on one axis
AXES: dict[str, dict[str, dict[Size, tuple[object, ...]]]] = {
    "swing": {
        "positions": {"quick": (10, 20), "full": (10, 20, 30)},
        "rebalance": {"quick": (1, 5), "full": (1, 5, 21)},
        "stop": {"quick": (None, 10.0), "full": (None, 10.0, 20.0)},
        "max_hold": {"quick": (20, 63), "full": (20, 63, 126, 252)},
    },
    # long-term: few trades with low costs (a fixed commission on each trade, currency
    # conversion on US stocks): a few large holdings, reviews every month or quarter
    "long_term": {
        "positions": {"quick": (10, 15), "full": (10, 15, 20)},
        "rebalance": {"quick": (21, 63), "full": (5, 21, 63)},
        "stop": {"quick": (None, 25.0), "full": (None, 20.0, 30.0)},
        "max_hold": {"quick": (252, 378), "full": (126, 252, 378, 504)},
    },
}
ENTRY_QUANTILES = (0.80, 0.90, 0.95)  # top 20% / 10% / 5% of scores
EXIT_QUANTILES = (0.50, 0.70)  # sell when a stock drops out of the top half / top 30%


def rule_axes(horizon: str, size: Size) -> dict[str, tuple[object, ...]]:
    grid = AXES["long_term" if horizon == "long_term" else "swing"]
    return {k: v[size] for k, v in grid.items()}


def rule_grid(horizon: str, size: Size, entry: float, exit: float) -> list[Rules]:
    axes = rule_axes(horizon, size)
    out = []
    for pos, reb, stop, hold in itertools.product(*axes.values()):
        out.append(
            Rules(int(pos), int(reb), stop if stop is None else float(stop), int(hold), entry, exit)  # type: ignore[call-overload,arg-type]
        )
    return out


MARKET_FILTER_DAYS = 200
MIN_HOLD = {"swing": 10, "long_term": 63}  # sessions before a score sell (about 3 months)
OVERLAY_MARGIN = 0.05  # a risk rule is kept only if it adds this much design Sharpe


def overlay_grid(current: Rules, horizon: str = "swing") -> list[Rules]:
    """The chosen rules with each combination of the risk rules (bad-market rule, sector
    limit, minimum hold), the plain rules first."""
    cap = max(2, current.positions // 4)
    min_hold = MIN_HOLD["long_term" if horizon == "long_term" else "swing"]
    out = []
    for mkt in (None, MARKET_FILTER_DAYS):
        for sec in (None, cap):
            for hold in (0, min_hold):
                out.append(replace(current, market_filter=mkt, sector_cap=sec, min_hold=hold))
    return out


def cutoff_grid(current: Rules, entries: list[float], exits: list[float]) -> list[Rules]:
    """Buy/sell cutoffs around the chosen rules (the sell cutoff stays below the buy one)."""
    out = []
    for e in entries:
        for x in exits:
            if x < e:
                out.append(
                    Rules(
                        current.positions,
                        current.rebalance,
                        current.stop,
                        current.max_hold,
                        round(e, 2),
                        round(x, 2),
                    )
                )
    return out
