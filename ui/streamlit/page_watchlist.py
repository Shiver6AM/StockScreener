"""Watchlist page: pick a list, add/remove tickers, see prices and key readings."""

from typing import Any

from common import DISCLAIMER, call, fmt_num, fmt_pct, open_stock, profile_picker, rating_text
from finder import add_button, find_stock

import streamlit as st


def _row(item: dict[str, Any], score: dict[str, Any] | None = None) -> dict[str, Any]:
    s = item["signals"]
    sma200 = s.get("trend.price_vs_sma200")
    vs200 = (item["last_close"] / sma200 - 1) * 100 if (sma200 and item["last_close"]) else None
    pos = s.get("range.pos52w")
    sc = score or {}
    return {
        "Symbol": item["symbol"],
        "Name": item["name"],
        "Rating": rating_text(sc["rating"]) if sc.get("rating") else "",
        "Score": sc.get("composite"),
        "Conf.": sc.get("confidence"),
        "1-week Δ": sc.get("change_1w"),
        "Top driver": sc.get("top_driver") or "",
        "Last": item["last_close"],
        "Ccy": item["currency"],
        "1-day %": item["change_1d_pct"],
        "RSI 14": s.get("momentum.rsi14"),
        "vs 200-day %": vs200,
        "vs benchmark (63d)": s.get("relative.rs63"),
        "52-week range": pos,
        "P/E": s.get("fundamental.pe_vs_history"),
        "Rev growth": (
            s["fundamental.revenue_growth"] * 100
            if s.get("fundamental.revenue_growth") is not None
            else None
        ),
        "Next earnings": item.get("next_earnings") or "",
        "News (3d)": s.get("news.sentiment_3d"),
        "Recent events": ", ".join(item["recent_events"]) or "",
        "Status": "Ready" if item["status"] == "ready" else "Loading history…",
    }


def watchlist_page() -> None:
    st.title("Watchlist")
    lists = call(lambda c: c.watchlists())
    if not lists:
        return
    names = {f"{w['name']} ({w['items']})": w["id"] for w in lists}
    current = st.session_state.get("watchlist_id")
    labels = list(names)
    index = next((i for i, lbl in enumerate(labels) if names[lbl] == current), 0)
    col1, col2 = st.columns([3, 2])
    choice = col1.selectbox("List", labels, index=index, label_visibility="collapsed")
    wl_id = names[choice]
    st.session_state["watchlist_id"] = wl_id

    with col2.popover("Manage lists"):
        with st.form("new_list", clear_on_submit=True):
            new_name = st.text_input("New list name")
            if st.form_submit_button("Create") and new_name.strip():
                created = call(lambda c: c.create_watchlist(new_name.strip()))
                if created:
                    st.session_state["watchlist_id"] = created["id"]
                    st.rerun()
        if len(lists) > 1 and st.button(f"Delete '{choice}'", type="secondary"):
            call(lambda c: c.delete_watchlist(wl_id))
            st.session_state.pop("watchlist_id", None)
            st.rerun()

    with st.expander("Add a stock", expanded=True):
        hit = find_stock("wl_find")
        if hit:
            list_name = next(w["name"] for w in lists if w["id"] == wl_id)
            add_button(hit, wl_id, list_name, key="wl_add")
        st.caption(
            "Search US exchanges and the Toronto Stock Exchange by company name or ticker, "
            "pick the right listing, and the app fetches its data."
        )

    detail = call(lambda c: c.watchlist(wl_id))
    if not detail:
        return
    items = detail["items"]
    if not items:
        st.info("This list is empty. Add a stock above to get started.")
        return
    profile = profile_picker("watchlist_profile")
    scores = call(lambda c: c.watchlist_scores(wl_id, profile["id"] if profile else None))
    by_symbol = {r["symbol"]: r for r in (scores or {}).get("rows", [])}
    rows = [_row(i, by_symbol.get(i["symbol"])) for i in items]
    event = st.dataframe(
        rows,
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            "Score": st.column_config.ProgressColumn(
                min_value=0,
                max_value=100,
                format="%.0f",
                help="Composite score 0-100 under the chosen model (50 = neutral)",
            ),
            "Conf.": st.column_config.NumberColumn(
                format="%d", help="Confidence 0-100: how much data, and how much it agrees"
            ),
            "1-week Δ": st.column_config.NumberColumn(
                format="%+.1f", help="Change in the score over the last 5 sessions"
            ),
            "Last": st.column_config.NumberColumn(format="%.2f"),
            "1-day %": st.column_config.NumberColumn(format="%+.2f%%"),
            "RSI 14": st.column_config.NumberColumn(format="%.0f"),
            "vs 200-day %": st.column_config.NumberColumn(format="%+.1f%%"),
            "vs benchmark (63d)": st.column_config.NumberColumn(
                format="%+.1f pts", help="Return over 63 sessions minus the benchmark's"
            ),
            "P/E": st.column_config.NumberColumn(format="%.1f"),
            "News (3d)": st.column_config.NumberColumn(
                format="%+.2f", help="Average news sentiment over 3 days (-1 to +1)"
            ),
            "Rev growth": st.column_config.NumberColumn(
                format="%+.0f%%", help="Revenue growth, trailing 12 months vs the year before"
            ),
            "52-week range": st.column_config.ProgressColumn(
                min_value=0, max_value=1, format="%.2f", help="0 = 52-week low, 1 = high"
            ),
        },
    )
    selected = event.selection.rows if event and event.selection else []
    if selected:
        item = items[selected[0]]
        c1, c2, _ = st.columns([2, 2, 4])
        if c1.button(f"Open {item['symbol']} chart", type="primary"):
            open_stock(item["symbol"])
            st.switch_page(st.session_state["pages"]["stock"])
        if c2.button(f"Remove {item['symbol']}"):
            call(lambda c: c.remove_from_watchlist(wl_id, item["security_id"]))
            st.rerun()
    else:
        st.caption("Select a row to open its chart or remove it.")
    st.caption(DISCLAIMER)
    if any(i["status"] == "loading" for i in items) and st.button("Refresh"):
        st.rerun()


def home_page() -> None:
    user = st.session_state["user"]
    st.title(f"Welcome, {user['display_name']}")
    lists = call(lambda c: c.watchlists()) or []
    if not lists:
        return
    detail = call(lambda c: c.watchlist(lists[0]["id"])) or {"items": []}
    items = [i for i in detail["items"] if i["status"] == "ready"]
    if not detail["items"]:
        st.info("Your watchlist is empty. Go to **Watchlist** to add tickers.")
        return
    c = st.columns(3)
    c[0].metric("On your watchlist", len(detail["items"]))
    ups = sum(1 for i in items if (i["change_1d_pct"] or 0) > 0)
    c[1].metric("Up / down today", f"{ups} / {len(items) - ups}")
    c[2].metric("Latest data", max((i["last_date"] for i in items), default="—"))

    movers = sorted(items, key=lambda i: abs(i["change_1d_pct"] or 0), reverse=True)[:5]
    st.subheader("Biggest moves")
    for i in movers:
        st.write(
            f"**{i['symbol']}** {fmt_num(i['last_close'])} {i['currency']} "
            f"({fmt_pct(i['change_1d_pct'], 2)}): {i['name']}"
        )
    upcoming = call(lambda c: c.upcoming_earnings(14)) or []
    if upcoming:
        st.subheader("Earnings in the next 2 weeks")
        for u in upcoming:
            est = "" if u["eps_estimate"] is None else f" (EPS est. {u['eps_estimate']:.2f})"
            st.write(f"**{u['date']}**: {u['symbol']}, {u['name']}{est}")
    events = [(i["symbol"], e) for i in items for e in i["recent_events"]]
    if events:
        st.subheader("Signals in the last week")
        for sym, e in events[:15]:
            st.write(f"**{sym}**: {e}")
