"""Weighting candidates and how they're judged (by IC on the design years).

Every candidate keeps the model's half-lives, freshness and rules, so one rebuilt history per
stock serves them all, and each is scored with the unchanged `score()`.
"""

from dataclasses import dataclass
from typing import Any

import polars as pl

from stockscreener.research.config import Splits
from stockscreener.research.stats import KEYS, ic_series, paired_t, summarize_ic
from stockscreener.scoring.catalog import GROUPS, NO_HISTORY_CATEGORIES
from stockscreener.scoring.config import ModelConfig

TECH_SHARES = (0.2, 0.35, 0.5, 0.65, 0.8)  # technical share of technical + fundamental
STRESS = 0.2  # each category weight +-20%: robustness only, never chosen
# a candidate must beat the current model by this much IC, reliably, to replace it
MIN_GAIN, MIN_T = 0.005, 2.0


@dataclass(frozen=True)
class Candidate:
    key: str
    label: str
    config: ModelConfig
    kind: str  # base | mix | drop_group | stress
    selectable: bool = True


def _mix(config: ModelConfig, tech_share: float) -> ModelConfig:
    cats = dict(config.categories)
    t, f = cats.get("technical"), cats.get("fundamental")
    if t is None or f is None:
        return config
    total = t.weight + f.weight
    cats["technical"] = t.model_copy(update={"weight": round(total * tech_share, 4)})
    cats["fundamental"] = f.model_copy(update={"weight": round(total * (1 - tech_share), 4)})
    return config.model_copy(update={"categories": cats})


def _drop_group(config: ModelConfig, cat: str, group: str) -> ModelConfig:
    cats = dict(config.categories)
    cc = cats[cat]
    groups = dict(cc.groups)
    groups[group] = config.group(cat, group).model_copy(update={"weight": 0.0})
    cats[cat] = cc.model_copy(update={"groups": groups})
    return config.model_copy(update={"categories": cats})


def _scale_category(config: ModelConfig, cat: str, factor: float) -> ModelConfig:
    cats = dict(config.categories)
    cats[cat] = cats[cat].model_copy(update={"weight": round(cats[cat].weight * factor, 4)})
    return config.model_copy(update={"categories": cats})


def candidates(current: ModelConfig, suggested: ModelConfig | None) -> list[Candidate]:
    out = [Candidate("current", "Current model", current, "base")]
    bases = [("current", "Current", current)]
    if suggested is not None:
        out.append(Candidate("research", "Research suggestion", suggested, "base"))
        bases.append(("research", "Research", suggested))
    for bkey, blabel, base in bases:
        for share in TECH_SHARES:
            out.append(
                Candidate(
                    f"{bkey}_mix{round(share * 100)}",
                    f"{blabel}, technical {round(share * 100)}% / fundamental "
                    f"{round((1 - share) * 100)}%",
                    _mix(base, share),
                    "mix",
                )
            )
    # leave one group out, from the newest base: does any group hurt?
    bkey, blabel, base = bases[-1]
    for g in GROUPS:
        if g.category in NO_HISTORY_CATEGORIES or base.category_weight(g.category) == 0:
            continue
        if base.group(g.category, g.key).weight == 0:
            continue
        out.append(
            Candidate(
                f"{bkey}_no_{g.key}",
                f"{blabel} without {g.label}",
                _drop_group(base, g.category, g.key),
                "drop_group",
                # reported (does a group hurt?), never chosen: groups stay in play
                selectable=False,
            )
        )
    for cat in ("technical", "fundamental", "news"):
        if current.category_weight(cat) == 0:
            continue
        for sign, f in (("plus", 1 + STRESS), ("minus", 1 - STRESS)):
            out.append(
                Candidate(
                    f"stress_{cat}_{sign}",
                    f"Current, {cat} weight {'+' if f > 1 else '-'}{round(STRESS * 100)}%",
                    _scale_category(current, cat, f),
                    "stress",
                    selectable=False,
                )
            )
    return out


def comp_col(key: str) -> str:
    return f"c:{key}"


def judge(
    rows: pl.DataFrame,
    cands: list[Candidate],
    splits: Splits,
    target: str,
    h: int,
    step: int,
) -> dict[str, Any]:
    """rows: date, market, security_id, in_universe, one `c:<key>` composite per candidate
    and the label `target`. Chooses on the design years; reports validation too."""
    dates = rows.get_column("date").unique()
    lookup = pl.DataFrame(
        {"date": dates, "period": [splits.period(d) for d in dates.to_list()]},
        schema={"date": pl.Date, "period": pl.Utf8},
    )
    df = rows.join(lookup, on="date").filter(pl.col("in_universe"))
    design = df.filter(pl.col("period") == "design")
    valid = df.filter(pl.col("period") == "validation")
    table: dict[str, Any] = {}
    series: dict[str, pl.DataFrame] = {}
    for c in cands:
        col = comp_col(c.key)
        ics = ic_series(design, col, target)
        series[c.key] = ics
        table[c.key] = {
            "label": c.label,
            "kind": c.kind,
            "design": summarize_ic(ics, h, step),
            "validation": summarize_ic(ic_series(valid, col, target), h, step),
        }
    base = series["current"]
    for c in cands:
        if c.key != "current":
            table[c.key]["vs_current"] = paired_t(series[c.key], base, h, step)
    eligible = [c for c in cands if c.selectable]
    best = max(eligible, key=lambda c: table[c.key]["design"].get("ic") or -1.0)
    chosen = "current"
    if best.key != "current":
        vs = table[best.key]["vs_current"]
        if (
            vs["diff"] is not None
            and vs["t"] is not None
            and vs["diff"] >= MIN_GAIN
            and (vs["t"] > MIN_T)
        ):
            chosen = best.key
    stress = [table[c.key]["design"].get("ic") for c in cands if c.kind == "stress"]
    cur_ic = table["current"]["design"].get("ic")
    return {
        "candidates": table,
        "best": best.key,
        "chosen": chosen,
        "why": _why(chosen, best, table),
        # how much the IC moves when a category weight changes by +-20%
        "stress_range": (
            [min(s for s in stress if s is not None), max(s for s in stress if s is not None)]
            if any(s is not None for s in stress)
            else None
        ),
        "current_ic": cur_ic,
    }


def _why(chosen: str, best: Candidate, table: dict[str, Any]) -> str:
    if chosen == "current":
        return "kept the current weights: no candidate beat them clearly"
    if best.key == "deep":
        vs = table[best.key]["vs_current"]
        return (
            f"{best.label} beat the current model by {vs['diff']:.3f} IC (t {vs['t']:.1f}) "
            "on the design years, and year by year on years it hadn't seen"
        )
    vs = table[best.key]["vs_current"]
    return f"{best.label} beat the current model by {vs['diff']:.3f} IC (t {vs['t']:.1f})"


__all__ = ["KEYS", "Candidate", "candidates", "comp_col", "judge"]
