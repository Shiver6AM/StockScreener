"""How a model weighs things, in plain words (pure)."""

from typing import Any

from stockscreener.scoring.catalog import CATEGORIES, GROUPS, catalog_by_type, signals_in_group
from stockscreener.scoring.config import ModelConfig

GROUP_LABEL = {g.key: g.label for g in GROUPS}


def weights(config: ModelConfig, top: int = 8) -> dict[str, Any]:
    """Each category's share of the score, then the groups and signals with the biggest
    share overall (category share x group share inside the category x signal share). For a
    machine-learning model: each signal's share of its score breakdown (A3)."""
    if config.ml is not None:
        return _ml_weights(config, top)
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
        "kind": "weights",
    }


def _ml_weights(config: ModelConfig, top: int) -> dict[str, Any]:
    m = config.ml
    if m is None:
        raise ValueError("not a machine-learning model")
    catalog = catalog_by_type()
    imp = m.importance or {f: 1 / len(m.features) for f in m.features}
    cat_s: dict[str, float] = {}
    grp_s: dict[str, float] = {}
    signals: list[dict[str, Any]] = []
    for f, share in imp.items():
        e = catalog.get(f)
        cat, group = (e.category, e.group) if e else ("technical", "")
        cat_s[cat] = cat_s.get(cat, 0.0) + share
        grp_s[group] = grp_s.get(group, 0.0) + share
        signals.append(
            {"signal": f, "label": e.label if e else f, "group": group, "share": round(share, 4)}
        )
    signals.sort(key=lambda x: -x["share"])
    group_cat = {g.key: g.category for g in GROUPS}
    groups: list[dict[str, Any]] = [
        {"group": g, "label": GROUP_LABEL.get(g, g), "category": group_cat[g], "share": round(v, 4)}
        for g, v in grp_s.items()
        if g in group_cat
    ]
    groups.sort(key=lambda x: -x["share"])
    return {
        "categories": [
            {"category": c, "label": CATEGORIES[c], "share": round(cat_s.get(c, 0.0), 4)}
            for c in CATEGORIES
        ],
        "groups": groups[:top],
        "signals": signals[:top],
        "switched_on": len(m.features),
        "thresholds": config.thresholds.model_dump(),
        "kind": "ml",
        "trained": m.trained,
    }


def sentences(config: ModelConfig, top: int = 4) -> list[str]:
    w = weights(config, top)
    cats = sorted((c for c in w["categories"] if c["share"] > 0), key=lambda c: -c["share"])
    out = []
    if w["kind"] == "ml":
        t = w["trained"]
        out.append(
            f"A machine-learning model: {t.get('trees', '?')} decision trees that learned from "
            f"{t.get('design_years', 'past years')} which stocks went on to beat the others. "
            "Its score is how likely it thinks a stock is to beat the rest."
        )
    if cats:
        out.append(
            ("What it leans on: " if w["kind"] == "ml" else "Score made of ")
            + ", ".join(f"{c['label'].lower()} {c['share']:.0%}" for c in cats)
            + "."
        )
    if w["groups"]:
        out.append(
            "Biggest drivers: "
            + ", ".join(f"{g['label'].lower()} ({g['share']:.0%})" for g in w["groups"])
            + "."
        )
    out.append(
        f"Reads {w['switched_on']} signals."
        if w["kind"] == "ml"
        else f"{w['switched_on']} signals switched on."
    )
    t = w["thresholds"]
    out.append(f"Buy at a score of {t['buy']:g}+, sell at {t['sell']:g} or below.")
    return out
