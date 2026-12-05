"""Paper trading page (Phase 7): simulated accounts, orders, portfolio, performance, journal.
Nothing here touches a real brokerage account."""

from datetime import datetime
from typing import Any

from charts import build_paper_curve
from common import DISCLAIMER, call, fmt_num, fmt_pct, rating_text
from guide import guide_button
from risk_ui import risk_inputs

import streamlit as st

RATINGS = ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"]
UNIVERSES = {
    "sp500": "S&P 500",
    "tsx60": "S&P/TSX 60",
    "tsxcomp": "S&P/TSX Composite",
    "watchlist": "One of my watchlists",
}
STATUS = {
    "pending": "⏳ waiting for the open",
    "filled": "✅ filled",
    "rejected": "❌ rejected",
    "cancelled": "🚫 cancelled",
}
REASONS = {
    "entry": "model: buy rule",
    "rating": "model: rating fell",
    "score": "model: score fell",
    "max_hold": "model: held too long",
    "stop_loss": "stop-loss",
    "trailing_stop": "trailing stop",
    "take_profit": "profit target",
    "dividend": "dividend",
}


def _when(iso: str | None) -> str:
    if not iso:
        return ""
    return datetime.fromisoformat(iso).astimezone().strftime("%a %b %d %H:%M")


def _money(v: float | None, ccy: str) -> str:
    return "—" if v is None else f"{v:,.2f} {ccy}"


def _strategy_inputs(prefix: str, s: dict[str, Any]) -> dict[str, Any]:
    """The Backtest Lab's trading rules, starting from `s`."""
    r1, r2 = st.columns(2)
    entry = r1.multiselect(
        "Buy when the rating is", RATINGS, default=s.get("entry_ratings"), key=f"{prefix}_entry"
    )
    exit_ = r2.multiselect(
        "Sell when the rating drops to",
        RATINGS,
        default=s.get("exit_ratings"),
        key=f"{prefix}_exit",
    )
    c1, c2, c3 = st.columns(3)
    conf = c1.slider(
        "Minimum confidence to buy",
        0,
        100,
        int(s.get("min_confidence", 30)),
        5,
        key=f"{prefix}_conf",
    )
    maxpos = c2.number_input(
        "Most stocks held at once",
        1,
        100,
        int(s.get("max_positions", 10)),
        key=f"{prefix}_maxpos",
        help="Each new buy gets an equal share of the account (account value ÷ this).",
    )
    rebal = c3.number_input(
        "Look for new buys every … sessions",
        1,
        63,
        int(s.get("rebalance_every", 1)),
        key=f"{prefix}_rebal",
    )
    c4, c5, c6, c7 = st.columns(4)
    stop = c4.number_input(
        "Stop-loss %",
        0.0,
        90.0,
        float(s.get("stop_loss_pct") or 0.0),
        1.0,
        key=f"{prefix}_stop",
        help="0 = off.",
    )
    trail = c5.number_input(
        "Trailing stop %",
        0.0,
        90.0,
        float(s.get("trailing_stop_pct") or 0.0),
        1.0,
        key=f"{prefix}_trail",
        help="0 = off.",
    )
    target = c6.number_input(
        "Profit target %",
        0.0,
        1000.0,
        float(s.get("take_profit_pct") or 0.0),
        1.0,
        key=f"{prefix}_target",
        help="0 = off.",
    )
    hold = c7.number_input(
        "Sell after … sessions",
        0,
        2000,
        int(s.get("max_hold_sessions") or 0),
        key=f"{prefix}_hold",
        help="0 = no limit.",
    )
    cool = st.number_input(
        "Wait … sessions before buying a stock again after selling it",
        0,
        250,
        int(s.get("reentry_cooldown_sessions", 5)),
        key=f"{prefix}_cool",
    )
    risk = risk_inputs(prefix, s)
    return {
        "entry_ratings": entry,
        "exit_ratings": exit_,
        "min_confidence": conf,
        "max_positions": int(maxpos),
        "rebalance_every": int(rebal),
        "stop_loss_pct": stop or None,
        "trailing_stop_pct": trail or None,
        "take_profit_pct": target or None,
        "max_hold_sessions": int(hold) or None,
        "reentry_cooldown_sessions": int(cool),
        **risk,
    }


def _universe_inputs(
    prefix: str, watchlists: list[dict[str, Any]], universe: str | None, wl: int | None
) -> tuple[str, int | None]:
    keys = list(UNIVERSES)
    u = st.selectbox(
        "Stocks the model may buy",
        keys,
        index=keys.index(universe) if universe in keys else 0,
        format_func=lambda k: UNIVERSES[k],
        key=f"{prefix}_universe",
    )
    wid = None
    if u == "watchlist":
        if not watchlists:
            st.warning("You have no watchlists yet.")
        else:
            ids = [w["id"] for w in watchlists]
            names = {w["id"]: w["name"] for w in watchlists}
            wid = st.selectbox(
                "Watchlist",
                ids,
                index=ids.index(wl) if wl in ids else 0,
                format_func=lambda i: names[i],
                key=f"{prefix}_wl",
            )
    return u, wid


def _new_account(models: list[dict[str, Any]], watchlists: list[dict[str, Any]]) -> None:
    defaults = call(lambda c: c.paper_strategy_defaults()) or {}
    name = st.text_input("Name", "Practice account", key="pn_name")
    c1, c2, c3 = st.columns(3)
    ccy = c1.selectbox("Currency", ["CAD", "USD"], key="pn_ccy")
    cash = c2.number_input("Starting cash", 100.0, 1e9, 100_000.0, 1000.0, key="pn_cash")
    mode = c3.radio(
        "Who trades it",
        ["manual", "auto"],
        format_func=lambda m: "Me (I place orders)" if m == "manual" else "A model (automatic)",
        key="pn_mode",
    )
    body: dict[str, Any] = {"name": name, "base_currency": ccy, "starting_cash": cash, "mode": mode}
    if mode == "auto":
        ids = [m["id"] for m in models]
        names = {m["id"]: m["name"] for m in models}
        pid = (
            st.selectbox("Model", ids, format_func=lambda i: names.get(i, str(i)), key="pn_model")
            if ids
            else None
        )
        horizon = next((m.get("horizon") for m in models if m["id"] == pid), "swing")
        u, wid = _universe_inputs("pn", watchlists, None, None)
        st.markdown("**Trading rules** (the same as the Backtest Lab's)")
        start = defaults.get("long_term" if horizon == "long_term" else "swing", {})
        strat = _strategy_inputs("pn_rule", start)
        body.update(
            {
                "profile_id": pid,
                "universe": u,
                "watchlist_id": wid,
                "strategy": {**start, **strat},
            }
        )
    with st.expander("Costs"):
        k1, k2, k3, k4 = st.columns(4)
        body["commission"] = k1.number_input(
            "Commission per trade", 0.0, 100.0, 0.0, 1.0, key="pn_comm"
        )
        body["slippage_bps"] = k2.number_input(
            "Slippage (bps)",
            0.0,
            500.0,
            10.0,
            1.0,
            key="pn_slip",
            help="How much worse than the open price each fill is. 10 bps = 0.1%.",
        )
        body["fx_fee_pct"] = k3.number_input(
            "Currency conversion fee %",
            0.0,
            5.0,
            0.0,
            0.25,
            key="pn_fx",
            help="Charged when a stock's currency differs from the account's.",
        )
        body["fractional"] = k4.checkbox("Fractional shares", key="pn_frac")
    if st.button("Create account", type="primary", key="pn_create"):
        created = call(lambda c: c.create_paper_account(body))
        if created:
            st.session_state["paper_account"] = created["id"]
            st.rerun()


def _portfolio(acct: dict[str, Any], view: dict[str, Any]) -> None:
    ccy = acct["base_currency"]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Account value", _money(view["equity"], ccy), fmt_pct(view["total_return_pct"]))
    m2.metric("Cash", _money(view["cash"], ccy))
    m3.metric("Open profit/loss", _money(view["unrealized"], ccy))
    m4.metric("Closed profit/loss", _money(view["realized"], ccy))
    if view["dividends"]:
        st.caption(f"Dividends received: {_money(view['dividends'], ccy)}")
    if not view["positions"]:
        st.info("No holdings yet.")
        return
    flagged = [p for p in view["positions"] if p["sell_flag"]]
    if flagged:
        st.warning(
            "**Sell signal:** "
            + ", ".join(f"{p['symbol']} ({p['rating']})" for p in flagged)
            + f". The model now rates {'it' if len(flagged) == 1 else 'them'} "
            f"{' / '.join(view['sell_ratings'])}."
        )
    st.dataframe(
        [
            {
                "": "🚩" if p["sell_flag"] else "",
                "Stock": p["symbol"],
                "Shares": p["shares"],
                "Bought at": f"{p['entry_price']:,.2f} {p['currency']}",
                "Last price": f"{p['price']:,.2f} {p['currency']}",
                "Value": round(p["value"], 2),
                "Profit/loss": round(p["pnl"], 2),
                "P/L %": fmt_pct(p["pnl_pct"]),
                "Weight": fmt_pct(p["weight_pct"], signed=False),
                "Rating": rating_text(p["rating"]) if p["rating"] else "—",
                "Score": fmt_num(p["score"], 0),
                "Held (sessions)": p["held_sessions"],
            }
            for p in view["positions"]
        ],
        hide_index=True,
        width="stretch",
    )
    st.caption(
        f"Values in {ccy} at the latest stored close and today's Bank of Canada rate. Ratings "
        "come from the account's model (or your default model)."
    )


def _orders(acct: dict[str, Any], view: dict[str, Any]) -> None:
    aid = acct["id"]
    st.subheader("Place an order")
    st.caption(
        "Orders are market orders. They fill at the **next market open** after you place them "
        "(an order placed while the market is open fills at the next day's open), with the "
        "account's slippage and fees."
    )
    held = [p["symbol"] for p in view["positions"]]
    c1, c2, c3 = st.columns([2, 1, 1])
    side = c2.radio("Side", ["buy", "sell"], horizontal=True, key=f"po_side_{aid}")
    if side == "sell" and held:
        symbol = c1.selectbox("Stock", held, key=f"po_sell_sym_{aid}")
    else:
        symbol = c1.text_input(
            "Symbol (e.g. AAPL or RY.TO)",
            key=f"po_sym_{aid}",
            help="The stock must be tracked: add it to a watchlist first.",
        )
    sell_all = side == "sell" and c3.checkbox("All shares", value=True, key=f"po_all_{aid}")
    qty: float | None = None
    if not sell_all:
        step = 0.1 if acct["fractional"] else 1.0
        qty = c3.number_input("Shares", step, 1e9, step * 10, step, key=f"po_qty_{aid}")
    note = st.text_area(
        "Why? (saved in the journal)",
        key=f"po_note_{aid}",
        height=80,
        placeholder="Your reasons, the plan, when you'd sell…",
    )
    if st.button("Place order", type="primary", key=f"po_go_{aid}", disabled=not symbol):
        body = {"symbol": symbol.strip(), "side": side, "quantity": qty, "note": note or None}
        if call(lambda c: c.place_paper_order(aid, body)):
            st.success("Order placed. It fills at the next open.")
            st.rerun()

    orders = call(lambda c: c.paper_orders(aid)) or []
    pending = [o for o in orders if o["status"] == "pending"]
    if pending:
        st.subheader("Waiting to fill")
        for o in pending:
            a, b = st.columns([5, 1])
            qty_txt = "all" if o["quantity"] is None else f"{o['quantity']:g}"
            src = "" if o["source"] == "manual" else f" ({REASONS.get(o['reason'], o['reason'])})"
            a.write(
                f"{o['side'].title()} {qty_txt} **{o['symbol']}**{src}, "
                f"placed {_when(o['created_at'])}"
            )
            if b.button("Cancel", key=f"po_cancel_{o['id']}"):
                call(lambda c, oid=o["id"]: c.cancel_paper_order(oid))
                st.rerun()
    st.subheader("History")
    done = [o for o in orders if o["status"] != "pending"]
    if not done:
        st.caption("No orders yet.")
        return
    st.dataframe(
        [
            {
                "When": _when(o["filled_at"] or o["created_at"]),
                "Stock": o["symbol"],
                "Action": o["side"].title(),
                "Shares": o["fill_shares"] if o["fill_shares"] is not None else o["quantity"],
                "Price": f"{o['fill_price']:,.2f} {o['currency']}"
                if o["fill_price"] is not None
                else "",
                "Cash": round(o["cash_change"], 2) if o["cash_change"] is not None else None,
                "Profit/loss": round(o["realized"], 2) if o["realized"] is not None else None,
                "Status": STATUS.get(o["status"], o["status"]),
                "Why": REASONS.get(o["reason"] or "", "my order")
                if o["side"] != "dividend"
                else "dividend",
                "Note": o["message"] or "",
            }
            for o in done
        ],
        hide_index=True,
        width="stretch",
    )


def _performance(acct: dict[str, Any]) -> None:
    perf = call(lambda c: c.paper_performance(acct["id"]))
    if not perf:
        return
    if not perf["curve"]:
        st.info("No finished sessions yet. Values appear after the first market close.")
        return
    s = perf["stats"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Return so far", fmt_pct(s.get("total_return_pct")))
    c2.metric("Worst drop", fmt_pct(s.get("max_drawdown_pct"), signed=False))
    c3.metric("Closed trades", s.get("closed_trades", 0))
    c4.metric("Winners", fmt_pct(s.get("win_rate_pct"), signed=False))
    st.plotly_chart(
        build_paper_curve(perf["curve"], perf["benchmarks"], acct["base_currency"]),
        width="stretch",
    )
    st.caption(
        "The dotted lines show what the starting cash would be worth in the index funds "
        "(SPY for US stocks, XIU for Canadian stocks), converted to the account's currency."
    )


def _settings(
    acct: dict[str, Any], models: list[dict[str, Any]], watchlists: list[dict[str, Any]]
) -> None:
    aid = acct["id"]
    st.write(
        f"Started {acct['started_on']}. Up to date through "
        f"**{acct['processed_through'] or 'not yet'}**."
    )
    if acct["last_error"]:
        st.error(f"Last update failed: {acct['last_error']}")
    c1, c2 = st.columns(2)
    if c1.button("Update now", key=f"ps_run_{aid}"):
        rep = call(lambda c: c.run_paper_account(aid))
        if rep:
            msg = (
                f"{rep['sessions']} session(s), {rep['fills']} fill(s), "
                f"{rep['decisions']} model order(s)."
            )
            if rep.get("waiting_for"):
                msg += f" Waiting for {rep['waiting_for']}."
            st.success(msg)
    paused = c2.toggle("Paused", value=acct["paused"], key=f"ps_pause_{aid}")
    if paused != acct["paused"]:
        call(lambda c: c.update_paper_account(aid, {"paused": paused}))
        st.rerun()
    if acct["mode"] != "auto":
        st.info(
            "You place this account's orders. To let a model trade, create an account with "
            "**A model (automatic)**."
        )
    else:
        st.subheader("Automatic trading")
        ids = [m["id"] for m in models]
        names = {m["id"]: m["name"] for m in models}
        pid = (
            st.selectbox(
                "Model",
                ids,
                index=ids.index(acct["profile_id"]) if acct["profile_id"] in ids else 0,
                format_func=lambda i: names.get(i, str(i)),
                key=f"ps_model_{aid}",
            )
            if ids
            else None
        )
        u, wid = _universe_inputs(f"ps_{aid}", watchlists, acct["universe"], acct["watchlist_id"])
        strat = _strategy_inputs(f"ps_rule_{aid}", acct["strategy"] or {})
        if st.button("Save rules", type="primary", key=f"ps_save_{aid}"):
            body = {
                "profile_id": pid,
                "universe": u,
                "watchlist_id": wid,
                "strategy": {**(acct["strategy"] or {}), **strat},
            }
            if call(lambda c: c.update_paper_account(aid, body)):
                st.success("Saved. New rules apply from the next session.")
    with st.expander("Delete this account"):
        st.write("This removes the account, its orders, history and its journal entries.")
        if st.button("Delete for good", key=f"ps_del_{aid}"):
            call(lambda c: c.delete_paper_account(aid))
            st.session_state.pop("paper_account", None)
            st.rerun()


def _journal(accounts: list[dict[str, Any]], acct: dict[str, Any] | None) -> None:
    only = st.checkbox(
        "Only this account", value=acct is not None, key="pj_only", disabled=acct is None
    )
    with st.expander("Add a note"):
        title = st.text_input("Title", key="pj_title")
        body = st.text_area("Note", key="pj_body", height=120)
        c1, c2 = st.columns(2)
        sym = c1.text_input("Stock (optional)", key="pj_sym")
        tags = c2.text_input("Tags (comma-separated)", key="pj_tags")
        if st.button("Save note", key="pj_save", disabled=not title):
            payload = {
                "title": title,
                "body": body or None,
                "account_id": acct["id"] if acct else None,
                "symbol": sym.strip() or None,
                "tags": [t.strip() for t in tags.split(",") if t.strip()],
            }
            if call(lambda c: c.add_journal(payload)):
                st.rerun()
    entries = call(lambda c: c.journal(acct["id"] if acct and only else None)) or []
    if not entries:
        st.caption("No journal entries yet.")
        return
    icons = {"note": "📝", "trade": "✍️", "auto": "🤖"}
    for e in entries:
        head = f"{icons.get(e['kind'], '')} **{e['title']}**"
        meta = " · ".join(
            x
            for x in (_when(e["created_at"]), e["account"], e["symbol"], ", ".join(e["tags"]))
            if x
        )
        with st.container(border=True):
            st.markdown(f"{head}  \n<small>{meta}</small>", unsafe_allow_html=True)
            if e["body"]:
                st.markdown(e["body"])
            if e["kind"] != "auto":
                with st.popover("Edit"):
                    t = st.text_input("Title", e["title"], key=f"pj_t_{e['id']}")
                    b = st.text_area("Note", e["body"] or "", key=f"pj_b_{e['id']}")
                    c1, c2 = st.columns(2)
                    if c1.button("Save", key=f"pj_s_{e['id']}"):
                        patch = {"title": t, "body": b}
                        call(lambda c, i=e["id"], p=patch: c.update_journal(i, p))
                        st.rerun()
                    if c2.button("Delete", key=f"pj_d_{e['id']}"):
                        call(lambda c, i=e["id"]: c.delete_journal(i))
                        st.rerun()


def paper_page() -> None:
    st.title("Paper trading")
    guide_button("paper")
    st.caption(
        "Practice accounts with pretend money. Nothing here is connected to a real brokerage "
        "account, and no real orders are ever placed."
    )
    accounts = call(lambda c: c.paper_accounts())
    if accounts is None:
        return
    models = call(lambda c: c.models()) or []
    watchlists = call(lambda c: c.watchlists()) or []
    with st.expander("New paper account", expanded=not accounts):
        _new_account(models, watchlists)
    if not accounts:
        st.caption(DISCLAIMER)
        return
    ids = [a["id"] for a in accounts]
    by_id = {a["id"]: a for a in accounts}
    current = st.session_state.get("paper_account")
    aid = st.selectbox(
        "Account",
        ids,
        index=ids.index(current) if current in ids else 0,
        format_func=lambda i: (
            f"{by_id[i]['name']} · {by_id[i]['base_currency']} · "
            f"{'🤖 model' if by_id[i]['mode'] == 'auto' else '🙋 manual'} · "
            f"{fmt_pct(by_id[i]['total_return_pct'])}"
            + (f" · 🚩 {by_id[i]['sell_flags']}" if by_id[i]["sell_flags"] else "")
            + (" · ⏸ paused" if by_id[i]["paused"] else "")
        ),
        key="paper_pick",
    )
    st.session_state["paper_account"] = aid
    acct = by_id[aid]
    view = call(lambda c: c.paper_account(aid))
    if view is None:
        return
    tabs = st.tabs(["Portfolio", "Orders", "Performance", "Settings", "Journal"])
    with tabs[0]:
        _portfolio(acct, view)
    with tabs[1]:
        _orders(acct, view)
    with tabs[2]:
        _performance(acct)
    with tabs[3]:
        _settings(view["account"], models, watchlists)
    with tabs[4]:
        _journal(accounts, acct)
    st.caption(DISCLAIMER)
