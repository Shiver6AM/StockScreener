"""Turns the scorecard into a suggested model version (never applied automatically).

- Signals that passed ("keep") get weights by how well they worked; dropped ones get 0.
- Signals that work backwards ("flip") also get 0: weights can't be negative, so the report
  lists them for a person to look at (a reversed signal is often a sign of a bug or a
  short-term mean-reversion effect that deserves its own signal).
- Groups where nothing passed get weight 0. Groups and signals without enough history to
  judge (often news, which is only collected from now on) keep their current weights.
- A category where no signal passed is left unchanged (zeroing all of it would leave the
  model nothing to score with); if nothing passed anywhere, the model is returned as it is.
- Category weights, thresholds, rules, half-lives and freshness are unchanged.
"""

from typing import Any

from stockscreener.scoring.catalog import GROUPS, NO_HISTORY_CATEGORIES, signals_in_group
from stockscreener.scoring.config import CategoryConfig, GroupConfig, ModelConfig

UNTOUCHED = set(NO_HISTORY_CATEGORIES)  # too little history to judge (news, social)
MAX_GROUP_WEIGHT = 2.0
MAX_SIGNAL_WEIGHT = 3.0


def suggest(config: ModelConfig, card: dict[str, Any]) -> tuple[ModelConfig, list[str]]:
    signals: dict[str, Any] = card["signals"]
    changes: list[str] = []
    strength: dict[str, float] = {
        k: abs(v.get("ic") or 0.0) for k, v in signals.items() if v["verdict"] == "keep"
    }
    if not strength:
        return config, ["No signal passed the scorecard: the model is unchanged."]
    top = max(strength.values())
    cats: dict[str, CategoryConfig] = {}
    for cat, cc in config.categories.items():
        if cat in UNTOUCHED:
            cats[cat] = cc
            continue
        cat_signals = [e for g in GROUPS if g.category == cat for e in signals_in_group(g.key)]
        if not any(e.signal_type in strength for e in cat_signals):
            judged_any = any(e.signal_type in signals for e in cat_signals)
            if judged_any:
                changes.append(f"category {cat}: no signal passed, so its weights are unchanged")
            cats[cat] = cc
            continue
        group_strength: dict[str, float] = {}
        new_groups: dict[str, GroupConfig] = {}
        for g in (g for g in GROUPS if g.category == cat):
            current = config.group(cat, g.key)
            entries = signals_in_group(g.key)
            judged = [
                e
                for e in entries
                if signals.get(e.signal_type, {}).get("verdict") in ("keep", "flip", "drop")
            ]
            if not judged:
                new_groups[g.key] = current
                continue
            weights = dict(current.signals)
            for e in judged:
                verdict = signals[e.signal_type]["verdict"]
                old = current.signal_weight(e.signal_type)
                if verdict == "keep" and top > 0:
                    new = round(max(0.5, MAX_SIGNAL_WEIGHT * strength[e.signal_type] / top), 1)
                else:
                    new = 0.0
                weights[e.signal_type] = new
                if abs(new - old) >= 0.05:
                    changes.append(f"{e.signal_type}: {old:g} -> {new:g} ({verdict})")
            group_strength[g.key] = sum(strength.get(e.signal_type, 0.0) for e in judged)
            new_groups[g.key] = current.model_copy(update={"signals": weights})
        best = max(group_strength.values(), default=0.0)
        for key, s in group_strength.items():
            old = new_groups[key].weight
            new = round(MAX_GROUP_WEIGHT * s / best, 2) if best > 0 else 0.0
            if abs(new - old) >= 0.05:
                changes.append(f"group {key}: {old:g} -> {new:g}")
            new_groups[key] = new_groups[key].model_copy(update={"weight": new})
        cats[cat] = cc.model_copy(update={"groups": new_groups})
    note = "Suggested by a research run from the signal scorecard (design period)."
    desc = f"{config.description} {note}".strip()[:1000]
    suggested = ModelConfig.model_validate(
        {
            **config.model_dump(),
            "categories": {k: v.model_dump() for k, v in cats.items()},
            "description": desc,
            "ml": None,  # a suggestion is a weighted model, even when studying a tree model
        }
    )
    return suggested, changes


def flipped(card: dict[str, Any]) -> list[str]:
    return sorted(k for k, v in card["signals"].items() if v["verdict"] == "flip")
