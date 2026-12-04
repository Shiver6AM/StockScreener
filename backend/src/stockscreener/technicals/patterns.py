"""Event and pattern detection on indicator frames.

Events are sparse: one row per (date, event) when the condition triggers. Each event has a
direction (+1 bullish, -1 bearish) and a confidence in 0..1.
"""

from dataclasses import dataclass

import polars as pl
import talib

from stockscreener.technicals.indicators import _np
from stockscreener.technicals.settings import DEFAULT_SETTINGS, TechnicalSettings


@dataclass(frozen=True)
class EventDef:
    key: str
    label: str
    description: str


EVENTS: dict[str, EventDef] = {
    e.key: e
    for e in [
        EventDef("golden_cross", "Golden cross", "50-day average crossed above the 200-day"),
        EventDef("death_cross", "Death cross", "50-day average crossed below the 200-day"),
        EventDef("new_52w_high", "New 52-week high", "Closed at a new 52-week high"),
        EventDef("new_52w_low", "New 52-week low", "Closed at a new 52-week low"),
        EventDef("breakout_20d", "Breakout", "Closed above the prior 20-day high (resistance)"),
        EventDef("breakdown_20d", "Breakdown", "Closed below the prior 20-day low (support)"),
        EventDef("gap_up", "Gap up", "Opened at least 2% above the prior day's high"),
        EventDef("gap_down", "Gap down", "Opened at least 2% below the prior day's low"),
        EventDef("volume_spike", "Volume spike", "Volume at least 2.5x its 20-day average"),
        EventDef("macd_bull_cross", "MACD bullish cross", "MACD crossed above its signal line"),
        EventDef("macd_bear_cross", "MACD bearish cross", "MACD crossed below its signal line"),
        EventDef("rsi_oversold_exit", "RSI leaves oversold", "RSI(14) rose back above 30"),
        EventDef("rsi_overbought_exit", "RSI leaves overbought", "RSI(14) fell back below 70"),
    ]
}

# TA-Lib candlestick functions -> labels. TA-Lib returns +100/-100 (bullish/bearish), with
# +/-200 for confirmed signals on some patterns.
CANDLESTICKS: dict[str, tuple[str, str]] = {
    "CDLENGULFING": ("engulfing", "Engulfing"),
    "CDLHAMMER": ("hammer", "Hammer"),
    "CDLINVERTEDHAMMER": ("inverted_hammer", "Inverted hammer"),
    "CDLHANGINGMAN": ("hanging_man", "Hanging man"),
    "CDLSHOOTINGSTAR": ("shooting_star", "Shooting star"),
    "CDLMORNINGSTAR": ("morning_star", "Morning star"),
    "CDLEVENINGSTAR": ("evening_star", "Evening star"),
    "CDLHARAMI": ("harami", "Harami"),
    "CDLPIERCING": ("piercing", "Piercing line"),
    "CDLDARKCLOUDCOVER": ("dark_cloud_cover", "Dark cloud cover"),
    "CDL3WHITESOLDIERS": ("three_white_soldiers", "Three white soldiers"),
    "CDL3BLACKCROWS": ("three_black_crows", "Three black crows"),
    "CDLDOJI": ("doji", "Doji"),
}

GAP_PCT = DEFAULT_SETTINGS.gap_pct
VOLUME_SPIKE = DEFAULT_SETTINGS.volume_spike

EVENT_SCHEMA = {
    "date": pl.Date(),
    "event": pl.String(),
    "direction": pl.Int8(),
    "confidence": pl.Float64(),
}


# Events that tend to repeat day after day during a trend: only the first in a run counts.
COOLDOWN_SESSIONS = 10
COOLDOWN_EVENTS = {"new_52w_high", "new_52w_low", "breakout_20d", "breakdown_20d"}


def _first_in_run(cond: pl.Expr, sessions: int = COOLDOWN_SESSIONS) -> pl.Expr:
    """True where `cond` holds and didn't hold in any of the previous `sessions` rows."""
    hit = cond.fill_null(False).cast(pl.Int8)
    recent = hit.shift(1).rolling_max(sessions, min_samples=1).fill_null(0)
    return (hit == 1) & (recent == 0)


def _crossed_above(a: pl.Expr, b: pl.Expr) -> pl.Expr:
    return (a > b) & (a.shift(1) <= b.shift(1))


def detect_events(
    ind: pl.DataFrame, settings: TechnicalSettings = DEFAULT_SETTINGS
) -> pl.DataFrame:
    """Detect chart events and candlestick patterns. `ind` = compute_indicators() output
    (with the same settings)."""
    if ind.is_empty():
        return pl.DataFrame(schema=EVENT_SCHEMA)
    df = ind.sort("date")
    close, vol_ratio = pl.col("close"), pl.col("rel_volume_20")
    day_ret = close / close.shift(1) - 1
    bw, rw = settings.breakout_window, settings.range_window - 1
    prior_high20 = pl.col("high").shift(1).rolling_max(bw, min_samples=bw)
    prior_low20 = pl.col("low").shift(1).rolling_min(bw, min_samples=bw)
    prior_max252 = close.shift(1).rolling_max(rw, min_samples=rw)
    prior_min252 = close.shift(1).rolling_min(rw, min_samples=rw)
    gap, spike = settings.gap_pct, settings.volume_spike
    trend_conf = (pl.col("adx_14") / 50).clip(0.2, 1.0).fill_null(0.5)
    vol_conf = (vol_ratio / 3).clip(0.2, 1.0).fill_null(0.5)

    rules: list[tuple[str, pl.Expr, int | pl.Expr, pl.Expr]] = [
        # key, condition, direction, confidence
        ("golden_cross", _crossed_above(pl.col("sma_50"), pl.col("sma_200")), 1, trend_conf),
        ("death_cross", _crossed_above(pl.col("sma_200"), pl.col("sma_50")), -1, trend_conf),
        ("new_52w_high", close > prior_max252, 1, pl.lit(0.6)),
        ("new_52w_low", close < prior_min252, -1, pl.lit(0.6)),
        ("breakout_20d", close > prior_high20, 1, vol_conf),
        ("breakdown_20d", close < prior_low20, -1, vol_conf),
        ("gap_up", pl.col("open") > pl.col("high").shift(1) * (1 + gap), 1, vol_conf),
        ("gap_down", pl.col("open") < pl.col("low").shift(1) * (1 - gap), -1, vol_conf),
        (
            "volume_spike",
            (vol_ratio >= spike) & (day_ret != 0),
            pl.when(day_ret > 0).then(1).otherwise(-1),
            (vol_ratio / 5).clip(0.5, 1.0),
        ),
        ("macd_bull_cross", _crossed_above(pl.col("macd"), pl.col("macd_signal")), 1, pl.lit(0.5)),
        ("macd_bear_cross", _crossed_above(pl.col("macd_signal"), pl.col("macd")), -1, pl.lit(0.5)),
        ("rsi_oversold_exit", _crossed_above(pl.col("rsi_14"), pl.lit(30.0)), 1, pl.lit(0.5)),
        ("rsi_overbought_exit", _crossed_above(pl.lit(70.0), pl.col("rsi_14")), -1, pl.lit(0.5)),
    ]
    # Evaluate every expression on the full, ordered frame *before* filtering: shift() and
    # rolling windows must see consecutive trading days, not just the matching rows.
    evaluated = df.select(
        "date",
        *[
            expr
            for i, (key, cond, direction, conf) in enumerate(rules)
            for expr in (
                (_first_in_run(cond) if key in COOLDOWN_EVENTS else cond.fill_null(False)).alias(
                    f"_c{i}"
                ),
                (direction if isinstance(direction, pl.Expr) else pl.lit(direction))
                .cast(pl.Int8)
                .alias(f"_d{i}"),
                conf.cast(pl.Float64).alias(f"_f{i}"),
            )
        ],
    )
    frames = [
        evaluated.filter(pl.col(f"_c{i}")).select(
            "date",
            pl.lit(key).alias("event"),
            pl.col(f"_d{i}").alias("direction"),
            pl.col(f"_f{i}").alias("confidence"),
        )
        for i, (key, *_rest) in enumerate(rules)
    ]
    frames.append(detect_candlesticks(df))
    return pl.concat(frames).cast(EVENT_SCHEMA).sort(["date", "event"])  # type: ignore[arg-type]


def detect_candlesticks(df: pl.DataFrame) -> pl.DataFrame:
    o, h, low, c = _np(df, "open"), _np(df, "high"), _np(df, "low"), _np(df, "close")
    dates = df.get_column("date")
    frames = []
    for fn_name, (key, _label) in CANDLESTICKS.items():
        out = getattr(talib, fn_name)(o, h, low, c)
        hits = pl.DataFrame({"date": dates, "raw": out}).filter(pl.col("raw") != 0)
        if hits.is_empty():
            continue
        frames.append(
            hits.select(
                "date",
                pl.lit(f"candle.{key}").alias("event"),
                # doji is indecision: TA-Lib reports +100; treat as neutral (0)
                (pl.lit(0) if key == "doji" else pl.col("raw").sign())
                .cast(pl.Int8)
                .alias("direction"),
                (pl.col("raw").abs() / 200 + 0.25).clip(0.0, 1.0).alias("confidence"),
            )
        )
    if not frames:
        return pl.DataFrame(schema=EVENT_SCHEMA)
    return pl.concat(frames).cast(EVENT_SCHEMA)  # type: ignore[arg-type]


CANDLE_DESCRIPTIONS = {
    "engulfing": "Body fully covers the previous day's body in the opposite direction",
    "hammer": "Long lower wick after a decline: buyers stepped in",
    "inverted_hammer": "Long upper wick after a decline: possible bottom",
    "hanging_man": "Long lower wick after a rise: possible top",
    "shooting_star": "Long upper wick after a rise: buyers couldn't hold the highs",
    "morning_star": "Three-candle bullish reversal after a decline",
    "evening_star": "Three-candle bearish reversal after a rise",
    "harami": "Small candle inside the previous large body: hesitation",
    "piercing": "Opens lower, closes above the middle of the previous down day",
    "dark_cloud_cover": "Opens higher, closes below the middle of the previous up day",
    "three_white_soldiers": "Three strong up days in a row",
    "three_black_crows": "Three strong down days in a row",
    "doji": "Open and close almost equal: indecision",
}


def event_description(event: str) -> str:
    if event.startswith("candle."):
        return CANDLE_DESCRIPTIONS.get(event.removeprefix("candle."), "")
    return EVENTS[event].description if event in EVENTS else ""


def event_label(event: str) -> str:
    if event.startswith("candle."):
        key = event.removeprefix("candle.")
        for k, label in CANDLESTICKS.values():
            if k == key:
                return f"Candlestick: {label}"
    return EVENTS[event].label if event in EVENTS else event


def hit_rates(ind: pl.DataFrame, events: pl.DataFrame, horizon: int = 10) -> pl.DataFrame:
    """Historical hit rate per event type: share of past occurrences where the price moved in
    the event's direction over the next `horizon` sessions.

    This looks at *future* prices by design. It's a descriptive statistic for display and
    must never feed point-in-time scoring.
    """
    schema = {
        "event": pl.String,
        "occurrences": pl.Int64,
        "hit_rate": pl.Float64,
        "avg_return_pct": pl.Float64,
    }
    if events.is_empty() or ind.is_empty():
        return pl.DataFrame(schema=schema)
    price = "adj_close" if "adj_close" in ind.columns else "close"
    fwd = ind.sort("date").select(
        "date", (pl.col(price).shift(-horizon) / pl.col(price) - 1).alias("fwd")
    )
    joined = events.filter(pl.col("direction") != 0).join(fwd, on="date").drop_nulls("fwd")
    if joined.is_empty():
        return pl.DataFrame(schema=schema)
    return (
        joined.group_by("event")
        .agg(
            pl.len().cast(pl.Int64).alias("occurrences"),
            ((pl.col("fwd") * pl.col("direction")) > 0).mean().alias("hit_rate"),
            (pl.col("fwd") * pl.col("direction") * 100).mean().alias("avg_return_pct"),
        )
        .sort("occurrences", descending=True)
        .cast(schema)  # type: ignore[arg-type]
    )
