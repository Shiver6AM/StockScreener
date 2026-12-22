"""report.md and summary.json for an optimizer run (same idea as the research kit)."""

import json
from collections.abc import Mapping
from datetime import date
from typing import Any

from stockscreener.backtest.service import json_safe
from stockscreener.optimize.config import OVERLAY_MARGIN, Rules
from stockscreener.research.report import DISCLAIMER, MAX_SUMMARY_BYTES, size
from stockscreener.survivorship import coverage_lines


def _rules_dict(r: Rules) -> dict[str, Any]:
    return {
        "positions": r.positions,
        "rebalance_every": r.rebalance,
        "stop_loss_pct": r.stop,
        "max_hold_sessions": r.max_hold,
        "buy_at_or_above": r.entry,
        "sell_below": r.exit,
        "risk_rules": r.overlays(),
    }


def pair_brief(p: Mapping[str, Any]) -> dict[str, Any] | None:
    """A pair of knobs moved together, in short (a few numbers instead of the whole grid):
    the best combination, how much the result spread, the best value of one for each value
    of the other, and whether they interact (that best value changes)."""
    xs, ys, z = p.get("x_values") or [], p.get("y_values") or [], p.get("ic") or []
    cells = [
        (v, i, j)
        for j, row in enumerate(z)
        for i, v in enumerate(row or [])
        if isinstance(v, int | float) and i < len(xs) and j < len(ys)
    ]
    if not cells:
        return None
    top = max(cells)
    best_x_by_y = []
    for j, row in enumerate(z):
        ok = [(v, i) for i, v in enumerate(row or []) if isinstance(v, int | float) and i < len(xs)]
        if ok and j < len(ys):
            best_x_by_y.append([ys[j], xs[max(ok)[1]]])
    return {
        "x": p.get("x"),
        "y": p.get("y"),
        "best": {"x": xs[top[1]], "y": ys[top[2]], "ic": top[0]},
        "spread": round(top[0] - min(c[0] for c in cells), 4),
        "best_x_by_y": best_x_by_y,
        "interact": len({bx for _, bx in best_x_by_y}) > 1,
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
        "membership": res.get("membership"),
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
            "risk_rules": rs.get("risk_rules"),
            "top": rs["table"][:15],
            "heatmaps": rs["heatmaps"],
        },
        "checks": ck,
        "acceptance": res["acceptance"],
        "suggested_thresholds": res["suggested"].thresholds.model_dump(),
        "strategy": res["strategy"].model_dump(),
    }
    memory = None
    if res.get("deep"):
        out["deep"] = {**res["deep"], "knobs": res["deep"].get("knobs", [])[:DEEP_KNOBS]}
        # pairs in short: a few numbers each, so they survive when the full grids below are
        # cut for size (the review file reads them)
        out["deep"]["pair_briefs"] = [
            b for b in (pair_brief(p) for p in res["deep"].get("pairs") or []) if b
        ]
        # the search memory (ADR 0022) is kept whole, outside the size budget below
        memory = out["deep"].pop("memory", None)
    if res.get("ml"):
        out["ml"] = res["ml"]
    if res.get("judge"):
        out["judge"] = res["judge"]
    plain: dict[str, Any] = json.loads(json.dumps(json_safe(out), default=str))
    if size(plain) > MAX_SUMMARY_BYTES:
        plain["rules"]["top"] = plain["rules"]["top"][:5]
        plain["checks"].pop("leave_year_out", None)
    deep = plain.get("deep") or {}
    while size(plain) > MAX_SUMMARY_BYTES and (
        deep.get("pairs") or len(deep.get("knobs", [])) > 10
    ):
        if len(deep.get("knobs", [])) > 20:
            deep["knobs"] = deep["knobs"][:20]
        elif deep.get("pairs"):
            deep["pairs"] = deep["pairs"][:-1]
        else:
            deep["knobs"] = deep["knobs"][:10]
    if memory is not None:
        deep["memory"] = json.loads(json.dumps(json_safe(memory), default=str))
    return plain


DEEP_KNOBS = 40  # knobs kept in summary.json (most influential first)


def changes_order(changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Indicator settings first, then the biggest weight changes."""
    return sorted(changes, key=lambda c: (c.get("kind") != "indicator", -abs(c["to"] - c["from"])))


def deep_lines(deep: dict[str, Any] | None) -> list[str]:
    """The deep search's section of report.md (R10a)."""
    if not deep:
        return []
    lines = ["", "## Deep search over weights", ""]
    if "error" in deep:
        return [*lines, f"Not run: {deep['error']}", ""]
    cur, ch, peak = deep["current"], deep["chosen"], deep["peak"]
    ck = deep.get("check") or {}
    lines += [
        f"Tried **{deep['evaluated']}** weightings over **{deep['knob_count']}** knobs "
        "(technical share, group and signal weights, event half-lives), judged by IC on the "
        "design years. They count toward this run's tries.",
        "",
        f"- Current model: design IC {_f(cur['design_ic'], 4)}, validation IC "
        f"{_f(cur['validation_ic'], 4)}.",
        f"- Best plateau found: design IC {_f(peak['design_ic'], 4)} (its neighbours average "
        f"{_f(peak['plateau_ic'], 4)}), validation IC {_f(peak['validation_ic'], 4)}.",
        f"- **Chosen** (that point, shrunk halfway toward equal weights): design IC "
        f"{_f(ch['design_ic'], 4)}, validation IC {_f(ch['validation_ic'], 4)}. It competes "
        'with the other weightings below as "Deep search".',
    ]
    rc = deep.get("recalled") or {}
    if rc.get("points"):
        lines.append(
            f"- **Search memory**: {rc['points']} weightings remembered from "
            f"{len(rc.get('runs') or [])} earlier runs (best design IC "
            f"{_f(rc.get('best_recalled_ic'), 4)}, against {_f(rc.get('best_random_ic'), 4)} "
            f"for this run's best random point); {rc.get('starts', 0)} extra guided searches "
            "started from them"
            + ("; the best plateau is a remembered one." if rc.get("peak_recalled") else ".")
        )
    wf = deep.get("walk_forward")
    if wf:
        lines.append(
            f"- **Walk-forward**: picking the best weighting from earlier years only beat the "
            f"current model in {wf['better_years']} of {len(wf['years'])} later design years "
            f"(average IC difference {_f(wf['mean_diff'], 4)}, t {_f(wf['t'], 1)}). This is "
            "the honest estimate of what the search adds."
        )
    else:
        lines.append("- Walk-forward: too few design years to test the search year by year.")
    lines.append(
        f"- Fast re-scoring matched the scoring engine on {ck.get('rows', 0)} stock-days "
        f"({_f((ck.get('share_off') or 0) * 100, 2)}% differed by more than 0.1 point)."
    )
    lines += [
        "",
        "### The knobs that mattered most (one at a time, the rest as the current model)",
        "",
        "| Knob | Current | Best value | IC range |",
        "|---|---|---|---|",
    ]
    for k in deep["knobs"][:15]:
        lines.append(
            f"| {k['label']} | {k.get('base_label', k['base'])} | "
            f"{k.get('best_label', _f(k['best']))} | {_f(k['range'], 4)} |"
        )
    if ch["changes"]:
        lines += [
            "",
            "### Changes in the chosen weighting",
            "",
            "| Knob | From | To |",
            "|---|---|---|",
        ]
        big = changes_order(ch["changes"])
        for c in big[:25]:
            lines.append(f"| {c['label']} | {c['from_label']} | {c['to_label']} |")
        if len(big) > 25:
            lines.append(f"| … and {len(big) - 25} more | | |")
    return [*lines, ""]


def ml_lines(ml: dict[str, Any] | None) -> list[str]:
    """The machine-learning model's section of report.md (A3)."""
    if not ml:
        return []
    t = ml.get("trained") or {}
    lines = [
        "## Machine-learning model (A3)",
        "",
        f"**{t.get('trees')}** gradient-boosted trees (up to {t.get('max_leaf_nodes')} leaves "
        f"each) learned from **{t.get('rows')}** stock-days of the design years "
        f"({t.get('design_years')}), reading {t.get('features')} signals. Target: "
        f"{t.get('target')}. Its design-year IC is in-sample (it learned from those years); "
        "the validation years are its real test.",
        "",
        "What it leans on most (share of its score breakdown on the training rows):",
        "",
        "| Signal | Share |",
        "|---|---|",
    ]
    for sig, share in (ml.get("importance") or {}).items():
        lines.append(f"| {sig} | {_pct(share * 100) if isinstance(share, float) else share} |")
    return [*lines, ""]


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


def judge_lines(wf: dict[str, Any] | None) -> list[str]:
    """The walk-forward judge (ADR 0023): the search re-tuned each year, traded the next."""
    if not wf or not wf.get("years"):
        return []
    yrs = wf["years"]
    lines = [
        "## Year by year (walk-forward judge)",
        "",
        "Each year below, the deep search's weights were picked again using only what was "
        "known before that year began, then traded for the year with plain rules "
        f"({wf.get('rules')}; buy in the earlier years' top 10% of scores, sell below the top "
        "30%), with costs. It tests the method over many years, not one model on four.",
        "",
        f"Beat the index in **{wf.get('beat_years')} of {len(yrs)}** years; on average "
        f"**{_f(wf.get('mean_excess'))}** points a year (t {_f(wf.get('t'))}).",
        "",
        "| Year | Return | Index | vs index | Trades |",
        "|---|---|---|---|---|",
    ]
    for y in yrs:
        lines.append(
            f"| {y['year']} | {_f(y.get('return'))} | {_f(y.get('index'))} | "
            f"{_f(y.get('excess'))} | {y.get('trades') if y.get('trades') is not None else '?'} |"
        )
    return [*lines, ""]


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
        "(want ≥ 0.95)"
        + (
            f", counting {ck.get('trials')} trading-rule trials here and "
            f"{ck['prior_trials']} in earlier runs on the same data."
            if ck.get("prior_trials")
            else "."
        ),
    ]
    if ck.get("random"):
        lines.append(
            f"- **Random picks**: on the validation years the chosen rules with the model's picks "
            f"beat {_f((ck['random'].get('beats') or 0) * 100, 0)}% of "
            f"{ck['random']['runs']} portfolios that used the same rules with random picks "
            "(want ≥ 95%)."
        )
    mem = res.get("membership") or {}
    if mem.get("warning"):
        lines.append(f"- **Survivorship**: {mem['warning']}")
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
        "Not checked here: the TSX confirmation (run it again with a TSX list) and the final "
        "holdout (look once, at the very end).",
        "",
        *judge_lines(res.get("judge")),
        *deep_lines(res.get("deep")),
        *ml_lines(res.get("ml")),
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
    if rs.get("risk_rules"):
        kept = rs["chosen"].overlays()
        lines += [
            "",
            "## Risk rules (design years)",
            "",
            "Tried on top of the chosen rules; one is kept only if it adds at least "
            f"{OVERLAY_MARGIN:g} to the design Sharpe. Kept: "
            + (", ".join(kept) if kept else "none")
            + ".",
            "",
            "| Risk rules | Sharpe |",
            "|---|---|",
        ]
        for row in rs["risk_rules"]:
            lines.append(f"| {', '.join(row['rules'])} | {_f(row['sharpe'])} |")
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
    lines += coverage_lines(res.get("membership"))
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
