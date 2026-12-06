"""Optimizer: the overnight search over weightings and trading rules, with overfitting checks,
a suggested model version and recommended backtest rules."""

import json
from typing import Any

from charts import build_heatmap, build_ic_heatmap, build_knob_ranges, build_sensitivity
from common import call, profile_picker
from guide import guide_button
from ml_ui import ml_section

import streamlit as st

NOT_ADVICE = (
    "Personal research tool, not investment advice. Past results don't predict future ones."
)
STATUS_ICONS = {"queued": "⏳", "running": "⚙️", "done": "✅", "failed": "❌"}
PASS = {True: "✅ pass", False: "❌ fail", None: "… n/a"}


def optimizer_page() -> None:
    st.title("Optimizer")
    st.caption(NOT_ADVICE)
    guide_button("optimizer")
    st.write(
        "Leave it running: it tries many weightings and trading rules on the design years, "
        "picks a robust setting (not a lucky peak), then checks it on later years it never "
        "tuned on, with overfitting tests. You decide whether to save the result."
    )
    with st.expander("Start an optimizer run", expanded=False):
        _form()
    runs = call(lambda c: c.optimizer_runs()) or []
    if not runs:
        st.info("No optimizer runs yet.")
        return
    active = [r for r in runs if r["status"] in ("queued", "running")]
    if active:
        r = active[0]
        st.progress(float(r["progress"] or 0), text=f"{r['name']}: {r['stage'] or 'waiting'}")
        st.button("Refresh", key="op_refresh")
    chosen = st.selectbox(
        "Run",
        runs,
        format_func=lambda r: f"{STATUS_ICONS.get(r['status'], '')} #{r['id']} {r['name']}",
        key="op_run",
    )
    if chosen:
        _show(chosen["id"])


def _form() -> None:
    opts = call(lambda c: c.optimizer_options())
    if not opts:
        return
    profile = profile_picker("op_profile")
    if not profile:
        return
    universes: dict[str, str] = opts["universes"]
    sizes: dict[str, str] = opts["sizes"]
    research = opts.get("research_runs") or []
    d = opts["defaults"]
    with st.form("op_form"):
        c1, c2 = st.columns(2)
        universe = c1.selectbox(
            "Stocks", list(universes), format_func=lambda k: universes[k], key="op_universe"
        )
        size = c2.selectbox(
            "Search size", list(sizes), index=0, format_func=lambda k: sizes[k], key="op_size"
        )
        rr = st.selectbox(
            "Also try a research run's suggested weights",
            [None, *research],
            format_func=lambda r: "No" if r is None else f"#{r['id']} {r['name']}",
        )
        c3, c4, c5 = st.columns(3)
        base = c3.selectbox("Currency", ["CAD", "USD"])
        slippage = c4.number_input(
            "Slippage per side (bps)", 0.0, 500.0, float(d["slippage_bps"]), step=5.0
        )
        commission = c5.number_input(
            "Commission per trade", 0.0, 100.0, float(d["commission"]), step=1.0
        )
        c6, c7 = st.columns(2)
        fx_fee = c6.number_input(
            "Currency conversion fee %", 0.0, 5.0, float(d["fx_fee_pct"]), step=0.1
        )
        random_n = c7.number_input(
            "Random portfolios to compare with",
            0,
            1000,
            int(d["random_portfolios"]),
            step=50,
            help="More = a firmer answer, but slower.",
        )
        trial = st.checkbox(
            "Trial on 40 stocks first (a few minutes)",
            value=False,
            help="Checks that a full run will work before you leave one running for hours. "
            "Too few stocks to judge the model.",
        )
        deep = st.checkbox(
            "Deep search of the weights",
            value=False,
            help=opts.get("deep")
            or "Also tries thousands of weightings inside technical and fundamental.",
        )
        deep_ind = st.checkbox(
            "Also try indicator settings (RSI length, MACD, …)",
            value=False,
            help=opts.get("deep_indicators")
            or "The deep search also tries other indicator lengths and thresholds.",
        )
        ml = st.checkbox(
            "Machine-learning model (decision trees) instead of weights",
            value=bool((profile.get("config") or {}).get("ml")),
            help=opts.get("ml")
            or "Trains gradient-boosted trees on the design years, then tests them.",
        )
        name = st.text_input("Name (optional)", max_chars=120)
        go = st.form_submit_button("Start", type="primary")
    if go:
        spec: dict[str, Any] = {
            "universe": universe,
            "size": size,
            "base_currency": base,
            "slippage_bps": float(slippage),
            "commission": float(commission),
            "fx_fee_pct": float(fx_fee),
            "random_portfolios": int(random_n),
            "research_run_id": rr["id"] if rr else None,
            "max_stocks": 40 if trial else None,
            "deep": bool(deep or deep_ind) and not ml,
            "deep_indicators": bool(deep_ind) and not ml,
            "ml": bool(ml),
        }
        body = {"profile_id": profile["id"], "name": name or None, "spec": spec}
        if call(lambda c: c.create_optimizer(body)):
            st.success("Started. Check back later: you can close the browser.")


def _show(run_id: int) -> None:
    run = call(lambda c: c.optimizer_run(run_id))
    if not run:
        return
    if run["status"] == "failed":
        st.error(run["error"] or "Failed.")
    if run["status"] != "done":
        st.info(f"{run['stage'] or 'Waiting'} ({round(100 * (run['progress'] or 0))}%)")
        _delete(run)
        return
    summary: dict[str, Any] = run["summary"] or {}
    _downloads(run, summary)
    _headline(run, summary)
    if (summary.get("membership") or {}).get("warning"):
        st.warning(summary["membership"]["warning"])
    names = ["Checks", "Rules", "Weightings", "Report", "Save & backtest"]
    if summary.get("deep"):
        names.insert(3, "Deep search")
    if summary.get("ml"):
        names.insert(3, "Machine learning")
    tabs = dict(zip(names, st.tabs(names), strict=True))
    with tabs["Checks"]:
        _checks(summary)
    with tabs["Rules"]:
        _rules(summary)
    with tabs["Weightings"]:
        _weights(summary)
    if "Deep search" in tabs:
        with tabs["Deep search"]:
            _deep(summary["deep"])
    if "Machine learning" in tabs:
        with tabs["Machine learning"]:
            ml_section(summary["ml"])
    with tabs["Report"]:
        st.markdown(run["report"] or "")
    with tabs["Save & backtest"]:
        _save(run, summary)
    _delete(run)


def _downloads(run: dict[str, Any], summary: dict[str, Any]) -> None:
    rid = run["id"]
    c1, c2, c3, c4 = st.columns(4)
    c1.download_button(
        "⬇ report.md",
        run["report"] or "",
        file_name=f"optimizer_{rid}_report.md",
        mime="text/markdown",
    )
    c2.download_button(
        "⬇ summary.json",
        json.dumps(summary, separators=(",", ":")),
        file_name=f"optimizer_{rid}_summary.json",
        mime="application/json",
    )
    c3.download_button(
        "⬇ suggested_model.json",
        json.dumps(run["suggested_config"] or {}, indent=1),
        file_name=f"optimizer_{rid}_suggested_model.json",
        mime="application/json",
    )
    c4.download_button(
        "⬇ strategy.json",
        json.dumps(run["strategy"] or {}, indent=1),
        file_name=f"optimizer_{rid}_strategy.json",
        mime="application/json",
    )


def _headline(run: dict[str, Any], summary: dict[str, Any]) -> None:
    h = run.get("headline") or {}
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Checks passed", f"{h.get('checks_passed', 0)} / {h.get('checks_total', 0)}")
    c2.metric(
        "Validation Sharpe",
        h.get("validation_sharpe") if h.get("validation_sharpe") is not None else "n/a",
        help="On years the search never saw. The index's is shown underneath.",
    )
    c2.caption(f"Index: {h.get('index_sharpe', 'n/a')}")
    excess = h.get("validation_excess")
    c3.metric("Yearly return vs index", "n/a" if excess is None else f"{excess:+.2f}%")
    c4.metric(
        "Settings tried",
        h.get("trials") or 0,
        help=f"This run. All tries so far: {summary.get('trials_total', 'n/a')}.",
    )
    w = summary.get("weights") or {}
    st.write(f"**Weights:** {h.get('weights') or 'n/a'}. {w.get('why') or ''}")
    st.caption(
        f"Design years {summary.get('design')}, validation years {summary.get('validation')}. "
        "The final holdout years were not used."
    )


def _checks(summary: dict[str, Any]) -> None:
    acc = summary.get("acceptance") or []
    st.dataframe(
        [{"Check": a["check"], "Result": PASS[a["passed"]], "Value": a["value"]} for a in acc],
        hide_index=True,
        width="stretch",
    )
    ck = summary.get("checks") or {}
    rows = []
    for label, key in (
        ("Chosen rules, design years", "design"),
        ("Current model, design years", "current_design"),
        ("Chosen rules, validation years", "validation"),
        ("Chosen rules, validation, costs doubled", "validation_costs2"),
        ("Current model, validation years", "current_validation"),
    ):
        v = ck.get(key)
        if isinstance(v, dict):
            rows.append(
                {
                    "Run": label,
                    "Sharpe": v.get("sharpe"),
                    "Yearly %": v.get("cagr"),
                    "Max drawdown %": v.get("max_drawdown"),
                    "Trades": v.get("trades"),
                    "Index Sharpe": v.get("bench_sharpe"),
                    "Equal-weight Sharpe": v.get("ew_sharpe"),
                }
            )
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    rand = ck.get("random") or {}
    if rand.get("runs"):
        st.write(
            f"Random portfolios: {rand['runs']} runs, median Sharpe {rand.get('median_sharpe')}, "
            f"best 5% above {rand.get('p95_sharpe')}. "
            f"The chosen rules beat {round(100 * (rand.get('beats') or 0))}% of them."
        )
    boot = ck.get("bootstrap") or {}
    if boot.get("sharpe"):
        st.write(f"Bootstrap Sharpe range (5% to 95%): {boot['sharpe'][0]} to {boot['sharpe'][1]}")
    lyo = ck.get("leave_year_out")
    if lyo:
        st.caption("Design-year Sharpe with each year left out:")
        st.dataframe([lyo], hide_index=True, width="stretch")


def _rules(summary: dict[str, Any]) -> None:
    rs = summary.get("rules") or {}
    chosen = rs.get("chosen") or {}
    st.write("**Chosen rules** (from a plateau of good settings):")
    st.json(chosen, expanded=True)
    st.caption(
        "Each heatmap cell averages the design-year Sharpe over the other settings. A broad "
        "green area is reassuring; a lone green cell is probably luck."
    )
    for i, hm in enumerate(rs.get("heatmaps") or []):
        st.plotly_chart(build_heatmap(hm), width="stretch", key=f"op_hm_{i}")
    top = rs.get("top") or []
    if top:
        st.write("Best settings by design-year Sharpe (plateau = with neighbours):")
        st.dataframe(top, hide_index=True, width="stretch")


def _weights(summary: dict[str, Any]) -> None:
    w = summary.get("weights") or {}
    st.caption(
        "IC: how well each weighting's scores ranked stocks by their next return. Design IC "
        "chose the weights; validation IC shows whether that held up. Stress rows (±20% on a "
        "category) show how sensitive the result is and are never chosen."
    )
    rows = []
    for key, c in (w.get("candidates") or {}).items():
        vs = c.get("vs_current") or [None, None]
        rows.append(
            {
                "Weighting": ("➡ " if key == w.get("chosen") else "") + c["label"],
                "Kind": c["kind"],
                "Design IC": c["design"][0],
                "t": c["design"][1],
                "Validation IC": c["validation"][0],
                "vs current": vs[0],
                "t vs current": vs[1],
            }
        )
    st.dataframe(rows, hide_index=True, width="stretch")


def _deep(deep: dict[str, Any]) -> None:
    if "error" in deep:
        st.warning(f"The deep search didn't run: {deep['error']}")
        return
    cur, ch = deep.get("current") or {}, deep.get("chosen") or {}
    st.caption(
        f"Tried {deep.get('evaluated', 0)} weightings over {deep.get('knob_count', 0)} knobs, "
        "judged by IC on the design years (how well the scores ranked stocks by their next "
        "return). Validation IC is shown, never used to choose."
    )
    c1, c2, c3 = st.columns(3)
    c1.metric("Current: design IC", cur.get("design_ic"))
    c2.metric(
        "Chosen: design IC",
        ch.get("design_ic"),
        delta=None
        if ch.get("design_ic") is None or cur.get("design_ic") is None
        else round(ch["design_ic"] - cur["design_ic"], 4),
    )
    c3.metric(
        "Chosen: validation IC",
        ch.get("validation_ic"),
        delta=None
        if ch.get("validation_ic") is None or cur.get("validation_ic") is None
        else round(ch["validation_ic"] - cur["validation_ic"], 4),
        help=f"Current model: {cur.get('validation_ic')}",
    )
    wf = deep.get("walk_forward")
    if wf:
        st.info(
            f"**Walk-forward:** picking the best weighting from earlier years only beat the "
            f"current model in {wf['better_years']} of {len(wf['years'])} later design years "
            f"(average IC difference {wf['mean_diff']}, t {wf['t']}). This is the honest "
            "estimate of what the search adds."
        )
    knobs = deep.get("knobs") or []
    if knobs:
        st.write("**What each knob does on its own** (the rest as the current model):")
        st.plotly_chart(build_knob_ranges(knobs), width="stretch", key="op_deep_ranges")
        pick = st.selectbox(
            "Look at one knob", knobs, format_func=lambda k: k["label"], key="op_deep_knob"
        )
        if pick:
            st.plotly_chart(
                build_sensitivity(pick, cur.get("design_ic")),
                width="stretch",
                key="op_deep_knob_chart",
            )
            st.caption(
                "A smooth slope or a flat top is a real effect you can rely on; a single tall "
                "bar among short ones is probably luck."
            )
    pairs = deep.get("pairs") or []
    if pairs:
        st.write("**Pairs of the most influential knobs** (design IC):")
        for i, p in enumerate(pairs):
            st.plotly_chart(build_ic_heatmap(p), width="stretch", key=f"op_deep_pair_{i}")
    changes = ch.get("changes") or []
    if changes:
        st.write(
            "**Changes in the chosen weighting** (the best plateau, shrunk halfway toward "
            'equal weights). It competes as "Deep search" in the Weightings tab.'
        )
        rows = sorted(
            changes, key=lambda c: (c.get("kind") != "indicator", -abs(c["to"] - c["from"]))
        )
        st.dataframe(
            [
                {
                    "Knob": c["label"],
                    "From": c.get("from_label", c["from"]),
                    "To": c.get("to_label", c["to"]),
                }
                for c in rows
            ],
            hide_index=True,
            width="stretch",
        )
    top = deep.get("top") or []
    if top:
        st.write("**Best weightings found** (plateau = average with its neighbours):")
        st.dataframe(top, hide_index=True, width="stretch")


def _save(run: dict[str, Any], summary: dict[str, Any]) -> None:
    st.write(
        "Saving adds a new version of the model with the chosen weights and buy/sell cutoffs; "
        "old versions are kept. Then backtest it with the recommended rules."
    )
    st.json(summary.get("suggested_thresholds") or {}, expanded=False)
    key = f"op_saved_{run['id']}"
    if st.button("Save as a new model version", key=f"op_save_{run['id']}", type="primary"):
        res = call(lambda c: c.save_optimizer_suggestion(run["id"]))
        if res:
            st.session_state[key] = res
            st.success(f"Saved as version {res['version']}.")
            if res.get("warning"):
                st.warning(res["warning"])
    saved = st.session_state.get(key)
    if saved and summary.get("validation"):
        start, end = summary["validation"]
        label = "Backtest the saved version on the validation years"
        if st.button(label, key=f"op_bt_{run['id']}"):
            spec = run.get("spec") or {}
            body = {
                "mode": "portfolio",
                "name": f"Optimizer run {run['id']} rules",
                "profile_id": saved["profile_id"],
                "version_id": saved["version_id"],
                "universe": spec.get("universe", "sp500"),
                "start": start,
                "end": end,
                "base_currency": spec.get("base_currency", "CAD"),
                "strategy": run["strategy"],
            }
            bt = call(lambda c: c.create_backtest(body))
            if bt:
                st.success(f"Backtest #{bt['id']} started: see the Backtest Lab.")


def _delete(run: dict[str, Any]) -> None:
    if run["status"] == "running":
        return
    if st.button("Delete this run", key=f"op_del_{run['id']}", type="tertiary"):
        call(lambda c: c.delete_optimizer(run["id"]))
        st.rerun()
