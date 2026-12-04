"""Indicator settings (R10b, docs/MODEL_OPTIMIZATION.md §12): part of each model version.

The defaults are the settings the app has always used, and the nightly jobs store signals
with them. A model with other settings gets its technical signals recomputed from prices
(backtests and the optimizer always rebuild them; live scores do it when needed, see
`scoring.data.load_pit_data`). Signal names stay the same (`momentum.rsi14` is "the RSI
signal", whatever its length).
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

SMA_SHORT = 50  # the shorter average in the 50/200 comparison and golden/death crosses


class TechnicalSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rsi_period: int = Field(default=14, ge=2, le=60)
    macd_fast: int = Field(default=12, ge=2, le=60)
    macd_slow: int = Field(default=26, ge=3, le=120)
    macd_signal: int = Field(default=9, ge=2, le=60)
    stoch_period: int = Field(default=14, ge=3, le=60)
    roc_period: int = Field(default=20, ge=2, le=250)
    bb_period: int = Field(default=20, ge=5, le=100)
    cmf_period: int = Field(default=20, ge=5, le=100)
    obv_period: int = Field(default=20, ge=5, le=250)
    rs_period: int = Field(default=63, ge=5, le=504)
    sma_long: int = Field(default=200, ge=60, le=400)  # the long average (vs price, vs 50-day)
    range_window: int = Field(default=252, ge=63, le=756)  # "52-week" range and highs/lows
    breakout_window: int = Field(default=20, ge=5, le=120)  # prior high/low for breakouts
    gap_pct: float = Field(default=0.02, ge=0.005, le=0.1)  # opening gap, share of price
    volume_spike: float = Field(default=2.5, ge=1.5, le=10.0)  # x the 20-day average volume

    @model_validator(mode="after")
    def _check(self) -> "TechnicalSettings":
        if self.macd_fast >= self.macd_slow:
            raise ValueError("MACD fast length must be shorter than the slow length")
        if self.sma_long <= SMA_SHORT:
            raise ValueError(f"the long average must be longer than {SMA_SHORT} days")
        return self

    def is_default(self) -> bool:
        return self == DEFAULT_SETTINGS

    def changes(self) -> dict[str, object]:
        """Settings that differ from the defaults."""
        base = DEFAULT_SETTINGS.model_dump()
        return {k: v for k, v in self.model_dump().items() if base[k] != v}


DEFAULT_SETTINGS = TechnicalSettings()

# Which stored signals each setting changes (tests/unit/test_technical_settings.py checks
# that nothing else changes). The deep search relies on this.
AFFECTS: dict[str, tuple[str, ...]] = {
    "rsi_period": ("momentum.rsi14", "event.rsi_oversold_exit", "event.rsi_overbought_exit"),
    "macd": ("trend.macd_hist", "event.macd_bull_cross", "event.macd_bear_cross"),
    "stoch_period": ("momentum.stoch",),
    "roc_period": ("momentum.roc20",),
    "bb_period": ("volatility.bb_pctb",),
    "cmf_period": ("volume.cmf20",),
    "obv_period": ("volume.obv_trend",),
    "rs_period": ("relative.rs63",),
    "sma_long": (
        "trend.price_vs_sma200",
        "trend.sma50_vs_sma200",
        "event.golden_cross",
        "event.death_cross",
    ),
    "range_window": ("range.pos52w", "event.new_52w_high", "event.new_52w_low"),
    "breakout_window": ("event.breakout_20d", "event.breakdown_20d"),
    "gap_pct": ("event.gap_up", "event.gap_down"),
    "volume_spike": ("event.volume_spike",),
}
# "macd" stands for the three MACD lengths together
FIELDS: dict[str, tuple[str, ...]] = {
    k: (("macd_fast", "macd_slow", "macd_signal") if k == "macd" else (k,)) for k in AFFECTS
}

# For the model editor: what each setting is, in plain words
DESCRIPTIONS: dict[str, str] = {
    "rsi_period": "RSI length (days)",
    "macd_fast": "MACD fast average (days)",
    "macd_slow": "MACD slow average (days)",
    "macd_signal": "MACD signal line (days)",
    "stoch_period": "Stochastic length (days)",
    "roc_period": "Rate of change over (days)",
    "bb_period": "Bollinger band length (days)",
    "cmf_period": "Chaikin Money Flow length (days)",
    "obv_period": "On-balance volume trend over (days)",
    "rs_period": "Strength vs the market over (days)",
    "sma_long": "Long moving average (days; compared with price and the 50-day)",
    "range_window": '"52-week" range and new highs/lows over (days)',
    "breakout_window": "Breakouts above the high / below the low of the last (days)",
    "gap_pct": "Opening gap counts from (share of price, 0.02 = 2%)",
    "volume_spike": "Volume spike counts from (times the 20-day average)",
}


def describe() -> list[dict[str, Any]]:
    """Each setting with its default and limits (the model editor's form)."""
    out = []
    for key, f in TechnicalSettings.model_fields.items():
        lim = {type(m).__name__: m for m in f.metadata}
        out.append(
            {
                "key": key,
                "label": DESCRIPTIONS[key],
                "default": f.default,
                "min": getattr(lim.get("Ge"), "ge", None),
                "max": getattr(lim.get("Le"), "le", None),
                "kind": "float" if isinstance(f.default, float) else "int",
            }
        )
    return out
