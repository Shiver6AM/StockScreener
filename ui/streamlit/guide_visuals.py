"""Illustrative example charts for the guide pop-ups and glossary.

All data here is made up to show a pattern clearly; it never represents a real stock.
Reference a visual from guide_content.md with a line containing only: [[visual:key]]
"""

import math
from collections.abc import Callable

import plotly.graph_objects as go
from plotly.subplots import make_subplots

UP, DOWN, BLUE, PURPLE, ORANGE, GREY = (
    "#16a34a",
    "#dc2626",
    "#2563eb",
    "#7c3aed",
    "#f59e0b",
    "#94a3b8",
)
SKY = "#0ea5e9"


def _layout(fig: go.Figure, height: int = 240, title: str | None = None) -> go.Figure:
    fig.update_layout(
        height=height,
        margin={"l": 10, "r": 10, "t": 36 if title else 10, "b": 10},
        title={"text": title, "font": {"size": 14}} if title else None,
        showlegend=True,
        legend={"orientation": "h", "y": -0.15, "x": 0},
        xaxis_rangeslider_visible=False,
        hovermode=False,
        dragmode=False,
    )
    fig.update_xaxes(showticklabels=False, showgrid=False)
    fig.update_yaxes(showticklabels=False, showgrid=True, gridcolor="rgba(148,163,184,0.25)")
    return fig


def _sma(xs: list[float], n: int) -> list[float | None]:
    return [None if i < n - 1 else sum(xs[i - n + 1 : i + 1]) / n for i in range(len(xs))]


def _note(
    fig: go.Figure,
    x: float,
    y: float,
    text: str,
    ax: int = 0,
    ay: int = -40,
    row: int | None = None,
) -> None:
    kw = {"row": row, "col": 1} if row else {}
    fig.add_annotation(
        x=x,
        y=y,
        text=text,
        showarrow=True,
        arrowhead=2,
        ax=ax,
        ay=ay,
        font={"size": 12},
        bgcolor="rgba(255,255,255,0.85)",
        **kw,
    )


def _candles(
    fig: go.Figure,
    bars: list[tuple[float, float, float, float]],
    x0: int = 0,
    row: int | None = None,
    name: str = "Price",
) -> None:
    kw = {"row": row, "col": 1} if row else {}
    fig.add_trace(
        go.Candlestick(
            x=list(range(x0, x0 + len(bars))),
            open=[b[0] for b in bars],
            high=[b[1] for b in bars],
            low=[b[2] for b in bars],
            close=[b[3] for b in bars],
            name=name,
            increasing_line_color=UP,
            decreasing_line_color=DOWN,
            showlegend=False,
        ),
        **kw,
    )


# --- price chart ---------------------------------------------------------------------------


def candle_anatomy() -> go.Figure:
    fig = go.Figure()
    _candles(fig, [(10, 14, 9, 13), (13, 14.5, 9.5, 10.5)])
    _note(fig, 0, 13, "Close (day ended here)", ax=-90, ay=-10)
    _note(fig, 0, 10, "Open (day started here)", ax=-90, ay=10)
    _note(fig, 0, 14, "High", ax=-50, ay=-25)
    _note(fig, 1, 9.5, "Low", ax=50, ay=25)
    _note(fig, 1.15, 12, "Red = closed lower<br>than it opened", ax=110, ay=0)
    fig.update_xaxes(range=[-1.5, 3.2])
    return _layout(fig, 260, "Reading a candle: green day vs red day")


def trend_with_averages() -> go.Figure:
    xs = [100 + i * 0.25 + 4 * math.sin(i / 6) for i in range(400)]
    fig = go.Figure()
    fig.add_trace(go.Scatter(y=xs, name="Price", line={"color": GREY}))
    fig.add_trace(go.Scatter(y=_sma(xs, 50), name="50-day average", line={"color": BLUE}))
    fig.add_trace(go.Scatter(y=_sma(xs, 200), name="200-day average", line={"color": PURPLE}))
    _note(
        fig,
        370,
        xs[370],
        "Price riding above a rising<br>200-day average: an uptrend",
        ax=-120,
        ay=-30,
    )
    return _layout(fig, 260, "Moving averages smooth out the daily wiggles")


def golden_cross() -> go.Figure:
    xs = [130 - i * 0.12 for i in range(200)] + [106 + i * 0.35 for i in range(160)]
    s50, s200 = _sma(xs, 50), _sma(xs, 200)
    cross = next(i for i in range(201, len(xs)) if s50[i] and s200[i] and s50[i] > s200[i])  # type: ignore[operator]
    fig = go.Figure()
    fig.add_trace(go.Scatter(y=xs, name="Price", line={"color": GREY}))
    fig.add_trace(go.Scatter(y=s50, name="50-day average", line={"color": BLUE}))
    fig.add_trace(go.Scatter(y=s200, name="200-day average", line={"color": PURPLE}))
    _note(
        fig,
        cross,
        s50[cross] or 0,
        "Golden cross: the 50-day<br>moves above the 200-day",
        ax=-90,
        ay=-60,
    )
    return _layout(fig, 260, "Golden cross (the opposite is a death cross)")


def bollinger_squeeze() -> go.Figure:
    width = [6 - i * 0.09 if i < 60 else 0.8 + (i - 60) * 0.25 for i in range(80)]
    mid = [100 + (0 if i < 60 else (i - 60) * 0.9) for i in range(80)]
    price = [m + w * 0.4 * math.sin(i) for i, (m, w) in enumerate(zip(mid, width, strict=True))]
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            y=[m + w for m, w in zip(mid, width, strict=True)],
            name="Upper band",
            line={"color": GREY, "dash": "dot"},
        )
    )
    fig.add_trace(
        go.Scatter(
            y=[m - w for m, w in zip(mid, width, strict=True)],
            name="Lower band",
            line={"color": GREY, "dash": "dot"},
            fill="tonexty",
            fillcolor="rgba(148,163,184,0.12)",
        )
    )
    fig.add_trace(go.Scatter(y=price, name="Price", line={"color": BLUE}))
    _note(fig, 55, 101, "Bands narrow: the stock<br>has gone quiet (a squeeze)", ax=-60, ay=-60)
    _note(fig, 76, price[76], "…often followed by a big move", ax=-90, ay=-20)
    return _layout(fig, 260, "Bollinger bands: a quiet spell before a move")


# --- volume ----------------------------------------------------------------------------------


def breakout_with_volume() -> go.Figure:
    bars, vols = [], []
    for i in range(30):
        base = 100 + (1.5 if i % 2 else -1.5)
        bars.append((base, base + 1.5, base - 1.5, base + (0.8 if i % 3 else -0.8)))
        vols.append(1000 + 150 * (i % 4))
    bars += [(101, 108, 100.5, 107.5), (107.5, 110, 106.5, 109.5)]
    vols += [3600, 2200]
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.7, 0.3], vertical_spacing=0.04
    )
    _candles(fig, bars, row=1)
    fig.add_hline(y=102.5, line={"color": ORANGE, "dash": "dash"}, row=1, col=1)
    fig.add_trace(
        go.Bar(
            y=vols,
            marker_color=[UP if b[3] >= b[0] else DOWN for b in bars],
            name="Volume",
            showlegend=False,
        ),
        row=2,
        col=1,
    )
    _note(fig, 30, 107.5, "Breaks above its recent ceiling…", ax=-110, ay=-25, row=1)
    _note(fig, 30, 3600, "…on 3x normal volume", ax=-90, ay=-5, row=2)
    return _layout(fig, 300, "A breakout is more convincing when volume jumps")


# --- RSI ----------------------------------------------------------------------------------------


def rsi_zones() -> go.Figure:
    rsi = [50 + 28 * math.sin(i / 9) + 6 * math.sin(i / 2.3) for i in range(120)]
    fig = go.Figure()
    fig.add_hrect(y0=70, y1=100, fillcolor="rgba(220,38,38,0.10)", line_width=0)
    fig.add_hrect(y0=0, y1=30, fillcolor="rgba(22,163,74,0.10)", line_width=0)
    fig.add_trace(go.Scatter(y=rsi, name="RSI", line={"color": SKY}))
    hi = max(range(120), key=lambda i: rsi[i])
    lo = min(range(120), key=lambda i: rsi[i])
    _note(fig, hi, rsi[hi], "Above 70: bought hard lately<br>(called overbought)", ax=90, ay=-18)
    _note(fig, lo, rsi[lo], "Below 30: sold hard lately<br>(called oversold)", ax=70, ay=30)
    _layout(fig, 270, "RSI: a 0 to 100 gauge of recent buying vs selling pressure")
    fig.update_yaxes(range=[0, 115], showticklabels=True, tickvals=[30, 50, 70])
    fig.update_layout(margin={"t": 44})
    return fig


def rsi_divergence() -> go.Figure:
    price = [100 + i * 0.5 + 6 * math.sin(i / 5) for i in range(60)]
    rsi = [62 + 12 * math.sin(i / 5) - i * 0.25 for i in range(60)]
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.06)
    fig.add_trace(go.Scatter(y=price, name="Price", line={"color": GREY}), row=1, col=1)
    fig.add_trace(go.Scatter(y=rsi, name="RSI", line={"color": SKY}), row=2, col=1)
    _note(fig, 39, price[39], "Price: higher high", ax=-40, ay=-25, row=1)
    _note(fig, 39, rsi[39], "RSI: lower high", ax=-40, ay=-25, row=2)
    return _layout(fig, 280, "Divergence: price rises but its push is weakening")


# --- MACD ---------------------------------------------------------------------------------------


def macd_cross() -> go.Figure:
    macd = [-2 + i * 0.08 + 0.6 * math.sin(i / 4) for i in range(60)]
    sig = [None] + [
        sum(macd[max(0, i - 8) : i + 1]) / len(macd[max(0, i - 8) : i + 1]) for i in range(1, 60)
    ]
    hist = [m - (s or m) for m, s in zip(macd, sig, strict=True)]
    cross = next(i for i in range(10, 60) if hist[i] > 0 and hist[i - 1] <= 0)
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            y=hist,
            name="Gap between the lines (histogram)",
            marker_color=[UP if h >= 0 else DOWN for h in hist],
        )
    )
    fig.add_trace(go.Scatter(y=macd, name="MACD line (fast)", line={"color": BLUE}))
    fig.add_trace(go.Scatter(y=sig, name="Signal line (slow)", line={"color": ORANGE}))
    _note(
        fig,
        cross,
        macd[cross],
        "Fast line crosses above slow:<br>momentum turning up",
        ax=-80,
        ay=-50,
    )
    return _layout(fig, 260, "MACD: two momentum lines and the gap between them")


# --- signal table & hit rates ------------------------------------------------------------------


def score_scale() -> go.Figure:
    fig = go.Figure()
    for x0, x1, color, label in (
        (-1, -0.33, DOWN, "🔴 Bearish"),
        (-0.33, 0.33, GREY, "⚪ Neutral"),
        (0.33, 1, UP, "🟢 Bullish"),
    ):
        fig.add_shape(
            type="rect", x0=x0, x1=x1, y0=0, y1=1, fillcolor=color, opacity=0.25, line_width=0
        )
        fig.add_annotation(x=(x0 + x1) / 2, y=0.5, text=label, showarrow=False, font={"size": 14})
    _layout(fig, 150, "How scores read: -1 to +1")
    fig.update_xaxes(range=[-1, 1], showticklabels=True, tickvals=[-1, -0.33, 0, 0.33, 1])
    fig.update_yaxes(range=[0, 1])
    return fig


def hit_rate_example() -> go.Figure:
    price = [100 - i * 0.2 for i in range(20)] + [96 + i * 0.6 for i in range(15)]
    fig = go.Figure()
    fig.add_trace(go.Scatter(y=price, name="Price", line={"color": GREY}))
    fig.add_trace(
        go.Scatter(
            x=[20],
            y=[96],
            mode="markers",
            name="Bullish event",
            marker={"symbol": "triangle-up", "size": 14, "color": UP},
        )
    )
    fig.add_vrect(x0=20, x1=30, fillcolor="rgba(22,163,74,0.08)", line_width=0)
    _note(
        fig,
        30,
        price[30],
        "10 trading days later the price was<br>higher: this one counts as a 'hit'",
        ax=-60,
        ay=-50,
    )
    return _layout(fig, 240, "What a 'hit' means")


# --- fundamentals, insiders, earnings, news -----------------------------------------------------


def valuation_history() -> go.Figure:
    pe = [22 + 5 * math.sin(i / 40) + 0.01 * i for i in range(1260)]
    fig = go.Figure()
    fig.add_hrect(y0=min(pe), y1=sorted(pe)[252], fillcolor="rgba(22,163,74,0.10)", line_width=0)
    fig.add_hrect(y0=sorted(pe)[1008], y1=max(pe), fillcolor="rgba(220,38,38,0.10)", line_width=0)
    fig.add_trace(go.Scatter(y=pe, name="P/E over 5 years", line={"color": BLUE}))
    fig.add_trace(
        go.Scatter(
            x=[1259],
            y=[pe[-1]],
            mode="markers",
            name="Today",
            marker={"size": 12, "color": "black"},
        )
    )
    fig.add_annotation(
        x=100,
        y=sorted(pe)[100],
        text="Cheapest 20% of its own history",
        showarrow=False,
        font={"size": 11},
        xanchor="left",
    )
    fig.add_annotation(
        x=100,
        y=sorted(pe)[1200],
        text="Most expensive 20%",
        showarrow=False,
        font={"size": 11},
        xanchor="left",
    )
    return _layout(fig, 240, "Is it cheap or expensive compared with its own past?")


def insider_cluster() -> go.Figure:
    price = [50 - 0.15 * i + 1.5 * math.sin(i / 3) for i in range(60)]
    fig = go.Figure()
    fig.add_trace(go.Scatter(y=price, name="Price", line={"color": GREY}))
    buys = [38, 44, 49]
    fig.add_trace(
        go.Scatter(
            x=buys,
            y=[price[i] - 1.2 for i in buys],
            mode="markers+text",
            text=["CEO buys", "CFO buys", "Director buys"],
            textposition="bottom center",
            name="Insider purchases",
            marker={"symbol": "diamond", "size": 11, "color": UP},
        )
    )
    _note(
        fig,
        49,
        price[49],
        "3 insiders buying with their own<br>money within a month: a cluster buy",
        ax=-120,
        ay=-60,
    )
    return _layout(fig, 250, "Cluster buy: several insiders buying around the same time")


def earnings_surprise() -> go.Figure:
    q = ["Q1", "Q2", "Q3", "Q4"]
    est, act = [1.00, 1.10, 1.15, 1.25], [1.08, 1.12, 1.05, 1.40]
    fig = go.Figure()
    fig.add_trace(go.Bar(x=q, y=est, name="Analysts expected", marker_color=GREY))
    fig.add_trace(
        go.Bar(
            x=q,
            y=act,
            name="Company reported",
            marker_color=[UP if a >= e else DOWN for a, e in zip(act, est, strict=True)],
        )
    )
    _note(fig, "Q3", 1.05, "A miss (-9%)", ay=-50)
    _note(fig, "Q4", 1.40, "A beat (+12%)", ay=-30)
    _layout(fig, 240, "Earnings surprise: reported profit per share vs expectations")
    fig.update_xaxes(showticklabels=True)
    return fig


def news_sentiment_example() -> go.Figure:
    vals = [-0.1, 0.05, -0.2, -0.45, -0.6, -0.3, 0.1, 0.35, 0.5, 0.42]
    fig = go.Figure(
        go.Bar(y=vals, marker_color=[UP if v >= 0 else DOWN for v in vals], name="Daily mood")
    )
    _note(fig, 7, 0.35, "Tone turns from negative<br>to positive", ax=-70, ay=-40)
    _layout(fig, 220, "News mood over time (-1 negative to +1 positive)")
    fig.update_yaxes(range=[-1, 1], showticklabels=True, tickvals=[-1, 0, 1])
    return fig


# --- candlestick patterns ------------------------------------------------------------------------


def _pattern(
    bars: list[tuple[float, float, float, float]], title: str, note: tuple[int, float, str]
) -> go.Figure:
    fig = go.Figure()
    _candles(fig, bars)
    _note(fig, note[0], note[1], note[2], ax=150, ay=0)
    _layout(fig, 220, title)
    fig.update_xaxes(range=[-0.8, len(bars) + 2.2])
    return fig


def _down() -> list[tuple[float, float, float, float]]:
    return [(20, 20.4, 18.6, 18.8), (18.8, 19, 17.4, 17.6)]


def _up() -> list[tuple[float, float, float, float]]:
    return [(15, 16.4, 14.8, 16.2), (16.2, 17.6, 16, 17.4)]


def score_waterfall() -> go.Figure:
    labels = [
        "Neutral start",
        "Price above 200-day average",
        "Analyst upgrade (news)",
        "Revenue growth",
        "RSI (14)",
        "Debt to equity",
        "Score",
    ]
    values = [50, 7.5, 5.0, 4.0, 2.5, -3.0, 0]
    measures = ["absolute", "relative", "relative", "relative", "relative", "relative", "total"]
    fig = go.Figure(
        go.Waterfall(
            orientation="h",
            y=labels,
            x=values,
            measure=measures,
            increasing={"marker": {"color": UP}},
            decreasing={"marker": {"color": DOWN}},
            totals={"marker": {"color": BLUE}},
            text=["50", "+7.5", "+5.0", "+4.0", "+2.5", "-3.0", "66"],
            textposition="outside",
            connector={"line": {"color": GREY}},
        )
    )
    _layout(fig, 290, "From neutral (50) to the score: each bar is one signal's push")
    fig.update_yaxes(autorange="reversed", showticklabels=True, showgrid=False)
    fig.update_xaxes(range=[40, 75], showticklabels=True, tickvals=[50, 58, 70])
    fig.update_layout(showlegend=False, margin={"l": 10, "r": 40, "t": 44, "b": 10})
    return fig


def score_history_bands() -> go.Figure:
    n = 120
    score = [50 + 18 * math.sin(i / 14) + 6 * math.sin(i / 4) for i in range(n)]
    fig = go.Figure()
    for lo, hi, color in (
        (70, 100, UP),
        (58, 70, "#4ade80"),
        (42, 58, GREY),
        (30, 42, "#f87171"),
        (0, 30, DOWN),
    ):
        fig.add_hrect(y0=lo, y1=hi, fillcolor=color, opacity=0.12, line_width=0)
    fig.add_trace(go.Scatter(y=score, name="Score", line={"color": BLUE, "width": 2}))
    _layout(fig, 260, "Score over time, with the rating bands behind it")
    fig.update_yaxes(range=[0, 100], showticklabels=True, tickvals=[30, 42, 58, 70])
    peak = max(range(n), key=lambda i: score[i])
    _note(fig, peak, score[peak], "Into the Strong Buy band", ax=60, ay=-10)
    low = min(range(n), key=lambda i: score[i])
    _note(fig, low, score[low], "Sell band", ax=60, ay=10)
    for y, label in (
        (85, "Strong Buy"),
        (64, "Buy"),
        (50, "Hold"),
        (36, "Sell"),
        (15, "Strong Sell"),
    ):
        fig.add_annotation(
            x=n - 1,
            y=y,
            text=label,
            showarrow=False,
            xanchor="right",
            font={"size": 11, "color": "#475569"},
        )
    fig.update_layout(showlegend=False)
    return fig


def backtest_example() -> go.Figure:
    """An illustrative strategy vs index curve with its drawdown (made-up numbers)."""
    from charts import build_equity_curve

    n = 260
    strat, bench, peak, dd = [], [], 0.0, []
    for i in range(n):
        s = 100_000 * (1 + 0.0006 * i + 0.06 * math.sin(i / 19) - (0.08 if 120 < i < 150 else 0))
        b = 100_000 * (1 + 0.0005 * i + 0.04 * math.sin(i / 25))
        strat.append(s)
        bench.append(b)
        peak = max(peak, s)
        dd.append(100 * (s / peak - 1))
    dates = [f"2024-{1 + i // 22:02d}-{1 + i % 22:02d}" for i in range(n)]
    fig = build_equity_curve(
        {
            "dates": dates,
            "equity": strat,
            "benchmark": bench,
            "drawdown": dd,
            "positions": [10] * n,
        },
        "Index",
        "CAD",
    )
    fig.update_layout(height=320)
    return fig


def rating_returns_example() -> go.Figure:
    """What a working model looks like: higher ratings did better afterwards."""
    from charts import build_rating_returns

    return build_rating_returns(
        [
            {"rating": "Strong Buy", "avg_excess_return": 0.9, "observations": 800},
            {"rating": "Buy", "avg_excess_return": 0.4, "observations": 2400},
            {"rating": "Hold", "avg_excess_return": 0.0, "observations": 6000},
            {"rating": "Sell", "avg_excess_return": -0.3, "observations": 2100},
            {"rating": "Strong Sell", "avg_excess_return": -0.8, "observations": 700},
        ],
        20,
    )


VISUALS: dict[str, Callable[[], go.Figure]] = {
    "backtest_example": backtest_example,
    "rating_returns": rating_returns_example,
    "score_waterfall": score_waterfall,
    "score_history_bands": score_history_bands,
    "candle_anatomy": candle_anatomy,
    "trend_averages": trend_with_averages,
    "golden_cross": golden_cross,
    "bollinger_squeeze": bollinger_squeeze,
    "breakout_volume": breakout_with_volume,
    "rsi_zones": rsi_zones,
    "rsi_divergence": rsi_divergence,
    "macd_cross": macd_cross,
    "score_scale": score_scale,
    "hit_rate": hit_rate_example,
    "valuation_history": valuation_history,
    "insider_cluster": insider_cluster,
    "earnings_surprise": earnings_surprise,
    "news_sentiment": news_sentiment_example,
    "candle_engulfing": lambda: _pattern(
        [*_down(), (17.2, 19.6, 17, 19.4)],
        "Bullish engulfing",
        (2, 19.6, "Green body swallows<br>yesterday's red body"),
    ),
    "candle_hammer": lambda: _pattern(
        [*_down(), (17.2, 17.5, 15.2, 17.4)],
        "Hammer",
        (2, 15.2, "Long lower wick: sellers pushed<br>down, buyers pushed back"),
    ),
    "candle_shooting_star": lambda: _pattern(
        [*_up(), (17.5, 19.6, 17.3, 17.4)],
        "Shooting star",
        (2, 19.6, "Long upper wick: buyers<br>couldn't hold the highs"),
    ),
    "candle_morning_star": lambda: _pattern(
        [(21, 21.2, 18.6, 18.8), (18.4, 18.7, 17.9, 18.3), (18.6, 20.8, 18.5, 20.6)],
        "Morning star",
        (1, 17.9, "Big drop, small pause,<br>then a strong recovery"),
    ),
    "candle_harami": lambda: _pattern(
        [*_down(), (17.9, 18.6, 17.7, 18.4)],
        "Harami",
        (2, 18.6, "Small candle inside<br>yesterday's body: hesitation"),
    ),
    "candle_piercing": lambda: _pattern(
        [*_down(), (17.0, 18.8, 16.9, 18.6)],
        "Piercing line",
        (2, 18.8, "Opens low, closes past the<br>middle of yesterday's drop"),
    ),
    "candle_soldiers": lambda: _pattern(
        [(15, 16.2, 14.9, 16.0), (16.0, 17.3, 15.9, 17.1), (17.1, 18.5, 17.0, 18.3)],
        "Three white soldiers",
        (2, 18.5, "Three strong up days in a row"),
    ),
    "candle_doji": lambda: _pattern(
        [*_up(), (17.4, 18.2, 16.6, 17.42)],
        "Doji",
        (2, 18.2, "Open ≈ close:<br>buyers and sellers tied"),
    ),
    "gap_up": lambda: _pattern(
        [(15, 16, 14.8, 15.8), (15.8, 16.3, 15.5, 16.1), (17.4, 18.4, 17.2, 18.2)],
        "Gap up",
        (2, 17.2, "Opens well above yesterday's high,<br>leaving a 'gap'"),
    ),
}


def visual(key: str) -> go.Figure | None:
    fn = VISUALS.get(key)
    return fn() if fn else None
