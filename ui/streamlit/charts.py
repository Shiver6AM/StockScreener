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
