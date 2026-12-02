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
