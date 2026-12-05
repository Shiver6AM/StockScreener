"""Normalized technical signals: every signal gets a score from -1 (bearish) to +1 (bullish).

Continuous signals are momentum/trend-oriented readings (e.g. RSI above 50 is positive).
Mean-reversion ideas (e.g. RSI leaving oversold) are expressed as events instead, so the
Phase 4 model can weight the two styles separately.
"""

from dataclasses import dataclass

import polars as pl

from stockscreener.prices import with_adjusted_close
from stockscreener.technicals.indicators import compute_indicators
from stockscreener.technicals.patterns import detect_events, event_label
from stockscreener.technicals.settings import DEFAULT_SETTINGS, TechnicalSettings


@dataclass(frozen=True)
class SignalDef:
    key: str
    group: str  # trend | momentum | ... | longmom | reversal (see scoring/catalog.GROUPS)
    label: str
    value_col: str
    score: pl.Expr


def _clip(e: pl.Expr) -> pl.Expr:
    return e.clip(-1.0, 1.0)


def _obv_trend(window: int) -> pl.Expr:
    return _clip(
        (pl.col("obv") - pl.col("obv").shift(window))
        / pl.col("volume").cast(pl.Float64).rolling_sum(window, min_samples=window)
    )


CONTINUOUS: list[SignalDef] = [
    SignalDef(
        "trend.price_vs_sma200",
        "trend",
        "Price vs 200-day average",
        "sma_200",
        _clip((pl.col("close") / pl.col("sma_200") - 1) / 0.20),
    ),
    SignalDef(
        "trend.sma50_vs_sma200",
        "trend",
        "50-day vs 200-day average",
        "sma_50",
        _clip((pl.col("sma_50") / pl.col("sma_200") - 1) / 0.10),
    ),
    SignalDef(
        "trend.macd_hist",
        "trend",
        "MACD histogram (in ATRs)",
        "macd_hist",
        _clip(pl.col("macd_hist") / pl.col("atr_14")),
    ),
    SignalDef(
        "trend.adx",
        "trend",
        "Trend strength and direction (ADX, DI)",
        "adx_14",
        pl.when(pl.col("plus_di_14") >= pl.col("minus_di_14")).then(1.0).otherwise(-1.0)
        * (pl.col("adx_14") / 50).clip(0.0, 1.0),
    ),
    SignalDef(
        "momentum.rsi14", "momentum", "RSI (14)", "rsi_14", _clip((pl.col("rsi_14") - 50) / 50)
    ),
    SignalDef(
        "momentum.stoch",
        "momentum",
        "Stochastic %K",
        "stoch_k",
        _clip((pl.col("stoch_k") - 50) / 50),
    ),
    SignalDef(
        "momentum.roc20",
        "momentum",
        "20-day rate of change",
        "roc_20",
        _clip(pl.col("roc_20") / 20),
    ),
    SignalDef(
        "volatility.bb_pctb",
        "volatility",
        "Position in Bollinger bands",
        "bb_pctb",
        _clip((pl.col("bb_pctb") - 0.5) * 2),
    ),
    SignalDef(
        "volume.cmf20", "volume", "Chaikin Money Flow (20)", "cmf_20", _clip(pl.col("cmf_20") * 2)
    ),
    SignalDef(
        "volume.obv_trend",
        "volume",
        "On-balance volume trend (20 days)",
        "obv",
        _obv_trend(DEFAULT_SETTINGS.obv_period),  # continuous_signals uses the model's
    ),
    SignalDef(
        "relative.rs63",
        "relative",
        "Return vs benchmark (63 days)",
        "rs_63",
        _clip(pl.col("rs_63") / 20),
    ),
    SignalDef(
        "range.pos52w",
        "range",
        "Position in 52-week range",
        "range_pos_52w",
        _clip(pl.col("range_pos_52w") * 2 - 1),
    ),
    # R3 (docs/MODEL_OPTIMIZATION.md §2): the two best-documented price effects, kept in
    # their own groups because they point in opposite directions
    SignalDef(
        "longmom.ret_12_1",
        "longmom",
        "12-month momentum (skipping the last month)",
        "ret_12_1",
        _clip(pl.col("ret_12_1") / 40),
    ),
    SignalDef(
        "reversal.ret_21",
        "reversal",
        "1-month reversal (last month's losers bounce)",
        "ret_21",
        _clip(-pl.col("ret_21") / 15),
    ),
]

SIGNAL_SCHEMA = {
    "date": pl.Date(),
    "signal_type": pl.String(),
    "value": pl.Float64(),
    "score": pl.Float64(),
    "details": pl.String(),  # JSON text (label, confidence, ...) or null
}


def continuous_signals(
    ind: pl.DataFrame, settings: TechnicalSettings = DEFAULT_SETTINGS
) -> pl.DataFrame:
    if ind.is_empty():
        return pl.DataFrame(schema=SIGNAL_SCHEMA)
    df = ind.sort("date")
    frames = [
        df.select(
            "date",
            pl.lit(s.key).alias("signal_type"),
            pl.col(s.value_col).cast(pl.Float64).alias("value"),
            (_obv_trend(settings.obv_period) if s.key == "volume.obv_trend" else s.score)
            .cast(pl.Float64)
            .alias("score"),
            pl.lit(None, dtype=pl.String).alias("details"),
        )
        .drop_nulls(["score"])
        .filter(pl.col("score").is_finite())
        for s in CONTINUOUS
    ]
    return pl.concat(frames).cast(SIGNAL_SCHEMA)  # type: ignore[arg-type]


def event_signals(
    ind: pl.DataFrame, settings: TechnicalSettings = DEFAULT_SETTINGS
) -> pl.DataFrame:
    events = detect_events(ind, settings)
    if events.is_empty():
        return pl.DataFrame(schema=SIGNAL_SCHEMA)
    group = (
        pl.when(pl.col("event").str.starts_with("candle."))
        .then(pl.lit(""))
        .otherwise(pl.lit("event."))
    )
    return events.select(
        "date",
        (group + pl.col("event")).alias("signal_type"),
        pl.col("confidence").alias("value"),
        (pl.col("direction").cast(pl.Float64) * pl.col("confidence")).alias("score"),
        pl.struct(
            pl.col("event").map_elements(event_label, return_dtype=pl.String).alias("label"),
            pl.col("confidence"),
            pl.col("direction"),
        )
        .struct.json_encode()
        .alias("details"),
    ).cast(SIGNAL_SCHEMA)  # type: ignore[arg-type]


def signal_frame(
    bars: pl.DataFrame,
    benchmark: pl.DataFrame | None,
    settings: TechnicalSettings = DEFAULT_SETTINGS,
) -> pl.DataFrame:
    """Every technical signal (continuous + events) for every day of `bars` (raw bars,
    BAR_SCHEMA), with the given indicator settings. Causal: a day's signals depend only on
    bars up to that day (see tests/lookahead/test_signal_causality.py)."""
    if bars.height < 30:
        return pl.DataFrame(schema=SIGNAL_SCHEMA)
    bench = with_adjusted_close(benchmark) if benchmark is not None and benchmark.height else None
    ind = compute_indicators(with_adjusted_close(bars), bench, settings)
    return pl.concat([continuous_signals(ind, settings), event_signals(ind, settings)])


def signal_label(signal_type: str) -> str:
    for s in CONTINUOUS:
        if s.key == signal_type:
            return s.label
    if signal_type.startswith("news."):
        from stockscreener.news.signals import NEWS_SIGNALS

        return NEWS_SIGNALS.get(signal_type, signal_type)
    if signal_type.startswith("social."):
        from stockscreener.social.signals import SOCIAL_SIGNALS

        return SOCIAL_SIGNALS.get(signal_type, signal_type)
    if signal_type.startswith("event.news_"):
        from stockscreener.news.events import EVENT_BY_KEY

        ev = EVENT_BY_KEY.get(signal_type.removeprefix("event.news_"))
        return f"News: {ev.label}" if ev else signal_type
    if signal_type.startswith(("fundamental.", "insider.", "event.earnings", "event.insider")):
        from stockscreener.fundamentals.signals import signal_label as fund_label

        return fund_label(signal_type)
    return event_label(signal_type.removeprefix("event."))
