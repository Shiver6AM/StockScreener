"""StockScreener dashboard (Streamlit MVP). Run: streamlit run ui/streamlit/app.py"""

import contextlib

import streamlit as st
from api_client import ApiClient, ApiError

DISCLAIMER = "Personal research tool, not investment advice."

st.set_page_config(page_title="StockScreener", page_icon="📈", layout="wide")


def client() -> ApiClient:
    return ApiClient(st.session_state.get("token"))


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
    if submitted:
        try:
            result = ApiClient().login(email, password)
        except ApiError as exc:
            st.error(exc.detail if exc.status else f"Server unavailable. {exc.detail}")
            return
        st.session_state["token"] = result["token"]
        st.session_state["user"] = result["user"]
        st.rerun()


def dashboard_page() -> None:
    user = st.session_state["user"]
    st.title(f"Welcome, {user['display_name']}")
    st.info(
        "Phase 0: the foundations are running. Watchlists, charts and signals arrive in "
        "Phase 1 (prices and technicals)."
    )
    cols = st.columns(3)
    cols[0].metric("Watchlist", "—", help="Coming in Phase 1")
    cols[1].metric("Signals today", "—", help="Coming in Phase 1")
    cols[2].metric("Alerts", "—", help="Coming in Phase 7")


def status_page() -> None:
    st.title("System status")
    try:
        health = client().health()
        res = client().resources()
    except ApiError as exc:
        if exc.status == 401:
            st.session_state.clear()
            st.rerun()
        st.error(exc.detail)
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

    st.subheader("Server utilization (last 7 days)")
    st.caption(
        "Oracle may reclaim an Always Free server if CPU, network and memory all stay under "
        "about 20% for a week. Steady memory use keeps this one active."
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
            st.error("At risk: CPU and memory are both close to Oracle's idle threshold.")
        else:
            st.success("Not at risk of looking idle.")
    st.caption(f"Version {health['version']}")


if "token" not in st.session_state:
    login_page()
else:
    with st.sidebar:
        st.write(f"Signed in as **{st.session_state['user']['email']}**")
        st.button("Log out", on_click=logout)
        st.caption(DISCLAIMER)
    nav = st.navigation(
        [
            st.Page(dashboard_page, title="Dashboard", icon="📊", default=True),
            st.Page(status_page, title="System status", icon="🩺"),
        ]
    )
    nav.run()
