"""Which parts of the model actually predicted returns.

- Information coefficient (IC): on sample days, rank all stocks by a part of the score (the
  composite, a category, a group) and by what they returned over the next `horizon`
  sessions (bought at the next open). The rank correlation of the two is that day's IC; its
  average says how useful the part was (0 = no better than chance, 0.05 is already decent).
  Sample days are `step` sessions apart but returns span `horizon` sessions, so neighbouring
  ICs share days; the t-stat uses Newey-West errors so that overlap doesn't inflate it.
- Returns by rating: the average next-`horizon` return of stocks in each rating.
- Trades by top driver: how trades did, grouped by the group that pushed the score most when
  each trade was entered, and by whether each category was positive at entry.
"""

import math
from datetime import date

import numpy as np

from stockscreener.backtest.history import CAT_KEYS, GROUP_KEYS, Prepared
from stockscreener.backtest.simulate import Trade
from stockscreener.scoring.catalog import CATEGORIES, GROUP_BY_KEY
from stockscreener.scoring.config import RATINGS

MIN_NAMES = 8


def _rank(x: np.ndarray) -> np.ndarray:
    """Ranks with ties averaged."""
    order = np.argsort(x, kind="mergesort")
    ranks = np.empty(len(x), dtype=float)
    ranks[order] = np.arange(len(x), dtype=float)
    _, inv, counts = np.unique(x, return_inverse=True, return_counts=True)
    sums = np.zeros(len(counts))
    np.add.at(sums, inv, ranks)
    return (sums / counts)[inv]


def overlap_lags(horizon: int, step: int) -> int:
    """How many neighbouring samples share days with each one."""
    return max(0, math.ceil(horizon / step) - 1)


def newey_west_t(vals: np.ndarray, lags: int) -> float | None:
    """t-stat of the mean with Newey-West (Bartlett) standard errors."""
    n = vals.size
    if n < 3:
        return None
    x = vals - vals.mean()
    var = float(x @ x) / n
    for lag in range(1, min(lags, n - 1) + 1):
        var += 2 * (1 - lag / (lags + 1)) * float(x[lag:] @ x[:-lag]) / n
    if var <= 0:
        return None
    return float(vals.mean()) / math.sqrt(var / n)


def spearman(a: np.ndarray, b: np.ndarray) -> float | None:
    if len(a) < 3:
        return None
    ra, rb = _rank(a), _rank(b)
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def _fwd(p: Prepared, d: date, h: int) -> float | None:
    i = p.prices.index.get(d)
    if i is None or i + h >= len(p.prices.dates):
        return None
    entry = float(p.prices.open[i + 1])
    return float(p.prices.close[i + h]) / entry - 1 if entry > 0 else None


def factor_study(
    prepared: list[Prepared], horizon: int, step: int = 5, start: date | None = None
) -> dict[str, object]:
    all_days = sorted({d for p in prepared for d in p.scores.dates if start is None or d >= start})
    sample = all_days[::step]
    names = ["composite", *[f"cat:{c}" for c in CAT_KEYS], *[f"grp:{g}" for g in GROUP_KEYS]]
    ics: dict[str, list[float]] = {n: [] for n in names}
    by_rating: dict[str, list[float]] = {r: [] for r in RATINGS}
    spreads: list[float] = []
    for d in sample:
        rows: list[tuple[float, float, np.ndarray, np.ndarray, str]] = []
        for p in prepared:
            si = p.scores.index.get(d)
            if si is None:
                continue
            f = _fwd(p, d, horizon)
            if f is None:
                continue
            rows.append(
                (
                    f,
                    float(p.scores.composite[si]),
                    p.scores.cat_score[si],
                    p.scores.grp_points[si],
                    p.scores.ratings[si],
                )
            )
        if len(rows) < MIN_NAMES:
            continue
        fwd = np.asarray([r[0] for r in rows])
        # de-mean by day so the market's overall move doesn't dominate the rating averages
        excess = fwd - fwd.mean()
        for r, x in zip(rows, excess, strict=True):
            by_rating[r[4]].append(float(x))
        comp = np.asarray([r[1] for r in rows])
        ic = spearman(comp, fwd)
        if ic is not None:
            ics["composite"].append(ic)
        q = max(1, len(rows) // 5)
        order = np.argsort(comp)
        spreads.append(float(fwd[order[-q:]].mean() - fwd[order[:q]].mean()))
        cats = np.vstack([r[2] for r in rows])
        grps = np.vstack([r[3] for r in rows])
        for j, c in enumerate(CAT_KEYS):
            col = cats[:, j]
            ok = np.isfinite(col)
            if ok.sum() >= MIN_NAMES and (ic := spearman(col[ok], fwd[ok])) is not None:
                ics[f"cat:{c}"].append(ic)
        for j, g in enumerate(GROUP_KEYS):
            col = grps[:, j]
            ok = np.isfinite(col)
            if ok.sum() >= MIN_NAMES and (ic := spearman(col[ok], fwd[ok])) is not None:
                ics[f"grp:{g}"].append(ic)

    lags = overlap_lags(horizon, step)

    def stat(vals: list[float]) -> dict[str, float | int | None]:
        if not vals:
            return {"mean_ic": None, "t_stat": None, "positive_share": None, "days": 0}
        a = np.asarray(vals)
        t = newey_west_t(a, lags)
        return {
            "mean_ic": round(float(a.mean()), 4),
            "t_stat": round(t, 2) if t is not None else None,
            "positive_share": round(100 * float((a > 0).mean()), 1),
            "days": int(a.size),
        }

    parts = []
    for n in names:
        kind, _, key = n.partition(":")
        if kind == "composite":
            label, category = "Composite score", None
        elif kind == "cat":
            label, category = CATEGORIES[key], key
        else:
            gdef = GROUP_BY_KEY[key]
            label, category = gdef.label, gdef.category
        parts.append(
            {
                "key": n,
                "kind": kind if kind != "cat" else "category",
                "label": label,
                "category": category,
                **stat(ics[n]),
            }
        )
    return {
        "horizon": horizon,
        "sample_days": len(sample),
        "t_stat_method": f"Newey-West, {lags} lags (samples every {step} sessions)",
        "parts": parts,
        "by_rating": [
            {
                "rating": r,
                "observations": len(by_rating[r]),
                "avg_excess_return": (
                    round(100 * float(np.mean(by_rating[r])), 3) if by_rating[r] else None
                ),
            }
            for r in reversed(RATINGS)
        ],
        "top_minus_bottom": round(100 * float(np.mean(spreads)), 3) if spreads else None,
    }


def trade_attribution(trades: list[Trade]) -> dict[str, object]:
    closed = [t for t in trades if t.exit_reason is not None]
    groups: dict[str, list[Trade]] = {}
    for t in closed:
        groups.setdefault(t.entry_top_group or "none", []).append(t)

    def agg(ts: list[Trade]) -> dict[str, float | int | None]:
        if not ts:
            return {"trades": 0, "win_rate": None, "avg_return": None, "pnl": 0.0}
        r = np.asarray([t.return_pct for t in ts])
        return {
            "trades": len(ts),
            "win_rate": round(100 * float((r > 0).mean()), 1),
            "avg_return": round(float(r.mean()), 2),
            "pnl": round(sum(t.pnl_base for t in ts), 2),
        }

    by_group = [
        {
            "group": g,
            "label": GROUP_BY_KEY[g].label if g in GROUP_BY_KEY else "No clear driver",
            **agg(ts),
        }
        for g, ts in groups.items()
    ]
    by_group.sort(key=lambda x: x["trades"], reverse=True)  # type: ignore[arg-type, return-value]
    by_category = []
    for c in CAT_KEYS:
        pos = [t for t in closed if (t.entry_categories.get(c) or 0) > 0]
        neg = [t for t in closed if (t.entry_categories.get(c) or 0) < 0]
        missing = [t for t in closed if t.entry_categories.get(c) is None]
        by_category.append(
            {
                "category": c,
                "label": CATEGORIES[c],
                "positive": agg(pos),
                "negative": agg(neg),
                "no_data": len(missing),
            }
        )
    return {"by_top_group": by_group, "by_category": by_category}
