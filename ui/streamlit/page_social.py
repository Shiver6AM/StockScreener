"""Social: per-stock tab, and the Social page (recent posts, credibility leaderboard,
communities)."""

from typing import Any

import plotly.graph_objects as go
from common import call
from guide import guide_button
from page_news import _when, badge

import streamlit as st

MODE_TEXT = {
    "api": "Reddit's official API (with votes and account age).",
    "rss": "Reddit's public RSS feeds (no votes or account age, so fewer spam checks). "
    "Add Reddit API keys in `.env` for the full checks.",
    "off": "Switched off (`REDDIT_MODE=off`).",
}


def render_posts(posts: list[dict[str, Any]], show_symbols: bool = True) -> None:
    if not posts:
        st.write("No posts yet.")
        return
    for p in posts:
        syms = " ".join(f"**{s}**" for s in p["symbols"][:4]) if show_symbols else ""
        score = "" if p["sentiment"] is None else f"{p['sentiment']:+.2f}"
        flags = " ".join(f"`⚠️ {f}`" for f in p["flags"])
        votes = f" · {p['votes']} votes" if p.get("votes") is not None else ""
        ignored = " · *ignored (likely spam)*" if p.get("ignored") else ""
        st.markdown(
            f"{badge(p['sentiment'])} [{p['title']}]({p['url']})  \n"
            f"<small>{_when(p['posted_at'])} · {p['community']}"
            f"{' · u/' + p['author'] if p.get('author') else ''}{votes} · tone {score} "
            f"{syms} {flags}{ignored}</small>",
            unsafe_allow_html=True,
        )


def social_insights(data: dict[str, Any] | None) -> list[str]:
    if not data:
        return []
    posts = data.get("posts", [])
    notes = [f"**{len(posts)}** Reddit posts in the last 30 days."]
    flagged = sum(1 for p in posts if p.get("flags"))
    if flagged:
        notes.append(f"**{flagged}** of them have spam or pump warnings.")
    sig = data.get("signals", {})
    s3 = sig.get("social.sentiment_3d") or []
    if s3:
        v = s3[-1]["value"]
        tone = "bullish" if v > 0.2 else "bearish" if v < -0.2 else "mixed"
        notes.append(f"Latest 3-day tone is **{v:+.2f}** ({tone}).")
    pump = sig.get("social.pump_risk") or []
    if pump and (pump[-1]["score"] or 0) < 0:
        notes.append("⚠️ **Pump warning**: a burst of hype from doubtful accounts.")
    return notes


def social_section(symbol: str) -> None:
    data = call(lambda c: c.security_social(symbol, 30))
    if not data:
        return
    guide_button("social", social_insights(data), symbol)
    series = data["signals"].get("social.sentiment_3d") or []
    if series:
        fig = go.Figure(
            go.Bar(
                x=[p["date"] for p in series],
                y=[p["value"] for p in series],
                marker_color=["#16a34a" if (p["value"] or 0) >= 0 else "#dc2626" for p in series],
            )
        )
        fig.update_xaxes(type="category")
        fig.update_layout(
            height=180,
            margin={"l": 10, "r": 10, "t": 10, "b": 10},
            yaxis={"range": [-1, 1], "title": "3-day tone"},
        )
        st.plotly_chart(fig, use_container_width=True)
    st.caption(
        "Last 30 days of Reddit posts about this stock, newest first. Social signals are left "
        "out for companies under the minimum size (see the guide)."
    )
    render_posts(data["posts"], show_symbols=False)


def _leaderboard(is_admin: bool) -> None:
    order = st.radio(
        "Show",
        ["best", "worst", "active", "flagged"],
        horizontal=True,
        format_func={
            "best": "Best track record",
            "worst": "Worst track record",
            "active": "Most active",
            "flagged": "Most flagged",
        }.get,
    )
    data = call(lambda c: c.social_leaderboard(order, 100))
    if not data:
        return
    st.caption(
        f"Track record = share of right calls on the next 5 trading days vs the market, "
        f"shrunk toward 50% for accounts with few calls. Best/worst need {data['min_calls']}+ "
        "calls. Updated on Sundays. Weight = how much the account counts in signals."
    )
    rows = [
        {
            "id": a["id"],
            "Account": f"u/{a['handle']}",
            "Track record": None if a["credibility"] is None else round(100 * a["credibility"]),
            "Calls": a["calls"],
            "Posts": a["posts"],
            "Flagged": a["flagged_posts"],
            "Weight used": a["weight_used"],
            "Override": a["weight_override"],
            "Muted": a["muted"],
        }
        for a in data["authors"]
    ]
    if not rows:
        st.write("No accounts to show yet.")
    else:
        edited = st.data_editor(
            rows,
            hide_index=True,
            use_container_width=True,
            disabled=not is_admin
            or ["id", "Account", "Track record", "Calls", "Posts", "Flagged", "Weight used"],
            column_config={
                "id": None,
                "Track record": st.column_config.ProgressColumn(
                    min_value=0, max_value=100, format="%d%%"
                ),
                "Override": st.column_config.NumberColumn(
                    min_value=0.0, max_value=5.0, step=0.25, help="Empty = use the track record"
                ),
            },
            key=f"social_authors_{order}",
        )
        if is_admin and st.button("Save account changes"):
            for before, after in zip(rows, edited, strict=True):
                body: dict[str, Any] = {}
                if after["Muted"] != before["Muted"]:
                    body["muted"] = after["Muted"]
                if after["Override"] != before["Override"]:
                    if after["Override"] is None:
                        body["clear_override"] = True
                    else:
                        body["weight_override"] = after["Override"]
                if body:
                    call(lambda c, aid=before["id"], b=body: c.update_social_author(aid, b))
            st.rerun()
    st.subheader("Communities")
    st.dataframe(
        [
            {
                "Community": s["name"],
                "Track record": None
                if s["credibility"] is None
                else f"{100 * s['credibility']:.0f}%",
                "Calls": s["calls"],
                "Weight from record": s["credibility_weight"],
            }
            for s in data["communities"]
        ],
        hide_index=True,
        use_container_width=True,
    )


def _communities(is_admin: bool) -> None:
    data = call(lambda c: c.social_sources())
    if not data:
        return
    st.info(f"**Source:** {MODE_TEXT.get(data['mode'], data['mode'])}")
    st.caption(
        "Communities are read every hour. Weight changes how much a community counts "
        "(0 = ignore, 1 = normal, up to 5); it's multiplied by the community's track record."
        + ("" if is_admin else " Only admins can change communities.")
    )
    rows = [
        {
            "id": s["id"],
            "Enabled": s["enabled"],
            "Community": s["name"],
            "Region": s["region"],
            "Weight": s["weight"],
            "Posts (7d)": s["posts_7d"],
            "Status": ("✅ " if (s["last_status"] or "").startswith("ok") else "⚠️ ")
            + (s["last_status"] or "not fetched yet"),
        }
        for s in data["sources"]
    ]
    edited = st.data_editor(
        rows,
        hide_index=True,
        use_container_width=True,
        disabled=not is_admin or ["id", "Community", "Region", "Posts (7d)", "Status"],
        column_config={
            "id": None,
            "Weight": st.column_config.NumberColumn(min_value=0.0, max_value=5.0, step=0.25),
        },
        key="social_sources_editor",
    )
    if is_admin and st.button("Save changes", type="primary"):
        for before, after in zip(rows, edited, strict=True):
            body = {
                k: after[c]
                for k, c in (("enabled", "Enabled"), ("weight", "Weight"))
                if after[c] != before[c]
            }
            if body:
                call(lambda c, sid=before["id"], b=body: c.update_social_source(sid, b))
        st.rerun()
    if is_admin:
        with st.expander("Add a subreddit"), st.form("add_subreddit", clear_on_submit=True):
            c1, c2, c3 = st.columns(3)
            name = c1.text_input("Subreddit", placeholder="e.g. baystreetbets")
            region = c2.selectbox("Region", ["US", "CA", "GLOBAL"])
            weight = c3.number_input("Weight", 0.0, 5.0, 1.0, 0.25)
            if st.form_submit_button("Add") and name:
                added = call(
                    lambda c: c.add_social_source(
                        {"community": name, "region": region, "weight": weight}
                    )
                )
                if added:
                    st.success(f"Added {added['name']}. It's read from the next hourly run.")


def social_page() -> None:
    st.title("Social")
    guide_button("social.page")
    is_admin = bool(st.session_state.get("user", {}).get("is_admin"))
    tabs = st.tabs(["💬 Recent posts", "🏆 Leaderboard", "👥 Communities"])
    with tabs[0]:
        c1, c2 = st.columns(2)
        days = c1.selectbox(
            "Period", [1, 3, 7, 30], index=1, format_func=lambda d: f"Last {d} days"
        )
        flagged = c2.toggle("Only posts with warnings")
        posts = call(lambda c: c.social_posts(days, flagged))
        if posts is not None:
            st.caption(
                f"{len(posts)} posts about tracked stocks. Tone: 🟢 bullish, 🔴 bearish, "
                "⚪ neutral. ⚠️ marks spam/pump warnings."
            )
            render_posts(posts)
    with tabs[1]:
        _leaderboard(is_admin)
    with tabs[2]:
        _communities(is_admin)
