"""Performance statistics for an equity curve and a list of trades."""

import math
from datetime import date

import numpy as np

from stockscreener.backtest.simulate import EquityPoint, SimResult, Trade

TRADING_DAYS = 252


def _r(x: float | None, nd: int = 2) -> float | None:
    if x is None or not math.isfinite(x):
        return None
    return round(float(x), nd)


def drawdowns(values: np.ndarray) -> np.ndarray:
    """Drop from the running peak, as a fraction (0 = at a new high, -0.2 = 20% below)."""
    if values.size == 0:
        return values
    peak = np.maximum.accumulate(values)
    return values / peak - 1


def series_stats(dates: list[date], values: list[float]) -> dict[str, float | int | None]:
    """Returns in percent; Sharpe/Sortino annualised with a 0% risk-free rate."""
    v = np.asarray(values, dtype=float)
    if v.size < 2 or v[0] <= 0:
        return {
            "total_return": None,
            "cagr": None,
            "volatility": None,
            "sharpe": None,
            "sortino": None,
            "max_drawdown": None,
            "max_drawdown_days": None,
            "calmar": None,
        }
    rets = v[1:] / v[:-1] - 1
    years = max((dates[-1] - dates[0]).days / 365.25, 1 / 365.25)
    total = v[-1] / v[0] - 1
    cagr = (v[-1] / v[0]) ** (1 / years) - 1 if v[-1] > 0 else -1.0
    sd = float(rets.std(ddof=1)) if rets.size > 1 else 0.0
    downside = rets[rets < 0]
    dsd = float(np.sqrt((downside**2).mean())) if downside.size else 0.0
    dd = drawdowns(v)
    # longest stretch (calendar days) spent below a previous peak
    longest, since = 0, None
    for d, x in zip(dates, dd, strict=True):
        if x < 0:
            since = since or d
            longest = max(longest, (d - since).days)
        else:
            since = None
    max_dd = float(dd.min())
    return {
        "total_return": _r(100 * total),
        "cagr": _r(100 * cagr),
        "volatility": _r(100 * sd * math.sqrt(TRADING_DAYS)),
        "sharpe": _r(float(rets.mean()) / sd * math.sqrt(TRADING_DAYS) if sd > 0 else None),
        "sortino": _r(float(rets.mean()) / dsd * math.sqrt(TRADING_DAYS) if dsd > 0 else None),
        "max_drawdown": _r(100 * max_dd),
        "max_drawdown_days": longest,
        "calmar": _r(cagr / -max_dd if max_dd < 0 else None),
    }


def trade_stats(trades: list[Trade]) -> dict[str, float | int | None]:
    closed = [t for t in trades if t.exit_reason != "open"]
    rets = np.asarray([t.return_pct for t in closed], dtype=float)
    pnl = np.asarray([t.pnl_base for t in closed], dtype=float)
    if rets.size == 0:
        return {
            "trades": 0,
            "open_at_end": len(trades),
            "win_rate": None,
            "avg_return": None,
            "avg_win": None,
            "avg_loss": None,
            "profit_factor": None,
            "avg_hold": None,
            "best": None,
            "worst": None,
        }
    wins, losses = rets[rets > 0], rets[rets <= 0]
    gross_loss = -pnl[pnl < 0].sum()
    return {
        "trades": int(rets.size),
        "open_at_end": len(trades) - len(closed),
        "win_rate": _r(100 * wins.size / rets.size, 1),
        "avg_return": _r(float(rets.mean())),
        "avg_win": _r(float(wins.mean())) if wins.size else None,
        "avg_loss": _r(float(losses.mean())) if losses.size else None,
        "profit_factor": _r(float(pnl[pnl > 0].sum() / gross_loss)) if gross_loss > 0 else None,
        "avg_hold": _r(float(np.mean([t.hold_sessions for t in closed])), 1),
        "best": _r(float(rets.max())),
        "worst": _r(float(rets.min())),
    }


def _relative(eq: list[EquityPoint]) -> dict[str, float | None]:
    pts = [p for p in eq if p.benchmark]
    if len(pts) < 20:
        return {"beta": None, "alpha": None, "correlation": None}
    s = np.asarray([p.equity for p in pts])
    b = np.asarray([p.benchmark for p in pts], dtype=float)
    rs, rb = s[1:] / s[:-1] - 1, b[1:] / b[:-1] - 1
    var = float(rb.var(ddof=1))
    if var <= 0:
        return {"beta": None, "alpha": None, "correlation": None}
    beta = float(np.cov(rs, rb, ddof=1)[0, 1] / var)
    alpha = (float(rs.mean()) - beta * float(rb.mean())) * TRADING_DAYS
    corr = float(np.corrcoef(rs, rb)[0, 1])
    return {"beta": _r(beta), "alpha": _r(100 * alpha), "correlation": _r(corr)}


def segment(
    eq: list[EquityPoint], trades: list[Trade], start: date, end: date
) -> dict[str, object]:
    pts = [p for p in eq if start <= p.date <= end]
    seg_trades = [t for t in trades if start <= t.entry_date <= end]
    out: dict[str, object] = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "strategy": series_stats([p.date for p in pts], [p.equity for p in pts]),
        "trades": trade_stats(seg_trades),
    }
    bpts = [p for p in pts if p.benchmark]
    out["benchmark"] = series_stats([p.date for p in bpts], [p.benchmark or 0.0 for p in bpts])
    out["benchmark_ew"] = _ew_stats(pts)
    return out


def _ew_stats(pts: list[EquityPoint]) -> dict[str, float | int | None]:
    epts = [p for p in pts if p.benchmark_ew]
    return series_stats([p.date for p in epts], [p.benchmark_ew or 0.0 for p in epts])


def summary(sim: SimResult, initial: float) -> dict[str, object]:
    eq = sim.equity
    dates, values = [p.date for p in eq], [p.equity for p in eq]
    strat = series_stats(dates, values)
    bpts = [p for p in eq if p.benchmark]
    bench = series_stats([p.date for p in bpts], [p.benchmark or 0.0 for p in bpts])
    exposure = float(np.mean([p.invested / p.equity for p in eq if p.equity > 0])) if eq else 0.0
    years = max((dates[-1] - dates[0]).days / 365.25, 1 / 365.25) if eq else 1.0
    bought = sum(t.cost_base for t in sim.trades)
    avg_eq = float(np.mean(values)) if values else initial
    out: dict[str, object] = {
        "strategy": strat,
        "benchmark": bench,
        "benchmark_ew": _ew_stats(eq),
        "relative": _relative(eq),
        "trades": trade_stats(sim.trades),
        "exposure": _r(100 * exposure, 1),
        "turnover": _r(100 * bought / avg_eq / years, 0),  # % of the portfolio bought per year
        "final_equity": _r(values[-1] if values else initial),
        "initial_capital": initial,
        "costs": {**sim.costs, "total": _r(sum(sim.costs.values()))},
    }
    sc, bc = strat.get("cagr"), bench.get("cagr")
    out["excess_cagr"] = _r(sc - bc) if isinstance(sc, float) and isinstance(bc, float) else None
    ec = out["benchmark_ew"].get("cagr") if isinstance(out["benchmark_ew"], dict) else None
    out["excess_cagr_ew"] = _r(sc - ec) if isinstance(sc, float) and isinstance(ec, float) else None
    return out


def yearly(sim: SimResult) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    years = sorted({p.date.year for p in sim.equity})
    prev: EquityPoint | None = None
    for y in years:
        pts = [p for p in sim.equity if p.date.year == y]
        first = prev or pts[0]
        last = pts[-1]
        s = last.equity / first.equity - 1 if first.equity else None
        b = last.benchmark / first.benchmark - 1 if last.benchmark and first.benchmark else None
        ew = (
            last.benchmark_ew / first.benchmark_ew - 1
            if last.benchmark_ew and first.benchmark_ew
            else None
        )
        out.append(
            {
                "year": y,
                "strategy": _r(100 * s) if s is not None else None,
                "benchmark": _r(100 * b) if b is not None else None,
                "excess": _r(100 * (s - b)) if s is not None and b is not None else None,
                "benchmark_ew": _r(100 * ew) if ew is not None else None,
                "trades": sum(1 for t in sim.trades if t.entry_date.year == y),
                "partial": (y == years[0] and prev is None) or y == years[-1],
            }
        )
        prev = last
    return out


def split_date(start: date, end: date, oos_fraction: float) -> date | None:
    if oos_fraction <= 0:
        return None
    return start + (end - start) * (1 - oos_fraction)


def walk_forward(sim: SimResult, start: date, end: date, oos_fraction: float) -> dict[str, object]:
    cut = split_date(start, end, oos_fraction)
    years = yearly(sim)
    excess = [float(e) for y in years if isinstance(e := y["excess"], float) and not y["partial"]]
    out: dict[str, object] = {
        "years": years,
        "full_years": len(excess),
        "years_beating_benchmark": sum(1 for e in excess if e > 0),
    }
    if cut is not None:
        out["split_date"] = cut.isoformat()
        out["in_sample"] = segment(sim.equity, sim.trades, start, cut)
        out["out_of_sample"] = segment(sim.equity, sim.trades, cut, end)
    return out


def curve(sim: SimResult, max_points: int = 1500) -> dict[str, list[object]]:
    eq = sim.equity
    step = max(1, math.ceil(len(eq) / max_points))
    pts = eq[::step]
    if eq and pts[-1] is not eq[-1]:
        pts.append(eq[-1])
    dd = drawdowns(np.asarray([p.equity for p in pts], dtype=float))
    return {
        "dates": [p.date.isoformat() for p in pts],
        "equity": [round(p.equity, 2) for p in pts],
        "benchmark": [round(p.benchmark, 2) if p.benchmark else None for p in pts],
        "benchmark_ew": [round(p.benchmark_ew, 2) if p.benchmark_ew else None for p in pts],
        "drawdown": [round(100 * float(x), 2) for x in dd],
        "exposure": [round(100 * p.invested / p.equity, 1) if p.equity else 0 for p in pts],
        "positions": [p.positions for p in pts],
    }
