"""How a machine-learning model (A3) is shown: what it was trained on and what it leans on."""

from typing import Any

import streamlit as st


def ml_lines(ml: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """The caption and the importance table for a trained model (A3)."""
    t = ml.get("trained") or {}
    caption = (
        f"{t.get('trees', '?')} decision trees learned from {t.get('rows', '?')} stock-days of "
        f"the design years ({t.get('design_years', '?')}), reading {t.get('features', '?')} "
        "signals, to predict which stocks would beat the others over the next "
        f"{t.get('horizon', '?')} sessions. Its design-year numbers are in-sample (it learned "
        "from those years): only the validation years test it."
    )
    rows = [
        {"Signal": k, "Share of its decisions": f"{100 * float(v):.1f}%"}
        for k, v in (ml.get("importance") or {}).items()
    ]
    return caption, rows


def ml_section(ml: dict[str, Any]) -> None:
    caption, rows = ml_lines(ml)
    st.caption(caption)
    st.markdown("**What it leans on most**")
    st.dataframe(rows, hide_index=True, width="stretch")
