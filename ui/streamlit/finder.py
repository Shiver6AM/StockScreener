"""Find a stock by name or ticker, confirm which listing is meant, and add it to a watchlist
(which starts fetching its data)."""

from typing import Any

from common import call

import streamlit as st

MARKETS = {"US": "US", "TSX": "Toronto (TSX)"}


def hit_label(h: dict[str, Any]) -> str:
    where = MARKETS.get(h["market"], h["market"])
    if h.get("exchange") and h["market"] == "US":
        where = f"{h['exchange']} (US)"
    bits = [f"{h['symbol']} · {h['name']}", where]
    if h.get("kind") == "ETF":
        bits.append("ETF")
    if h.get("tracked"):
        bits.append("✓ has data")
    return " — ".join(bits)


def find_stock(key: str, query: str | None = None) -> dict[str, Any] | None:
    """A search box and the matching listings; returns the one picked (or None)."""
    q = query
    if q is None:
        q = st.text_input(
            "Find a stock",
            placeholder="Company name or ticker, e.g. Shopify, Royal Bank, AAPL",
            key=f"{key}_q",
        )
    q = (q or "").strip()
    if not q:
        return None
    res = call(lambda c: c.lookup(q))
    if res is None:
        return None
    if res.get("warning"):
        st.caption(res["warning"])
    hits: list[dict[str, Any]] = res["results"]
    if not hits:
        st.info(
            f"Nothing called '{q}' on US exchanges or the TSX. Check the spelling or try the "
            "ticker (Canadian tickers end in .TO, e.g. RY.TO)."
        )
        return None
    i = st.radio(
        "Which one do you mean?",
        range(len(hits)),
        format_func=lambda i: hit_label(hits[i]),
        key=f"{key}_pick_{q.lower()}",
    )
    return hits[int(i)] if i is not None else None


def add_button(hit: dict[str, Any], watchlist_id: int, list_name: str, key: str) -> bool:
    """Adds the picked stock to a watchlist; True once added."""
    verb = "Add" if hit.get("tracked") else "Add and fetch data for"
    if not st.button(f"{verb} {hit['symbol']} → '{list_name}'", type="primary", key=key):
        return False
    with st.spinner(f"Adding {hit['symbol']}…"):
        added = call(lambda c: c.add_to_watchlist(watchlist_id, hit["symbol"]))
    if not added:
        return False
    msg = f"Added {added['symbol']} ({added['name']}) to '{list_name}'."
    if added.get("status") == "loading":
        msg += (
            " Fetching its prices, fundamentals, earnings and news in the background: prices "
            "take about a minute, the rest a few minutes."
        )
    st.success(msg)
    return True


def add_to_a_watchlist(hit: dict[str, Any], key: str) -> None:
    """Pick one of your watchlists and add the stock to it."""
    lists = call(lambda c: c.watchlists()) or []
    if not lists:
        st.info("Create a watchlist first (Watchlist page).")
        return
    names = {wl["name"]: wl["id"] for wl in lists}
    c1, c2 = st.columns([2, 3])
    name = c1.selectbox("Watchlist", list(names), key=f"{key}_wl", label_visibility="collapsed")
    with c2:
        add_button(hit, names[name], name, key=f"{key}_add")
