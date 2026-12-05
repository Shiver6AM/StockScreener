"""How a model weighs things, in plain words (pure)."""

from typing import Any

from stockscreener.scoring.catalog import CATEGORIES, GROUPS, signals_in_group
from stockscreener.scoring.config import ModelConfig

GROUP_LABEL = {g.key: g.label for g in GROUPS}


def weights(config: ModelConfig, top: int = 8) -> dict[str, Any]:
    """Each category's share of the score, then the groups and signals with the biggest
    share overall (category share x group share inside the category x signal share)."""
    cat_w = {c: config.category_weight(c) for c in CATEGORIES}
    total = sum(cat_w.values())
    cats: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    signals: list[dict[str, Any]] = []
    for cat, w in cat_w.items():
        share = w / total if total else 0.0
        cats.append({"category": cat, "label": CATEGORIES[cat], "share": round(share, 4)})
        gs = [g for g in GROUPS if g.category == cat]
        gw = {g.key: config.group(cat, g.key).weight for g in gs}
        gtot = sum(gw.values())
        for g in gs:
            if not gtot or not gw[g.key] or not share:
                continue
            gshare = share * gw[g.key] / gtot
            groups.append(
                {"group": g.key, "label": g.label, "category": cat, "share": round(gshare, 4)}
            )
            gc = config.group(cat, g.key)
            sigs = signals_in_group(g.key)
            sw = {s.signal_type: gc.signal_weight(s.signal_type) for s in sigs}
            stot = sum(sw.values())
            for s in sigs:
                if stot and sw[s.signal_type]:
                    signals.append(
                        {
                            "signal": s.signal_type,
                            "label": s.label,
                            "group": g.key,
                            "share": round(gshare * sw[s.signal_type] / stot, 4),
                        }
                    )
    groups.sort(key=lambda x: -x["share"])
    signals.sort(key=lambda x: -x["share"])
    return {
        "categories": cats,
        "groups": groups[:top],
        "signals": signals[:top],
        "switched_on": len(signals),
        "thresholds": config.thresholds.model_dump(),
    }


def sentences(config: ModelConfig, top: int = 4) -> list[str]:
    w = weights(config, top)
    cats = sorted((c for c in w["categories"] if c["share"] > 0), key=lambda c: -c["share"])
    out = []
    if cats:
        out.append(
            "Score made of "
            + ", ".join(f"{c['label'].lower()} {c['share']:.0%}" for c in cats)
            + "."
        )
    if w["groups"]:
        out.append(
            "Biggest drivers: "
            + ", ".join(f"{g['label'].lower()} ({g['share']:.0%})" for g in w["groups"])
            + "."
        )
    out.append(f"{w['switched_on']} signals switched on.")
    t = w["thresholds"]
    out.append(f"Buy at a score of {t['buy']:g}+, sell at {t['sell']:g} or below.")
    return out
