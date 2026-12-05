"""Turn prepared data + a simulation into the stored, JSON-ready result of a run:
performance, walk-forward split, attribution, data coverage and honest warnings."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np

from stockscreener.backtest.attribution import factor_study, trade_attribution
from stockscreener.backtest.config import BacktestSpec
from stockscreener.backtest.events import event_study
from stockscreener.backtest.history import CAT_KEYS, Prepared, PriceSeries
from stockscreener.backtest.metrics import curve, summary, walk_forward
from stockscreener.backtest.simulate import FxTable, SimResult, SimSecurity, Trade, simulate
from stockscreener.markets import MARKETS, Market, display_symbol
from stockscreener.scoring.catalog import CATEGORIES, GROUP_BY_KEY
from stockscreener.scoring.config import RATINGS, ModelConfig

COSTS_WARN = 0.1  # costs above 10% of the starting amount get a warning
MIN_TRADES = 30
SURVIVORSHIP = {
    "sp500_history": (
        "Stocks are only bought while they were in the S&P 500, using the index's real past "
        "members, including companies that later left it (see the coverage per year)."
    ),
    "sp500": (
        "Stocks are only bought while they were in the S&P 500 (using published join dates), "
        "but companies that left the index before we started tracking it aren't included. "
        "Those are often the ones that did badly, so results are probably a little too good."
    ),
    "tsx60": (
        "The TSX 60's join dates aren't published, so today's members are used for the whole "
        "test. Companies that dropped out (often after doing badly) are missing, so results "
        "are probably too good."
    ),
    "tsxcomp": (
        "The TSX Composite's join dates aren't published, so today's members are used for the "
        "whole test. Companies that dropped out (often after doing badly) are missing, so "
        "results are probably too good."
    ),
    "all": (
        "Only stocks we track today are tested. Companies that were delisted or went bankrupt "
        "earlier are missing, so results are probably too good."
    ),
    "watchlist": (
        "Your watchlists are stocks you chose today, partly with hindsight, so this test is "
        "flattered by that choice."
    ),
    "symbols": (
        "These stocks were picked today, with hindsight, so the test is flattered by that choice."
    ),
}


@dataclass
class RunContext:
    version_saved_at: datetime | None = None
    overlapping_runs: int = 0  # earlier runs of this model over overlapping dates
    names: dict[int, str] | None = None
    requested: int = 0
    membership: dict[str, object] | None = None  # S&P 500 coverage per year (R7)


def _warn(level: str, text: str) -> dict[str, str]:
    return {"level": level, "text": text}


def trade_rows(trades: list[Trade]) -> list[dict[str, object]]:
    return [
        {
            "symbol": t.symbol,
            "market": t.market,
            "currency": t.currency,
            "signal_date": t.signal_date.isoformat(),
            "entry_date": t.entry_date.isoformat(),
            "entry_price": round(t.entry_price, 4),
            "exit_date": t.exit_date.isoformat() if t.exit_date else None,
            "exit_price": round(t.exit_price, 4) if t.exit_price else None,
            "exit_reason": t.exit_reason,
            "return_pct": round(t.return_pct, 2),
            "price_return_pct": round(t.price_return_pct, 2),
            "pnl": round(t.pnl_base, 2),
            "hold_sessions": t.hold_sessions,
            "entry_score": round(t.entry_score, 1),
            "entry_rating": t.entry_rating,
            "entry_confidence": t.entry_confidence,
            "entry_categories": t.entry_categories,
            "top_driver": (
                GROUP_BY_KEY[t.entry_top_group].label if t.entry_top_group in GROUP_BY_KEY else None
            ),
        }
        for t in trades
    ]


def coverage(prepared: list[Prepared], config: ModelConfig, ctx: RunContext) -> dict[str, object]:
    years: dict[int, dict[str, list[float]]] = {}
    for p in prepared:
        s = p.scores
        for i, d in enumerate(s.dates):
            y = years.setdefault(d.year, {"conf": [], **{c: [] for c in CAT_KEYS}})
            y["conf"].append(float(s.confidence[i]))
            for j, c in enumerate(CAT_KEYS):
                y[c].append(0.0 if np.isnan(s.cat_score[i, j]) else 1.0)
    first_news = min((p.first_news for p in prepared if p.first_news), default=None)
    return {
        "securities_requested": ctx.requested or len(prepared),
        "securities_scored": sum(1 for p in prepared if p.scores.dates),
        "with_fundamentals": sum(1 for p in prepared if p.has_fundamentals),
        "first_news": first_news.isoformat() if first_news else None,
        "stock_days": sum(len(p.scores.dates) for p in prepared),
        "category_weights": {c: config.category_weight(c) for c in CAT_KEYS},
        # S&P 500 runs: real members per year and how many have prices (R7)
        "membership": (ctx.membership or {}).get("years"),
        "years": [
            {
                "year": y,
                "stock_days": len(v["conf"]),
                "avg_confidence": round(float(np.mean(v["conf"])), 1) if v["conf"] else None,
                **{c: round(100 * float(np.mean(v[c])), 1) if v[c] else None for c in CAT_KEYS},
            }
            for y, v in sorted(years.items())
        ],
    }


def warnings(
    spec: BacktestSpec,
    config: ModelConfig,
    cov: dict[str, object],
    report: dict[str, object],
    sim: SimResult | None,
    ctx: RunContext,
) -> list[dict[str, str]]:
    mem = ctx.membership or {}
    if spec.universe == "sp500" and mem.get("history"):
        out = [_warn("info", SURVIVORSHIP["sp500_history"])]
    else:
        out = [_warn("info", SURVIVORSHIP[spec.universe])]
    if mem.get("history") and mem.get("warning"):
        out.append(_warn("caution", str(mem["warning"])))
    if ctx.version_saved_at and ctx.version_saved_at.date() > spec.start:
        out.append(
            _warn(
                "caution",
                f"This model version was saved on {ctx.version_saved_at.date().isoformat()}. "
                "If you set its weights while looking at stocks over that period, the results "
                "before that date are flattered. Only the days after it are a true test.",
            )
        )
    if ctx.overlapping_runs >= 4:
        out.append(
            _warn(
                "caution",
                f"You've already run {ctx.overlapping_runs} backtests of this model over "
                "overlapping dates. When you try many settings and keep the best, it looks "
                "better than it will really be: check it on a period you haven't looked at.",
            )
        )
    fn = cov.get("first_news")
    if config.category_weight("news") > 0 and (
        fn is None or date.fromisoformat(str(fn)) > spec.start + timedelta(days=30)
    ):
        if fn:
            text = (
                f"News is only available from {fn}. Before that the news weight is shared out "
                "to the other categories, so that part of the test checks technicals and "
                "fundamentals only."
            )
        else:
            text = (
                "There's no news for these stocks in this period, so the news weight is shared "
                "out to the other categories: this test checks technicals and fundamentals only."
            )
        out.append(_warn("info", text))
    if config.category_weight("social") > 0:
        out.append(
            _warn(
                "info",
                "Reddit posts are only collected from when the app started, so in most of this "
                "period the social weight is shared out to the other categories.",
            )
        )
    yrs = cov.get("years")
    if config.category_weight("fundamental") > 0 and isinstance(yrs, list) and yrs:
        days = sum(int(y["stock_days"]) for y in yrs)
        have = sum(float(y["fundamental"] or 0) * int(y["stock_days"]) for y in yrs) / 100
        if days and have / days < 0.5:
            out.append(
                _warn(
                    "caution",
                    f"Fundamental data covered only {100 * have / days:.0f}% of stock-days, so "
                    "the fundamental part of the model barely took part.",
                )
            )
    if sim is not None:
        s = report.get("summary")
        trades = s.get("trades") if isinstance(s, dict) else None
        n = int(trades.get("trades") or 0) if isinstance(trades, dict) else 0
        if n < MIN_TRADES:
            out.append(
                _warn(
                    "caution",
                    f"Only {n} completed trades: too few to tell skill from luck. Use a longer "
                    "period or more stocks.",
                )
            )
        wf = report.get("walk_forward")
        if isinstance(wf, dict) and "in_sample" in wf:
            is_sh = wf["in_sample"]["strategy"].get("sharpe")
            oos_sh = wf["out_of_sample"]["strategy"].get("sharpe")
            if (
                isinstance(is_sh, float)
                and isinstance(oos_sh, float)
                and is_sh > 0.5
                and oos_sh < 0.5 * is_sh
            ):
                out.append(
                    _warn(
                        "caution",
                        f"Results fade in the later (out-of-sample) part: Sharpe ratio "
                        f"{is_sh:.2f} before {wf['split_date']} vs {oos_sh:.2f} after. "
                        "The settings may fit the past better than they predict.",
                    )
                )
        profits = sorted((t.pnl_base for t in sim.trades if t.pnl_base > 0), reverse=True)
        total = sum(t.pnl_base for t in sim.trades)
        if profits and total > 0 and profits[0] > 0.5 * total:
            top = max(sim.trades, key=lambda t: t.pnl_base)
            out.append(
                _warn(
                    "caution",
                    f"One trade ({top.symbol}, {top.entry_date.isoformat()}) made more than "
                    "half of the total profit; results depend heavily on it.",
                )
            )
        costs = sim.costs
        paid = sum(costs.values())
        if paid > COSTS_WARN * spec.strategy.initial_capital:
            parts = {
                "fx_fee": "currency conversion",
                "commission": "commissions",
                "slippage": "slippage",
            }
            worst = max(costs, key=lambda k: costs[k])
            tip = (
                " Most of it is the currency fee, charged on every buy and sale in the other "
                "currency: try the other base currency, a lower fee (e.g. a USD account), or "
                "fewer, longer trades."
                if worst == "fx_fee"
                else " Fewer, longer trades would cut it."
            )
            out.append(
                _warn(
                    "caution",
                    f"Trading costs took {paid:,.0f} {spec.base_currency} "
                    f"({100 * paid / spec.strategy.initial_capital:.0f}% of the starting "
                    f"amount), mostly {parts[worst]}.{tip}",
                )
            )
        if sim.fx_missing:
            out.append(
                _warn("caution", "Exchange rates were missing for part of the test (1:1 used).")
            )
    return out


def _factor_horizon(spec: BacktestSpec) -> int:
    h = spec.strategy.max_hold_sessions or 60
    return int(min(max(h, 5), 63))


def portfolio_report(
    prepared: list[Prepared],
    membership: dict[int, list[tuple[date, date | None]] | None],
    benchmarks: dict[str, PriceSeries],
    fx: FxTable,
    spec: BacktestSpec,
    config: ModelConfig,
    ctx: RunContext,
) -> dict[str, object]:
    sims = [
        SimSecurity(
            p.ref,
            display_symbol(p.ref.symbol, p.ref.market),
            p.prices,
            p.scores,
            membership.get(p.ref.id),
            p.sector,
        )
        for p in prepared
    ]
    sim = simulate(sims, benchmarks, fx, spec.strategy, spec.start, spec.end, spec.base_currency)
    bench_symbol = MARKETS[Market(sim.benchmark_market)].benchmark_symbol
    report: dict[str, object] = {
        "summary": summary(sim, spec.strategy.initial_capital),
        "curve": curve(sim),
        "walk_forward": walk_forward(sim, spec.start, spec.end, spec.oos_fraction),
        "factors": factor_study(prepared, _factor_horizon(spec)),
        "trade_attribution": trade_attribution(sim.trades),
        "trades": trade_rows(sim.trades[-5000:]),
        "benchmark": {"market": sim.benchmark_market, "symbol": bench_symbol},
        "base_currency": spec.base_currency,
    }
    cov = coverage(prepared, config, ctx)
    report["coverage"] = cov
    report["warnings"] = warnings(spec, config, cov, report, sim, ctx)
    return report


def event_report(
    prepared: list[Prepared],
    benchmarks: dict[str, PriceSeries],
    spec: BacktestSpec,
    config: ModelConfig,
    ctx: RunContext,
) -> dict[str, object]:
    study = event_study(
        prepared,
        {m: b for m, b in benchmarks.items()},
        spec.event_types,
        spec.horizons,
        spec.start,
        spec.end,
    )
    cov = coverage(prepared, config, ctx)
    report: dict[str, object] = {"events": study, "coverage": cov}
    report["warnings"] = warnings(spec, config, cov, report, None, ctx)
    return report


TM_HORIZONS = [5, 21, 63]


def time_machine_report(
    prepared: list[Prepared],
    benchmarks: dict[str, PriceSeries],
    spec: BacktestSpec,
    config: ModelConfig,
    ctx: RunContext,
) -> dict[str, object]:
    """The screener as it would have looked at the close of `spec.start`, and what each stock
    did afterwards (bought at the next open)."""
    on = spec.start
    rows: list[dict[str, Any]] = []
    for p in prepared:
        si = p.scores.index.get(on)
        if si is None:
            continue
        i = p.prices.index[on]
        rets: dict[str, float | None] = {}
        for h in TM_HORIZONS:
            if i + h < len(p.prices.dates) and p.prices.open[i + 1] > 0:
                rets[str(h)] = round(
                    100 * (float(p.prices.close[i + h]) / float(p.prices.open[i + 1]) - 1), 2
                )
            else:
                rets[str(h)] = None
        top = p.scores.top_group[si]
        rows.append(
            {
                "symbol": display_symbol(p.ref.symbol, p.ref.market),
                "name": (ctx.names or {}).get(p.ref.id, ""),
                "market": p.ref.market,
                "composite": round(float(p.scores.composite[si]), 1),
                "rating": p.scores.ratings[si],
                "confidence": int(p.scores.confidence[si]),
                "top_driver": GROUP_BY_KEY[top].label if top in GROUP_BY_KEY else None,
                "categories": {
                    c: (None if np.isnan(v) else round(float(v), 3))
                    for c, v in zip(CAT_KEYS, p.scores.cat_score[si], strict=True)
                },
                "returns": rets,
            }
        )
    rows.sort(key=lambda r: float(r["composite"]), reverse=True)

    def avg(rs: list[dict[str, Any]], h: int) -> float | None:
        vals = [float(x["returns"][str(h)]) for x in rs if x["returns"][str(h)] is not None]
        return round(float(np.mean(vals)), 2) if vals else None

    by_rating = []
    for r in reversed(RATINGS):
        rs = [x for x in rows if x["rating"] == r]
        by_rating.append(
            {
                "rating": r,
                "count": len(rs),
                "avg_returns": {str(h): avg(rs, h) for h in TM_HORIZONS},
            }
        )
    bench_rets = {}
    for m, b in benchmarks.items():
        bi = b.index.get(on)
        bench_rets[m] = {
            str(h): (
                round(100 * (float(b.close[bi + h]) / float(b.open[bi + 1]) - 1), 2)
                if bi is not None and bi + h < len(b.dates)
                else None
            )
            for h in TM_HORIZONS
        }
    cov = coverage(prepared, config, ctx)
    report: dict[str, object] = {
        "date": on.isoformat(),
        "horizons": TM_HORIZONS,
        "rows": rows,
        "by_rating": by_rating,
        "benchmarks": bench_rets,
        "coverage": cov,
        "categories": {c: CATEGORIES[c] for c in CAT_KEYS},
    }
    report["warnings"] = warnings(spec, config, cov, report, None, ctx)
    return report
