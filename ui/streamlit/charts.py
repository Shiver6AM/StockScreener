"""Plotly chart for the stock page (pure function of the API's /chart payload)."""

from typing import Any

import plotly.graph_objects as go
from plotly.subplots import make_subplots

UP, DOWN, NEUTRAL = "#16a34a", "#dc2626", "#64748b"


def build_chart(
    data: dict[str, Any],
    overlays: set[str],
    show_events: bool = True,
    show_candles: bool = False,
) -> go.Figure:
    """Price (candles + overlays + event markers), volume, RSI and MACD panels."""
    d, ind = data["dates"], data["indicators"]
    fig = make_subplots(
        rows=4,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.02,
        row_heights=[0.55, 0.13, 0.16, 0.16],
    )
    fig.add_trace(
        go.Candlestick(
            x=d,
            open=data["open"],
            high=data["high"],
            low=data["low"],
            close=data["close"],
            name="Price",
            increasing_line_color=UP,
            decreasing_line_color=DOWN,
            showlegend=False,
        ),
        row=1,
        col=1,
    )
    lines = {
        "sma_20": ("SMA 20", "#f59e0b"),
        "sma_50": ("SMA 50", "#2563eb"),
        "sma_200": ("SMA 200", "#7c3aed"),
    }
    for key, (label, color) in lines.items():
        if key in overlays:
            fig.add_trace(
                go.Scatter(x=d, y=ind[key], name=label, line={"color": color, "width": 1.4}),
                row=1,
                col=1,
            )
    if "bollinger" in overlays:
        for key, label in (("bb_upper", "Bollinger upper"), ("bb_lower", "Bollinger lower")):
            fig.add_trace(
                go.Scatter(
                    x=d,
                    y=ind[key],
                    name=label,
                    line={"color": NEUTRAL, "width": 1, "dash": "dot"},
                ),
                row=1,
                col=1,
            )

    # Event markers: bullish below the bar, bearish above it.
    by_date = dict(zip(d, zip(data["low"], data["high"], strict=True), strict=True))
    groups: dict[tuple[int, bool], dict[str, list[Any]]] = {}
    for e in data.get("events", []):
        is_candle = e["event"].startswith("candle.")
        if (is_candle and not show_candles) or (not is_candle and not show_events):
            continue
        if e["direction"] == 0 or e["date"] not in by_date:
            continue
        low, high = by_date[e["date"]]
        g = groups.setdefault((e["direction"], is_candle), {"x": [], "y": [], "text": []})
        g["x"].append(e["date"])
        g["y"].append(low * 0.985 if e["direction"] > 0 else high * 1.015)
        g["text"].append(
            e["label"] + (f"<br><i>{e['description']}</i>" if e.get("description") else "")
        )
    for (direction, is_candle), g in groups.items():
        fig.add_trace(
            go.Scatter(
                x=g["x"],
                y=g["y"],
                mode="markers",
                text=g["text"],
                hovertemplate="%{x}<br>%{text}<extra></extra>",
                name=("Candlestick " if is_candle else "")
                + ("bullish" if direction > 0 else "bearish"),
                marker={
                    "symbol": ("triangle-up" if direction > 0 else "triangle-down")
                    + ("-open" if is_candle else ""),
                    "size": 8 if is_candle else 11,
                    "color": UP if direction > 0 else DOWN,
                },
            ),
            row=1,
            col=1,
        )

    colors = [
        UP if (c or 0) >= (o or 0) else DOWN
        for o, c in zip(data["open"], data["close"], strict=True)
    ]
    fig.add_trace(
        go.Bar(x=d, y=data["volume"], marker_color=colors, name="Volume", showlegend=False),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(x=d, y=ind["rsi_14"], name="RSI 14", line={"color": "#0ea5e9", "width": 1.3}),
        row=3,
        col=1,
    )
    for level in (30, 70):
        fig.add_hline(y=level, line={"color": NEUTRAL, "width": 0.8, "dash": "dash"}, row=3, col=1)
    fig.add_trace(
        go.Bar(
            x=d,
            y=ind["macd_hist"],
            name="MACD histogram",
            showlegend=False,
            marker_color=[UP if (v or 0) >= 0 else DOWN for v in ind["macd_hist"]],
        ),
        row=4,
        col=1,
    )
    fig.add_trace(
        go.Scatter(x=d, y=ind["macd"], name="MACD", line={"color": "#2563eb", "width": 1.2}),
        row=4,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=d, y=ind["macd_signal"], name="Signal", line={"color": "#f59e0b", "width": 1.2}
        ),
        row=4,
        col=1,
    )
    fig.update_layout(
        height=760,
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        xaxis_rangeslider_visible=False,
        legend={"orientation": "h", "y": 1.02, "x": 0},
        hovermode="x unified",
    )
    fig.update_xaxes(rangebreaks=[{"bounds": ["sat", "mon"]}])
    fig.update_yaxes(title_text=data.get("currency", ""), row=1, col=1)
    fig.update_yaxes(title_text="Vol", row=2, col=1)
    fig.update_yaxes(title_text="RSI", range=[0, 100], row=3, col=1)
    fig.update_yaxes(title_text="MACD", row=4, col=1)
    return fig


RATING_COLORS = {
    "Strong Buy": "#15803d",
    "Buy": "#4ade80",
    "Hold": "#94a3b8",
    "Sell": "#f87171",
    "Strong Sell": "#b91c1c",
}


def build_waterfall(contributions: list[dict[str, Any]], top_n: int = 12) -> go.Figure:
    """From 50 (neutral) to the composite: the biggest contributions, the rest grouped."""
    top = contributions[:top_n]
    rest = sum(c["points"] for c in contributions[top_n:])
    labels = ["Neutral start"] + [c["label"] for c in top]
    measures = ["absolute"] + ["relative"] * len(top)
    values = [50.0] + [c["points"] for c in top]
    if contributions[top_n:]:
        labels.append(f"{len(contributions) - top_n} smaller signals")
        measures.append("relative")
        values.append(rest)
    labels.append("Score")
    measures.append("total")
    values.append(0.0)
    fig = go.Figure(
        go.Waterfall(
            orientation="h",
            y=labels,
            x=values,
            measure=measures,
            increasing={"marker": {"color": UP}},
            decreasing={"marker": {"color": DOWN}},
            totals={"marker": {"color": NEUTRAL}},
            text=[
                f"{v:+.1f}" if m == "relative" else ""
                for v, m in zip(values, measures, strict=True)
            ],
            textposition="outside",
            connector={"line": {"color": "#cbd5e1"}},
        )
    )
    # zoom to where the score actually moves (the axis would otherwise start at 0)
    running, lo, hi = 50.0, 50.0, 50.0
    for v, m in zip(values[1:-1], measures[1:-1], strict=True):
        if m == "relative":
            running += v
            lo, hi = min(lo, running), max(hi, running)
    pad = max(3.0, (hi - lo) * 0.25)
    fig.update_yaxes(autorange="reversed")
    fig.update_xaxes(title="Score (0-100)", range=[max(0.0, lo - pad), min(100.0, hi + pad)])
    fig.update_layout(
        height=120 + 28 * len(labels), margin={"l": 10, "r": 30, "t": 10, "b": 30}, showlegend=False
    )
    return fig


def build_score_history(
    points: list[dict[str, Any]],
    thresholds: dict[str, float],
    prices: dict[str, Any] | None = None,
) -> go.Figure:
    """Composite score over time (left axis) with the rating bands, price on the right."""
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    dates = [p["date"] for p in points]
    bands = [
        (thresholds["strong_buy"], 100, "Strong Buy"),
        (thresholds["buy"], thresholds["strong_buy"], "Buy"),
        (thresholds["sell"], thresholds["buy"], "Hold"),
        (thresholds["strong_sell"], thresholds["sell"], "Sell"),
        (0, thresholds["strong_sell"], "Strong Sell"),
    ]
    for lo, hi, name in bands:
        fig.add_hrect(y0=lo, y1=hi, fillcolor=RATING_COLORS[name], opacity=0.10, line_width=0)
    if prices and prices.get("dates"):
        fig.add_trace(
            go.Scatter(
                x=prices["dates"],
                y=prices["close"],
                name="Price",
                line={"color": "#94a3b8", "width": 1},
            ),
            secondary_y=True,
        )
    fig.add_trace(
        go.Scatter(
            x=dates,
            y=[p["composite"] for p in points],
            name="Score",
            line={"color": "#2563eb", "width": 2},
            customdata=[[p["rating"], p["confidence"]] for p in points],
            hovertemplate="%{x}: %{y:.1f} (%{customdata[0]}, confidence %{customdata[1]})"
            "<extra></extra>",
        ),
        secondary_y=False,
    )
    fig.update_yaxes(range=[0, 100], title="Score", secondary_y=False)
    fig.update_yaxes(title="Price", showgrid=False, secondary_y=True)
    fig.update_layout(
        height=360,
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        legend={"orientation": "h", "y": 1.08},
        hovermode="x unified",
    )
    return fig


# --- backtests ---------------------------------------------------------------------------
STRATEGY, BENCH, BENCH_EW = "#2563eb", "#94a3b8", "#0f766e"
EW_LABEL = "Same stocks, equal weight"
SERIES = ["#2563eb", "#f59e0b", "#16a34a", "#db2777", "#7c3aed", "#0891b2"]


def build_equity_curve(
    curve: dict[str, Any], benchmark_label: str, currency: str, log: bool = False
) -> go.Figure:
    """Portfolio value vs the benchmark (top) and the drop from the last high (bottom)."""
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.72, 0.28], vertical_spacing=0.04
    )
    fig.add_trace(
        go.Scatter(
            x=curve["dates"],
            y=curve["benchmark"],
            name=f"{benchmark_label} (buy and hold)",
            line={"color": BENCH, "width": 1.5},
        ),
        row=1,
        col=1,
    )
    if any(curve.get("benchmark_ew") or []):
        fig.add_trace(
            go.Scatter(
                x=curve["dates"],
                y=curve["benchmark_ew"],
                name=EW_LABEL,
                line={"color": BENCH_EW, "width": 1.2, "dash": "dot"},
            ),
            row=1,
            col=1,
        )
    fig.add_trace(
        go.Scatter(
            x=curve["dates"],
            y=curve["equity"],
            name="Strategy",
            line={"color": STRATEGY, "width": 2},
            customdata=curve.get("positions"),
            hovertemplate="%{y:,.0f} (%{customdata} positions)<extra>Strategy</extra>",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=curve["dates"],
            y=curve["drawdown"],
            name="Drop from high",
            fill="tozeroy",
            line={"color": DOWN, "width": 1},
            hovertemplate="%{y:.1f}%<extra>Drop from high</extra>",
        ),
        row=2,
        col=1,
    )
    fig.update_yaxes(title_text=currency, type="log" if log else "linear", row=1, col=1)
    fig.update_yaxes(title_text="Drop %", row=2, col=1)
    fig.update_layout(
        height=480,
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        legend={"orientation": "h", "y": 1.06},
        hovermode="x unified",
    )
    return fig


def build_yearly(years: list[dict[str, Any]], benchmark_label: str) -> go.Figure:
    labels = [f"{y['year']}{'*' if y.get('partial') else ''}" for y in years]
    fig = go.Figure(
        [
            go.Bar(
                x=labels, y=[y["strategy"] for y in years], name="Strategy", marker_color=STRATEGY
            ),
            go.Bar(
                x=labels,
                y=[y["benchmark"] for y in years],
                name=benchmark_label,
                marker_color=BENCH,
            ),
        ]
    )
    if any(y.get("benchmark_ew") is not None for y in years):
        fig.add_trace(
            go.Bar(
                x=labels,
                y=[y.get("benchmark_ew") for y in years],
                name=EW_LABEL,
                marker_color=BENCH_EW,
            )
        )
    fig.update_layout(
        barmode="group",
        height=300,
        yaxis_title="Return %",
        # years as categories: otherwise "2021*" (a part year) isn't a number and is dropped
        xaxis={"type": "category"},
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        legend={"orientation": "h", "y": 1.1},
    )
    return fig


def build_rating_returns(by_rating: list[dict[str, Any]], horizon: int) -> go.Figure:
    """Average return vs the average stock, over the next `horizon` sessions, by rating."""
    rows = [r for r in by_rating if r.get("avg_excess_return") is not None]
    fig = go.Figure(
        go.Bar(
            x=[r["rating"] for r in rows],
            y=[r["avg_excess_return"] for r in rows],
            marker_color=[RATING_COLORS.get(r["rating"], NEUTRAL) for r in rows],
            text=[f"{r['avg_excess_return']:+.2f}%" for r in rows],
            textposition="outside",
            customdata=[r["observations"] for r in rows],
            hovertemplate="%{x}: %{y:+.2f}% (%{customdata} stock-days)<extra></extra>",
        )
    )
    fig.add_hline(y=0, line_color="#cbd5e1")
    fig.update_layout(
        height=300,
        yaxis_title=f"vs average stock, next {horizon} sessions (%)",
        margin={"l": 10, "r": 10, "t": 20, "b": 10},
    )
    return fig


def build_ic_bars(parts: list[dict[str, Any]]) -> go.Figure:
    """Mean information coefficient of each part of the model (higher = more predictive)."""
    rows = [p for p in parts if p.get("mean_ic") is not None]
    rows.sort(key=lambda p: p["mean_ic"])
    fig = go.Figure(
        go.Bar(
            orientation="h",
            y=[p["label"] for p in rows],
            x=[p["mean_ic"] for p in rows],
            marker_color=[UP if p["mean_ic"] > 0 else DOWN for p in rows],
            customdata=[[p["t_stat"], p["positive_share"], p["days"]] for p in rows],
            hovertemplate="%{y}: IC %{x:.3f} · t %{customdata[0]} · positive on "
            "%{customdata[1]}% of %{customdata[2]} days<extra></extra>",
        )
    )
    fig.add_vline(x=0, line_color="#cbd5e1")
    fig.update_layout(
        height=120 + 24 * len(rows),
        xaxis_title="Average information coefficient",
        margin={"l": 10, "r": 10, "t": 10, "b": 30},
    )
    return fig


def build_compare(runs: list[dict[str, Any]]) -> go.Figure:
    """Equity curves rebased to 100, with the first run's benchmark for reference."""
    fig = go.Figure()
    if runs:
        c0 = runs[0]["curve"]
        fig.add_trace(
            go.Scatter(
                x=c0["dates"],
                y=c0["benchmark"],
                name="Benchmark",
                line={"color": BENCH, "width": 1.5, "dash": "dot"},
            )
        )
    for i, r in enumerate(runs):
        fig.add_trace(
            go.Scatter(
                x=r["curve"]["dates"],
                y=r["curve"]["equity"],
                name=f"#{r['id']} {r['name']}"[:60],
                line={"color": SERIES[i % len(SERIES)], "width": 2},
            )
        )
    fig.update_layout(
        height=420,
        yaxis_title="Value (start = 100)",
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        legend={"orientation": "h", "y": -0.15},
        hovermode="x unified",
    )
    return fig


def build_event_study(types: list[dict[str, Any]], excess: bool = False) -> go.Figure:
    """Average return after each kind of event, at each horizon (bought at the next open)."""
    key = "mean_excess" if excess else "mean"
    fig = go.Figure()
    for i, t in enumerate(types):
        hs = [h for h in t["horizons"] if h.get(key) is not None]
        fig.add_trace(
            go.Scatter(
                x=[h["h"] for h in hs],
                y=[h[key] for h in hs],
                mode="lines+markers",
                name=f"{t['label']} ({t['count']})"[:70],
                line={"color": SERIES[i % len(SERIES)]},
                customdata=[[h["n"], h["hit_rate"]] for h in hs],
                hovertemplate="after %{x} sessions: %{y:+.2f}% · %{customdata[1]}% rose "
                "(%{customdata[0]} cases)<extra></extra>",
            )
        )
    fig.add_hline(y=0, line_color="#cbd5e1")
    fig.update_layout(
        height=360,
        xaxis_title="Sessions after the event",
        yaxis_title=("vs benchmark" if excess else "Average return") + " (%)",
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        legend={"orientation": "h", "y": -0.2},
    )
    return fig


def build_heatmap(hm: dict[str, Any]) -> go.Figure:
    """An optimizer heatmap: average design-year Sharpe for each pair of settings."""

    def label(v: Any) -> str:
        return "none" if v is None else f"{v:g}" if isinstance(v, float) else str(v)

    names = {
        "positions": "Stocks held",
        "rebalance": "Look for buys every N sessions",
        "stop": "Stop loss %",
        "max_hold": "Longest hold (sessions)",
    }
    z = hm["z"]
    fig = go.Figure(
        go.Heatmap(
            x=[label(v) for v in hm["x_values"]],
            y=[label(v) for v in hm["y_values"]],
            z=z,
            colorscale="RdYlGn",
            zmid=0,
            text=[["" if c is None else f"{c:.2f}" for c in row] for row in z],
            texttemplate="%{text}",
            colorbar={"title": "Sharpe"},
            hovertemplate="%{x} / %{y}: Sharpe %{z:.2f}<extra></extra>",
        )
    )
    fig.update_layout(
        height=320,
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        xaxis={"title": names.get(hm["x"], hm["x"]), "type": "category"},
        yaxis={"title": names.get(hm["y"], hm["y"]), "type": "category"},
    )
    return fig


def build_knob_ranges(knobs: list[dict[str, Any]], top: int = 25) -> go.Figure:
    """Deep search: how far each knob moved the design IC on its own (most first)."""
    rows = [k for k in knobs if k.get("range") is not None][:top][::-1]
    fig = go.Figure(
        go.Bar(
            x=[k["range"] for k in rows],
            y=[k["label"] for k in rows],
            orientation="h",
            marker_color="#4c78a8",
            hovertemplate="%{y}: IC range %{x:.4f}<extra></extra>",
        )
    )
    fig.update_layout(
        height=max(240, 22 * len(rows) + 60),
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        xaxis={"title": "Change in design IC across its values"},
    )
    return fig


def build_sensitivity(knob: dict[str, Any], current_ic: float | None = None) -> go.Figure:
    """Deep search: design IC for each value of one knob, the rest as the current model."""
    xs = knob.get("labels") or [f"{v:g}" for v in knob["values"]]
    colors = ["#e45756" if v == knob["base"] else "#4c78a8" for v in knob["values"]]
    fig = go.Figure(
        go.Bar(
            x=xs,
            y=knob["ic"],
            marker_color=colors,
            hovertemplate="value %{x}: IC %{y:.4f}<extra></extra>",
        )
    )
    if current_ic is not None:
        fig.add_hline(y=current_ic, line_dash="dot", line_color="#888")
    fig.update_layout(
        height=300,
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        title={"text": f"{knob['label']} (red = current value)", "font": {"size": 13}},
        xaxis={"title": "Value", "type": "category"},
        yaxis={"title": "Design IC"},
    )
    return fig


def build_ic_heatmap(pair: dict[str, Any]) -> go.Figure:
    """Deep search: design IC for each combination of two knobs."""
    z = pair["ic"]
    fig = go.Figure(
        go.Heatmap(
            x=[f"{v:g}" for v in pair["x_values"]],
            y=[f"{v:g}" for v in pair["y_values"]],
            z=z,
            colorscale="RdYlGn",
            text=[["" if c is None else f"{c:.3f}" for c in row] for row in z],
            texttemplate="%{text}",
            colorbar={"title": "IC"},
            hovertemplate="%{x} / %{y}: IC %{z:.4f}<extra></extra>",
        )
    )
    fig.update_layout(
        height=340,
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        xaxis={"title": pair["x"], "type": "category"},
        yaxis={"title": pair["y"], "type": "category"},
    )
    return fig


def build_paper_curve(
    curve: list[dict[str, Any]], benchmarks: dict[str, list[dict[str, Any]]], currency: str
) -> go.Figure:
    """A paper account's value after each session, with the benchmarks bought on day one."""
    fig = go.Figure()
    for i, (label, pts) in enumerate(sorted(benchmarks.items())):
        fig.add_trace(
            go.Scatter(
                x=[p["date"] for p in pts],
                y=[p["value"] for p in pts],
                name=f"{label} (buy and hold)",
                line={"color": [BENCH, BENCH_EW][i % 2], "width": 1.3, "dash": "dot"},
            )
        )
    fig.add_trace(
        go.Scatter(
            x=[p["date"] for p in curve],
            y=[p["equity"] for p in curve],
            name="Account",
            line={"color": STRATEGY, "width": 2},
        )
    )
    fig.update_yaxes(title_text=currency)
    fig.update_xaxes(tickformat="%b %d")
    fig.update_layout(
        height=380,
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        legend={"orientation": "h", "y": 1.08},
        hovermode="x unified",
    )
    return fig
