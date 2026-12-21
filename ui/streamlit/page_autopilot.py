"""Autopilot page (ADR 0016): the champion model, why it is trusted and how it weighs things,
the challengers and their gates, the readiness bar and every decision. Paper only: nothing
here places a real order."""

from datetime import datetime
from typing import Any

from charts import build_paper_curve
from common import DISCLAIMER, call, fmt_pct
from guide import guide_button

import streamlit as st

STATUS_ICON = {
    "researching": "🔬",
    "optimizing": "🎛️",
    "validated": "✅",
    "paper": "💼",
    "promoted": "🏆",
    "rejected": "❌",
    "retired": "💤",
}
SOURCE = {
    "tweak": "Fine-tune the champion",
    "lessons": "Apply what the searches learned",
    "fresh": "Fresh search (every indicator)",
    "research": "Research, then optimize",
    "classic": "Classic recipe",
}


def _when(iso: str | None) -> str:
    if not iso:
        return ""
    return datetime.fromisoformat(iso).astimezone().strftime("%b %d %H:%M")


def _prob(p: float | None) -> str:
    return "—" if p is None else f"{p:.0%}"


def check_line(c: dict[str, Any]) -> str:
    """One gate as a line: ✅/❌/❔, the check, and its value."""
    icon = {True: "✅", False: "❌"}.get(c.get("passed"), "❔")
    v = c.get("value")
    val = f" ({v:.3g})" if isinstance(v, int | float) and not isinstance(v, bool) else ""
    return f"{icon} {c['check']}{val}"


GROUP_TITLES = {
    "required": "Always required",
    "goal": "Goal: beat the index",
    "champion": "Or: a clear step up from the champion",
}


def gate_lines(gates: list[dict[str, Any]]) -> list[str]:
    """The gates as lines, grouped when they carry groups (runs from 2026-12-12 on): the
    checks every challenger needs, then the goal and its alternative."""
    if not any("group" in g for g in gates):
        return [check_line(g) for g in gates]
    out: list[str] = []
    for key, title in GROUP_TITLES.items():
        rows = [g for g in gates if g.get("group") == key]
        if rows:
            out.append(f"**{title}**")
            out += [check_line(g) for g in rows]
    return out


PROGRESS_ICON = {"ok": "✅", "watch": "👀", "problem": "⚠️"}


def progress_lines(p: dict[str, Any]) -> list[str]:
    """Each progress finding as a line: icon, title, detail."""
    return [
        f"{PROGRESS_ICON.get(f.get('status', ''), '•')} **{f['title']}**: {f['detail']}"
        for f in p.get("findings") or []
    ]


def _progress(p: dict[str, Any] | None) -> None:
    st.subheader("Is it working?")
    if not p:
        st.caption("Nothing to judge yet.")
        return
    show = {"ok": st.success, "watch": st.info, "problem": st.warning}.get(
        str(p.get("status")), st.info
    )
    show(p.get("verdict") or "")
    for line in progress_lines(p):
        st.markdown(line)
    trend = p.get("best_over_time") or []
    if len(trend) > 1:
        import pandas as pd

        df = pd.DataFrame(
            {
                "date": [pd.Timestamp(t["at"]) for t in trend],
                "best vs index (%/yr)": [t["best"] for t in trend],
            }
        ).set_index("date")
        st.caption("Best challenger so far against the index, on years the search never saw")
        st.line_chart(df)
    st.caption(
        "Checked automatically every half hour; a problem is also sent to Discord (once a week "
        "for each). Weekly and monthly summaries include this list."
    )


def strategy_words(s: dict[str, Any] | None) -> str:
    if not s:
        return "—"
    parts = [f"up to {s.get('max_positions', '?')} stocks"]
    every = s.get("rebalance_every")
    if every:
        parts.append(
            "looks for new buys every day" if every == 1 else f"new buys every {every} days"
        )
    if s.get("stop_loss_pct"):
        parts.append(f"stop-loss {s['stop_loss_pct']:g}%")
    if s.get("trailing_stop_pct"):
        parts.append(f"trailing stop {s['trailing_stop_pct']:g}%")
    if s.get("max_hold_sessions"):
        parts.append(f"sells after {s['max_hold_sessions']} days at most")
    if s.get("entry_ratings"):
        parts.append("buys on " + " / ".join(s["entry_ratings"]))
    if s.get("market_filter_days"):
        parts.append(
            f"no new buys while the index is below its {s['market_filter_days']}-day average "
            f"(sells the weakest {s.get('market_filter_sell_pct', 50):g}% when it turns)"
        )
    if s.get("max_per_sector"):
        parts.append(f"at most {s['max_per_sector']} per sector")
    if s.get("max_position_pct"):
        parts.append(f"each buy at most {s['max_position_pct']:g}% of the account")
    if s.get("min_hold_sessions"):
        parts.append(f"holds at least {s['min_hold_sessions']} days before a score sell")
    if s.get("us_dividend_withholding_pct"):
        parts.append(f"{s['us_dividend_withholding_pct']:g}% US dividend tax counted")
    return "; ".join(parts) + "."


def _settings(data: dict[str, Any], models: list[dict[str, Any]]) -> None:
    s = data["settings"]
    with st.form("autopilot_settings"):
        on = st.toggle("Autopilot on", value=s["enabled"])
        c1, c2 = st.columns(2)
        ids = [m["id"] for m in models]
        names = {m["id"]: m["name"] for m in models}
        start = (
            c1.selectbox(
                "Start the champion from",
                ids,
                index=ids.index(s["start_profile_id"]) if s["start_profile_id"] in ids else 0,
                format_func=lambda i: names.get(i, str(i)),
                help="Only used when the champion is first created.",
                disabled=bool(s["champion_profile_id"]),
            )
            if ids
            else None
        )
        unis = data["universes"]
        uni = c2.selectbox(
            "Stocks it may buy",
            list(unis),
            index=list(unis).index(s["universe"]),
            format_func=lambda k: unis[k],
        )
        c3, c4, c5 = st.columns(3)
        ccy = c3.selectbox(
            "Currency", ["CAD", "USD"], index=["CAD", "USD"].index(s["base_currency"])
        )
        cash = c4.number_input(
            "Paper cash", min_value=1000.0, value=float(s["starting_cash"]), step=5000.0
        )
        slots = c5.number_input(
            "Challengers on paper at once", min_value=1, max_value=5, value=int(s["max_paper"])
        )
        c6, c7, c8 = st.columns(3)
        comm = c6.number_input("Commission per trade", min_value=0.0, value=float(s["commission"]))
        slip = c7.number_input("Slippage (bps)", min_value=0.0, value=float(s["slippage_bps"]))
        fx = c8.number_input(
            "Currency conversion fee %",
            min_value=0.0,
            max_value=5.0,
            value=float(s["fx_fee_pct"]),
            help="Many Canadian brokers charge about 1.5% to convert CAD and USD.",
        )
        st.caption(
            "Cash, currency and costs apply to accounts Autopilot creates from now on; the "
            "champion's existing account keeps its own."
        )
        if st.form_submit_button("Save", type="primary"):
            body = {
                "enabled": on,
                "universe": uni,
                "base_currency": ccy,
                "starting_cash": cash,
                "commission": comm,
                "slippage_bps": slip,
                "fx_fee_pct": fx,
                "max_paper": int(slots),
                "start_profile_id": start,
            }
            if call(lambda c: c.update_autopilot(body)) is not None:
                st.rerun()


def _champion(ch: dict[str, Any], data: dict[str, Any]) -> None:
    st.subheader(f"🏆 Champion: {ch['name']} v{ch['version']}")
    st.caption(f"Since {_when(ch['since'])}" + (f" · {ch['note']}" if ch.get("note") else ""))
    idx = ch["index"]
    m = st.columns(5)
    m[0].metric("Paper return", fmt_pct(ch["return_pct"]))
    m[1].metric(f"{idx} same period", fmt_pct(ch["index_return_pct"]))
    m[2].metric("Chance it beats the index", _prob(ch["prob_vs_index"]))
    m[3].metric("Worst drop", fmt_pct(ch["max_drawdown_pct"]))
    m[4].metric("Closed trades", ch["closed_trades"])
    perf = ch["performance"]
    if perf["curve"]:
        ccy = data["settings"]["base_currency"]
        st.plotly_chart(build_paper_curve(perf["curve"], perf["benchmarks"], ccy), width="stretch")
    else:
        st.info(
            "The champion's paper account has no trading days yet. It starts after the next "
            "nightly scores."
        )

    left, right = st.columns(2)
    with left:
        st.markdown("#### Why trust it")
        promoted = ch.get("promoted_from")
        if promoted:
            st.markdown(f"Promoted from challenger #{promoted['id']} ({promoted['label']}).")
            for line in gate_lines(promoted.get("gates") or []):
                st.markdown(line)
            p = promoted.get("paper") or {}
            if p:
                st.markdown(
                    f"Then on paper for {p.get('sessions')} sessions: "
                    f"{fmt_pct(p.get('return_pct'))} vs the old champion's "
                    f"{fmt_pct(p.get('champion_return_pct'))} and the index's "
                    f"{fmt_pct(p.get('index_return_pct'))}; chance it was better than the old "
                    f"champion {_prob(p.get('prob_vs_champion'))}."
                )
        else:
            r = data["rules"]
            st.markdown(
                "This is still the model you started with: **it hasn't earned its place yet**. "
                "A challenger replaces it only after passing every backtest check on years the "
                f"search never saw, then trading on paper for at least {r['min_paper_sessions']} "
                f"sessions and beating it with {r['promote_vs_champion']:.0%} probability (and "
                f"the index with {r['promote_vs_index']:.0%})."
            )
    with right:
        st.markdown("#### How it weighs things")
        for line in ch["sentences"]:
            st.markdown(f"- {line}")
        if ch["untested_share"] > 0:
            st.caption(
                f"News and social make up {ch['untested_share']:.0%} of the score. They have no "
                "history to backtest, so Autopilot keeps them at "
                f"{data['rules']['untested_cap']:.0%} or less and judges them on paper."
            )
        st.markdown(f"**Trading rules:** {strategy_words(ch.get('strategy'))}")
        w = ch["weights"]
        with st.expander("Biggest groups and signals"):
            st.dataframe(
                [
                    {"Group": g["label"], "Share of the score": f"{g['share']:.1%}"}
                    for g in w["groups"]
                ],
                hide_index=True,
                width="stretch",
            )
            st.dataframe(
                [
                    {"Signal": s["label"], "Share of the score": f"{s['share']:.1%}"}
                    for s in w["signals"]
                ],
                hide_index=True,
                width="stretch",
            )

    st.markdown("#### Ready for real money?")
    ready = ch["readiness"]
    done = sum(1 for r in ready if r.get("passed") is True)
    st.progress(done / len(ready), text=f"{done} of {len(ready)}")
    for r in ready:
        icon = {True: "✅", False: "⬜"}.get(r.get("passed"), "❔")
        st.markdown(f"{icon} {r['check']}")
    st.caption(
        "Trading often inside a TFSA can lead the CRA to treat it as a business and tax the "
        "gains. Autopilot prefers few trades, but check before trading real money."
    )


def _leaderboard(cands: list[dict[str, Any]]) -> None:
    st.subheader("Challengers")
    if not cands:
        st.caption("None yet. Autopilot starts one experiment a night.")
        return
    rows = []
    for c in cands:
        p = c.get("paper") or {}
        rows.append(
            {
                "#": c["id"],
                "Status": f"{STATUS_ICON.get(c['status'], '')} {c['status_words']}",
                "Idea": c["label"],
                "Backtest vs index (%/yr)": c["score"],
                "Paper sessions": p.get("sessions"),
                "Paper return %": p.get("return_pct"),
                "Beats champion": _prob(p.get("prob_vs_champion")) if p else None,
                "Why": c.get("reason") or "",
            }
        )
    st.dataframe(rows, hide_index=True, width="stretch")
    pick = st.selectbox(
        "Details",
        [c["id"] for c in cands],
        format_func=lambda i: next(f"#{c['id']} {c['label']}" for c in cands if c["id"] == i),
    )
    c = next(x for x in cands if x["id"] == pick)
    st.markdown(
        f"**Source:** {SOURCE.get(c['source'], c['source'])} · started {_when(c['created_at'])}"
    )
    for line in gate_lines(c.get("gates") or []):
        st.markdown(line)
    if c.get("paper"):
        for reason in c["paper"].get("reasons", []):
            st.markdown(f"- {reason}")
    links = []
    if c.get("optimizer_run_id"):
        links.append(f"optimizer run #{c['optimizer_run_id']}")
    if c.get("research_run_id"):
        links.append(f"research run #{c['research_run_id']}")
    if c.get("paper_account_id"):
        links.append(f"paper account #{c['paper_account_id']}")
    if links:
        st.caption("See " + ", ".join(links) + " on their pages.")


def autopilot_page() -> None:
    st.title("Autopilot")
    guide_button("autopilot")
    st.caption(
        "Keeps testing new versions of the model, runs the promising ones on paper, and switches "
        "to a better one only when it has earned it. Paper money only."
    )
    data = call(lambda c: c.autopilot())
    if data is None:
        return
    models = call(lambda c: c.models()) or []
    s = data["settings"]
    with st.expander("Settings", expanded=not s["enabled"]):
        _settings(data, models)
    if s.get("last_error"):
        st.warning(f"Last run failed: {s['last_error']}")
    if s["enabled"]:
        c1, c2 = st.columns([1, 3])
        if c1.button("Run a step now") and call(lambda c: c.run_autopilot()) is not None:
            st.rerun()
        c2.caption(
            f"Last step: {_when(s['last_tick_at']) or 'not yet'} · "
            "experiments run back to back, pausing for the evening data jobs"
        )
    for r in data.get("running") or []:
        st.progress(
            r.get("progress") or 0.0, text=f"Running: {r['name']} · {r.get('stage') or r['status']}"
        )
    if s["enabled"] or data.get("candidates"):
        _progress(data.get("progress"))
    if data.get("champion"):
        _champion(data["champion"], data)
    elif s["enabled"]:
        st.info("The champion is being set up.")
    else:
        st.info("Switch Autopilot on in Settings to create the champion and start experimenting.")
    _leaderboard(data.get("candidates") or [])
    st.subheader("Decision log")
    log = data.get("log") or []
    if log:
        for e in log[:40]:
            st.markdown(f"`{_when(e['at'])}` {e['message']}")
    else:
        st.caption("Nothing yet.")
    _export()
    st.caption(DISCLAIMER)


def _export() -> None:
    st.subheader("Export for review")
    st.caption(
        "One file with everything needed to judge whether Autopilot is improving: the "
        "champion's versions and weights, every challenger's checks and paper record, each "
        "optimizer and research run's results, paper trading against the index, and the "
        "decision log. Upload it to Claude to have the outcomes analysed. No passwords or "
        "webhook links are included."
    )
    if st.button("Prepare export"):
        text = call(lambda c: c.autopilot_export())
        if text is not None:
            st.session_state["autopilot_export"] = text
    text = st.session_state.get("autopilot_export")
    if text:
        st.download_button(
            f"Download autopilot_export.json ({len(text) // 1024} KB)",
            text,
            file_name="autopilot_export.json",
            mime="application/json",
            type="primary",
        )
