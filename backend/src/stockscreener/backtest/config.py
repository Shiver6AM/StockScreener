"""Backtest settings: the trading rules (StrategyConfig) and a run request (BacktestSpec)."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stockscreener.scoring.config import RATINGS

Rating = Literal["Strong Sell", "Sell", "Hold", "Buy", "Strong Buy"]
Mode = Literal["portfolio", "event_study", "time_machine"]
Universe = Literal["all", "sp500", "tsx60", "tsxcomp", "watchlist", "symbols"]


_ENTRY: list[Rating] = ["Strong Buy", "Buy"]
_EXIT: list[Rating] = ["Sell", "Strong Sell"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StrategyConfig(_Strict):
    """Long-only rules. Decisions are made at a session's close with that day's scores and
    filled at the next session's open."""

    entry_ratings: list[Rating] = Field(default_factory=lambda: list(_ENTRY))
    min_entry_score: float | None = Field(default=None, ge=0, le=100)
    min_confidence: int = Field(default=30, ge=0, le=100)
    exit_ratings: list[Rating] = Field(default_factory=lambda: list(_EXIT))
    exit_below_score: float | None = Field(default=None, ge=0, le=100)
    max_positions: int = Field(default=10, ge=1, le=100)
    rebalance_every: int = Field(default=1, ge=1, le=63)  # look for new buys every N sessions
    stop_loss_pct: float | None = Field(default=8.0, gt=0, lt=100)
    trailing_stop_pct: float | None = Field(default=None, gt=0, lt=100)
    take_profit_pct: float | None = Field(default=None, gt=0, le=1000)
    max_hold_sessions: int | None = Field(default=20, ge=1, le=2000)
    reentry_cooldown_sessions: int = Field(default=5, ge=0, le=250)
    commission: float = Field(default=0.0, ge=0, le=100)  # per trade, in the base currency
    slippage_bps: float = Field(default=10.0, ge=0, le=500)  # each side
    fx_fee_pct: float = Field(default=0.0, ge=0, le=5)  # currency conversion, each side
    initial_capital: float = Field(default=100_000.0, gt=0, le=1e10)
    # --- risk rules (Autopilot A2, ADR 0017); all off by default ---
    # bad-market rule: while a market's index closes below its average of this many sessions,
    # no new buys in that market; on the day it turns bad, sell this share of the holdings
    # there (the lowest-scored first)
    market_filter_days: int | None = Field(default=None, ge=20, le=400)
    market_filter_sell_pct: float = Field(default=50.0, ge=0, le=100)
    # each new buy is at most this share of the account (on top of the equal slots)
    max_position_pct: float | None = Field(default=None, gt=0, le=100)
    # at most this many holdings in one sector (stocks without a sector count as their own)
    max_per_sector: int | None = Field(default=None, ge=1, le=100)
    # rating/score sells wait until a holding is this old (stops and max hold still apply):
    # fewer round trips, lower costs
    min_hold_sessions: int = Field(default=0, ge=0, le=250)
    # tax withheld on US-listed stocks' dividends (15 in a TFSA; 0 in an RRSP or for US
    # accounts)
    us_dividend_withholding_pct: float = Field(default=0.0, ge=0, le=50)

    @field_validator("entry_ratings")
    @classmethod
    def _some_entry(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("pick at least one rating to buy on")
        return sorted(set(v), key=RATINGS.index)

    @field_validator("exit_ratings")
    @classmethod
    def _sorted(cls, v: list[str]) -> list[str]:
        return sorted(set(v), key=RATINGS.index)

    @model_validator(mode="after")
    def _no_overlap(self) -> "StrategyConfig":
        both = set(self.entry_ratings) & set(self.exit_ratings)
        if both:
            raise ValueError(f"a rating can't be both a buy and a sell rule: {sorted(both)}")
        return self


def default_strategy(horizon: str) -> StrategyConfig:
    if horizon == "long_term":
        return StrategyConfig(
            max_positions=20,
            rebalance_every=5,
            stop_loss_pct=25.0,
            max_hold_sessions=378,  # ~18 months
            reentry_cooldown_sessions=20,
        )
    return StrategyConfig(
        exit_ratings=["Hold", "Sell", "Strong Sell"],
        max_positions=10,
        rebalance_every=1,
        stop_loss_pct=8.0,
        max_hold_sessions=20,
    )


HORIZONS = [1, 5, 10, 20, 60]
MAX_SYMBOLS = 50


class BacktestSpec(_Strict):
    mode: Mode = "portfolio"
    name: str | None = Field(default=None, max_length=120)
    profile_id: int
    version_id: int | None = None  # default: the model's latest version
    universe: Universe = "sp500"
    symbols: list[str] = Field(default_factory=list, max_length=MAX_SYMBOLS)
    start: date
    end: date
    base_currency: Literal["CAD", "USD"] = "CAD"
    strategy: StrategyConfig = Field(default_factory=StrategyConfig)
    oos_fraction: float = Field(default=0.3, ge=0, le=0.9)
    event_types: list[str] = Field(default_factory=list, max_length=20)
    horizons: list[int] = Field(default_factory=lambda: list(HORIZONS), max_length=8)

    @field_validator("horizons")
    @classmethod
    def _horizons(cls, v: list[int]) -> list[int]:
        if not v or any(h < 1 or h > 250 for h in v):
            raise ValueError("horizons must be 1..250 sessions")
        return sorted(set(v))

    @model_validator(mode="after")
    def _check(self) -> "BacktestSpec":
        if self.mode == "time_machine":
            self.end = self.start
        elif self.end <= self.start:
            raise ValueError("the end date must be after the start date")
        if self.universe == "symbols" and not self.symbols:
            raise ValueError("list at least one symbol")
        if self.mode == "event_study" and not self.event_types:
            raise ValueError("pick at least one event to study")
        return self
