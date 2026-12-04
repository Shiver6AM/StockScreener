"""Fast re-scoring for the deep search (R10a, docs/MODEL_OPTIMIZATION.md §12).

`score()` is too slow to run for thousands of weightings, so the deep search captures, once
per stock and sample day, every reading the technical and fundamental categories use:

- `r:<signal>`: a continuous signal's latest fresh reading (-1..+1), missing if stale;
- `e:<signal>@<hl>`: an event signal's recent events summed, each faded with half-life
  `hl` (only events within 4 half-lives, as in `score()`), capped at +/-1;
- `b:<category>`: whether the category has any fresh data (event groups count only then).

`Readings.composite` then rebuilds `score()`'s composite for any weighting from these, with
the same arithmetic (tests/unit/test_deep_search.py checks it against `score()`, and each run
checks it against the real composites of the current model). Freshness limits and the
rules stay the model's own. News is left out, as everywhere in the optimizer (see
`search.for_history`): it has no history.

A weighting is a `Point`: knob -> value, where the knobs are
`split` (technical's share of technical + fundamental), `g:<group>` (group weight),
`s:<signal>` (signal weight), `hl:<group>` (an event group's half-life) and, with indicator
settings (R10b), `ind:<setting>` (which of that setting's options, by index). Each option
other than the model's own gets its own captured columns, `<column>~ind:<setting>#<index>`,
for just the signals that setting changes (`technicals.settings.AFFECTS`); a point reads
those columns instead. Settings change disjoint sets of signals, so options of different
settings combine exactly.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import numpy as np
import polars as pl

from stockscreener.scoring.catalog import GROUPS, GroupDef, signals_in_group
from stockscreener.scoring.config import DEFAULT_HALF_LIFE, ModelConfig
from stockscreener.scoring.pit import PointInTimeView
from stockscreener.technicals.settings import AFFECTS, FIELDS, TechnicalSettings

SEARCH_CATS = ("technical", "fundamental")
HL_FACTORS = (0.5, 1.0, 2.0, 4.0)  # half-lives tried, as multiples of the model's own
_PREFIXES = {
    "technical": ("trend.", "momentum.", "volatility.", "volume.", "relative.", "range."),
    "fundamental": ("fundamental.", "insider."),
}

# Options tried for each indicator setting (plus the model's own value, if it isn't one)
OPTIONS: dict[str, tuple[Any, ...]] = {
    "rsi_period": (7, 10, 14, 21, 28),
    "macd": ((8, 17, 9), (12, 26, 9), (19, 39, 9), (24, 52, 18)),
    "stoch_period": (5, 9, 14, 21),
    "roc_period": (10, 20, 40, 60),
    "bb_period": (10, 20, 30, 50),
    "cmf_period": (10, 20, 40),
    "obv_period": (10, 20, 40, 60),
    "rs_period": (21, 63, 126, 252),
    "sma_long": (100, 150, 200, 250),
    "range_window": (126, 252, 504),
    "breakout_window": (10, 20, 55),
    "gap_pct": (0.01, 0.02, 0.03, 0.05),
    "volume_spike": (2.0, 2.5, 3.0, 4.0),
}
LABELS = {
    "rsi_period": "RSI length (days)",
    "macd": "MACD lengths (fast/slow/signal)",
    "stoch_period": "Stochastic length (days)",
    "roc_period": "Rate-of-change length (days)",
    "bb_period": "Bollinger band length (days)",
    "cmf_period": "Chaikin Money Flow length (days)",
    "obv_period": "On-balance volume trend (days)",
    "rs_period": "Relative strength vs market (days)",
    "sma_long": "Long moving average (days)",
    "range_window": "High/low range window (days)",
    "breakout_window": "Breakout window (days)",
    "gap_pct": "Opening gap size",
    "volume_spike": "Volume spike (x average)",
}


@dataclass(frozen=True)
class IndKnob:
    """One indicator setting's options, in order (so neighbours are one step apart)."""

    name: str  # setting, as in AFFECTS
    options: tuple[dict[str, Any], ...]  # field updates
    labels: tuple[str, ...]
    base: int  # index of the model's own value
    types: tuple[str, ...]  # signals it changes

    @property
    def key(self) -> str:
        return f"ind:{self.name}"

    @property
    def label(self) -> str:
        return LABELS[self.name]


def _value(st: TechnicalSettings, name: str) -> Any:
    fields = FIELDS[name]
    vals = tuple(getattr(st, f) for f in fields)
    return vals if len(fields) > 1 else vals[0]


def _label(v: Any) -> str:
    if isinstance(v, tuple):
        return "/".join(str(x) for x in v)
    if isinstance(v, float) and v < 1:
        return f"{v:.1%}"
    return f"{v:g}"


def indicator_knobs(config: ModelConfig) -> list[IndKnob]:
    st = config.technicals
    out = []
    for name, opts in OPTIONS.items():
        own = _value(st, name)
        vals = sorted({*opts, own}, key=lambda v: v[1] if isinstance(v, tuple) else v)
        fields = FIELDS[name]
        options = tuple(
            dict(zip(fields, v if isinstance(v, tuple) else (v,), strict=True)) for v in vals
        )
        out.append(
            IndKnob(name, options, tuple(_label(v) for v in vals), vals.index(own), AFFECTS[name])
        )
    return out


def variant_col(col: str, knob: str, index: int) -> str:
    return f"{col}~{knob}#{index}"


CACHE_GROUPS = 160  # group score arrays kept (about 4 MB each on a full S&P 500 run)
Point = dict[str, float]


def _groups() -> list[GroupDef]:
    return [g for g in GROUPS if g.category in SEARCH_CATS]


def base_half_life(config: ModelConfig, g: GroupDef) -> float:
    hl = config.group(g.category, g.key).half_life_days or DEFAULT_HALF_LIFE.get(g.key) or 5.0
    return float(hl)


def hl_col(signal: str, hl: float) -> str:
    return f"e:{signal}@{hl:g}"


@dataclass(frozen=True)
class Layout:
    """Which readings are captured: every technical and fundamental signal, and each event
    group's half-life grid (built around the model's own half-life)."""

    continuous: tuple[str, ...]
    events: tuple[tuple[str, tuple[str, ...], tuple[float, ...]], ...]  # group, signals, hls
    indicators: tuple[IndKnob, ...] = ()  # R10b: settings whose options are captured too

    def half_lives(self, group: str) -> tuple[float, ...]:
        return next(h for g, _, h in self.events if g == group)

    def variants(self, base: TechnicalSettings) -> list[tuple[IndKnob, int, TechnicalSettings]]:
        """Every option other than the model's own, as full settings."""
        return [
            (k, i, base.model_copy(update=opt))
            for k in self.indicators
            for i, opt in enumerate(k.options)
            if i != k.base
        ]


def layout(config: ModelConfig, indicators: bool = False) -> Layout:
    cont: list[str] = []
    events: list[tuple[str, tuple[str, ...], tuple[float, ...]]] = []
    for g in _groups():
        types = tuple(e.signal_type for e in signals_in_group(g.key))
        if g.kind == "event":
            base = base_half_life(config, g)
            hls = tuple(sorted({round(base * f, 2) for f in HL_FACTORS}))
            events.append((g.key, types, hls))
        else:
            cont += types
    ind = tuple(indicator_knobs(config)) if indicators else ()
    return Layout(tuple(cont), tuple(events), ind)


def capture(
    view: PointInTimeView,
    config: ModelConfig,
    lay: Layout,
    only: frozenset[str] | None = None,
    suffix: str = "",
) -> dict[str, Any]:
    """One stock-day's readings, through the point-in-time view only (CLAUDE.md rule 1).
    With `only`, just those signals' readings (for an indicator option's own view), with
    `suffix` added to the column names."""
    out: dict[str, Any] = {}
    if only is None:
        for cat in SEARCH_CATS:
            out[f"b:{cat}"] = view.has_any_signal(
                _PREFIXES[cat], timedelta(days=config.freshness.for_category(cat))
            )
    for t in lay.continuous:
        if only is not None and t not in only:
            continue
        cat = "fundamental" if t.startswith(_PREFIXES["fundamental"]) else "technical"
        obs = view.latest_signal(t, timedelta(days=config.freshness.for_category(cat)))
        out[f"r:{t}{suffix}"] = None if obs is None else max(-1.0, min(1.0, obs.score))
    for _, all_types, hls in lay.events:
        types = all_types if only is None else tuple(t for t in all_types if t in only)
        if not types:
            continue
        for hl in hls:
            since = view.as_of - timedelta(days=hl * 4)
            sums: dict[str, float] = {}
            for ev in view.events(types, since):
                age = (view.as_of - ev.available_at).total_seconds() / 86400
                sums[ev.signal_type] = sums.get(ev.signal_type, 0.0) + ev.score * float(
                    0.5 ** (max(age, 0.0) / hl)
                )
            for t in types:
                out[hl_col(t, hl) + suffix] = max(-1.0, min(1.0, sums.get(t, 0.0)))
    return out


def point_of(config: ModelConfig) -> Point:
    """The model's own weighting as a point (only technical and fundamental)."""
    t, f = config.category_weight("technical"), config.category_weight("fundamental")
    p: Point = {"split": t / (t + f) if t + f > 0 else 0.5}
    for g in _groups():
        gc = config.group(g.category, g.key)
        p[f"g:{g.key}"] = gc.weight
        for e in signals_in_group(g.key):
            p[f"s:{e.signal_type}"] = gc.signal_weight(e.signal_type)
        if g.kind == "event":
            p[f"hl:{g.key}"] = base_half_life(config, g)
    for k in indicator_knobs(config):
        p[k.key] = float(k.base)
    return p


def config_of(base: ModelConfig, point: Point, note: str = "") -> ModelConfig:
    """`base` with the point's weights; news, cutoffs, rules and freshness unchanged. The
    technical + fundamental total weight stays the same, so news keeps its share."""
    data = base.model_dump()
    cats = data["categories"]
    t, f = base.category_weight("technical"), base.category_weight("fundamental")
    total = t + f
    split = point.get("split", t / total if total else 0.5)
    for cat in SEARCH_CATS:
        cats.setdefault(cat, {"weight": 0.0, "groups": {}})
        share = split if cat == "technical" else 1 - split
        cats[cat]["weight"] = round(min(10.0, total * share), 4)
    for g in _groups():
        groups = cats[g.category]["groups"]
        gc = groups.setdefault(g.key, {"weight": 1.0, "signals": {}, "half_life_days": None})
        if f"g:{g.key}" in point:
            gc["weight"] = round(point[f"g:{g.key}"], 4)
        for e in signals_in_group(g.key):
            k = f"s:{e.signal_type}"
            if k in point:
                gc["signals"][e.signal_type] = round(point[k], 4)
        if g.kind == "event" and f"hl:{g.key}" in point:
            gc["half_life_days"] = round(point[f"hl:{g.key}"], 4)
    tech = dict(data.get("technicals") or {})
    for ik in indicator_knobs(base):
        if ik.key in point:
            tech.update(ik.options[round(point[ik.key])])
    data["technicals"] = tech
    if note:
        data["description"] = f"{base.description} {note}".strip()[:1000]
    return ModelConfig.model_validate(data)


class Readings:
    """The captured readings as arrays, and `score()`'s composite for any point."""

    def __init__(self, rows: pl.DataFrame, lay: Layout) -> None:
        self.lay = lay
        self.n = rows.height

        def arr(col: str, fill: float | None) -> np.ndarray:
            if col not in rows.columns:
                return np.full(self.n, np.nan if fill is None else fill)
            a = rows.get_column(col).cast(pl.Float64).to_numpy()
            return a if fill is None else np.nan_to_num(a, nan=fill)

        self.base = {c: arr(f"b:{c}", 0.0) > 0 for c in SEARCH_CATS}
        self.cont = {t: arr(f"r:{t}", None) for t in lay.continuous}
        self.events = {
            (t, hl): arr(hl_col(t, hl), 0.0)
            for _, types, hls in lay.events
            for t in types
            for hl in hls
        }
        self._hl = {g: hls for g, _, hls in lay.events}
        # indicator options: signal -> its knob, and the option columns
        self._knob_of = {t: k for k in lay.indicators for t in k.types}
        self._base_of = {k.key: k.base for k in lay.indicators}
        for k in lay.indicators:
            for i in range(len(k.options)):
                if i == k.base:
                    continue
                suf = variant_col("", k.key, i)
                for t in k.types:
                    if t in self.cont:
                        self.cont[t + suf] = arr(f"r:{t}{suf}", None)
                    for _g, types, hls in lay.events:
                        if t in types:
                            for hl in hls:
                                self.events[(t + suf, hl)] = arr(hl_col(t, hl) + suf, 0.0)
        self._cache: dict[tuple[Any, ...], tuple[np.ndarray, np.ndarray]] = {}

    def _hl_of(self, point: Point, group: str) -> float:
        hl = point[f"hl:{group}"]
        grid = self._hl[group]
        best = min(grid, key=lambda x: abs(x - hl))
        if abs(best - hl) > 1e-6:
            raise ValueError(f"half-life {hl} for {group} was not captured (have {grid})")
        return best

    def _suffix(self, signal: str, point: Point) -> str:
        k = self._knob_of.get(signal)
        if k is None:
            return ""
        i = round(point.get(k.key, self._base_of[k.key]))
        return "" if i == k.base else variant_col("", k.key, i)

    def group_score(self, g: GroupDef, point: Point) -> tuple[np.ndarray, np.ndarray] | None:
        """(score, has data) of one group, or None when it has no active signal. Cached:
        when one knob changes, every other group's arrays are reused."""
        ws = {e.signal_type: point.get(f"s:{e.signal_type}", 1.0) for e in signals_in_group(g.key)}
        active = {k: w for k, w in ws.items() if w > 0}
        if not active:
            return None
        mean_w = sum(active.values()) / len(active)
        hl = self._hl_of(point, g.key) if g.kind == "event" else 0.0
        # each signal's column: the model's own, or an indicator option's
        col = {t: t + self._suffix(t, point) for t in active}
        key = (g.key, hl, tuple(sorted((col[k], round(w / mean_w, 9)) for k, w in active.items())))
        hit = self._cache.get(key)
        if hit is not None:
            self._cache[key] = self._cache.pop(key)  # most recently used last
            return hit
        n = self.n
        if g.kind == "event":
            tot = np.zeros(n)
            for t, w in active.items():
                tot += self.events[(col[t], hl)] * (w / mean_w)
            score = np.clip(tot, -1.0, 1.0)
            has = self.base[g.category]
        else:
            s_num = np.zeros(n)
            s_w = np.zeros(n)
            for t, w in active.items():
                v = self.cont[col[t]]
                ok = ~np.isnan(v)
                s_w += np.where(ok, w, 0.0)
                s_num += np.where(ok, w * np.nan_to_num(v), 0.0)
            has = s_w > 0
            score = np.divide(s_num, s_w, out=np.zeros(n), where=has)
        out = (score, has)
        self._cache[key] = out
        while len(self._cache) > CACHE_GROUPS:
            self._cache.pop(next(iter(self._cache)))
        return out

    def composite(self, point: Point, base_weights: tuple[float, float]) -> np.ndarray:
        """`base_weights`: the model's technical and fundamental category weights (their total
        is kept; the point's split shares it out)."""
        total = base_weights[0] + base_weights[1]
        split = point["split"]
        cw = {  # rounded as config_of stores them
            "technical": round(min(10.0, total * split), 4),
            "fundamental": round(min(10.0, total * (1 - split)), 4),
        }
        n = self.n
        raw = np.zeros(n)
        present_cw = np.zeros(n)
        for cat in SEARCH_CATS:
            if cw[cat] <= 0:
                continue
            num = np.zeros(n)
            pw = np.zeros(n)
            total_gw = 0.0
            for g in (g for g in _groups() if g.category == cat):
                gw = point.get(f"g:{g.key}", 1.0)
                if gw <= 0:
                    continue
                total_gw += gw
                gs = self.group_score(g, point)
                if gs is None:
                    continue
                score, has = gs
                num += np.where(has, gw * score, 0.0)
                pw += np.where(has, gw, 0.0)
            if total_gw == 0:
                continue
            ok = pw > 0
            cscore = np.divide(num, pw, out=np.zeros(n), where=ok)
            raw += np.where(ok, cw[cat] * cscore, 0.0)
            present_cw += np.where(ok, cw[cat], 0.0)
        comp = np.divide(raw, present_cw, out=np.zeros(n), where=present_cw > 0)
        out: np.ndarray = np.round(np.clip(50 + 50 * comp, 0.0, 100.0), 1)
        return out
