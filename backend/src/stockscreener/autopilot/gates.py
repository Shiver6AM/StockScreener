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

MAX_DRAWDOWN_PCT = 25.0  # the owner's tolerable drop in normal markets
DRAWDOWN_MARGIN = 5.0  # in a crash: at most this many points worse than the index's own drop
MAX_TRADES_PER_YEAR = 20.0  # round trips (a buy and its sale): costs and a long-term plan
CHAMPION_MARGIN = 1.0  # %/yr a challenger must add to the champion's validation return
UNTESTED_CAP = 0.10  # news + social share of category weight (no history to test them)
MIN_PAPER_SESSIONS = 63  # about three months
MAX_PAPER_SESSIONS = 252  # a year without a result: retired
MIN_PAPER_TRADES = 5
PROMOTE_VS_CHAMPION = 0.90
PROMOTE_VS_INDEX = 0.80  # reported, and needed to be ready for real money (readiness)
REJECT_BELOW = 0.10
BLOCK = 5
DRAWS = 2000
SEED = 7

# the optimizer's checks that measure the goal (beating the index); the others say whether
# a result can be trusted
GOAL_CHECKS = frozenset(
    {
        "Validation excess return vs the index (after costs)",
        "Validation excess return vs equal-weighted stocks",
        "Validation Sharpe at least the index's",
        "With costs doubled, Sharpe still at least the index's",
    }
)


JUDGE_PREFIX = "Year by year"  # the walk-forward judge's checks (optimize/judge.py)
RECENT_SLACK = 2.0  # with the judge: validation may trail the index by at most this (%/yr)


@dataclass
class GateResult:
    passed: bool
    checks: list[dict[str, Any]]
    score: float | None  # validation excess return vs the index (%/yr), for ranking
    metrics: dict[str, Any] = field(default_factory=dict)
    # "index": beats the index; "champion": clearly beats the champion, not the index yet
    tier: str | None = None


def drawdown_limit(bench_drawdown: float | None) -> float:
    """The worst drop allowed (a positive %): the owner's limit, or in a crash the index's
    own drop plus a margin (no stock picker avoids a crash the whole market goes through)."""
    if bench_drawdown is None:
        return MAX_DRAWDOWN_PCT
    return max(MAX_DRAWDOWN_PCT, -bench_drawdown + DRAWDOWN_MARGIN)


def _beats_champion(ck: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The challenger against the champion (its model and rules) on the validation years."""
    val = ck.get("validation") or {}
    cur = ck.get("current_validation") or {}
    c2 = ck.get("validation_costs2") or {}
    a, b = val.get("cagr"), cur.get("cagr")
    gain = None if a is None or b is None else round(a - b, 2)
    sa, sb = val.get("sharpe"), cur.get("sharpe")
    c2a = c2.get("cagr")
    return [
        {
            "check": f"Beats the champion by {CHAMPION_MARGIN:g}%/yr or more on validation",
            "passed": None if gain is None else bool(gain >= CHAMPION_MARGIN),
            "value": gain,
            "group": "champion",
        },
        {
            "check": "Sharpe at least the champion's on validation",
            "passed": None if sa is None or sb is None else bool(sa >= sb),
            "value": sa,
            "group": "champion",
        },
        {
            "check": "With costs doubled, still returns more than the champion",
            "passed": None if c2a is None or b is None else bool(c2a >= b),
            "value": c2a,
            "group": "champion",
        },
    ]


def validation_gate(summary: Mapping[str, Any]) -> GateResult:
    """The optimizer's checks plus Autopilot's own. Every reliability check must pass
    (overfitting checks, drawdown against the index's, trading pace, the whole list); then
    either every goal check (beats the index) or, when the run compared with the champion,
    every champion check (a clear step up, kept even before the index is beaten). A check
    that couldn't be computed fails.

    With a walk-forward judge (ADR 0023: the search re-tuned each year and traded the next,
    over many years) the goal is its track record plus validation no more than
    `RECENT_SLACK` behind the index; the four validation-only goal checks are then shown
    (group "info") but don't decide: four years alone are too few to judge by."""
    rows = [dict(c) for c in summary.get("acceptance") or []]
    judge = [r for r in rows if str(r.get("check", "")).startswith(JUDGE_PREFIX)]
    judged = bool(judge) and all(r.get("passed") is not None for r in judge)
    for r in rows:
        if r in judge:
            r["group"] = "goal" if judged else "info"
        elif r.get("check") in GOAL_CHECKS:
            r["group"] = "info" if judged else "goal"
        else:
            r["group"] = "required"
    ck = summary.get("checks") or {}
    val = ck.get("validation") or {}
    if judged:
        ex = val.get("excess_cagr")
        rows.append(
            {
                "check": f"Validation return no more than {RECENT_SLACK:g}%/yr behind the index "
                "(recent years)",
                "passed": None if ex is None else bool(ex >= -RECENT_SLACK),
                "value": ex,
                "group": "goal",
            }
        )
    dd = val.get("max_drawdown")
    limit = drawdown_limit(val.get("bench_max_drawdown"))
    rows.append(
        {
            "check": f"Validation drawdown no worse than -{limit:g}% (the index fell "
            f"{_num(val.get('bench_max_drawdown'))}%)",
            "passed": None if dd is None else bool(dd >= -limit),
            "value": dd,
            "group": "required",
        }
    )
    if not any("trades a year" in str(r.get("check")) for r in rows):
        tpy = val.get("trades_per_year")
        rows.append(
            {
                "check": f"Validation trades a year at most {MAX_TRADES_PER_YEAR:g} (low costs)",
                "passed": None if tpy is None else bool(tpy <= MAX_TRADES_PER_YEAR),
                "value": tpy,
                "group": "required",
            }
        )
    trial = (summary.get("spec") or {}).get("max_stocks")
    rows.append(
        {
            "check": "Run on the whole list (not a trial)",
            "passed": not trial,
            "value": trial,
            "group": "required",
        }
    )
    vs_champion = ck.get("baseline") == "champion"
    if vs_champion:
        rows += _beats_champion(ck)

    def ok(group: str) -> bool:
        g = [r for r in rows if r["group"] == group]
        # the required and champion checks must exist; goal checks may not (an old run)
        return (bool(g) or group == "goal") and all(r.get("passed") is True for r in g)

    required = ok("required")
    tier = None
    if required and ok("goal"):
        tier = "index"
    elif required and vs_champion and ok("champion"):
        tier = "champion"
    metrics = {
        k: val.get(k)
        for k in (
            "sharpe",
            "cagr",
            "max_drawdown",
            "bench_max_drawdown",
            "trades",
            "trades_per_year",
            "avg_hold",
            "excess_cagr",
            "excess_cagr_ew",
            "bench_sharpe",
            "bench_cagr",
        )
    }
    cur = ck.get("current_validation") or {}
    metrics["champion_cagr"] = cur.get("cagr") if vs_champion else None
    metrics["trials_total"] = summary.get("trials_total")
    metrics["tier"] = tier
    wf = summary.get("judge") or {}
    metrics["judge_mean_excess"] = wf.get("mean_excess")
    metrics["judge_beat_years"] = (
        f"{wf.get('beat_years')} of {len(wf['years'])}" if wf.get("years") else None
    )
    return GateResult(tier is not None, rows, val.get("excess_cagr"), metrics, tier)


def _num(v: Any) -> str:
    return "?" if v is None else f"{v:g}"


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

    idx = [v for d, v in index if d <= as_of and ch and d >= ch[0][0]]
    idx_dd = max_drawdown_pct(idx) if idx else None
    limit = drawdown_limit(idx_dd)
    m = {
        "index_drawdown_pct": None if idx_dd is None else round(idx_dd, 2),
        "sessions": sessions,
        "closed_trades": closed_trades,
        "max_drawdown_pct": round(dd, 2),
        "return_pct": total(rc, days_k),
        "champion_return_pct": total(rk, days_k),
        "index_return_pct": total(ri, days_i),
        "prob_vs_champion": p_k,
        "prob_vs_index": p_i,
    }
    if dd < -limit:
        return Verdict("reject", [f"Paper drawdown {dd:.1f}% is worse than -{limit:g}%."], m)
    if sessions < MIN_PAPER_SESSIONS:
        return Verdict("wait", [f"{sessions} of {MIN_PAPER_SESSIONS} paper sessions so far."], m)
    if p_k is not None and p_k < REJECT_BELOW:
        return Verdict("reject", [f"Only a {p_k:.0%} chance it beats the champion."], m)
    reasons = []
    if p_k is None or p_k < PROMOTE_VS_CHAMPION:
        reasons.append(
            f"Chance it beats the champion {_pct(p_k)} (needs {PROMOTE_VS_CHAMPION:.0%})."
        )
    if closed_trades < MIN_PAPER_TRADES:
        reasons.append(f"{closed_trades} closed trades (needs {MIN_PAPER_TRADES}).")
    if not reasons:
        # a clear step up from the champion is promoted; beating the index is the goal,
        # reported here and required before real money (readiness)
        vs_index = (
            "and is beating the index"
            if p_i is not None and p_i >= PROMOTE_VS_INDEX
            else f"but isn't beating the index yet ({_pct(p_i)} chance)"
        )
        return Verdict(
            "promote",
            [
                f"Beat the champion with {_pct(p_k)} probability over {sessions} sessions "
                f"{vs_index}; drawdown {dd:.1f}%."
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
