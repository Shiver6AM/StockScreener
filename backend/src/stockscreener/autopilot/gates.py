"""The gates a challenger passes (pure): the validation checks of its optimizer run, then
its paper record against the champion and the index, judged with a block bootstrap."""

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np

from stockscreener.scoring.catalog import NO_HISTORY_CATEGORIES
from stockscreener.scoring.config import ModelConfig

MAX_DRAWDOWN_PCT = 25.0  # the owner's tolerable drop
UNTESTED_CAP = 0.10  # news + social share of category weight (no history to test them)
MIN_PAPER_SESSIONS = 63  # about three months
MAX_PAPER_SESSIONS = 252  # a year without a result: retired
MIN_PAPER_TRADES = 5
PROMOTE_VS_CHAMPION = 0.90
PROMOTE_VS_INDEX = 0.80
REJECT_BELOW = 0.10
BLOCK = 5
DRAWS = 2000
SEED = 7


@dataclass
class GateResult:
    passed: bool
    checks: list[dict[str, Any]]
    score: float | None  # validation excess return vs the index (%/yr), for ranking
    metrics: dict[str, Any] = field(default_factory=dict)


def validation_gate(summary: Mapping[str, Any]) -> GateResult:
    """The optimizer's acceptance checks plus Autopilot's own: drawdown within the owner's
    limit and a run on the whole list (not a trial). A check that couldn't be computed fails."""
    checks = [dict(c) for c in summary.get("acceptance") or []]
    val = (summary.get("checks") or {}).get("validation") or {}
    dd = val.get("max_drawdown")
    checks.append(
        {
            "check": f"Validation drawdown no worse than -{MAX_DRAWDOWN_PCT:g}%",
            "passed": None if dd is None else bool(dd >= -MAX_DRAWDOWN_PCT),
            "value": dd,
        }
    )
    trial = (summary.get("spec") or {}).get("max_stocks")
    checks.append(
        {"check": "Run on the whole list (not a trial)", "passed": not trial, "value": trial}
    )
    passed = bool(checks) and all(c.get("passed") is True for c in checks)
    metrics = {
        k: val.get(k)
        for k in (
            "sharpe",
            "cagr",
            "max_drawdown",
            "trades",
            "excess_cagr",
            "excess_cagr_ew",
            "bench_sharpe",
            "bench_cagr",
        )
    }
    metrics["trials_total"] = summary.get("trials_total")
    return GateResult(passed, checks, val.get("excess_cagr"), metrics)


def cap_untested(config: ModelConfig, cap: float = UNTESTED_CAP) -> tuple[ModelConfig, bool]:
    """Scale news and social down so together they are at most `cap` of the category weight.
    Returns the model and whether anything changed."""
    w = {c: config.category_weight(c) for c in config.categories}
    untested = sum(v for c, v in w.items() if c in NO_HISTORY_CATEGORIES)
    tested = sum(v for c, v in w.items() if c not in NO_HISTORY_CATEGORIES)
    total = untested + tested
    if untested <= 0 or total <= 0 or untested / total <= cap + 1e-9:
        return config, False
    target = cap * tested / (1 - cap)
    k = target / untested
    out = config.model_copy(deep=True)
    for c in NO_HISTORY_CATEGORIES:
        cc = out.categories.get(c)
        if cc is not None:
            cc.weight = round(cc.weight * k, 4)
    return out, True


def untested_share(config: ModelConfig) -> float:
    w = {c: config.category_weight(c) for c in config.categories}
    total = sum(w.values())
    return sum(v for c, v in w.items() if c in NO_HISTORY_CATEGORIES) / total if total else 0.0


def prob_better(
    diffs: Sequence[float], block: int = BLOCK, draws: int = DRAWS, seed: int = SEED
) -> float | None:
    """Moving-block bootstrap: the share of resamples whose mean daily difference is above
    zero (ties count half). Blocks keep the streaks markets have; the fixed seed makes it
    repeatable."""
    x = np.asarray(diffs, dtype=float)
    n = len(x)
    if n < 2 * block:
        return None
    rng = np.random.default_rng(seed)
    nb = -(-n // block)
    starts = rng.integers(0, n - block + 1, size=(draws, nb))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(draws, -1)[:, :n]
    means = x[idx].mean(axis=1)
    eps = 1e-12  # exact ties (identical records) count half: no evidence either way
    return float((means > eps).mean() + 0.5 * (np.abs(means) <= eps).mean())


def returns(series: Sequence[tuple[date, float]]) -> dict[date, float]:
    """Daily returns keyed by the later day."""
    out: dict[date, float] = {}
    for (_, a), (d, b) in itertools.pairwise(series):
        if a > 0:
            out[d] = b / a - 1
    return out


def max_drawdown_pct(values: Sequence[float]) -> float:
    peak, mdd = 0.0, 0.0
    for v in values:
        peak = max(peak, v)
        if peak > 0:
            mdd = min(mdd, v / peak - 1)
    return mdd * 100


@dataclass
class Verdict:
    decision: str  # wait | promote | reject | retire
    reasons: list[str]
    metrics: dict[str, Any]


def paper_verdict(
    challenger: Sequence[tuple[date, float]],
    champion: Sequence[tuple[date, float]],
    index: Sequence[tuple[date, float]],
    closed_trades: int,
    as_of: date,
) -> Verdict:
    """Judge a challenger's paper record (equity by day) against the champion's account and
    the index over the days they share. Only days up to `as_of` count."""
    ch = [(d, v) for d, v in challenger if d <= as_of]
    rc, rk, ri = (
        returns(ch),
        returns([p for p in champion if p[0] <= as_of]),
        returns([p for p in index if p[0] <= as_of]),
    )
    days_k = sorted(set(rc) & set(rk))
    days_i = sorted(set(rc) & set(ri))
    p_k = prob_better([rc[d] - rk[d] for d in days_k])
    p_i = prob_better([rc[d] - ri[d] for d in days_i])
    sessions = len(ch)
    dd = max_drawdown_pct([v for _, v in ch])

    def total(r: Mapping[date, float], days: Sequence[date]) -> float | None:
        if not days:
            return None
        g = 1.0
        for d in days:
            g *= 1 + r[d]
        return (g - 1) * 100

    m = {
        "sessions": sessions,
        "closed_trades": closed_trades,
        "max_drawdown_pct": round(dd, 2),
        "return_pct": total(rc, days_k),
        "champion_return_pct": total(rk, days_k),
        "index_return_pct": total(ri, days_i),
        "prob_vs_champion": p_k,
        "prob_vs_index": p_i,
    }
    if dd < -MAX_DRAWDOWN_PCT:
        return Verdict(
            "reject", [f"Paper drawdown {dd:.1f}% is worse than -{MAX_DRAWDOWN_PCT:g}%."], m
        )
    if sessions < MIN_PAPER_SESSIONS:
        return Verdict("wait", [f"{sessions} of {MIN_PAPER_SESSIONS} paper sessions so far."], m)
    if p_k is not None and p_k < REJECT_BELOW:
        return Verdict("reject", [f"Only a {p_k:.0%} chance it beats the champion."], m)
    reasons = []
    if p_k is None or p_k < PROMOTE_VS_CHAMPION:
        reasons.append(
            f"Chance it beats the champion {_pct(p_k)} (needs {PROMOTE_VS_CHAMPION:.0%})."
        )
    if p_i is None or p_i < PROMOTE_VS_INDEX:
        reasons.append(f"Chance it beats the index {_pct(p_i)} (needs {PROMOTE_VS_INDEX:.0%}).")
    if closed_trades < MIN_PAPER_TRADES:
        reasons.append(f"{closed_trades} closed trades (needs {MIN_PAPER_TRADES}).")
    if not reasons:
        return Verdict(
            "promote",
            [
                f"Beat the champion with {_pct(p_k)} and the index with {_pct(p_i)} probability "
                f"over {sessions} sessions; drawdown {dd:.1f}%."
            ],
            m,
        )
    if sessions >= MAX_PAPER_SESSIONS:
        return Verdict("retire", [f"No clear result after {sessions} sessions.", *reasons], m)
    return Verdict("wait", reasons, m)


def _pct(p: float | None) -> str:
    return "unknown" if p is None else f"{p:.0%}"


READY_SESSIONS = 126  # about six months
READY_TRADES = 30
READY_PROB = 0.80
READY_GAP = 10.0  # paper's yearly gap vs the index may trail the backtest's by this much


def readiness(
    sessions: int,
    closed_trades: int,
    prob_vs_index: float | None,
    paper_excess_yearly: float | None,
    backtest_excess_yearly: float | None,
) -> list[dict[str, Any]]:
    """The bar for trading real money with the champion (docs/AUTOPILOT.md)."""
    consistent: bool | None = None
    if paper_excess_yearly is not None and backtest_excess_yearly is not None:
        consistent = paper_excess_yearly >= backtest_excess_yearly - READY_GAP
    return [
        {
            "check": "At least 6 months of paper trading",
            "passed": sessions >= READY_SESSIONS,
            "value": sessions,
            "target": READY_SESSIONS,
        },
        {
            "check": "At least 30 closed trades",
            "passed": closed_trades >= READY_TRADES,
            "value": closed_trades,
            "target": READY_TRADES,
        },
        {
            "check": "Beating the index beyond luck (80%+)",
            "passed": prob_vs_index is not None and prob_vs_index >= READY_PROB,
            "value": prob_vs_index,
            "target": READY_PROB,
        },
        {
            "check": "Paper results in line with the backtest",
            "passed": consistent,
            "value": paper_excess_yearly,
            "target": backtest_excess_yearly,
        },
    ]
