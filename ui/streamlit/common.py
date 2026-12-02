"""Shared UI helpers."""

from collections.abc import Callable
from typing import Any

import streamlit as st
from api_client import ApiClient, ApiError

DISCLAIMER = "Personal research tool, not investment advice."


def client() -> ApiClient:
    return ApiClient(st.session_state.get("token"))


def call[T](fn: Callable[[ApiClient], T]) -> T | None:
    """Run an API call; on an expired session go back to login, otherwise show the error."""
    try:
        return fn(client())
    except ApiError as exc:
        if exc.status == 401:
            st.session_state.clear()
            st.rerun()
        st.error(exc.detail)
        return None


def fmt_pct(v: Any, digits: int = 1, signed: bool = True) -> str:
    if v is None:
        return "—"
    return f"{v:+.{digits}f}%" if signed else f"{v:.{digits}f}%"


def fmt_num(v: Any, digits: int = 2) -> str:
    return "—" if v is None else f"{v:,.{digits}f}"


def open_stock(symbol: str) -> None:
    st.session_state["symbol"] = symbol
    st.query_params["symbol"] = symbol


RATING_ICONS = {
    "Strong Buy": "🟢🟢",
    "Buy": "🟢",
    "Hold": "⚪",
    "Sell": "🔴",
    "Strong Sell": "🔴🔴",
}


def rating_text(rating: str) -> str:
    return f"{RATING_ICONS.get(rating, '')} {rating}".strip()


def profile_picker(key: str, label: str = "Model") -> dict[str, Any] | None:
    """Choose a scoring model; the choice is shared across pages for this session."""
    models = call(lambda c: c.models()) or []
    if not models:
        return None
    ids = [m["id"] for m in models]
    current = st.session_state.get("profile_id")
    index = ids.index(current) if current in ids else 0
    chosen = st.selectbox(
        label,
        models,
        index=index,
        key=key,
        format_func=lambda m: f"{m['name']} (v{m['version']})",
        help="Which scoring model to use. Edit models on the Models page.",
    )
    st.session_state["profile_id"] = chosen["id"]
    return dict(chosen)
