"""Fundamentals, insider trades and earnings sections of the stock page."""

from typing import Any

from common import call
from guide import earnings_insights, fundamentals_insights, guide_button, insiders_insights

import streamlit as st


def fmt_money(v: float | None, ccy: str | None = "") -> str:
    if v is None:
        return "—"
    a = abs(v)
    for div, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return f"{v / div:,.2f}{suffix} {ccy or ''}".strip()
    return f"{v:,.2f} {ccy or ''}".strip()


def fmt_metric(v: float | None, kind: str, ccy: str | None) -> str:
    if v is None:
        return "—"
    if kind == "pct":
        return f"{v * 100:+.1f}%" if abs(v) < 100 else "—"
    if kind == "ratio":
        return f"{v:,.1f}x"
    return fmt_money(v, ccy)


def _pct_text(p: float | None) -> str:
    return "—" if p is None else f"{p * 100:.0f}th"


def fundamentals_section(symbol: str) -> None:
    data = call(lambda c: c.fundamentals(symbol))
    if not data:
        return
    guide_button("fundamentals", fundamentals_insights(data), symbol)
    if data["status"] != "ok":
        st.info(f"No fundamentals yet. {data.get('note') or ''}")
        return
    ccy = (data.get("currency") or "")[:3]
    st.caption(
        f"{data['note']} Latest period: {data['latest_period']} "
        f"({'trailing 12 months' if data['basis'] == 'TTM' else 'latest fiscal year'}). "
        f"Figures in {ccy}."
    )

    def table(rows: list[dict[str, Any]]) -> None:
        st.dataframe(
            [
                {
                    "Metric": r["label"],
                    "Value": fmt_metric(r["value"], r["kind"], ccy),
                    "vs own 5-yr history": _pct_text(r["own_history_pct"]),
                    f"vs {data.get('sector') or 'sector'} peers": _pct_text(r["sector_pct"]),
                }
                for r in rows
            ],
            hide_index=True,
            use_container_width=True,
        )

    left, right = st.columns(2)
    with left:
        st.subheader("Business")
        table(data["metrics"])
    with right:
        st.subheader("Valuation")
        table(data["valuation"])
        st.caption(
            "Percentiles: 90th = higher than 90% of comparisons. For P/E and P/S, "
            "a low percentile means cheaper than usual."
        )

    for title, key in (("Quarterly results", "quarterly"), ("Annual results", "annual")):
        rows = data[key]
        if not rows:
            continue
        st.subheader(title)
        st.dataframe(
            [
                {
                    "Period end": r["period_end"],
                    "Revenue": fmt_money(r["revenue"]),
                    "Gross profit": fmt_money(r["gross_profit"]),
                    "Operating income": fmt_money(r["operating_income"]),
                    "Net income": fmt_money(r["net_income"]),
                    "EPS": "—" if r["eps_diluted"] is None else f"{r['eps_diluted']:.2f}",
                    "Free cash flow": fmt_money(r["free_cash_flow"]),
                }
                for r in rows
            ],
            hide_index=True,
            use_container_width=True,
        )


def insiders_section(symbol: str) -> None:
    data = call(lambda c: c.insiders(symbol))
    if not data:
        return
    guide_button("insiders", insiders_insights(data), symbol)
    if not data["available"]:
        st.info(data["note"])
        return
    s = data["summary_90d"]
    c = st.columns(4)
    c[0].metric("Open-market buys (90d)", s["buys"], help=f"{s['buyers']} different insiders")
    c[1].metric("Bought (90d)", fmt_money(s["buy_value"]))
    c[2].metric(
        "Open-market sales (90d)",
        s["sells"],
        help=f"{s['planned_sells']} were pre-planned (10b5-1)",
    )
    c[3].metric("Sold (90d)", fmt_money(s["sell_value"]))
    st.caption(
        "Open-market buys are the meaningful signal; most sales are routine "
        "(compensation, taxes, pre-planned 10b5-1 sales). Awards, option exercises and "
        "tax withholding are shown for completeness."
    )
    tx = data["transactions"]
    if not tx:
        st.write("No insider transactions in the last year.")
        return
    only_market = st.toggle("Only open-market buys and sales", value=True)
    rows = [t for t in tx if not only_market or t["code"] in ("P", "S")]
    st.dataframe(
        [
            {
                "Date": t["date"],
                "Insider": t["insider"],
                "Role": t["role"],
                "Type": t["type"] + (" (planned)" if t["planned"] else ""),
                "Shares": t["shares"],
                "Price": t["price"],
                "Value": fmt_money(t["value"]),
                "Holdings after": t["shares_after"],
            }
            for t in rows
        ],
        hide_index=True,
        use_container_width=True,
        column_config={
            "Shares": st.column_config.NumberColumn(format="%,.0f"),
            "Price": st.column_config.NumberColumn(format="%.2f"),
            "Holdings after": st.column_config.NumberColumn(format="%,.0f"),
        },
    )


def earnings_section(symbol: str) -> None:
    data = call(lambda c: c.earnings(symbol))
    if not data:
        return
    guide_button("earnings", earnings_insights(data), symbol)
    up = data["upcoming"]
    if up:
        c = st.columns(3)
        c[0].metric("Next earnings", up["date"])
        c[1].metric(
            "EPS estimate", "—" if up["eps_estimate"] is None else f"{up['eps_estimate']:.2f}"
        )
        c[2].metric("Revenue estimate", fmt_money(up["revenue_estimate"]))
    else:
        st.write("No upcoming earnings date known.")
    hist = data["history"]
    if hist:
        st.subheader("Past announcements")
        st.dataframe(
            [
                {
                    "Date": ("~" if h["date_estimated"] else "") + h["date"],
                    "Quarter ended": h["period_end"] or "—",
                    "EPS estimate": h["eps_estimate"],
                    "EPS actual": h["eps_actual"],
                    "Surprise %": h["surprise_pct"],
                }
                for h in hist
            ],
            hide_index=True,
            use_container_width=True,
            column_config={
                "EPS estimate": st.column_config.NumberColumn(format="%.2f"),
                "EPS actual": st.column_config.NumberColumn(format="%.2f"),
                "Surprise %": st.column_config.NumberColumn(format="%+.1f%%"),
            },
        )
        st.caption(
            "~ = estimated date (no SEC timestamp). EPS estimates and surprises cover "
            "the most recent quarters available from Yahoo."
        )
