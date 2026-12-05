"""Screener: tracked stocks ranked by score under a chosen model."""

from typing import Any

from common import DISCLAIMER, call, open_stock, profile_picker, rating_text
from guide import guide_button

import streamlit as st

RATINGS = ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"]
UNIVERSES = {
    "all": "Everything tracked",
    "sp500": "S&P 500",
    "tsx60": "S&P/TSX 60",
    "tsxcomp": "S&P/TSX Composite",
    "watchlist": "My watchlists",
}


def symbol_to_open(event: Any, rows: list[dict[str, Any]]) -> tuple[str, bool] | None:
    """The stock picked in the table, and whether to open it right away (a click on its
    symbol) or offer a button (a click elsewhere in the row, or a selected row)."""
    sel = getattr(event, "selection", None) if event else None
    if not sel:
        return None
    cells = list(getattr(sel, "cells", None) or [])
    if cells:
        row, col = cells[0]
        if 0 <= row < len(rows):
            return rows[row]["symbol"], col == "Symbol"
    picked = list(getattr(sel, "rows", None) or [])
    if picked and 0 <= picked[0] < len(rows):
        return rows[picked[0]]["symbol"], False
    return None


def screener_page() -> None:
    st.title("Screener")
    guide_button("screener", [], None)
    c1, c2, c3 = st.columns([3, 2, 3])
    with c1:
        profile = profile_picker("screener_profile")
    universe = c2.selectbox("Stocks", list(UNIVERSES), format_func=UNIVERSES.__getitem__)
    ratings = c3.multiselect("Ratings", RATINGS, default=["Strong Buy", "Buy"])
    c4, c5 = st.columns([2, 3])
    min_conf = c4.slider("Minimum confidence", 0, 100, 30, 5)
    sector = c5.text_input("Sector (optional)", placeholder="e.g. Information Technology")
    if not profile:
        return
    res = call(
        lambda c: c.screener(
            profile_id=profile["id"],
            universe=universe,
            ratings=ratings,
            min_confidence=min_conf,
            sector=sector.strip() or None,
        )
    )
    if not res:
        return
    rows = res["rows"]
    if not rows:
        if res.get("pending"):
            st.info(
                "Scores for this model haven't been stored yet. They're being calculated now; "
                "check back in a few minutes."
            )
        else:
            st.info("No stocks match these filters.")
        return
    st.caption(f"{len(rows)} stocks · scores as of {max(r['date'] for r in rows)}")
    event = st.dataframe(
        [
            {
                "Symbol": r["symbol"],
                "Name": r["name"],
                "Rating": rating_text(r["rating"]),
                "Score": r["composite"],
                "Conf.": r["confidence"],
                "Top driver": r["top_driver"] or "",
                "Sector": r["sector"] or "",
            }
            for r in rows
        ],
        hide_index=True,
        use_container_width=True,
        on_select="rerun",
        selection_mode=["single-cell", "single-row"],
        key="screener_table",
        column_config={
            "Symbol": st.column_config.TextColumn(help="Click a symbol to open its stock page."),
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f"),
        },
    )
    target = symbol_to_open(event, rows)
    if target and (target[1] or st.button(f"Open {target[0]}", type="primary")):
        # forget the click, so coming back to the screener doesn't open the stock again
        st.session_state.pop("screener_table", None)
        open_stock(target[0])
        st.switch_page(st.session_state["pages"]["stock"])
    else:
        st.caption("Click a symbol to open the stock page.")
    st.caption(DISCLAIMER)
