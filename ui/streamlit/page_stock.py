"""Stock page: interactive chart with indicators and detected events, plus signals."""

from charts import build_chart
from common import call, fmt_num, fmt_pct, open_stock, profile_picker
from finder import add_to_a_watchlist, find_stock
from guide import chart_insights, guide_button, signal_insights
from page_fundamentals import earnings_section, fundamentals_section, insiders_section
from page_news import news_section
from page_score import score_section, score_summary
from page_social import social_section

import streamlit as st

RANGES = {
    "3 months": 92,
    "6 months": 183,
    "1 year": 365,
    "2 years": 730,
    "5 years": 1826,
    "10 years": 3653,
    "20 years": 7305,
}
GROUP_LABELS = {
    "trend": "Trend",
    "momentum": "Momentum",
    "volatility": "Volatility",
    "volume": "Volume",
    "relative": "Relative strength",
    "range": "52-week range",
}


def _score_badge(score: float) -> str:
    if score >= 0.33:
        return "🟢"
    if score <= -0.33:
        return "🔴"
    return "⚪"


def stock_page() -> None:
    symbol = st.query_params.get("symbol") or st.session_state.get("symbol")
    with st.form("lookup"):
        c1, c2 = st.columns([4, 1])
        typed = c1.text_input(
            "Stock",
            value=symbol or "",
            placeholder="Ticker or company name, e.g. AAPL, RY.TO, Shopify",
            label_visibility="collapsed",
        )
        if c2.form_submit_button("Show", use_container_width=True) and typed:
            text = typed.strip()
            known = call(lambda c: c.search(text)) or []
            exact = [s for s in known if s["symbol"].upper() == text.upper()]
            if exact:
                st.session_state.pop("stock_query", None)
                open_stock(exact[0]["symbol"])
                symbol = exact[0]["symbol"]
            else:  # a name, or a ticker the app doesn't have: search for it
                st.session_state["stock_query"] = text
                st.session_state.pop("symbol", None)
                st.query_params.pop("symbol", None)
                symbol = None
    query = st.session_state.get("stock_query")
    if query and not symbol:
        hit = find_stock("stock_find", query=query)
        if hit and hit.get("tracked"):
            if st.button(f"Open {hit['symbol']}", type="primary"):
                st.session_state.pop("stock_query", None)
                open_stock(hit["symbol"])
                st.rerun()
        elif hit:
            st.caption(
                f"The app doesn't have data for {hit['symbol']} yet. Add it to a watchlist and "
                "it fetches prices, fundamentals, earnings and news, then keeps them updated."
            )
            add_to_a_watchlist(hit, "stock_add")
        return
    if not symbol:
        st.info("Enter a ticker or company name, or open a stock from your watchlist.")
        return

    info = call(lambda c: c.security(symbol))
    if not info:
        st.caption(
            "Only tracked stocks have data: the S&P 500, the S&P/TSX Composite and anything "
            "on a watchlist. Search for it by name above to add it."
        )
        return
    st.title(f"{info['symbol']} · {info['name']}")
    meta = " · ".join(
        x for x in [info["market"], info["currency"], info.get("sector"), *info["lists"]] if x
    )
    st.caption(meta)
    if info["last_close"] is None:
        st.info("Price history is still loading. Check back in a minute.")
        return
    m = st.columns([2, 2, 3])
    m[0].metric(
        f"Close {info['last_date']}",
        f"{fmt_num(info['last_close'])} {info['currency']}",
        fmt_pct(info["change_1d_pct"], 2),
    )
    m[1].metric("History", f"{info['history_days']:,} days")
    with m[2]:
        profile = profile_picker("stock_profile")
    profile_id = profile["id"] if profile else None
    score = score_summary(symbol, profile_id)

    tabs = st.tabs(
        [
            "🎯 Rating",
            "📈 Chart & technicals",
            "📊 Fundamentals",
            "📰 News",
            "💬 Social",
            "👤 Insiders",
            "📅 Earnings",
        ]
    )
    with tabs[0]:
        if score:
            score_section(symbol, score, profile_id)
    with tabs[1]:
        technicals_section(symbol)
    with tabs[2]:
        fundamentals_section(symbol)
    with tabs[3]:
        news_section(symbol)
    with tabs[4]:
        social_section(symbol)
    with tabs[5]:
        insiders_section(symbol)
    with tabs[6]:
        earnings_section(symbol)


def technicals_section(symbol: str) -> None:
    c1, c2, c3 = st.columns([2, 3, 3])
    rng = c1.selectbox("Range", list(RANGES), index=2)
    overlays = set(
        c2.multiselect(
            "Overlays",
            ["sma_20", "sma_50", "sma_200", "bollinger"],
            default=["sma_50", "sma_200"],
            format_func=lambda k: {
                "sma_20": "SMA 20",
                "sma_50": "SMA 50",
                "sma_200": "SMA 200",
                "bollinger": "Bollinger bands",
            }[k],
        )
    )
    with c3:
        show_events = st.toggle(
            "Chart events", value=True, help="Crosses, breakouts, gaps, 52-week highs/lows, …"
        )
        show_candles = st.toggle("Candlestick patterns", value=False)

    data = call(lambda c: c.chart(symbol, RANGES[rng]))
    if not data or not data.get("dates"):
        st.info("No chart data yet.")
        return
    g = st.columns(4)
    for col, (key, label) in zip(
        g,
        [
            ("chart.price", "ⓘ Price chart"),
            ("chart.volume", "ⓘ Volume"),
            ("chart.rsi", "ⓘ RSI"),
            ("chart.macd", "ⓘ MACD"),
        ],
        strict=True,
    ):
        with col:
            guide_button(key, chart_insights(key, data), symbol, label=label)
    st.plotly_chart(
        build_chart(data, overlays, show_events, show_candles), use_container_width=True
    )

    sig = call(lambda c: c.signals(symbol))
    if not sig:
        return
    left, right = st.columns(2)
    with left:
        st.subheader(f"Signal readings ({sig['as_of']})")
        guide_button("signals.readings", signal_insights("signals.readings", sig), symbol)
        st.caption("Score from -1 (bearish) to +1 (bullish). Trend/momentum view.")
        st.dataframe(
            [
                {
                    "": _score_badge(s["score"]),
                    "Group": GROUP_LABELS.get(s["group"], s["group"]),
                    "Signal": s["label"],
                    "Value": s["value"],
                    "Score": s["score"],
                }
                for s in sig["current"]
            ],
            hide_index=True,
            use_container_width=True,
            column_config={
                "Group": st.column_config.TextColumn(
                    help="Trend, momentum, volatility, volume, relative strength or 52-week range"
                ),
                "Value": st.column_config.NumberColumn(
                    format="%.2f", help="The indicator's raw value (see the Glossary)"
                ),
                "Score": st.column_config.ProgressColumn(
                    min_value=-1,
                    max_value=1,
                    format="%+.2f",
                    help="-1 = bearish, 0 = neutral, +1 = bullish",
                ),
            },
        )
    with right:
        st.subheader("Recent events (90 days)")
        guide_button("signals.events", signal_insights("signals.events", sig), symbol)
        events = [e for e in sig["recent_events"] if e["signal_type"] != "candle.doji"]
        if events:
            st.dataframe(
                [
                    {"Date": e["date"], "": _score_badge(e["score"]), "Event": e["label"]}
                    for e in events
                ],
                hide_index=True,
                use_container_width=True,
            )
        else:
            st.write("None.")
        st.subheader("How these events played out here")
        guide_button("signals.hit_rates", signal_insights("signals.hit_rates", sig), symbol)
        st.caption(sig["hit_rate_note"])
        st.dataframe(
            [
                {
                    "Event": r["label"],
                    "Times": r["occurrences"],
                    "Hit rate": r["hit_rate"] * 100,
                    "Avg move %": r["avg_return_pct"],
                }
                for r in sig["hit_rates"]
            ],
            hide_index=True,
            use_container_width=True,
            column_config={
                "Times": st.column_config.NumberColumn(
                    help="How many times it happened. Fewer than ~10 is too few to trust"
                ),
                "Hit rate": st.column_config.ProgressColumn(
                    min_value=0,
                    max_value=100,
                    format="%.0f%%",
                    help="Share of times the price moved in the event's direction over 10 days",
                ),
                "Avg move %": st.column_config.NumberColumn(
                    format="%+.2f", help="Average 10-day move in the event's direction"
                ),
            },
        )
