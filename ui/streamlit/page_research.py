"""Research: which signals actually predicted returns, whether a different weighting (or
machine learning) would have done better, and a suggested model to save and backtest."""

import json
from typing import Any

from common import call, profile_picker
from guide import guide_button

import streamlit as st

NOT_ADVICE = (
    "Personal research tool, not investment advice. Past results don't predict future ones."
)
STATUS_ICONS = {"queued": "⏳", "running": "⚙️", "done": "✅", "failed": "❌"}
MODEL_NAMES = {
    "current": "Current model",
    "equal": "Equal weights (kept signals)",
    "ic_weighted": "IC-weighted",
    "ridge": "Ridge regression",
    "gbt": "Gradient-boosted trees",
    "gbt_additive": "Trees without interactions",
}
VERDICTS = {
    "keep": "✅ keep",
    "flip": "🔄 works backwards",
    "drop": "✖ drop",
    "no data": "… no data",
}


def research_page() -> None:
    st.title("Research")
    st.caption(NOT_ADVICE)
    guide_button("research")
    st.write(
        "Tests every signal on years of history: which ones really ranked stocks by what "
        "they returned next, whether another weighting (or machine learning) beats the current "
        "model, and suggests new weights. Download the report and summary to get a second "
        "opinion from Claude."
    )
    with st.expander("Start a research run", expanded=False):
        _form()
    runs = call(lambda c: c.research_runs()) or []
    if not runs:
        st.info("No research runs yet.")
        return
    active = [r for r in runs if r["status"] in ("queued", "running")]
    if active:
        r = active[0]
        st.progress(float(r["progress"] or 0), text=f"{r['name']}: {r['stage'] or 'waiting'}")
        st.button("Refresh", key="rs_refresh")
    chosen = st.selectbox(
        "Run",
        runs,
        format_func=lambda r: f"{STATUS_ICONS.get(r['status'], '')} #{r['id']} {r['name']}",
        key="rs_run",
    )
    if chosen:
        _show(chosen["id"])


def _form() -> None:
    opts = call(lambda c: c.research_options())
    if not opts:
        return
    profile = profile_picker("rs_profile")
    if not profile:
        return
    universes: dict[str, str] = opts["universes"]
    with st.form("rs_form"):
        universe = st.selectbox(
            "Stocks", list(universes), format_func=lambda k: universes[k], key="rs_universe"
        )
        c1, c2, c3 = st.columns(3)
        step = c1.number_input(
            "Sample every N sessions", 1, 21, 5, help="Smaller = more rows, slower, more precise."
        )
        horizon = c2.selectbox(
            "Judge on returns over (sessions)",
            ["By the model's horizon", *opts["horizons"]],
            help="Swing models default to 21 sessions (a month), long-term to 126 (six months).",
        )
        ml = c3.checkbox("Machine learning (slower)", value=True)
        holdout = st.checkbox(
            "Include the final holdout years",
            value=False,
            help="Keep this off until you have settled on a model. Look at the holdout once.",
        )
        name = st.text_input("Name (optional)", max_chars=120)
        go = st.form_submit_button("Start", type="primary")
    if go:
        spec: dict[str, Any] = {
            "universe": universe,
            "step": int(step),
            "ml": ml,
            "include_holdout": holdout,
        }
        if isinstance(horizon, int):
            spec["horizon"] = horizon
        body = {"profile_id": profile["id"], "name": name or None, "spec": spec}
        if call(lambda c: c.create_research(body)):
            st.success("Started. It can take an hour or more on the full S&P 500.")


def _show(run_id: int) -> None:
    run = call(lambda c: c.research_run(run_id))
    if not run:
        return
    if run["status"] == "failed":
        st.error(run["error"] or "Failed.")
    if run["status"] != "done":
        st.info(f"{run['stage'] or 'Waiting'} ({round(100 * (run['progress'] or 0))}%)")
        _delete(run)
        return
    summary: dict[str, Any] = run["summary"] or {}
    c1, c2, c3 = st.columns(3)
    c1.download_button(
        "⬇ report.md",
        run["report"] or "",
        file_name=f"research_{run_id}_report.md",
        mime="text/markdown",
    )
    c2.download_button(
        "⬇ summary.json",
        json.dumps(summary, separators=(",", ":")),
        file_name=f"research_{run_id}_summary.json",
        mime="application/json",
    )
    c3.download_button(
        "⬇ suggested_model.json",
        json.dumps(run["suggested_config"] or {}, indent=1),
        file_name=f"research_{run_id}_suggested_model.json",
        mime="application/json",
    )
    for w in summary.get("warnings", []):
        st.warning(w)
    tabs = st.tabs(["Report", "Signals", "Models", "Suggestion"])
    with tabs[0]:
        st.markdown(run["report"] or "")
    with tabs[1]:
        _signals(summary)
    with tabs[2]:
        _models(summary)
    with tabs[3]:
        _suggestion(run, summary)
    _delete(run)


def _signals(summary: dict[str, Any]) -> None:
    st.caption(
        "IC: how well the signal ranked stocks by their next return (0 = chance). "
        "t above 2 is a hint, above 3 solid. Validation: did it keep working in later years?"
    )
    rows = []
    for key, s in summary.get("signals", {}).items():
        val = s.get("val") or [None, None, None]
        rows.append(
            {
                "Signal": key,
                "Verdict": VERDICTS.get(s["v"], s["v"]),
                "IC": s.get("ic"),
                "t": s.get("t"),
                "Coverage": s.get("cov"),
                "Validation IC": val[0],
                "Held up": {True: "yes", False: "no", None: ""}[val[2]],
            }
        )
    rows.sort(key=lambda r: -abs(r["t"] or 0))
    st.dataframe(rows, hide_index=True, width="stretch")
    inter = summary.get("interactions") or []
    if inter:
        st.subheader("Interactions")
        st.dataframe(inter, hide_index=True, width="stretch")


def _models(summary: dict[str, Any]) -> None:
    wf = summary.get("walk_forward") or {}
    if "error" in wf:
        st.info(wf["error"])
        return
    st.caption("Each year is predicted by models fitted only on earlier years.")
    rows = []
    for m, r in (wf.get("models") or {}).items():
        vs = r.get("vs_current") or [None, None]
        rows.append(
            {
                "Model": MODEL_NAMES.get(m, m),
                "IC": r["all"][0],
                "t": r["all"][1],
                "Validation IC": r["validation"][0],
                "vs current": vs[0],
                "t vs current": vs[1],
                "Top-bottom fifth": r.get("spread"),
            }
        )
    st.dataframe(rows, hide_index=True, width="stretch")
    if "ml_clearly_better" in wf:
        if wf["ml_clearly_better"]:
            st.success("The trees clearly beat the best simple weighting.")
        else:
            st.info("The trees don't clearly beat a simple weighting: keep the simple model.")
    if wf.get("importance"):
        st.subheader("What the trees relied on most")
        st.bar_chart(wf["importance"], horizontal=True)
    if wf.get("folds"):
        st.subheader("By year")
        st.dataframe(wf["folds"], hide_index=True, width="stretch")


def _suggestion(run: dict[str, Any], summary: dict[str, Any]) -> None:
    changes = summary.get("suggested_changes") or []
    if not changes:
        st.info("No changes suggested.")
        return
    st.write("Suggested weight changes (from the design years only):")
    st.code("\n".join(changes), language=None)
    if summary.get("flipped"):
        st.write(
            "These work backwards and were set to 0 (weights can't be negative): "
            + ", ".join(summary["flipped"])
        )
    st.caption("Saving adds a new version of the model; old versions are kept. Backtest it next.")
    if st.button("Save as a new model version", key=f"rs_save_{run['id']}", type="primary"):
        res = call(lambda c: c.save_research_suggestion(run["id"]))
        if res:
            st.success(f"Saved as version {res['version']}.")
            if res.get("warning"):
                st.warning(res["warning"])


def _delete(run: dict[str, Any]) -> None:
    if run["status"] == "running":
        return
    if st.button("Delete this run", key=f"rs_del_{run['id']}", type="tertiary"):
        call(lambda c: c.delete_research(run["id"]))
        st.rerun()
