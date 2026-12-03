"""report.md and summary.json for an optimizer run (same idea as the research kit)."""

import json
from datetime import date
from typing import Any

from stockscreener.backtest.service import json_safe
from stockscreener.optimize.config import Rules
from stockscreener.research.report import DISCLAIMER, MAX_SUMMARY_BYTES, size


def _rules_dict(r: Rules) -> dict[str, Any]:
    return {
        "positions": r.positions,
        "rebalance_every": r.rebalance,
        "stop_loss_pct": r.stop,
        "max_hold_sessions": r.max_hold,
        "buy_at_or_above": r.entry,
        "sell_below": r.exit,
    }


def build_summary(
    res: dict[str, Any], spec: dict[str, Any], model: str, trials_total: int
) -> dict[str, Any]:
    w, rs, ck = res["weights"], res["rules"], res["checks"]
    win = res["windows"]
    cands = {
        k: {
            "label": v["label"],
            "kind": v["kind"],
            "design": [v["design"].get("ic"), v["design"].get("t")],
            "validation": [v["validation"].get("ic"), v["validation"].get("t")],
            "vs_current": [v["vs_current"]["diff"], v["vs_current"]["t"]]
            if "vs_current" in v
            else None,
        }
        for k, v in w["candidates"].items()
    }
    out: dict[str, Any] = {
        "about": "StockScreener optimizer run. Weights judged by composite IC on design years; "
        "trading rules by Sharpe after costs on design years, chosen from a plateau; checks "
        "on validation years. sharpe/cagr in yearly terms (cagr in %). " + DISCLAIMER,
        "spec": spec,
        "model": model,
        "design": [win.design[0], win.design[1]],
        "validation": [win.validation[0], win.validation[1]] if win.validation else None,
        "trials_this_run": res["trials"],
        "trials_total": trials_total,
        "weights": {
            "chosen": w["chosen"],
            "best": w["best"],
            "why": w["why"],
            "stress_ic_range": w.get("stress_range"),
            "candidates": cands,
        },
        "rules": {
            "chosen": _rules_dict(rs["chosen"]),
            "best_before_cutoffs": _rules_dict(rs["best_rules"]),
            "axes": rs["axes"],
            "entries": rs["entries"],
            "exits": rs["exits"],
            "grid_size": rs["grid_size"],
            "top": rs["table"][:15],
            "heatmaps": rs["heatmaps"],
        },
        "checks": ck,
        "acceptance": res["acceptance"],
        "suggested_thresholds": res["suggested"].thresholds.model_dump(),
        "strategy": res["strategy"].model_dump(),
    }
    plain: dict[str, Any] = json.loads(json.dumps(json_safe(out), default=str))
    if size(plain) > MAX_SUMMARY_BYTES:
        plain["rules"]["top"] = plain["rules"]["top"][:5]
        plain["checks"].pop("leave_year_out", None)
    return plain


def _f(v: Any, nd: int = 2) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def _pct(v: Any) -> str:
    return "n/a" if v is None else f"{v:.1f}%"


def _row(label: str, b: dict[str, Any] | None) -> str:
    b = b or {}
    return (
        f"| {label} | {_f(b.get('sharpe'))} | {_pct(b.get('cagr'))} | "
        f"{_pct(b.get('max_drawdown'))} | {_f(b.get('trades'))} | {_f(b.get('bench_sharpe'))} | "
        f"{_pct(b.get('excess_cagr'))} | {_pct(b.get('excess_cagr_ew'))} |"
    )


def build_report(res: dict[str, Any], model: str, created: date, trials_total: int) -> str:
    w, rs, ck = res["weights"], res["rules"], res["checks"]
    win = res["windows"]
    r: Rules = rs["chosen"]
    passed = [a for a in res["acceptance"] if a["passed"]]
    known = [a for a in res["acceptance"] if a["passed"] is not None]
    stop = "no stop-loss" if r.stop is None else f"a {r.stop:g}% stop-loss"
    lines = [
        f"# Optimizer run: {model}",
        "",
        f"*{DISCLAIMER}* Created {created.isoformat()}.",
        "",
        "## Headline findings",
        "",
        f"- **Weights**: {w['why']}.",
        f"- **Trading rules chosen** (from a plateau of good settings): {r.positions} positions, "
        f"look for buys every {r.rebalance} session(s), {stop}, sell after at most "
        f"{r.max_hold} sessions; buy at a score of {r.entry:g} or more, sell below {r.exit:g}.",
        f"- **Acceptance checks**: {len(passed)} of {len(known)} passed "
        "(see the table; all must pass before this replaces the current model).",
        f"- **Overfitting**: probability of overfitting {_f((ck.get('pbo') or {}).get('pbo'))} "
        f"(want < 0.2); deflated Sharpe probability {_f(ck.get('deflated_sharpe'))} "
        "(want ≥ 0.95).",
    ]
    if ck.get("random"):
        lines.append(
            f"- **Random picks**: on the validation years the chosen rules with the model's picks "
            f"beat {_f((ck['random'].get('beats') or 0) * 100, 0)}% of "
            f"{ck['random']['runs']} portfolios that used the same rules with random picks "
            "(want ≥ 95%)."
        )
    lines += [
        "",
        "## How to read this",
        "",
        f"- Choices were made on the **design** years ({win.design[0]} to {win.design[1]}) only."
        + (
            f" The **validation** years ({win.validation[0]} to {win.validation[1]}) are the "
            "honest test."
            if win.validation
            else ""
        )
        + " The final holdout years were not used.",
        "- **Sharpe**: return per unit of risk, yearly (index funds usually run 0.4 to 0.8 over "
        "long periods). **Excess**: yearly growth above the index, and above holding every "
        "stock in the list equally.",
        f"- This run tried **{res['trials']}** variants; **{trials_total}** tries so far in "
        "total (backtests, research and optimizer runs). The more tries, the more the best "
        "one flatters itself: that's what the deflated Sharpe and PBO correct for.",
        "",
        "## Results",
        "",
        "| | Sharpe | Growth/yr | Worst drop | Trades | Index Sharpe | vs index | vs equal wt |",
        "|---|---|---|---|---|---|---|---|",
        _row("Chosen, design years", ck.get("design")),
        _row("Current model, design years", ck.get("current_design")),
    ]
    if ck.get("validation"):
        lines += [
            _row("**Chosen, validation years**", ck.get("validation")),
            _row("Chosen, validation, costs x2", ck.get("validation_costs2")),
            _row("Current model, validation years", ck.get("current_validation")),
        ]
    lines += ["", "## Acceptance checks", "", "| Check | Result | Value |", "|---|---|---|"]
    for a in res["acceptance"]:
        mark = {True: "✅ pass", False: "❌ fail", None: "n/a"}[a["passed"]]
        lines.append(f"| {a['check']} | {mark} | {_f(a['value'], 3)} |")
    lines += [
        "",
        "Not checked here: the TSX confirmation (run it again with the TSX 60) and the final "
        "holdout (look once, at the very end).",
        "",
        "## Weightings tried (IC on the design years)",
        "",
        "| Candidate | Design IC | t | Validation IC | vs current |",
        "|---|---|---|---|---|",
    ]
    cands = sorted(w["candidates"].values(), key=lambda v: -(v["design"].get("ic") or -1))
    for v in cands[:20]:
        vs = v.get("vs_current") or {}
        lines.append(
            f"| {v['label']} | {_f(v['design'].get('ic'), 3)} | {_f(v['design'].get('t'), 1)} | "
            f"{_f(v['validation'].get('ic'), 3)} | {_f(vs.get('diff'), 3)} |"
        )
    if w.get("stress_range"):
        a, b = w["stress_range"]
        lines += [
            "",
            f"Changing a category weight by ±20% moves the IC between {a:.3f} and "
            f"{b:.3f} (current {_f(w.get('current_ic'), 3)}): small = robust.",
            "",
        ]
    lines += [
        "",
        "## Best rule settings (design years)",
        "",
        "| Positions | Rebalance | Stop | Max hold | Buy ≥ | Sell < | Sharpe | Plateau |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for t in rs["table"][:10]:
        lines.append(
            f"| {t['positions']} | {t['rebalance']} | {_f(t['stop'], 0) if t['stop'] else 'none'}"
            f" | {t['max_hold']} | {t['entry']:g} | {t['exit']:g} | {_f(t['sharpe'])} | "
            f"{_f(t['plateau'])} |"
        )
    lyo = ck.get("leave_year_out") or {}
    if len(lyo) > 1:
        vals = [v for v in lyo.values() if v is not None]
        if vals:
            lines += [
                "",
                f"Leaving out one year at a time, the design Sharpe ranges from "
                f"{min(vals):.2f} to {max(vals):.2f}.",
            ]
    bs = (ck.get("bootstrap") or {}).get("sharpe")
    if bs:
        lines.append("")
        lines.append(f"Bootstrap range (5% to 95%) for the design Sharpe: {bs[0]} to {bs[1]}.")
    lines += [
        "",
        "## Next steps",
        "",
        "1. Save the suggestion as a new model version (Optimizer page). It keeps the chosen "
        "weights and sets the Buy/Sell cutoffs; the trading rules are shown to copy into the "
        "Backtest Lab.",
        "2. Backtest the new version with those rules on the validation years and compare it "
        "with the current one.",
        "3. Upload `summary.json` and this report to Claude for a second opinion.",
        "",
    ]
    return "\n".join(lines)
