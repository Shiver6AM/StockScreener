"""Event studies: what happened to prices after a kind of event (a chart pattern, an earnings
surprise, a stock being upgraded to Strong Buy...). Each occurrence is "bought" at the next
session's open (the event is only known at the close) and measured at the close h sessions
later, against the market's benchmark over the same days."""

from datetime import date

import numpy as np

from stockscreener.backtest.history import EventHit, Prepared, PriceSeries, ScoreSeries
from stockscreener.markets import display_symbol
from stockscreener.scoring.catalog import catalog_by_type

RATING_PREFIX = "rating:"


def rating_events(scores: ScoreSeries) -> list[EventHit]:
    """A day the rating changed, e.g. 'rating:Strong Buy' (the first scored day isn't one)."""
    out = []
    for i in range(1, len(scores.dates)):
        if scores.ratings[i] != scores.ratings[i - 1]:
            out.append(
                EventHit(
                    f"{RATING_PREFIX}{scores.ratings[i]}",
                    scores.dates[i],
                    float(scores.composite[i] - 50) / 50,
                )
            )
    return out


def event_label(event_type: str) -> str:
    if event_type.startswith(RATING_PREFIX):
        return f"Rating changed to {event_type[len(RATING_PREFIX) :]}"
    e = catalog_by_type().get(event_type)
    return e.label if e else event_type


def _fwd(prices: PriceSeries, d: date, h: int) -> tuple[date, float] | None:
    i = prices.index.get(d)
    if i is None or i + h >= len(prices.dates) or i + 1 >= len(prices.dates):
        return None
    entry = float(prices.open[i + 1])
    if entry <= 0:
        return None
    return prices.dates[i + 1], float(prices.close[i + h]) / entry - 1


def _bench_ret(bench: PriceSeries | None, entry: date, exit_: date) -> float | None:
    if bench is None:
        return None
    i, j = bench.index.get(entry), bench.index.get(exit_)
    if i is None or j is None or bench.open[i] <= 0:
        return None
    return float(bench.close[j]) / float(bench.open[i]) - 1


def _stats(rets: list[float], excess: list[float]) -> dict[str, float | int | None]:
    if not rets:
        return {"n": 0, "mean": None, "median": None, "hit_rate": None, "mean_excess": None}
    a = np.asarray(rets)
    return {
        "n": len(rets),
        "mean": round(100 * float(a.mean()), 3),
        "median": round(100 * float(np.median(a)), 3),
        "hit_rate": round(100 * float((a > 0).mean()), 1),
        "mean_excess": round(100 * float(np.mean(excess)), 3) if excess else None,
    }


def event_study(
    prepared: list[Prepared],
    benchmarks: dict[str, PriceSeries | None],
    event_types: list[str],
    horizons: list[int],
    start: date,
    end: date,
    recent: int = 50,
) -> dict[str, object]:
    wanted = set(event_types)
    # (event type, direction) -> occurrences
    occ: dict[tuple[str, int], list[tuple[Prepared, EventHit]]] = {}
    for p in prepared:
        hits = [e for e in p.events if e.signal_type in wanted]
        if any(t.startswith(RATING_PREFIX) for t in wanted):
            hits += [e for e in rating_events(p.scores) if e.signal_type in wanted]
        for e in hits:
            if not (start <= e.date <= end) or e.score == 0:
                continue
            direction = 0 if e.signal_type.startswith(RATING_PREFIX) else (1 if e.score > 0 else -1)
            occ.setdefault((e.signal_type, direction), []).append((p, e))
    rows = []
    for (etype, direction), items in sorted(occ.items(), key=lambda kv: (kv[0][0], -kv[0][1])):
        per_h = []
        for h in horizons:
            rets, excess = [], []
            for p, e in items:
                f = _fwd(p.prices, e.date, h)
                if f is None:
                    continue
                rets.append(f[1])
                exit_date = p.prices.dates[p.prices.index[e.date] + h]
                b = _bench_ret(benchmarks.get(p.ref.market), f[0], exit_date)
                if b is not None:
                    excess.append(f[1] - b)
            per_h.append({"h": h, **_stats(rets, excess)})
        latest = sorted(items, key=lambda x: x[1].date, reverse=True)[:recent]
        recent_rows = []
        for p, e in latest:
            entry = _fwd(p.prices, e.date, 1)
            recent_rows.append(
                {
                    "symbol": display_symbol(p.ref.symbol, p.ref.market),
                    "date": e.date.isoformat(),
                    "entry_date": entry[0].isoformat() if entry else None,
                    "score": round(e.score, 3),
                    "returns": {
                        str(h): (round(100 * f[1], 2) if (f := _fwd(p.prices, e.date, h)) else None)
                        for h in horizons
                    },
                }
            )
        label = event_label(etype)
        if direction:
            label += " (bullish)" if direction > 0 else " (bearish)"
        rows.append(
            {
                "event_type": etype,
                "direction": direction,
                "label": label,
                "count": len(items),
                "horizons": per_h,
                "recent": recent_rows,
            }
        )
    return {"types": rows, "horizons": horizons}
