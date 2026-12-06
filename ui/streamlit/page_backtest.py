"""Backtest Lab: test a model's ratings on past data, compare runs, study events, and see
what the screener would have said on a past date."""

import csv
import io
from datetime import date, timedelta
from typing import Any

from charts import (
    build_compare,
    build_equity_curve,
    build_event_study,
    build_ic_bars,
    build_rating_returns,
    build_yearly,
)
from common import call, client, fmt_num, fmt_pct, open_stock, profile_picker, rating_text
from guide import guide_button
from risk_ui import risk_inputs

import streamlit as st
from api_client import ApiError

NOT_ADVICE = (
    "Personal research tool, not investment advice. Past results don't predict future ones."
)
RATINGS = ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"]
VIEWS = ["Run a backtest", "Results", "Compare", "Event study", "Time machine"]
STATUS_ICONS = {"queued": "⏳", "running": "⚙️", "done": "✅", "failed": "❌"}
EXIT_REASONS = {
    "rating": "Rating fell to a sell rule",
    "score": "Score fell below the exit level",
    "max_hold": "Held for the maximum time",
    "stop_loss": "Stop-loss",
    "trailing_stop": "Trailing stop",
    "take_profit": "Profit target",
    "no_data": "Prices stopped (delisted?)",
    "open": "Still open at the end",
}
COST_PRESETS: dict[str, dict[str, float] | None] = {
    "Custom": None,
    "No costs (idealised)": {"commission": 0.0, "slippage_bps": 0.0, "fx_fee_pct": 0.0},
    "Commission-free, US stocks held in a USD account": {
        "commission": 0.0,
        "slippage_bps": 10.0,
        "fx_fee_pct": 0.0,
    },
    "Commission-free, 1.5% fee on every currency conversion (e.g. Wealthsimple CAD account)": {
        "commission": 0.0,
        "slippage_bps": 10.0,
        "fx_fee_pct": 1.5,
    },
    "$9.99 per trade (e.g. TD Direct Investing)": {
        "commission": 9.99,
        "slippage_bps": 10.0,
        "fx_fee_pct": 0.0,
    },
}


def _options() -> dict[str, Any] | None:
    if "bt_options" not in st.session_state:
        opts = call(lambda c: c.backtest_options())
        if not opts:
            return None
        st.session_state["bt_options"] = opts
    opts: dict[str, Any] = st.session_state["bt_options"]
    return opts


def backtest_page() -> None:
    st.title("Backtest Lab")
    st.caption(NOT_ADVICE)
    if nxt := st.session_state.pop("bt_next_view", None):
        st.session_state["bt_view"] = nxt
    if not st.session_state.get("bt_view"):
        st.session_state["bt_view"] = VIEWS[0]
    view = st.segmented_control("View", VIEWS, key="bt_view", label_visibility="collapsed")
    opts = _options()
    if not opts:
        return
    if view == "Run a backtest":
        _new_run(opts)
    elif view == "Results":
        _results()
    elif view == "Compare":
        _compare()
    elif view == "Event study":
        _event_study(opts)
    elif view == "Time machine":
        _time_machine(opts)


# --- shared form parts -------------------------------------------------------------------


def _model_and_stocks(
    opts: dict[str, Any], key: str
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    c1, c2 = st.columns(2)
    with c1:
        profile = profile_picker(f"{key}_profile")
    body: dict[str, Any] = {}
    if profile:
        versions = call(lambda c: c.model_versions(profile["id"])) or []
        if versions:
            v = c2.selectbox(
                "Model version",
                versions,
                format_func=lambda v: (
                    f"v{v['version']}"
                    + (" (latest)" if v["id"] == versions[0]["id"] else "")
                    + (f" · {v['note']}" if v.get("note") else "")
                ),
                key=f"{key}_version",
                help="Test an older version to see whether a change helped.",
            )
            body["profile_id"] = profile["id"]
            body["version_id"] = v["id"]
    universes: dict[str, str] = opts["universes"]
    c3, c4 = st.columns([1, 2])
    universe = c3.selectbox(
        "Stocks", list(universes), format_func=universes.__getitem__, key=f"{key}_universe"
    )
    body["universe"] = universe
    if universe == "symbols":
        text = c4.text_input(
            "Symbols (comma-separated)", placeholder="AAPL, MSFT, RY.TO", key=f"{key}_symbols"
        )
        body["symbols"] = [s.strip() for s in text.split(",") if s.strip()]
    return profile, body


def _submit(body: dict[str, Any], view: str) -> None:
    try:
        run = client().create_backtest(body)
    except ApiError as exc:
        st.error(exc.detail)
        return
    st.success(f"Started **{run['name']}**. It runs in the background; results appear below.")
    st.session_state["bt_run"] = run["id"]
    st.session_state[f"{view}_last"] = run["id"]


# --- 1. new portfolio backtest -----------------------------------------------------------


def _new_run(opts: dict[str, Any]) -> None:
    guide_button("backtest.setup", [], None)
    latest = date.fromisoformat(opts["latest_date"])
    earliest = date.fromisoformat(opts["earliest_date"])
    profile, body = _model_and_stocks(opts, "bt")
    if not profile:
        return
    c1, c2, c3 = st.columns(3)
    start = c1.date_input(
        "From",
        latest - timedelta(days=5 * 365),
        min_value=earliest,
        max_value=latest,
        key="bt_start",
    )
    end = c2.date_input("To", latest, min_value=earliest, max_value=latest, key="bt_end")
    base = c3.selectbox(
        "Portfolio currency",
        ["CAD", "USD"],
        key="bt_ccy",
        help="Results are measured in this currency. Stocks in the other currency are "
        "converted at the Bank of Canada rate of the previous business day.",
    )
    defaults: dict[str, Any] = opts["defaults"].get(str(profile["id"])) or {}
    # reset the rule widgets to this model's defaults when the model changes
    if st.session_state.get("bt_rules_for") != profile["id"]:
        st.session_state["bt_rules_for"] = profile["id"]
        for k in list(st.session_state):
            if k.startswith("bt_rule_"):
                del st.session_state[k]
    st.subheader("Trading rules")
    st.caption(
        "Decisions use each day's scores at the close and are filled at the next day's open. "
        "Long only (no short selling). The defaults suit this model's horizon."
    )
    r1, r2 = st.columns(2)
    entry = r1.multiselect(
        "Buy when the rating is",
        RATINGS,
        default=defaults.get("entry_ratings"),
        key="bt_rule_entry",
    )
    exit_ = r2.multiselect(
        "Sell when the rating drops to",
        RATINGS,
        default=defaults.get("exit_ratings"),
        key="bt_rule_exit",
    )
    r3, r4, r5 = st.columns(3)
    min_conf = r3.slider(
        "Minimum confidence to buy",
        0,
        100,
        int(defaults.get("min_confidence", 30)),
        5,
        key="bt_rule_conf",
    )
    max_pos = r4.number_input(
        "Most stocks held at once",
        1,
        100,
        int(defaults.get("max_positions", 10)),
        key="bt_rule_maxpos",
        help="Each new position gets an equal share of the portfolio (portfolio value ÷ this).",
    )
    rebalance = r5.number_input(
        "Look for new buys every … sessions",
        1,
        63,
        int(defaults.get("rebalance_every", 1)),
        key="bt_rule_rebal",
        help="1 = every trading day, 5 = weekly. Sells are checked every day.",
    )
    r6, r7, r8, r9 = st.columns(4)
    stop = r6.number_input(
        "Stop-loss %",
        0.0,
        90.0,
        float(defaults.get("stop_loss_pct") or 0.0),
        1.0,
        key="bt_rule_stop",
        help="Sell if the price falls this far below the buy price. 0 = off.",
    )
    trail = r7.number_input(
        "Trailing stop %",
        0.0,
        90.0,
        float(defaults.get("trailing_stop_pct") or 0.0),
        1.0,
        key="bt_rule_trail",
        help="Sell if the price falls this far below its highest close since buying. 0 = off.",
    )
    target = r8.number_input(
        "Profit target %",
        0.0,
        1000.0,
        float(defaults.get("take_profit_pct") or 0.0),
        1.0,
        key="bt_rule_target",
        help="Sell once the price is up this much. 0 = off.",
    )
    max_hold = r9.number_input(
        "Sell after … sessions",
        0,
        2000,
        int(defaults.get("max_hold_sessions") or 0),
        key="bt_rule_hold",
        help="Maximum holding time in trading days (252 ≈ a year). 0 = no limit.",
    )
    with st.expander("Costs, money and other settings"):
        preset = st.selectbox("Trading costs", list(COST_PRESETS), index=2, key="bt_rule_preset")
        p = COST_PRESETS[preset] or {}
        k1, k2, k3, k4 = st.columns(4)
        commission = k1.number_input(
            "Commission per trade",
            0.0,
            100.0,
            p.get("commission", 0.0),
            0.5,
            key=f"bt_rule_comm_{preset}",
        )
        slippage = k2.number_input(
            "Slippage (basis points)",
            0.0,
            500.0,
            p.get("slippage_bps", 10.0),
            5.0,
            key=f"bt_rule_slip_{preset}",
            help="Price paid above the open when buying (and received below it when selling). "
            "10 bp = 0.1%.",
        )
        fx_fee = k3.number_input(
            "Currency conversion fee %",
            0.0,
            5.0,
            p.get("fx_fee_pct", 0.0),
            0.25,
            key=f"bt_rule_fx_{preset}",
            help="Charged each time a stock in the other currency is bought or sold.",
        )
        capital = k4.number_input(
            "Starting amount",
            1000.0,
            1e9,
            float(defaults.get("initial_capital", 100_000)),
            1000.0,
            key="bt_rule_capital",
        )
        o1, o2, o3 = st.columns(3)
        cooldown = o1.number_input(
            "Wait before re-buying (sessions)",
            0,
            250,
            int(defaults.get("reentry_cooldown_sessions", 5)),
            key="bt_rule_cool",
        )
        min_score = o2.number_input(
            "Minimum score to buy (0 = any)", 0.0, 100.0, 0.0, 1.0, key="bt_rule_minscore"
        )
        oos = o3.slider(
            "Out-of-sample part (%)",
            0,
            50,
            30,
            5,
            key="bt_rule_oos",
            help="The last part of the period is reported separately, as a check on results "
            "that only look good on the data you tuned on.",
        )
    risk = risk_inputs("bt_rule", defaults)
    name = st.text_input("Name (optional)", key="bt_name", placeholder="e.g. Swing, tighter stop")
    if st.button("Run backtest", type="primary", disabled=not entry):
        body.update(
            {
                "mode": "portfolio",
                "name": name or None,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "base_currency": base,
                "oos_fraction": oos / 100,
                "strategy": {
                    "entry_ratings": entry,
                    "exit_ratings": exit_,
                    "min_confidence": min_conf,
                    "max_positions": int(max_pos),
                    "rebalance_every": int(rebalance),
                    "stop_loss_pct": stop or None,
                    "trailing_stop_pct": trail or None,
                    "take_profit_pct": target or None,
                    "max_hold_sessions": int(max_hold) or None,
                    "reentry_cooldown_sessions": int(cooldown),
                    "min_entry_score": min_score or None,
                    "commission": commission,
                    "slippage_bps": slippage,
                    "fx_fee_pct": fx_fee,
                    "initial_capital": capital,
                    **risk,
                },
            }
        )
        _submit(body, "portfolio")
    last = st.session_state.get("portfolio_last")
    if last:
        _progress(last, "Results")


@st.fragment(run_every=4)
def _progress(run_id: int, view: str, show_when_done: bool = False) -> None:
    """Live progress of a run. With `show_when_done` (on the run's own results view) the page
    reloads by itself when it finishes; elsewhere a button leads to the results."""
    try:
        run = client().backtest(run_id)
    except ApiError:
        return
    seen = f"bt_seen_{run_id}"
    if run["status"] in ("queued", "running"):
        st.session_state[seen] = True
        st.progress(run["progress"] or 0.0, text=f"{run['name']}: {run['stage'] or 'waiting'}")
        return
    if show_when_done and st.session_state.pop(seen, False):
        # a fragment only redraws itself; showing the results needs the whole page
        st.rerun(scope="app")
    if run["status"] == "failed":
        st.error(f"{run['name']} failed: {run['error']}")
    else:
        st.success(f"{run['name']} is done.")
        # a click inside a fragment only reruns the fragment; switching views needs the app
        if st.button("See the results", type="primary", key=f"see-{run_id}"):
            st.session_state["bt_next_view"] = view
            st.session_state["bt_run"] = run_id
            st.rerun(scope="app")


# --- 2. results ----------------------------------------------------------------------------


def _run_label(r: dict[str, Any]) -> str:
    h = r.get("headline") or {}
    extra = ""
    if r["mode"] == "portfolio" and h.get("cagr") is not None:
        extra = f" · {fmt_pct(h['cagr'])} a year vs {fmt_pct(h.get('benchmark_cagr'))}"
    return f"{STATUS_ICONS.get(r['status'], '')} #{r['id']} {r['name']}{extra}"


def _pick_run(mode: str, key: str) -> dict[str, Any] | None:
    runs = call(lambda c: c.backtests(mode)) or []
    if not runs:
        return None
    ids = [r["id"] for r in runs]
    current = st.session_state.get("bt_run")
    chosen = st.selectbox(
        "Saved runs",
        runs,
        index=ids.index(current) if current in ids else 0,
        format_func=_run_label,
        key=key,
    )
    st.session_state["bt_run"] = chosen["id"]
    return dict(chosen)


def _status_box(run: dict[str, Any]) -> bool:
    """True when the run is finished and has results."""
    if run["status"] in ("queued", "running"):
        _progress(run["id"], st.session_state.get("bt_view", "Results"), show_when_done=True)
        return False
    if run["status"] == "failed":
        st.error(run["error"] or "This run failed.")
        return False
    return True


def _warnings(results: dict[str, Any]) -> None:
    for w in results.get("warnings", []):
        (st.warning if w["level"] == "caution" else st.info)(
            w["text"], icon="⚠️" if w["level"] == "caution" else "💡"
        )


def _delete(run: dict[str, Any]) -> None:
    if st.button("Delete this run", key=f"del-{run['id']}", type="tertiary"):
        try:
            client().delete_backtest(run["id"])
        except ApiError as exc:
            st.error(exc.detail)
            return
        st.session_state.pop("bt_run", None)
        st.rerun()


def _results() -> None:
    picked = _pick_run("portfolio", "bt_pick_results")
    if not picked:
        st.info("No backtests yet. Start one under **Run a backtest**.")
        return
    run = call(lambda c: c.backtest(picked["id"]))
    if not run or not _status_box(run):
        if run:
            _delete(run)
        return
    res: dict[str, Any] = run["results"]
    s = res["summary"]
    strat, bench, trades = s["strategy"], s["benchmark"], s["trades"]
    ccy = res["base_currency"]
    blabel = res["benchmark"]["symbol"]
    guide_button("backtest.results", _result_notes(res), None)
    _warnings(res)

    cols = st.columns(6)
    cols[0].metric(
        "Total return",
        fmt_pct(strat["total_return"]),
        f"{(strat['total_return'] or 0) - (bench['total_return'] or 0):+.1f} pts vs {blabel}",
        help=f"{blabel} returned {fmt_pct(bench['total_return'])} over the same period.",
    )
    ew = s.get("benchmark_ew") or {}
    cols[1].metric(
        "Per year (CAGR)",
        fmt_pct(strat["cagr"]),
        f"{blabel}: {fmt_pct(bench['cagr'])}",
        delta_color="off",
        help=(
            f"Equal weight: the same stocks held in equal amounts returned "
            f"{fmt_pct(ew.get('cagr'))} a year. That's the like-for-like comparison: the "
            f"strategy holds equal amounts too, while {blabel} weights by company size, so in "
            "years when a few giants lead, any equal-weight portfolio lags it."
            if ew.get("cagr") is not None
            else None
        ),
    )
    cols[2].metric(
        "Sharpe ratio",
        fmt_num(strat["sharpe"]),
        f"{blabel}: {fmt_num(bench['sharpe'])}",
        delta_color="off",
    )
    cols[3].metric(
        "Worst drop",
        fmt_pct(strat["max_drawdown"]),
        f"{blabel}: {fmt_pct(bench['max_drawdown'])}",
        delta_color="off",
    )
    cols[4].metric(
        "Trades",
        trades["trades"],
        f"{fmt_pct(trades['win_rate'], signed=False)} won",
        delta_color="off",
    )
    cols[5].metric(
        "Time invested",
        fmt_pct(s["exposure"], signed=False),
        f"turnover {s['turnover']:.0f}%/yr" if s.get("turnover") is not None else None,
        delta_color="off",
    )
    log = st.toggle("Log scale", key="bt_log")
    st.plotly_chart(build_equity_curve(res["curve"], blabel, ccy, log), use_container_width=True)
    verb = "grew to" if (s["final_equity"] or 0) >= s["initial_capital"] else "shrank to"
    costs = s.get("costs") or {}
    cost_text = (
        f" Trading costs took {costs['total']:,.0f} {ccy} (currency fees "
        f"{costs.get('fx_fee', 0):,.0f}, commissions {costs.get('commission', 0):,.0f}, "
        f"slippage {costs.get('slippage', 0):,.0f})."
        if costs.get("total") is not None
        else ""
    )
    st.caption(
        f"{s['initial_capital']:,.0f} {ccy} {verb} {s['final_equity']:,.0f} {ccy}.{cost_text} "
        f"Grey: {blabel} bought and held with the same money. Dotted: the same stocks held in "
        "equal amounts (the fairest yardstick). Bottom: how far the portfolio was below its "
        "previous high."
    )

    tabs = st.tabs(
        ["📅 Year by year", "🧩 What worked", "📋 Trades", "🔍 Data coverage", "⚙️ Settings"]
    )
    with tabs[0]:
        _walk_forward(res, blabel)
    with tabs[1]:
        _attribution(res)
    with tabs[2]:
        _trades(res["trades"], ccy)
    with tabs[3]:
        _coverage(res["coverage"])
    with tabs[4]:
        st.json(run["spec"], expanded=False)
        st.caption(f"Model: {run['profile_name']} v{run['model_version']} (settings as tested):")
        st.json(run["model_config"], expanded=False)
        _delete(run)
    st.caption(NOT_ADVICE)


def _result_notes(res: dict[str, Any]) -> list[str]:
    s = res["summary"]
    notes = []
    ex = s.get("excess_cagr")
    if ex is not None:
        notes.append(
            f"The strategy made **{fmt_pct(s['strategy']['cagr'])}** a year vs "
            f"**{fmt_pct(s['benchmark']['cagr'])}** for {res['benchmark']['symbol']} "
            f"({'ahead' if ex > 0 else 'behind'} by {abs(ex):.1f} points a year)."
        )
    wf = res.get("walk_forward", {})
    if wf.get("full_years"):
        notes.append(
            f"It beat the benchmark in **{wf['years_beating_benchmark']} of {wf['full_years']}** "
            "full calendar years."
        )
    t = s["trades"]
    if t["trades"]:
        notes.append(
            f"{t['trades']} trades, {fmt_pct(t['win_rate'], signed=False)} profitable; average "
            f"win {fmt_pct(t['avg_win'])}, average loss {fmt_pct(t['avg_loss'])}."
        )
    return notes


def _walk_forward(res: dict[str, Any], blabel: str) -> None:
    wf = res["walk_forward"]
    guide_button("backtest.walk_forward", [], None, label="ⓘ About this split")
    if "in_sample" in wf:
        rows = []
        for key, label in (("in_sample", "Earlier part"), ("out_of_sample", "Later part (check)")):
            seg = wf[key]
            rows.append(
                {
                    "Part": label,
                    "Dates": f"{seg['start']} to {seg['end']}",
                    "Per year": fmt_pct(seg["strategy"]["cagr"]),
                    f"{blabel} per year": fmt_pct(seg["benchmark"]["cagr"]),
                    "Sharpe": fmt_num(seg["strategy"]["sharpe"]),
                    "Worst drop": fmt_pct(seg["strategy"]["max_drawdown"]),
                    "Trades": seg["trades"]["trades"],
                    "Won": fmt_pct(seg["trades"]["win_rate"], signed=False),
                }
            )
        st.dataframe(rows, hide_index=True, use_container_width=True)
    st.plotly_chart(build_yearly(wf["years"], blabel), use_container_width=True)
    st.caption("\\* = part of a year (the test started or ended during it).")


def _attribution(res: dict[str, Any]) -> None:
    f = res["factors"]
    guide_button("backtest.attribution", [], None)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown(f"**Did higher ratings do better?** (next {f['horizon']} sessions)")
        st.plotly_chart(
            build_rating_returns(f["by_rating"], f["horizon"]), use_container_width=True
        )
        if f.get("top_minus_bottom") is not None:
            st.caption(
                f"Top fifth of scores minus bottom fifth: {fmt_pct(f['top_minus_bottom'], 2)} "
                f"per {f['horizon']} sessions on average."
            )
    with c2:
        st.markdown("**Which parts predicted returns?** (information coefficient)")
        parts = [p for p in f["parts"] if p["kind"] in ("composite", "category")]
        st.plotly_chart(build_ic_bars(parts), use_container_width=True)
    with st.expander("Every group of signals"):
        st.plotly_chart(
            build_ic_bars([p for p in f["parts"] if p["kind"] == "grp"]), use_container_width=True
        )
    if f.get("t_stat_method"):
        st.caption(
            "Hover a bar for its t-stat (how sure we can be it isn't luck; above about 3 is "
            f"convincing). Corrected for overlapping returns: {f['t_stat_method']}."
        )
    else:
        st.caption(
            "This run was made before the t-stat correction: its t-stats are too high when "
            "the horizon is longer than 5 sessions. Re-run it for corrected numbers."
        )
    ta = res["trade_attribution"]
    st.markdown("**Trades by what drove the score when they were bought**")
    st.dataframe(
        [
            {
                "Main driver": g["label"],
                "Trades": g["trades"],
                "Won": fmt_pct(g["win_rate"], signed=False),
                "Average return": fmt_pct(g["avg_return"], 2),
                "Profit": round(g["pnl"]),
            }
            for g in ta["by_top_group"]
        ],
        hide_index=True,
        use_container_width=True,
    )
    st.markdown("**Trades when each category was positive vs negative at the buy**")
    st.dataframe(
        [
            {
                "Category": c["label"],
                "Positive: trades": c["positive"]["trades"],
                "Positive: avg return": fmt_pct(c["positive"]["avg_return"], 2),
                "Negative: trades": c["negative"]["trades"],
                "Negative: avg return": fmt_pct(c["negative"]["avg_return"], 2),
                "No data": c["no_data"],
            }
            for c in ta["by_category"]
        ],
        hide_index=True,
        use_container_width=True,
    )


def _trades(trades: list[dict[str, Any]], ccy: str) -> None:
    if not trades:
        st.write("No trades.")
        return
    rows = [
        {
            "Symbol": t["symbol"],
            "Signal": t["signal_date"],
            "Bought": t["entry_date"],
            "Sold": t["exit_date"],
            "Days held": t["hold_sessions"],
            "Return %": t["return_pct"],
            f"Profit ({ccy})": t["pnl"],
            "Why sold": EXIT_REASONS.get(t["exit_reason"], t["exit_reason"]),
            "Score at buy": t["entry_score"],
            "Rating at buy": t["entry_rating"],
            "Main driver": t["top_driver"] or "",
        }
        for t in reversed(trades)
    ]
    event = st.dataframe(
        rows,
        hide_index=True,
        use_container_width=True,
        on_select="rerun",
        selection_mode="single-row",
        column_config={"Return %": st.column_config.NumberColumn(format="%+.2f")},
    )
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    c1, c2 = st.columns([1, 3])
    c1.download_button("Download CSV", buf.getvalue(), "trades.csv", "text/csv")
    sel = event.selection.rows if event and event.selection else []
    if sel and c2.button(f"Open {rows[sel[0]]['Symbol']}"):
        open_stock(rows[sel[0]]["Symbol"])
        st.switch_page(st.session_state["pages"]["stock"])
    st.caption(
        "Prices include dividends (adjusted). Returns are after costs, in the portfolio currency."
    )


def _coverage(cov: dict[str, Any]) -> None:
    st.write(
        f"**{cov['securities_scored']}** of {cov['securities_requested']} stocks had prices in "
        f"the period; **{cov['with_fundamentals']}** have fundamentals; news from "
        f"**{cov['first_news'] or 'none'}**. {cov['stock_days']:,} stock-days scored."
    )
    st.dataframe(
        [
            {
                "Year": y["year"],
                "Stock-days": y["stock_days"],
                "Technical data %": y["technical"],
                "Fundamental data %": y["fundamental"],
                "News data %": y["news"],
                "Average confidence": y["avg_confidence"],
            }
            for y in cov["years"]
        ],
        hide_index=True,
        use_container_width=True,
    )
    st.caption(
        "Share of scored stock-days where each category had data. Where one is missing, its "
        "weight is shared out to the others (and confidence is lower)."
    )
    mem = cov.get("membership")
    if mem:
        st.markdown("**S&P 500 members per year** (including companies that later left)")
        st.dataframe(
            [
                {
                    "Year": y["year"],
                    "Members": y["members"],
                    "With prices": y["with_prices"],
                    "Coverage %": None if y["coverage"] is None else round(100 * y["coverage"]),
                }
                for y in mem
            ],
            hide_index=True,
            use_container_width=True,
        )
        st.caption(
            "Companies that left the index are often ones that did badly, so years where many "
            "of them lack prices look better than they were. Trust years with 95% or more."
        )


# --- 3. compare ------------------------------------------------------------------------------


def _compare() -> None:
    guide_button("backtest.compare", [], None)
    runs = [r for r in call(lambda c: c.backtests("portfolio")) or [] if r["status"] == "done"]
    if len(runs) < 2:
        st.info("Run at least two backtests to compare them.")
        return
    chosen = st.multiselect(
        "Runs to compare (2 to 6)",
        runs,
        default=runs[:2],
        format_func=_run_label,
        max_selections=6,
        key="bt_cmp",
    )
    if len(chosen) < 2:
        return
    data = call(lambda c: c.compare_backtests([r["id"] for r in chosen]))
    if not data:
        return
    st.plotly_chart(build_compare(data["runs"]), use_container_width=True)
    st.dataframe(
        [
            {
                "Run": f"#{r['id']} {r['name']}",
                "Model": f"{r['profile_name']} v{r['model_version']}",
                "Period": f"{r['start']} to {r['end']}",
                "Per year": fmt_pct(r["summary"]["strategy"]["cagr"]),
                "Benchmark per year": fmt_pct(r["summary"]["benchmark"]["cagr"]),
                "Sharpe": fmt_num(r["summary"]["strategy"]["sharpe"]),
                "Worst drop": fmt_pct(r["summary"]["strategy"]["max_drawdown"]),
                "Trades": r["summary"]["trades"]["trades"],
                "Won": fmt_pct(r["summary"]["trades"]["win_rate"], signed=False),
                "Later part per year": fmt_pct(
                    (r["walk_forward"].get("out_of_sample") or {}).get("strategy", {}).get("cagr")
                ),
            }
            for r in data["runs"]
        ],
        hide_index=True,
        use_container_width=True,
    )
    if data["differences"]:
        st.markdown("**What's different between them**")
        st.dataframe(
            [
                {
                    "Setting": d["setting"],
                    **{
                        f"#{r['id']}": str(v)
                        for r, v in zip(data["runs"], d["values"], strict=True)
                    },
                }
                for d in data["differences"]
            ],
            hide_index=True,
            use_container_width=True,
        )
    st.caption(
        "Curves start at 100. When runs cover different periods or stocks, compare them with care. "
        + NOT_ADVICE
    )


# --- 4. event study --------------------------------------------------------------------------


def _event_study(opts: dict[str, Any]) -> None:
    guide_button("backtest.events", [], None)
    with st.expander("New event study", expanded=not call(lambda c: c.backtests("event_study"))):
        profile, body = _model_and_stocks(opts, "ev")
        events = opts["events"]
        chosen = st.multiselect(
            "Events",
            events,
            format_func=lambda e: f"{e['label']} ({e['category']})",
            default=[e for e in events if e["type"] in ("rating:Strong Buy", "rating:Strong Sell")],
            max_selections=20,
            key="ev_types",
        )
        latest = date.fromisoformat(opts["latest_date"])
        c1, c2 = st.columns(2)
        start = c1.date_input(
            "From", latest - timedelta(days=5 * 365), max_value=latest, key="ev_start"
        )
        end = c2.date_input("To", latest, max_value=latest, key="ev_end")
        if st.button("Run event study", type="primary", disabled=not (profile and chosen)):
            body.update(
                {
                    "mode": "event_study",
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "event_types": [e["type"] for e in chosen],
                }
            )
            _submit(body, "event_study")
    picked = _pick_run("event_study", "bt_pick_events")
    if not picked:
        return
    run = call(lambda c: c.backtest(picked["id"]))
    if not run or not _status_box(run):
        return
    res = run["results"]
    _warnings(res)
    types = res["events"]["types"]
    if not types:
        st.info("None of those events happened to these stocks in this period.")
        _delete(run)
        return
    vs = st.toggle("Compare with the market (benchmark)", value=True, key="ev_excess")
    st.plotly_chart(build_event_study(types, excess=vs), use_container_width=True)
    rows = []
    for t in types:
        row: dict[str, Any] = {"Event": t["label"], "Cases": t["count"]}
        for h in t["horizons"]:
            row[f"{h['h']}d avg"] = fmt_pct(h["mean"], 2)
            row[f"{h['h']}d vs mkt"] = fmt_pct(h["mean_excess"], 2)
            row[f"{h['h']}d rose"] = fmt_pct(h["hit_rate"], 0, signed=False)
        rows.append(row)
    st.dataframe(rows, hide_index=True, use_container_width=True)
    with st.expander("Most recent cases"):
        t = st.selectbox("Event", types, format_func=lambda t: t["label"], key="ev_recent")
        st.dataframe(
            [
                {
                    "Symbol": r["symbol"],
                    "Event date": r["date"],
                    "Bought": r["entry_date"],
                    **{f"{h}d %": r["returns"].get(str(h)) for h in res["events"]["horizons"]},
                }
                for r in t["recent"]
            ],
            hide_index=True,
            use_container_width=True,
        )
    st.caption(
        "Each case is bought at the next open after the event and measured at the close "
        "that many sessions later. " + NOT_ADVICE
    )
    _delete(run)


# --- 5. time machine -------------------------------------------------------------------------


def _time_machine(opts: dict[str, Any]) -> None:
    guide_button("backtest.time_machine", [], None)
    with st.expander("Go back to a date", expanded=not call(lambda c: c.backtests("time_machine"))):
        profile, body = _model_and_stocks(opts, "tm")
        latest = date.fromisoformat(opts["latest_date"])
        on = st.date_input("Date", latest - timedelta(days=180), max_value=latest, key="tm_date")
        if st.button("Show the screener on that date", type="primary", disabled=not profile):
            body.update({"mode": "time_machine", "start": on.isoformat(), "end": on.isoformat()})
            _submit(body, "time_machine")
    picked = _pick_run("time_machine", "bt_pick_tm")
    if not picked:
        return
    run = call(lambda c: c.backtest(picked["id"]))
    if not run or not _status_box(run):
        return
    res = run["results"]
    hs = [str(h) for h in res["horizons"]]
    st.subheader(f"The screener at the close of {res['date']}")
    _warnings(res)
    bench = res["benchmarks"]
    st.markdown("**How each rating did afterwards** (average return, bought at the next open)")
    st.dataframe(
        [
            {
                "Rating": rating_text(b["rating"]),
                "Stocks": b["count"],
                **{f"+{h} sessions": fmt_pct(b["avg_returns"].get(h), 2) for h in hs},
            }
            for b in res["by_rating"]
        ]
        + [
            {
                "Rating": f"Benchmark ({m})",
                "Stocks": None,
                **{f"+{h} sessions": fmt_pct(v.get(h), 2) for h in hs},
            }
            for m, v in bench.items()
        ],
        hide_index=True,
        use_container_width=True,
    )
    ratings = st.multiselect("Show ratings", RATINGS, default=RATINGS, key="tm_ratings")
    rows = [r for r in res["rows"] if r["rating"] in ratings]
    st.dataframe(
        [
            {
                "Symbol": r["symbol"],
                "Name": r["name"],
                "Rating": rating_text(r["rating"]),
                "Score": r["composite"],
                "Conf.": r["confidence"],
                "Top driver": r["top_driver"] or "",
                **{f"+{h}": r["returns"].get(h) for h in hs},
            }
            for r in rows
        ],
        hide_index=True,
        use_container_width=True,
        column_config={
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f"),
            **{
                f"+{h}": st.column_config.NumberColumn(f"+{h} sessions %", format="%+.1f")
                for h in hs
            },
        },
    )
    st.caption(
        "Scores use only what was public by that day's close. Returns are what happened "
        "next (dividends included). " + NOT_ADVICE
    )
    _delete(run)
