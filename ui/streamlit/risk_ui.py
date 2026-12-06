"""Inputs for the risk rules (Autopilot A2), shared by the Backtest Lab and paper trading."""

from typing import Any

import streamlit as st


def risk_values(
    market_days: int,
    sell_pct: float,
    position_pct: float,
    per_sector: int,
    min_hold: int,
    withholding: float,
) -> dict[str, Any]:
    """The StrategyConfig fields for the inputs (0 = off)."""
    return {
        "market_filter_days": int(market_days) or None,
        "market_filter_sell_pct": float(sell_pct),
        "max_position_pct": float(position_pct) or None,
        "max_per_sector": int(per_sector) or None,
        "min_hold_sessions": int(min_hold),
        "us_dividend_withholding_pct": float(withholding),
    }


def risk_inputs(prefix: str, s: dict[str, Any]) -> dict[str, Any]:
    with st.expander("Risk rules (optional)"):
        r1, r2 = st.columns(2)
        days = r1.number_input(
            "Bad-market rule: index below its … -day average",
            0,
            400,
            int(s.get("market_filter_days") or 0),
            10,
            key=f"{prefix}_mkt",
            help="While the market's index (SPY or XIU) closes below its average of this many "
            "days: no new buys there. 0 = off; 200 is the classic setting.",
        )
        sell = r2.slider(
            "… and on the day it turns bad, sell this share of holdings (weakest first)",
            0,
            100,
            int(s.get("market_filter_sell_pct", 50)),
            10,
            key=f"{prefix}_mktsell",
        )
        r3, r4, r5, r6 = st.columns(4)
        pos = r3.number_input(
            "Largest buy, % of account",
            0.0,
            100.0,
            float(s.get("max_position_pct") or 0.0),
            1.0,
            key=f"{prefix}_pospct",
            help="0 = off (each buy is an equal slot).",
        )
        sector = r4.number_input(
            "Most stocks per sector",
            0,
            100,
            int(s.get("max_per_sector") or 0),
            key=f"{prefix}_sector",
            help="0 = no limit.",
        )
        hold = r5.number_input(
            "Hold at least … sessions",
            0,
            250,
            int(s.get("min_hold_sessions") or 0),
            key=f"{prefix}_minhold",
            help="Rating and score sells wait this long (stops still apply): fewer trades, "
            "lower costs.",
        )
        tax = r6.number_input(
            "US dividend tax %",
            0.0,
            50.0,
            float(s.get("us_dividend_withholding_pct") or 0.0),
            5.0,
            key=f"{prefix}_tax",
            help="15 in a TFSA (US-listed stocks); 0 in an RRSP.",
        )
    return risk_values(days, sell, pos, sector, hold, tax)
