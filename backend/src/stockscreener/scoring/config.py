"""ModelConfig: the editable weight model, stored as versioned JSON (never overwritten).

Weights are relative inside each level: categories are compared with categories, groups
with the other groups in their category, signals with the other signals in their group.
A weight of 0 switches something off. Signals not listed in a group get weight 1, so new
signals join the model automatically. The exception: a model saved before a signal existed
(older `schema_version`) gets it with weight 0 when loaded, so it keeps scoring as it did.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stockscreener.scoring.catalog import CATEGORIES, GROUP_BY_KEY, GROUPS, newer_than
from stockscreener.scoring.ml import MlModel
from stockscreener.technicals.settings import TechnicalSettings

SCHEMA_VERSION = 3  # 2: R3 signals (12-1 momentum, reversal, ...); 3: social (Phase 6)
Horizon = Literal["swing", "long_term", "custom"]
RATINGS = ("Strong Sell", "Sell", "Hold", "Buy", "Strong Buy")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GroupConfig(_Strict):
    weight: float = Field(default=1.0, ge=0, le=10)
    signals: dict[str, float] = Field(default_factory=dict)  # signal_type -> weight (0..10)
    # Event groups and news sentiment: how fast old items fade (days until half weight).
    half_life_days: float | None = Field(default=None, gt=0, le=730)

    @model_validator(mode="after")
    def _check_signal_weights(self) -> "GroupConfig":
        for k, w in self.signals.items():
            if not 0 <= w <= 10:
                raise ValueError(f"weight for {k} must be between 0 and 10")
        return self

    def signal_weight(self, signal_type: str) -> float:
        return self.signals.get(signal_type, 1.0)


class CategoryConfig(_Strict):
    weight: float = Field(default=1.0, ge=0, le=10)
    groups: dict[str, GroupConfig] = Field(default_factory=dict)


class NewsWeights(_Strict):
    """Per-model overrides of the shared source/author registry (keys are ids as text).

    An override replaces the registry weight; 0 mutes. Muted authors in the registry stay
    muted unless overridden with a weight above 0.
    """

    source_weights: dict[str, float] = Field(default_factory=dict)
    author_weights: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> "NewsWeights":
        for k, w in {**self.source_weights, **self.author_weights}.items():
            if not k.isdigit():
                raise ValueError(f"news weight keys must be ids, got {k!r}")
            if not 0 <= w <= 10:
                raise ValueError("news weights must be between 0 and 10")
        return self


class Thresholds(_Strict):
    """Composite (0-100) cutoffs. At or above strong_buy = Strong Buy, at or above buy = Buy,
    at or below sell = Sell, at or below strong_sell = Strong Sell, otherwise Hold."""

    strong_buy: float = Field(default=70, ge=0, le=100)
    buy: float = Field(default=58, ge=0, le=100)
    sell: float = Field(default=42, ge=0, le=100)
    strong_sell: float = Field(default=30, ge=0, le=100)

    @model_validator(mode="after")
    def _ordered(self) -> "Thresholds":
        if not self.strong_sell <= self.sell < self.buy <= self.strong_buy:
            raise ValueError("thresholds must satisfy strong_sell <= sell < buy <= strong_buy")
        return self

    def rating(self, composite: float) -> str:
        if composite >= self.strong_buy:
            return "Strong Buy"
        if composite >= self.buy:
            return "Buy"
        if composite <= self.strong_sell:
            return "Strong Sell"
        if composite <= self.sell:
            return "Sell"
        return "Hold"


class Rules(_Strict):
    # No Buy / Strong Buy when an earnings report is this many days away or closer (0 = off).
    earnings_blackout_days: int = Field(default=0, ge=0, le=30)
    # Hold when average daily trading value (20 sessions, in USD) is below this (0 = off).
    min_avg_dollar_volume_usd: float = Field(default=0, ge=0)
    # Hold when confidence (0-100) is below this (0 = off).
    min_confidence: int = Field(default=0, ge=0, le=100)


class Freshness(_Strict):
    """Ignore a continuous reading older than this many calendar days."""

    technical_days: int = Field(default=7, ge=1, le=60)
    fundamental_days: int = Field(default=14, ge=1, le=400)
    news_days: int = Field(default=14, ge=1, le=60)
    social_days: int = Field(default=5, ge=1, le=60)

    def for_category(self, category: str) -> int:
        return {
            "technical": self.technical_days,
            "fundamental": self.fundamental_days,
            "social": self.social_days,
        }.get(category, self.news_days)


class ModelConfig(_Strict):
    schema_version: int = SCHEMA_VERSION
    horizon: Horizon = "custom"
    description: str = Field(default="", max_length=1000)
    categories: dict[str, CategoryConfig]
    news: NewsWeights = Field(default_factory=NewsWeights)
    thresholds: Thresholds = Field(default_factory=Thresholds)
    rules: Rules = Field(default_factory=Rules)
    freshness: Freshness = Field(default_factory=Freshness)
    # indicator settings (R10b): technical signals are recomputed when they aren't the defaults
    technicals: TechnicalSettings = Field(default_factory=TechnicalSettings)
    # A3: a machine-learning model; when set it makes the composite from the readings of
    # every signal (`all_on`), and the category/group weights above are not used for it
    ml: MlModel | None = None

    @model_validator(mode="before")
    @classmethod
    def _stored_version(cls, data: Any) -> Any:
        # stored and posted configs always carry their version; one without it predates it
        if isinstance(data, dict) and "schema_version" not in data:
            return {**data, "schema_version": 1}
        return data

    @model_validator(mode="after")
    def _upgrade(self) -> "ModelConfig":
        """Write the signals and groups added since this model was saved, switched off, so
        it scores exactly as before (the model editor then shows them at 0)."""
        if self.schema_version >= SCHEMA_VERSION:
            return self
        groups, signals = newer_than(self.schema_version)
        new_groups = {g.key for g in groups}
        for g in groups:
            cc = self.categories.get(g.category)
            if cc is None and all(x.key in new_groups for x in GROUPS if x.category == g.category):
                # a whole new category (social): added switched off, its groups at 1 inside
                cc = self.categories[g.category] = CategoryConfig(weight=0.0)
                cc.groups[g.key] = GroupConfig()
            elif cc is not None and g.key not in cc.groups:
                cc.groups[g.key] = GroupConfig(weight=0.0)
        for e in signals:
            cc = self.categories.get(e.category)
            if cc is None or e.group in new_groups:
                continue
            gc = cc.groups.setdefault(e.group, GroupConfig())
            gc.signals.setdefault(e.signal_type, 0.0)
        self.schema_version = SCHEMA_VERSION
        return self

    @model_validator(mode="after")
    def _known_keys(self) -> "ModelConfig":
        for cat, cc in self.categories.items():
            if cat not in CATEGORIES:
                raise ValueError(f"unknown category {cat!r}")
            for g in cc.groups:
                gd = GROUP_BY_KEY.get(g)
                if gd is None or gd.category != cat:
                    raise ValueError(f"unknown group {g!r} in {cat!r}")
        return self

    def group(self, category: str, group: str) -> GroupConfig:
        cc = self.categories.get(category)
        if cc is None:
            return GroupConfig(weight=0.0)
        return cc.groups.get(group, GroupConfig())

    def category_weight(self, category: str) -> float:
        cc = self.categories.get(category)
        return cc.weight if cc else 0.0


def all_on(config: ModelConfig) -> ModelConfig:
    """The model with every category, group and signal switched on at weight 1, keeping its
    half-lives and freshness, so score() reports a reading for every signal that has data.
    (A machine-learning model is dropped: these are the readings it reads.)"""
    cats: dict[str, CategoryConfig] = {}
    for cat in CATEGORIES:
        groups = {
            g.key: GroupConfig(weight=1.0, half_life_days=config.group(cat, g.key).half_life_days)
            for g in GROUPS
            if g.category == cat
        }
        cats[cat] = CategoryConfig(weight=1.0, groups=groups)
    return config.model_copy(update={"categories": cats, "ml": None})


def weighted(config: ModelConfig) -> ModelConfig:
    """The model without its machine-learning part (its weights alone)."""
    return config if config.ml is None else config.model_copy(update={"ml": None})


def _cat(weight: float, **groups: GroupConfig) -> CategoryConfig:
    return CategoryConfig(weight=weight, groups=groups)


def _g(weight: float, half_life: float | None = None, **signals: float) -> GroupConfig:
    # keyword names can't contain dots: callers use "__" for "."
    return GroupConfig(
        weight=weight,
        half_life_days=half_life,
        signals={k.replace("__", "."): v for k, v in signals.items()},
    )


def swing_default() -> ModelConfig:
    return ModelConfig(
        schema_version=SCHEMA_VERSION,
        horizon="swing",
        description=(
            "Days to weeks. Technicals and momentum count most, plus news and earnings "
            "catalysts. Old events fade quickly."
        ),
        categories={
            "technical": _cat(
                0.55,
                trend=_g(1.0),
                momentum=_g(1.2, None, momentum__stoch=0.5),
                volatility=_g(0.4),
                volume=_g(0.8),
                relative=_g(0.8),
                range=_g(0.4),
                longmom=_g(0.3),
                reversal=_g(0.5),
                chart_events=_g(1.0, 5),
                candles=_g(0.4, 3),
            ),
            "fundamental": _cat(
                0.15,
                growth=_g(1.0),
                quality=_g(0.5),
                balance_sheet=_g(0.3),
                valuation=_g(0.5),
                insiders=_g(1.0, 20, insider__net_buying_90d=0.5, insider__opportunistic_90d=1.0),
                earnings=_g(1.5, 20),
            ),
            "news": _cat(
                0.30,
                sentiment=_g(1.0, 2, news__sentiment_3d=1.5, news__sentiment_14d=0.5),
                attention=_g(0.3),
                news_events=_g(1.0, 3),
            ),
            "social": _cat(
                0.10,
                social_sentiment=_g(1.0, None, social__sentiment_3d=1.5, social__sentiment_7d=0.5),
                social_attention=_g(0.3),
                social_warnings=_g(0.8),
            ),
        },
        thresholds=Thresholds(strong_buy=70, buy=58, sell=42, strong_sell=30),
        rules=Rules(
            earnings_blackout_days=3, min_avg_dollar_volume_usd=2_000_000, min_confidence=25
        ),
        freshness=Freshness(technical_days=7, fundamental_days=14, news_days=14),
    )


def long_term_default() -> ModelConfig:
    return ModelConfig(
        schema_version=SCHEMA_VERSION,
        horizon="long_term",
        description=(
            "About 18 months. Fundamentals count most (valuation, growth, quality, insider "
            "buying); technicals mainly confirm the trend. Events fade slowly."
        ),
        categories={
            "technical": _cat(
                0.20,
                trend=_g(1.5, None, trend__price_vs_sma200=1.5),
                momentum=_g(0.5),
                volatility=_g(0.2),
                volume=_g(0.5),
                relative=_g(1.0),
                range=_g(0.5),
                longmom=_g(1.2),
                reversal=_g(0.0),
                chart_events=_g(0.5, 20),
                candles=_g(0.0, 3),
            ),
            "fundamental": _cat(
                0.65,
                growth=_g(1.2),
                quality=_g(1.2, None, fundamental__gross_profitability=1.5),
                balance_sheet=_g(0.8),
                valuation=_g(1.3, None, fundamental__value_vs_sector=1.5),
                insiders=_g(1.0, 60, insider__net_buying_90d=0.5, insider__opportunistic_90d=1.5),
                earnings=_g(0.8, 60),
            ),
            "news": _cat(
                0.15,
                sentiment=_g(0.6, 7, news__sentiment_3d=0.5, news__sentiment_14d=1.5),
                attention=_g(0.0),
                news_events=_g(1.0, 20),
            ),
            # SPEC: social counts little for an 18-month view
            "social": _cat(
                0.03,
                social_sentiment=_g(1.0, None, social__sentiment_3d=0.5, social__sentiment_7d=1.5),
                social_attention=_g(0.0),
                social_warnings=_g(1.0),
            ),
        },
        thresholds=Thresholds(strong_buy=68, buy=57, sell=43, strong_sell=32),
        rules=Rules(
            earnings_blackout_days=0, min_avg_dollar_volume_usd=1_000_000, min_confidence=25
        ),
        freshness=Freshness(technical_days=7, fundamental_days=14, news_days=14),
    )


DEFAULT_PROFILES: dict[str, tuple[str, ModelConfig]] = {
    "swing": ("Swing (days to weeks)", swing_default()),
    "long_term": ("Long-term (~18 months)", long_term_default()),
}

DEFAULT_HALF_LIFE = {g.key: (5.0 if g.kind == "event" else None) for g in GROUPS}
DEFAULT_HALF_LIFE["sentiment"] = 3.0
