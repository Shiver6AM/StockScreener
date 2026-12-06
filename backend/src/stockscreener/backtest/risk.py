"""Risk rules shared by the Backtest Lab and paper trading (pure; Autopilot A2, ADR 0017).

Everything here decides at a session's close with what is known then: the index closes up
to and including that session, the holdings' scores of that session."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from stockscreener.backtest.config import StrategyConfig


def below_average(closes: Sequence[float] | np.ndarray, days: int) -> bool | None:
    """True when the last close is below the average of the last `days` closes (itself
    included). None while there aren't enough closes yet (the rule then stays off)."""
    x = np.asarray(closes, dtype=float)[-days:]
    if len(x) < days or not np.all(np.isfinite(x)):
        return None
    return bool(x[-1] < x.mean())


@dataclass(frozen=True)
class Regime:
    """A market's state at a close: `bad` now, and whether it turned bad today."""

    bad: bool
    turned: bool


def regime(closes: Sequence[float] | np.ndarray, days: int) -> Regime:
    """From the index closes up to and including the decision session."""
    now = below_average(closes, days)
    before = below_average(closes[:-1], days) if len(closes) > 1 else None
    bad = bool(now)
    return Regime(bad, bad and not before)


def trim(held: Mapping[int, float], pct: float) -> list[int]:
    """Holdings to sell when a market turns bad: the lowest-scored `pct` percent (rounded
    up). `held` = security id -> latest score (missing scores count as the lowest)."""
    if pct <= 0 or not held:
        return []
    n = math.ceil(len(held) * pct / 100 - 1e-9)
    return [sid for _, sid in sorted((s, sid) for sid, s in held.items())][:n]


def budget(strategy: StrategyConfig, prev_equity: float, cash: float) -> float:
    """One new buy: an equal slot, at most `max_position_pct` of the account, at most the cash."""
    b = prev_equity / strategy.max_positions
    if strategy.max_position_pct is not None:
        b = min(b, prev_equity * strategy.max_position_pct / 100)
    return min(b, cash)


def sector_key(sid: int, sector: str | None) -> str:
    return sector or f"_none_{sid}"


def pick(
    ranked: Sequence[int],
    slots: int,
    strategy: StrategyConfig,
    sector_of: Mapping[int, str | None],
    already: Sequence[int],
) -> list[int]:
    """The best-ranked candidates for the free slots, at most `max_per_sector` per sector
    counting what is already held or being bought (`already`)."""
    if strategy.max_per_sector is None:
        return list(ranked[:slots])
    count: dict[str, int] = {}
    for sid in already:
        k = sector_key(sid, sector_of.get(sid))
        count[k] = count.get(k, 0) + 1
    out: list[int] = []
    for sid in ranked:
        if len(out) >= slots:
            break
        k = sector_key(sid, sector_of.get(sid))
        if count.get(k, 0) >= strategy.max_per_sector:
            continue
        count[k] = count.get(k, 0) + 1
        out.append(sid)
    return out


def may_sell_on_score(strategy: StrategyConfig, held_sessions: int) -> bool:
    return held_sessions >= strategy.min_hold_sessions


def withheld(strategy: StrategyConfig, market: str, amount: float) -> float:
    """The part of a dividend kept back as tax (US-listed stocks only)."""
    if market != "US" or strategy.us_dividend_withholding_pct <= 0:
        return 0.0
    return amount * strategy.us_dividend_withholding_pct / 100
