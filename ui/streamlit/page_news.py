"""News: per-stock tab, the news feed page and the source registry page."""

from datetime import datetime
from typing import Any

import plotly.graph_objects as go
from common import call
from guide import guide_button

import streamlit as st


def badge(score: float | None) -> str:
    if score is None:
        return "⚪"
    if score >= 0.2:
        return "🟢"
    if score <= -0.2:
        return "🔴"
    return "⚪"


def _when(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%b %d %H:%M UTC")
    except ValueError:
        return iso


def render_items(items: list[dict[str, Any]], show_symbols: bool = True) -> None:
    if not items:
        st.write("No news yet.")
        return
    for it in items:
        tags = " ".join(f"`{e}`" for e in it["events"])
        syms = " ".join(f"**{s}**" for s in it["symbols"][:4]) if show_symbols else ""
        score = "" if it["sentiment"] is None else f"{it['sentiment']:+.2f}"
        st.markdown(
            f"{badge(it['sentiment'])} [{it['title']}]({it['url']})  \n"
            f"<small>{_when(it['published_at'])} · {it['source']}"
            f"{' · ' + it['author'] if it.get('author') else ''} · sentiment {score} {syms} "
            f"{tags}</small>",
            unsafe_allow_html=True,
        )


def news_section(symbol: str) -> None:
    data = call(lambda c: c.security_news(symbol, 30))
    if not data:
        return
    guide_button("news", news_insights(data), symbol)
    series = data["sentiment_3d"]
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
            yaxis={"range": [-1, 1], "title": "3-day sentiment"},
        )
        st.plotly_chart(fig, use_container_width=True)
    st.caption("Last 30 days, newest first. Duplicate copies of the same story are hidden.")
    render_items(data["items"], show_symbols=False)


def news_insights(data: dict[str, Any] | None) -> list[str]:
    if not data:
        return []
    items = data.get("items", [])
    notes = [f"**{len(items)}** stories in the last 30 days."]
    series = [p for p in data.get("sentiment_3d", []) if p["value"] is not None]
    if series:
        v = series[-1]["value"]
        tone = "positive" if v > 0.2 else "negative" if v < -0.2 else "neutral"
        notes.append(f"Latest 3-day sentiment is **{v:+.2f}** ({tone}).")
    return notes


def news_page() -> None:
    st.title("News")
    c1, c2, c3 = st.columns([2, 2, 2])
    scope = c1.radio("Show", ["My watchlists", "All stocks"], horizontal=True)
    days = c2.selectbox("Period", [1, 3, 7, 30], index=2, format_func=lambda d: f"Last {d} days")
    tone = c3.selectbox("Sentiment", ["All", "Positive", "Negative"])
    items = call(
        lambda c: c.news(
            "watchlist" if scope == "My watchlists" else "all",
            days,
            None if tone == "All" else tone.lower(),
        )
    )
    if items is None:
        return
    st.caption(
        f"{len(items)} stories. Sentiment: 🟢 positive, 🔴 negative, ⚪ neutral. "
        "Duplicate copies of the same story are hidden."
    )
    render_items(items)


def sources_page() -> None:
    st.title("News sources")
    is_admin = bool(st.session_state.get("user", {}).get("is_admin"))
    st.caption(
        "Feeds are checked every 30 minutes (6:00 to 22:30 Toronto time). Weight changes "
        "how much a source counts in news signals (0 = ignore, 1 = normal, up to 5)."
        + ("" if is_admin else " Only admins can change sources.")
    )
    sources = call(lambda c: c.news_sources()) or []
    rows = [
        {
            "id": s["id"],
            "Enabled": s["enabled"],
            "Name": s["name"],
            "Region": s["region"],
            "Type": s["category"],
            "Weight": s["weight"],
            "Stories (7d)": s["items_7d"],
            "Status": ("✅ " if (s["last_status"] or "").startswith("ok") else "⚠️ ")
            + (s["last_status"] or "not fetched yet"),
        }
        for s in sources
    ]
    edited = st.data_editor(
        rows,
        hide_index=True,
        use_container_width=True,
        disabled=not is_admin or ["id", "Name", "Region", "Type", "Stories (7d)", "Status"],
        column_config={
            "id": None,
            "Weight": st.column_config.NumberColumn(min_value=0.0, max_value=5.0, step=0.25),
        },
        key="sources_editor",
    )
    if is_admin and st.button("Save changes", type="primary"):
        changed = 0
        for before, after in zip(rows, edited, strict=True):
            body = {}
            if after["Enabled"] != before["Enabled"]:
                body["enabled"] = after["Enabled"]
            if after["Weight"] != before["Weight"]:
                body["weight"] = after["Weight"]
            if body:
                call(lambda c, sid=before["id"], b=body: c.update_news_source(sid, b))
                changed += 1
        st.success(f"Saved {changed} change(s).")
        st.rerun()

    if is_admin:
        with (
            st.expander("Add an RSS or Atom feed"),
            st.form("add_source", clear_on_submit=True),
        ):
            name = st.text_input("Name", placeholder="e.g. Example Markets")
            url = st.text_input("Feed URL", placeholder="https://…/rss")
            c1, c2, c3 = st.columns(3)
            cat = c1.selectbox("Type", ["news", "analysis", "press", "blog"])
            region = c2.selectbox("Region", ["US", "CA", "GLOBAL"])
            weight = c3.number_input("Weight", 0.0, 5.0, 1.0, 0.25)
            if st.form_submit_button("Check and add") and name and url:
                added = call(
                    lambda c: c.add_news_source(
                        {
                            "name": name,
                            "url": url,
                            "category": cat,
                            "region": region,
                            "weight": weight,
                        }
                    )
                )
                if added:
                    st.success(f"Added {added['name']}: {added['last_status']}.")

    st.subheader("Authors")
    named = {s["name"]: s["id"] for s in sources}
    pick = st.selectbox("Source", list(named)) if named else None
    if pick:
        authors = call(lambda c: c.news_authors(named[pick])) or []
        if not authors:
            st.write("No named authors for this source yet.")
        else:
            st.caption(
                "Mute an author to ignore their stories in signals, or change their "
                "weight (they're still shown in the news feed)."
            )
            arows = [
                {
                    "id": a["id"],
                    "Author": a["name"],
                    "Stories": a["items"],
                    "Weight": a["weight"],
                    "Muted": a["muted"],
                }
                for a in authors
            ]
            aedit = st.data_editor(
                arows,
                hide_index=True,
                use_container_width=True,
                disabled=not is_admin or ["id", "Author", "Stories"],
                column_config={
                    "id": None,
                    "Weight": st.column_config.NumberColumn(
                        min_value=0.0, max_value=5.0, step=0.25
                    ),
                },
                key=f"authors_{pick}",
            )
            if is_admin and st.button("Save author changes"):
                for before, after in zip(arows, aedit, strict=True):
                    body = {
                        k: after[c]
                        for k, c in (("weight", "Weight"), ("muted", "Muted"))
                        if after[c] != before[c]
                    }
                    if body:
                        call(lambda c, aid=before["id"], b=body: c.update_news_author(aid, b))
                st.rerun()
