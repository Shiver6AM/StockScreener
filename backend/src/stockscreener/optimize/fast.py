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
`s:<signal>` (signal weight) and `hl:<group>` (an event group's half-life).
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import numpy as np
import polars as pl

from stockscreener.scoring.catalog import GROUPS, GroupDef, signals_in_group
from stockscreener.scoring.config import DEFAULT_HALF_LIFE, ModelConfig
from stockscreener.scoring.pit import PointInTimeView

SEARCH_CATS = ("technical", "fundamental")
HL_FACTORS = (0.5, 1.0, 2.0, 4.0)  # half-lives tried, as multiples of the model's own
_PREFIXES = {
    "technical": ("trend.", "momentum.", "volatility.", "volume.", "relative.", "range."),
    "fundamental": ("fundamental.", "insider."),
}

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

    def half_lives(self, group: str) -> tuple[float, ...]:
        return next(h for g, _, h in self.events if g == group)


def layout(config: ModelConfig) -> Layout:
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
    return Layout(tuple(cont), tuple(events))


def capture(view: PointInTimeView, config: ModelConfig, lay: Layout) -> dict[str, Any]:
    """One stock-day's readings, through the point-in-time view only (CLAUDE.md rule 1)."""
    out: dict[str, Any] = {}
    for cat in SEARCH_CATS:
        out[f"b:{cat}"] = view.has_any_signal(
            _PREFIXES[cat], timedelta(days=config.freshness.for_category(cat))
        )
    for t in lay.continuous:
        cat = "fundamental" if t.startswith(_PREFIXES["fundamental"]) else "technical"
        obs = view.latest_signal(t, timedelta(days=config.freshness.for_category(cat)))
        out[f"r:{t}"] = None if obs is None else max(-1.0, min(1.0, obs.score))
    for _, types, hls in lay.events:
        for hl in hls:
            since = view.as_of - timedelta(days=hl * 4)
            sums: dict[str, float] = {}
            for ev in view.events(types, since):
                age = (view.as_of - ev.available_at).total_seconds() / 86400
                sums[ev.signal_type] = sums.get(ev.signal_type, 0.0) + ev.score * float(
                    0.5 ** (max(age, 0.0) / hl)
                )
            for t in types:
                out[hl_col(t, hl)] = max(-1.0, min(1.0, sums.get(t, 0.0)))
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
        self._cache: dict[tuple[Any, ...], tuple[np.ndarray, np.ndarray]] = {}

    def _hl_of(self, point: Point, group: str) -> float:
        hl = point[f"hl:{group}"]
        grid = self._hl[group]
        best = min(grid, key=lambda x: abs(x - hl))
        if abs(best - hl) > 1e-6:
            raise ValueError(f"half-life {hl} for {group} was not captured (have {grid})")
        return best

    def group_score(self, g: GroupDef, point: Point) -> tuple[np.ndarray, np.ndarray] | None:
        """(score, has data) of one group, or None when it has no active signal. Cached:
        when one knob changes, every other group's arrays are reused."""
        ws = {e.signal_type: point.get(f"s:{e.signal_type}", 1.0) for e in signals_in_group(g.key)}
        active = {k: w for k, w in ws.items() if w > 0}
        if not active:
            return None
        mean_w = sum(active.values()) / len(active)
        hl = self._hl_of(point, g.key) if g.kind == "event" else 0.0
        key = (g.key, hl, tuple(sorted((k, round(w / mean_w, 9)) for k, w in active.items())))
        hit = self._cache.get(key)
        if hit is not None:
            self._cache[key] = self._cache.pop(key)  # most recently used last
            return hit
        n = self.n
        if g.kind == "event":
            tot = np.zeros(n)
            for t, w in active.items():
                tot += self.events[(t, hl)] * (w / mean_w)
            score = np.clip(tot, -1.0, 1.0)
            has = self.base[g.category]
        else:
            s_num = np.zeros(n)
            s_w = np.zeros(n)
            for t, w in active.items():
                v = self.cont[t]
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
