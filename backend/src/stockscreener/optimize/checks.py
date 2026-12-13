"""Overfitting checks (docs/MODEL_OPTIMIZATION.md §5 step 5), on daily returns.

- Deflated Sharpe ratio (Bailey & López de Prado 2014): the probability that the chosen
  strategy's true Sharpe is above zero, after allowing for how many were tried and for fat
  tails.
- Probability of backtest overfitting, PBO (Bailey, Borwein, López de Prado & Zhu 2017), by
  combinatorially symmetric cross-validation: split the period into blocks; for every way of
  using half the blocks to pick the best setting, how often does that setting land in the
  bottom half on the other blocks?
- Bootstrap ranges (blocks of 21 sessions, so streaks are kept) and leave-one-year-out.
"""

import itertools
import math
from datetime import date
from statistics import NormalDist

import numpy as np

ANNUAL = 252
EULER = 0.5772156649
_N = NormalDist()


def sharpe(r: np.ndarray, annualize: bool = True) -> float | None:
    r = r[np.isfinite(r)]
    if r.size < 20:
        return None
    sd = float(r.std(ddof=1))
    if sd == 0:
        return None
    s = float(r.mean()) / sd
    return s * math.sqrt(ANNUAL) if annualize else s


def cagr(r: np.ndarray) -> float | None:
    r = r[np.isfinite(r)]
    if r.size < 20:
        return None
    growth = float(np.prod(1 + r))
    if growth <= 0:
        return -1.0
    return float(growth ** (ANNUAL / r.size) - 1)


def _moments(r: np.ndarray) -> tuple[float, float]:
    x = r - r.mean()
    sd = float(x.std())
    if sd == 0:
        return 0.0, 3.0
    return float((x**3).mean()) / sd**3, float((x**4).mean()) / sd**4


def expected_max_sharpe(trial_sharpes: np.ndarray, extra_trials: int = 0) -> float:
    """The best (per-period) Sharpe that luck alone would give among this many trials, plus
    `extra_trials` earlier ones on the same data (their spread taken to be like these)."""
    n = trial_sharpes.size + max(0, extra_trials)
    if trial_sharpes.size < 2:
        return 0.0
    sd = float(trial_sharpes.std(ddof=1))
    return sd * ((1 - EULER) * _N.inv_cdf(1 - 1 / n) + EULER * _N.inv_cdf(1 - 1 / (n * math.e)))


def deflated_sharpe(
    r: np.ndarray, trial_sharpes: np.ndarray, extra_trials: int = 0
) -> float | None:
    """r: the chosen strategy's daily returns; trial_sharpes: every trial's daily Sharpe;
    extra_trials: earlier runs' trials on the same data (ADR 0022)."""
    r = r[np.isfinite(r)]
    sr = sharpe(r, annualize=False)
    if sr is None:
        return None
    t = r.size
    skew, kurt = _moments(r)
    sr0 = expected_max_sharpe(trial_sharpes[np.isfinite(trial_sharpes)], extra_trials)
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr**2
    if denom <= 0:
        return None
    return _N.cdf((sr - sr0) * math.sqrt(t - 1) / math.sqrt(denom))


def pbo(returns: np.ndarray, blocks: int = 10) -> dict[str, float | int | None]:
    """returns: (sessions x settings) daily returns. Uses Sharpe as the yardstick."""
    t, n = returns.shape
    if n < 2 or t < blocks * 20:
        return {"pbo": None, "splits": 0}
    r = np.nan_to_num(returns)
    edges = np.linspace(0, t, blocks + 1).astype(int)
    sums = np.array([r[a:b].sum(0) for a, b in itertools.pairwise(edges)])
    sq = np.array([(r[a:b] ** 2).sum(0) for a, b in itertools.pairwise(edges)])
    counts = np.diff(edges).astype(float)

    def sharpes(idx: list[int]) -> np.ndarray:
        cnt = counts[idx].sum()
        m = sums[idx].sum(0) / cnt
        var = sq[idx].sum(0) / cnt - m**2
        return np.where(var > 0, m / np.sqrt(np.maximum(var, 1e-30)), -np.inf)

    logits = []
    degraded = []
    for ins in itertools.combinations(range(blocks), blocks // 2):
        oos = [i for i in range(blocks) if i not in ins]
        s_in, s_out = sharpes(list(ins)), sharpes(oos)
        best = int(np.argmax(s_in))
        rank = float((s_out < s_out[best]).sum() + 0.5 * ((s_out == s_out[best]).sum() - 1) + 1)
        w = rank / (n + 1)
        logits.append(math.log(w / (1 - w)))
        degraded.append(float(s_out[best]) - float(np.median(s_out)))
    arr = np.array(logits)
    return {
        "pbo": round(float((arr <= 0).mean()), 3),
        "splits": len(logits),
        # how far the in-sample winner sits above the median setting out of sample (per day)
        "median_edge_out": round(float(np.median(degraded)) * math.sqrt(ANNUAL), 3),
    }


def bootstrap(
    r: np.ndarray, n: int = 1000, block: int = 21, seed: int = 11
) -> dict[str, list[float] | None]:
    """5%-95% ranges for the yearly Sharpe and growth rate."""
    r = r[np.isfinite(r)]
    if r.size < block * 4:
        return {"sharpe": None, "cagr": None}
    rng = np.random.default_rng(seed)
    starts_n = r.size - block + 1
    k = math.ceil(r.size / block)
    sh, gr = [], []
    for _ in range(n):
        idx = (rng.integers(0, starts_n, k)[:, None] + np.arange(block)).ravel()[: r.size]
        s = r[idx]
        a, b = sharpe(s), cagr(s)
        if a is not None and b is not None:
            sh.append(a)
            gr.append(b)
    if not sh:
        return {"sharpe": None, "cagr": None}
    return {
        "sharpe": [round(float(np.percentile(sh, 5)), 2), round(float(np.percentile(sh, 95)), 2)],
        "cagr": [round(float(np.percentile(gr, 5)), 4), round(float(np.percentile(gr, 95)), 4)],
    }


def leave_year_out(dates: list[date], r: np.ndarray) -> dict[str, float | None]:
    """The yearly Sharpe with each calendar year left out in turn."""
    years = np.array([d.year for d in dates])
    out: dict[str, float | None] = {}
    for y in sorted(set(years.tolist())):
        s = sharpe(r[years != y])
        out[str(y)] = round(s, 2) if s is not None else None
    return out


def percentile_rank(value: float, sample: list[float]) -> float | None:
    """Share of `sample` below `value` (ties count half)."""
    if not sample:
        return None
    a = np.array(sample)
    return float(((a < value).sum() + 0.5 * (a == value).sum()) / a.size)
