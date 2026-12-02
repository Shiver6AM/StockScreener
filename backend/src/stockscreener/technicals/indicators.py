"""Indicator calculations on daily bars (polars in, polars out).

Standard indicators come from TA-Lib (C library; wheels for amd64 and arm64). A few
(relative strength, 52-week range, CMF, relative volume) are computed directly.
"""

import numpy as np
import polars as pl
import talib
from talib import MA_Type  # type: ignore[attr-defined]

MA_SMA = MA_Type.SMA

# Each entry: indicator column -> human description (shown in the API / UI)
INDICATORS: dict[str, str] = {
    "sma_20": "Simple moving average (20 days)",
    "sma_50": "Simple moving average (50 days)",
    "sma_200": "Simple moving average (200 days)",
    "ema_12": "Exponential moving average (12 days)",
    "ema_26": "Exponential moving average (26 days)",
    "macd": "MACD line (12, 26)",
    "macd_signal": "MACD signal line (9)",
    "macd_hist": "MACD histogram",
    "rsi_14": "Relative Strength Index (14)",
    "stoch_k": "Stochastic %K (14, 3)",
    "stoch_d": "Stochastic %D (3)",
    "willr_14": "Williams %R (14)",
    "roc_20": "Rate of change, 20 days (%)",
    "cci_20": "Commodity Channel Index (20)",
    "adx_14": "Average Directional Index (14)",
    "plus_di_14": "+DI (14)",
    "minus_di_14": "-DI (14)",
    "atr_14": "Average True Range (14)",
    "bb_upper": "Bollinger upper band (20, 2)",
    "bb_middle": "Bollinger middle band (20)",
    "bb_lower": "Bollinger lower band (20, 2)",
    "bb_pctb": "Bollinger %B",
    "bb_width": "Bollinger bandwidth",
    "keltner_upper": "Keltner upper channel (EMA20 + 2 ATR)",
    "keltner_lower": "Keltner lower channel (EMA20 - 2 ATR)",
    "obv": "On-balance volume",
    "ad_line": "Accumulation/distribution line",
    "cmf_20": "Chaikin Money Flow (20)",
    "rel_volume_20": "Volume relative to its 20-day average",
    "high_52w": "52-week high (252 sessions, closes)",
    "low_52w": "52-week low (252 sessions, closes)",
    "range_pos_52w": "Position in 52-week range (0 = low, 1 = high)",
    "rs_63": "Return vs benchmark over 63 sessions (percentage points)",
}


def _np(df: pl.DataFrame, col: str) -> np.ndarray:
    return df.get_column(col).cast(pl.Float64).to_numpy(writable=True)


def compute_indicators(bars: pl.DataFrame, benchmark: pl.DataFrame | None = None) -> pl.DataFrame:
    """Return `bars` (sorted by date) plus one column per entry in INDICATORS.

    `benchmark` (optional): frame with `date` and `adj_close` for the market's benchmark ETF.
    `bars` should include `adj_close` (stockscreener.prices.with_adjusted_close) for the
    relative-strength calculation; otherwise `close` is used.
    """
    df = bars.sort("date")
    if df.is_empty():
        return df.with_columns([pl.lit(None, dtype=pl.Float64).alias(c) for c in INDICATORS])
    o, h, low, c = _np(df, "open"), _np(df, "high"), _np(df, "low"), _np(df, "close")
    v = _np(df, "volume")

    macd, macd_sig, macd_hist = talib.MACD(c, 12, 26, 9)
    stoch_k, stoch_d = talib.STOCH(h, low, c, 14, 3, MA_SMA, 3, MA_SMA)
    bb_u, bb_m, bb_l = talib.BBANDS(c, 20, 2.0, 2.0, MA_SMA)
    atr = talib.ATR(h, low, c, 14)
    ema20 = talib.EMA(c, 20)
    del o

    cols: dict[str, np.ndarray] = {
        "sma_20": talib.SMA(c, 20),
        "sma_50": talib.SMA(c, 50),
        "sma_200": talib.SMA(c, 200),
        "ema_12": talib.EMA(c, 12),
        "ema_26": talib.EMA(c, 26),
        "macd": macd,
        "macd_signal": macd_sig,
        "macd_hist": macd_hist,
        "rsi_14": talib.RSI(c, 14),
        "stoch_k": stoch_k,
        "stoch_d": stoch_d,
        "willr_14": talib.WILLR(h, low, c, 14),
        "roc_20": talib.ROC(c, 20),
        "cci_20": talib.CCI(h, low, c, 20),
        "adx_14": talib.ADX(h, low, c, 14),
        "plus_di_14": talib.PLUS_DI(h, low, c, 14),
        "minus_di_14": talib.MINUS_DI(h, low, c, 14),
        "atr_14": atr,
        "bb_upper": bb_u,
        "bb_middle": bb_m,
        "bb_lower": bb_l,
        "keltner_upper": ema20 + 2 * atr,
        "keltner_lower": ema20 - 2 * atr,
        "obv": talib.OBV(c, v),
        "ad_line": talib.AD(h, low, c, v),
    }
    df = df.with_columns([pl.Series(k, arr).fill_nan(None) for k, arr in cols.items()])

    band = pl.col("bb_upper") - pl.col("bb_lower")
    mfm = ((pl.col("close") - pl.col("low")) - (pl.col("high") - pl.col("close"))) / (
        pl.col("high") - pl.col("low")
    )
    mfv = pl.when(pl.col("high") > pl.col("low")).then(mfm * pl.col("volume")).otherwise(0.0)
    vol = pl.col("volume").cast(pl.Float64)
    df = df.with_columns(
        pl.when(band > 0).then((pl.col("close") - pl.col("bb_lower")) / band).alias("bb_pctb"),
        pl.when(pl.col("bb_middle") > 0).then(band / pl.col("bb_middle")).alias("bb_width"),
        (mfv.rolling_sum(20, min_samples=20) / vol.rolling_sum(20, min_samples=20)).alias("cmf_20"),
        # vs the *previous* 20 days' average, so a spike isn't diluted by itself
        (vol / vol.shift(1).rolling_mean(20, min_samples=20)).alias("rel_volume_20"),
        pl.col("close").rolling_max(252, min_samples=252).alias("high_52w"),
        pl.col("close").rolling_min(252, min_samples=252).alias("low_52w"),
    )
    rng = pl.col("high_52w") - pl.col("low_52w")
    df = df.with_columns(
        pl.when(rng > 0).then((pl.col("close") - pl.col("low_52w")) / rng).alias("range_pos_52w")
    )

    price = "adj_close" if "adj_close" in df.columns else "close"
    own_ret = pl.col(price) / pl.col(price).shift(63) - 1
    if benchmark is not None and not benchmark.is_empty():
        bench = benchmark.select("date", pl.col("adj_close").alias("_bench")).sort("date")
        df = df.join(bench, on="date", how="left").with_columns(pl.col("_bench").forward_fill())
        bench_ret = pl.col("_bench") / pl.col("_bench").shift(63) - 1
        df = df.with_columns(((own_ret - bench_ret) * 100).alias("rs_63")).drop("_bench")
    else:
        df = df.with_columns(pl.lit(None, dtype=pl.Float64).alias("rs_63"))
    return df.with_columns([pl.col(k).cast(pl.Float64) for k in INDICATORS])
