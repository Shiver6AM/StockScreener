"""Composite rating on the stock page: score, breakdown, evidence and history."""

from typing import Any

from charts import build_score_history, build_waterfall
from common import DISCLAIMER, call, rating_text
from guide import guide_button, score_insights

import streamlit as st

CATEGORY_ICONS = {"technical": "📈", "fundamental": "📊", "news": "📰", "social": "💬"}


def score_summary(symbol: str, profile_id: int | None) -> dict[str, Any] | None:
    """One line of metrics above the tabs."""
    res = call(lambda c: c.score(symbol, profile_id))
    if not res:
        return None
    m = st.columns([2, 2, 2, 3])
    m[0].metric(
        "Rating",
        rating_text(res["rating"]),
        help="From the composite score and the model's cutoffs (and its rules).",
    )
    m[1].metric(
        "Score (0-100)",
        f"{res['composite']:.0f}",
        None if res["change_1w"] is None else f"{res['change_1w']:+.1f} in a week",
        help="50 = neutral. Above 50 the signals lean bullish, below 50 bearish.",
    )
    m[2].metric(
        "Confidence",
        f"{res['confidence']}/100",
        help="How much data the score had and how much the signals agree.",
    )
    with m[3]:
        st.caption(f"Model: **{res['profile']['name']}** (version {res['profile']['version']})")
        for f in res["flags"]:
            st.caption(f"⚠️ {f}")
        if res["raw_rating"] != res["rating"]:
            st.caption(f"Before the model's rules: {res['raw_rating']}")
    return res


def score_section(symbol: str, res: dict[str, Any], profile_id: int | None) -> None:
    guide_button("score.overview", score_insights(res), symbol, label="ⓘ How the rating works")
    left, right = st.columns([3, 2])
    with left:
        st.subheader("What moved the score")
        guide_button("score.breakdown", score_insights(res), symbol)
        if res["contributions"]:
            st.plotly_chart(build_waterfall(res["contributions"]), use_container_width=True)
        else:
            st.info("No signals yet for this stock.")
    with right:
        st.subheader("By category")
        for cat in res["categories"]:
            icon = CATEGORY_ICONS.get(cat["key"], "")
            if cat["score"] is None:
                st.write(f"{icon} **{cat['label']}**: no data")
                continue
            st.write(
                f"{icon} **{cat['label']}**: {cat['score']:+.2f} → "
                f"{cat['points']:+.1f} points ({cat['weight_share'] * 100:.0f}% of the score, "
                f"{cat['coverage'] * 100:.0f}% of its data present)"
            )
        st.caption(
            f"Coverage {res['coverage'] * 100:.0f}% · agreement {res['agreement'] * 100:.0f}% · "
            f"data up to {res['data_date'] or '—'}"
        )

    st.subheader("Evidence")
    st.caption("The biggest contributions and what's behind them.")
    for c in res["contributions"][:10]:
        with st.expander(f"{c['points']:+.1f} pts · {c['label']} ({c['signal_score']:+.2f})"):
            if not c["evidence"]:
                st.write("No details.")
            for ev in c["evidence"]:
                if "url" in ev:
                    st.markdown(
                        f"- [{ev['title']}]({ev['url']}) · {ev['source']} · "
                        f"sentiment {ev['sentiment']:+.2f} · {ev['available_at'][:16]}"
                    )
                elif "faded_to" in ev:
                    st.markdown(
                        f"- {ev['date']}: {ev.get('label') or c['label']} "
                        f"(strength {ev['score']:+.2f}, faded to {ev['faded_to']:+.2f})"
                    )
                else:
                    val = ev.get("value")
                    st.markdown(
                        f"- Reading on {ev['date']}"
                        + ("" if val is None else f": value {val:,.3g}")
                    )

    st.subheader("Score history")
    guide_button("score.history", [], symbol)
    hist = call(lambda c: c.score_history(symbol, profile_id, 365))
    chart = call(lambda c: c.chart(symbol, 365))
    if hist and hist["points"]:
        st.plotly_chart(
            build_score_history(hist["points"], hist["thresholds"], chart),
            use_container_width=True,
        )
        st.caption(
            "Each point is the score as it would have been at that day's close, using only "
            "data public by then. News history only goes back to when collection started."
        )
    st.caption(DISCLAIMER)
