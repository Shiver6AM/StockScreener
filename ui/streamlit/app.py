"""StockScreener dashboard (Streamlit MVP). Run: streamlit run ui/streamlit/app.py"""

import contextlib

from common import DISCLAIMER, call, client
from guide import glossary_page
from page_alerts import alerts_page
from page_autopilot import autopilot_page
from page_backtest import backtest_page
from page_models import models_page
from page_news import news_page, sources_page
from page_optimizer import optimizer_page
from page_paper import paper_page
from page_research import research_page
from page_screener import screener_page
from page_social import social_page
from page_stock import stock_page
from page_watchlist import home_page, watchlist_page

import streamlit as st
from api_client import ApiClient, ApiError

st.set_page_config(page_title="StockScreener", page_icon="📈", layout="wide")


def logout() -> None:
    # Button callback: Streamlit reruns afterwards. The session may already be gone on the
    # server; log out locally regardless.
    with contextlib.suppress(ApiError):
        client().logout()
    st.session_state.clear()


def login_page() -> None:
    st.title("📈 StockScreener")
    st.caption(DISCLAIMER)
    with st.form("login"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Log in", type="primary")
    probe = st.session_state.get("auth_probe")
    if isinstance(probe, ApiError) and probe.status == 401 and "create-user" in probe.detail:
        st.warning(probe.detail)
    elif isinstance(probe, ApiError) and not probe.status:
        st.warning(f"Can't reach the API right now. {probe.detail}")
    else:
        st.caption(
            "Sign-in is on for this server. To skip it while only you can reach the app, set "
            "`AUTH_DISABLED=true` in the server's `.env` and redeploy (see the server guide, "
            '"Turning sign-in off").'
        )
    if submitted:
        try:
            result = ApiClient().login(email, password)
        except ApiError as exc:
            st.error(exc.detail if exc.status else f"Server unavailable. {exc.detail}")
            return
        st.session_state["token"] = result["token"]
        st.session_state["user"] = result["user"]
        st.rerun()


def status_page() -> None:
    st.title("System status")
    health = call(lambda c: c.health())
    res = call(lambda c: c.resources())
    data = call(lambda c: c.data_status())
    if not (health and res and data):
        return

    ok = health["status"] == "ok"
    (st.success if ok else st.warning)(f"Overall: {health['status'].upper()}")
    cols = st.columns(3)
    cols[0].metric("Database", "OK" if health["database"] else "DOWN")
    cols[1].metric("Redis", "OK" if health["redis"] else "DOWN")
    cols[2].metric(
        "Background worker",
        "OK" if health["worker_alive"] else "NOT RUNNING",
        help=f"Last heartbeat: {health['worker_last_heartbeat'] or 'never'}",
    )

    st.subheader("Market data")
    st.dataframe(
        [
            {
                "Market": m["market"],
                "Tracked": m["tracked"],
                "With data": m["with_data"],
                "Up to date": m["up_to_date"],
                "Latest bar": m["latest_bar"] or "—",
                "Expected": m["expected_latest"],
            }
            for m in data["markets"]
        ],
        hide_index=True,
        use_container_width=True,
    )
    st.caption(
        f"USD/CAD (Bank of Canada) latest: {data['fx_latest'] or '—'} · "
        f"Securities in database: {data['securities_total']}. Prices update weekdays at "
        "18:15 Toronto time; stock lists refresh Sundays."
    )

    st.subheader("Background jobs (latest run of each)")
    if data["jobs"]:
        icons = {"ok": "✅", "partial": "⚠️", "failed": "❌", "running": "⏳"}
        st.dataframe(
            [
                {
                    "Job": j["job"],
                    "Status": f"{icons.get(j['status'], '')} {j['status']}",
                    "Started (UTC)": j["started_at"][:16].replace("T", " "),
                    "Warnings": j["warnings"],
                }
                for j in data["jobs"]
            ],
            hide_index=True,
            use_container_width=True,
        )
        for j in data["jobs"]:
            err = (j.get("details") or {}).get("error")
            if j["status"] == "failed" and err:
                st.error(f"**{j['job']}** failed: {err}")
        with st.expander("Job details"):
            for j in data["jobs"]:
                st.write(f"**{j['job']}**")
                st.json(j["details"], expanded=False)
    else:
        st.write("No jobs have run yet. The first data load starts when the worker starts.")

    if data["provider_usage"]:
        st.subheader("Data provider requests (last 7 days)")
        st.dataframe(data["provider_usage"], hide_index=True, use_container_width=True)

    st.subheader("Server utilization (last 7 days)")
    st.caption(
        "Oracle may reclaim an Always Free server if CPU, network and memory all stay under "
        "about 20% for a week (not applicable to Pay-As-You-Go accounts)."
    )
    if res["samples"] == 0:
        st.write("No samples yet. The worker records one every 5 minutes.")
    else:
        cols = st.columns(3)
        cols[0].metric("CPU (95th percentile)", f"{res['cpu_p95']}%")
        cols[1].metric("Memory (95th percentile)", f"{res['mem_p95']}%")
        cols[2].metric("Samples", res["samples"])
        if not res["enough_data"]:
            st.info("Collecting data: a verdict needs about a day of samples.")
        elif res["at_risk"]:
            st.warning("CPU and memory are both close to Oracle's idle threshold.")
        else:
            st.success("Not at risk of looking idle.")
    st.caption(f"Version {health['version']}")


def sign_in_is_off() -> bool:
    """With AUTH_DISABLED on the server, the API answers without a token: skip the login."""
    if st.session_state.get("auth_off"):
        return True
    try:
        user = ApiClient().me()
    except ApiError as exc:
        st.session_state["auth_probe"] = exc
        return False
    st.session_state["user"] = user
    st.session_state["auth_off"] = True
    return True


if "token" not in st.session_state and not sign_in_is_off():
    login_page()
else:
    pages = {
        "home": st.Page(home_page, title="Home", icon="🏠", default=True),
        "watchlist": st.Page(watchlist_page, title="Watchlist", icon="⭐", url_path="watchlist"),
        "stock": st.Page(stock_page, title="Stock", icon="📈", url_path="stock"),
        "screener": st.Page(screener_page, title="Screener", icon="🔎", url_path="screener"),
        "models": st.Page(models_page, title="Models", icon="⚖️", url_path="models"),
        "backtest": st.Page(backtest_page, title="Backtest Lab", icon="🧪", url_path="backtest"),
        "research": st.Page(research_page, title="Research", icon="🔬", url_path="research"),
        "optimizer": st.Page(optimizer_page, title="Optimizer", icon="🎛️", url_path="optimizer"),
        "news": st.Page(news_page, title="News", icon="📰", url_path="news"),
        "sources": st.Page(sources_page, title="News sources", icon="🗞️", url_path="sources"),
        "social": st.Page(social_page, title="Social", icon="💬", url_path="social"),
        "alerts": st.Page(alerts_page, title="Alerts", icon="🔔", url_path="alerts"),
        "paper": st.Page(paper_page, title="Paper trading", icon="💼", url_path="paper"),
        "autopilot": st.Page(autopilot_page, title="Autopilot", icon="🤖", url_path="autopilot"),
        "glossary": st.Page(glossary_page, title="Glossary", icon="📖", url_path="glossary"),
        "status": st.Page(status_page, title="System status", icon="🩺", url_path="status"),
    }
    st.session_state["pages"] = pages
    with st.sidebar:
        if st.session_state.get("auth_off"):
            st.caption(f"Sign-in is off: using **{st.session_state['user']['email']}**")
        else:
            st.write(f"Signed in as **{st.session_state['user']['email']}**")
            st.button("Log out", on_click=logout)
        st.caption(DISCLAIMER)
    st.navigation(list(pages.values())).run()
