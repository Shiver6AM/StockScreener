"""The two files a research run produces: `summary.json` (compact numbers, small enough to
paste into a chat with Claude for a second opinion) and `report.md` (plain-language
findings for a person)."""

import json
from datetime import date
from typing import Any

import polars as pl

from stockscreener.backtest.service import json_safe
from stockscreener.survivorship import coverage_lines

DISCLAIMER = "Personal research tool, not investment advice."
MAX_SUMMARY_BYTES = 30_000
SURVIVORSHIP_YEAR = 2016  # index membership history only from here (see R7)


def data_profile(df: pl.DataFrame) -> dict[str, Any]:
    """Rows and stocks per year and market, for the coverage and survivorship notes."""
    if df.is_empty():
        return {"rows": 0}
    per_year = (
        df.group_by(pl.col("date").dt.year().alias("y"), "market")
        .agg(pl.col("security_id").n_unique().alias("stocks"))
        .sort("y", "market")
    )
    years: dict[str, dict[str, int]] = {}
    for y, m, n in per_year.iter_rows():
        years.setdefault(str(y), {})[m] = n
    first, last = df.get_column("date").min(), df.get_column("date").max()
    return {
        "rows": df.height,
        "stocks": df.get_column("security_id").n_unique(),
        "first": first,
        "last": last,
        "stocks_by_year": years,
    }


def _r(v: Any, nd: int = 3) -> Any:
    return round(v, nd) if isinstance(v, float) else v


def compact_signal(s: dict[str, Any], with_years: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "v": s["verdict"],
        "g": s.get("group"),
        "cov": s.get("coverage"),
        "ic": s.get("ic"),
        "t": s.get("t"),
        "pos": s.get("pos"),
        "mkt": {m: [x.get("ic"), x.get("t")] for m, x in s.get("markets", {}).items()},
    }
    if s["verdict"] == "no data":
        return out
    out["decay"] = [_r(v) for v in s.get("decay", {}).values()]
    out["q"] = [_r(v, 4) for v in s.get("quintiles", [])]
    out["mono"] = s.get("monotonic")
    out["sn_ic"] = _r(s.get("sector_neutral_ic"))
    if s.get("raw_ic") is not None:
        out["raw_ic"] = _r(s.get("raw_ic"))
    out["turn"] = s.get("turnover")
    out["reg"] = {k: _r(v) for k, v in s.get("regimes", {}).items()}
    if "validation" in s:
        val = s["validation"]
        out["val"] = [val.get("ic"), val.get("t"), val.get("same_sign")]
    if with_years:
        out["yrs"] = s.get("years", {})
    return out


def compact_models(wf: dict[str, Any]) -> dict[str, Any]:
    if "error" in wf:
        return {"error": wf["error"]}
    models = {
        m: {
            "all": [r["all"].get("ic"), r["all"].get("t")],
            "design": [r["design"].get("ic"), r["design"].get("t")],
            "validation": [r["validation"].get("ic"), r["validation"].get("t")],
            "spread": r.get("top_minus_bottom"),
            "vs_current": [r["vs_current"]["diff"], r["vs_current"]["t"]]
            if "vs_current" in r
            else None,
        }
        for m, r in wf.get("models", {}).items()
    }
    keys = ("best_linear", "gbt_vs_linear", "interactions_add", "ml_clearly_better", "importance")
    out: dict[str, Any] = {"models": models, **{k: wf[k] for k in keys if k in wf}}
    out["folds"] = wf.get("folds", [])
    out["ridge"] = wf.get("ridge_last_fold")
    return out


def build_summary(
    *,
    spec: dict[str, Any],
    config_name: str,
    horizon: int,
    splits: dict[str, Any],
    profile: dict[str, Any],
    card: dict[str, Any],
    wf: dict[str, Any],
    inter: list[dict[str, Any]],
    changes: list[str],
    flips: list[str],
    trials: int,
    warnings: list[str],
) -> dict[str, Any]:
    signals = card["signals"]
    summary: dict[str, Any] = {
        "about": "StockScreener research run. ic = mean daily rank correlation with the "
        "next-horizon return; t = Newey-West t-stat (overlap-corrected); sn_ic = ranked "
        "within sector vs sector-relative return; raw_ic = the underlying value instead of the "
        "-1..+1 reading; q = quintile excess returns; val = [ic, t, same sign] on validation "
        "years. " + DISCLAIMER,
        "spec": spec,
        "model": config_name,
        "horizon_sessions": horizon,
        "splits": splits,
        "data": {k: v for k, v in profile.items() if k != "stocks_by_year"},
        "stocks_by_year": profile.get("stocks_by_year", {}),
        "trials": trials,
        "warnings": warnings,
        "current_model": {
            k: {
                "ic": v.get("ic"),
                "t": v.get("t"),
                "val": [v["validation"].get("ic"), v["validation"].get("t")]
                if "validation" in v
                else None,
                "decay": [_r(x) for x in v.get("decay", {}).values()],
            }
            for k, v in card["model"].items()
        },
        "counts": card["counts"],
        "tested": card["tested"],
        "expected_lucky": card["expected_lucky"],
        "signals": {
            k: compact_signal(v, v["verdict"] in ("keep", "flip")) for k, v in signals.items()
        },
        "walk_forward": compact_models(wf),
        "interactions": inter[:8],
        "suggested_changes": changes,
        "flipped": flips,
    }
    # plain JSON types only (dates as text): stored in Postgres and downloaded as is
    plain: dict[str, Any] = json.loads(dumps(json_safe(summary)))
    return shrink(plain)


def size(obj: Any) -> int:
    return len(json.dumps(obj, separators=(",", ":"), default=str).encode())


def shrink(summary: dict[str, Any]) -> dict[str, Any]:
    """Drop detail, least useful first, until the file fits."""
    steps = [
        ("yrs", "signals"),
        ("reg", "signals"),
        ("decay", "signals"),
        ("q", "signals"),
    ]
    for key, where in steps:
        if size(summary) <= MAX_SUMMARY_BYTES:
            break
        for s in summary[where].values():
            s.pop(key, None)
    if size(summary) > MAX_SUMMARY_BYTES:
        summary["signals"] = {
            k: v for k, v in summary["signals"].items() if v["v"] in ("keep", "flip")
        }
        summary["warnings"] = [*summary["warnings"], "Dropped signals left out to keep it small."]
    return summary


def dumps(summary: dict[str, Any]) -> str:
    return json.dumps(summary, separators=(",", ":"), default=str)


# --- report.md ---------------------------------------------------------------------------


def _fmt(v: Any, nd: int = 3) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def _verdict_lines(signals: dict[str, Any], verdict: str, limit: int) -> list[str]:
    rows = sorted(
        ((k, v) for k, v in signals.items() if v["verdict"] == verdict),
        key=lambda kv: -abs(kv[1].get("t") or 0),
    )[:limit]
    out = []
    for k, v in rows:
        val = v.get("validation") or {}
        check = {True: "held up", False: "reversed", None: "n/a"}[val.get("same_sign")]
        out.append(
            f"| {k} | {_fmt(v.get('ic'))} | {_fmt(v.get('t'), 1)} | {_fmt(v.get('coverage'), 2)} "
            f"| {check} |"
        )
    return out


MODEL_NAMES = {
    "current": "Current model",
    "equal": "Equal weights (kept signals)",
    "ic_weighted": "IC-weighted",
    "ridge": "Ridge regression",
    "gbt": "Gradient-boosted trees",
    "gbt_additive": "Trees without interactions",
}


def headline(card: dict[str, Any], wf: dict[str, Any], horizon: int) -> list[str]:
    out: list[str] = []
    comp = card["model"].get("composite", {})
    out.append(
        f"- **Current model**: average IC {_fmt(comp.get('ic'))} (t {_fmt(comp.get('t'), 1)}) "
        f"on the design period at {horizon} sessions"
        + (f"; validation {_fmt(comp['validation'].get('ic'))}." if comp.get("validation") else ".")
    )
    c = card["counts"]
    out.append(
        f"- **Signals**: {c['keep']} keep, {c['flip']} work backwards, {c['drop']} drop, "
        f"{c['no data']} without enough history. With {card['tested']} signals tested, about "
        f"{card['expected_lucky']} would pass |t| > 2 by luck alone."
    )
    models = wf.get("models", {})
    if models:
        best = max(models, key=lambda m: models[m]["all"].get("ic") or -1)
        b = models[best]
        vs = b.get("vs_current")
        out.append(
            f"- **Best out-of-sample**: {MODEL_NAMES.get(best, best)}, IC "
            f"{_fmt(b['all'].get('ic'))}"
            + (f" ({_fmt(vs['diff'])} above the current model, t {_fmt(vs['t'], 1)})" if vs else "")
            + "."
        )
    if "ml_clearly_better" in wf:
        g = wf["gbt_vs_linear"]
        verdict = "clearly better" if wf["ml_clearly_better"] else "not clearly better"
        out.append(
            f"- **Machine learning**: the trees are {verdict} than the best simple weighting "
            f"(difference {_fmt(g['diff'])}, t {_fmt(g['t'], 1)}; needs ≥ 0.010 and t > 2)."
        )
    elif "error" in wf:
        out.append(f"- **Model comparison** skipped: {wf['error']}.")
    return out


def build_report(
    *,
    title: str,
    created: date,
    horizon: int,
    splits: dict[str, Any],
    profile: dict[str, Any],
    card: dict[str, Any],
    wf: dict[str, Any],
    inter: list[dict[str, Any]],
    changes: list[str],
    flips: list[str],
    trials: int,
    warnings: list[str],
) -> str:
    lines = [f"# Research run: {title}", "", f"*{DISCLAIMER}* Created {created.isoformat()}.", ""]
    lines += ["## Headline findings", "", *headline(card, wf, horizon), ""]
    if warnings:
        lines += ["## Warnings", "", *[f"- {w}" for w in warnings], ""]
    lines += [
        "## How to read this",
        "",
        "- **IC** (information coefficient): on each sample day, stocks are ranked by a signal "
        "and by what they returned next; IC is how well the two rankings agree (0 = chance, "
        "0.02-0.05 is useful, above 0.1 is suspicious).",
        "- **t**: how sure we can be the IC isn't luck (above 2 is a hint, above 3 is solid). "
        "It allows for overlapping return windows.",
        f"- **Design** years ({splits['design']}) were used to judge signals; **validation** "
        f"({splits['validation']}) checks them once; the **holdout** ({splits['holdout']}) is "
        + ("included in this run." if splits.get("holdout_used") else "kept unseen."),
        f"- Trials so far (research runs + backtests): **{trials}**. The more variants tried, "
        "the more likely the best one is lucky.",
        "",
        "## Data",
        "",
        f"{profile.get('rows', 0):,} rows, {profile.get('stocks', 0)} stocks, "
        f"{_fmt(profile.get('first'))} to {_fmt(profile.get('last'))}.",
        "",
    ]
    if profile.get("membership"):
        lines += coverage_lines({"history": True, "years": profile["membership"]})
    header = "| Signal | IC | t | Coverage | Validation |"
    sep = "|---|---|---|---|---|"
    for verdict, label in (
        ("keep", "Signals that worked"),
        ("flip", "Signals that worked backwards"),
        ("drop", "Strongest of the dropped signals"),
    ):
        rows = _verdict_lines(card["signals"], verdict, 15 if verdict != "drop" else 8)
        if rows:
            lines += [f"## {label}", "", header, sep, *rows, ""]
    models = wf.get("models", {})
    if models:
        lines += [
            "## Model comparison (walk-forward, each year predicted from earlier years only)",
            "",
            "| Model | IC | t | Design IC | Validation IC | Top-bottom fifth |",
            "|---|---|---|---|---|---|",
        ]
        for m, r in models.items():
            lines.append(
                f"| {MODEL_NAMES.get(m, m)} | {_fmt(r['all'].get('ic'))} | "
                f"{_fmt(r['all'].get('t'), 1)} | {_fmt(r['design'].get('ic'))} | "
                f"{_fmt(r['validation'].get('ic'))} | {_fmt(r.get('top_minus_bottom'), 4)} |"
            )
        lines.append("")
        if wf.get("importance"):
            top = ", ".join(f"{k} ({v:.3f})" for k, v in list(wf["importance"].items())[:8])
            lines += [f"Most important inputs for the trees (last year): {top}.", ""]
    if inter:
        lines += ["## Interactions (does one signal work better depending on another?)", ""]
        for r in inter[:5]:
            lines.append(
                f"- {r['signal']}: IC {_fmt(r['ic_high'])} when {r['when']} is high, "
                f"{_fmt(r['ic_low'])} when low."
            )
        lines.append("")
    lines += ["## Suggested model changes", ""]
    if changes:
        lines += [f"- {c}" for c in changes[:40]]
        lines += [
            "",
            "Save these as a new model version from the Research page, then backtest it "
            "before relying on it. News weights are unchanged (too little history).",
        ]
    else:
        lines.append("No changes suggested.")
    if flips:
        lines += [
            "",
            "Signals that work backwards can't get negative weights; they were set to 0. "
            f"Worth a look: {', '.join(flips)}.",
        ]
    lines += [
        "",
        "## Second opinion",
        "",
        "Upload `summary.json` and this report to Claude and ask what to change next.",
        "",
    ]
    return "\n".join(lines)
