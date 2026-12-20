"""A small review file for automatic second opinions (ADR 0021).

The full export (`export.build_export`) is several hundred KB, mostly optimizer and research
summaries. `compact_review` keeps what a reviewer needs to judge whether Autopilot is moving
toward its goal, at a size that is cheap to read often (~50 KB):

- the progress checks, digest, settings and rules as they are;
- the champion's current weights, its version history (notes and weight moves only) and
  its paper record;
- the last `RECENT` challengers in full (minus the stored config), older ones in one line;
- the last `RUNS` optimizer runs with their checks, without the deep-search details;
- research runs and the log in short form;
- what the deep searches learned about the weights, all on design years (`weight_findings`
  across every run, `deep_learned` per recent run): which weights moved the result most when
  moved alone, which way, and whether pairs of them interact.

`publish` sends it to a private GitHub repository (`providers/github.py`), one commit per
change, so each review can compare with the previous file. Nothing secret is in it.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from stockscreener.autopilot.export import build_export
from stockscreener.providers.base import ProviderError
from stockscreener.providers.github import GitHubFiles

REVIEW_VERSION = 1
RECENT = 8  # challengers kept in full
RUNS = 4  # optimizer runs kept with their checks
LOG = 40  # latest log entries
LEARN_KNOBS = 8  # most influential weights kept per run (moved one at a time)
FINDINGS = 15  # weights kept in the summary across runs
SUMMARY_KEYS = (
    "checks",
    "acceptance",
    "design",
    "validation",
    "suggested_thresholds",
    "about",
    "judge",
)
PATH = "autopilot/latest.json"

ABOUT = (
    "Compact Autopilot review file, made by the app for an automatic second opinion. "
    "The full export is on the Autopilot page. Personal research tool, not investment advice."
)


def _short_candidate(c: Mapping[str, Any]) -> dict[str, Any]:
    return {
        k: c.get(k)
        for k in ("id", "source", "status", "score", "reason", "created_at", "decided_at")
    }


def _candidate(c: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in c.items() if k not in ("config", "started_from")}


def _run(r: Mapping[str, Any]) -> dict[str, Any]:
    spec = {k: v for k, v in (r.get("spec") or {}).items() if k not in ("champion", "memory")}
    summary = r.get("summary") or {}
    deep = summary.get("deep") if isinstance(summary, Mapping) else None
    out: dict[str, Any] = {
        k: r.get(k) for k in ("id", "name", "status", "error", "trials", "started_at", "minutes")
    }
    out["spec"] = spec
    out["weight_moves"] = r.get("weight_moves")
    out["strategy"] = r.get("strategy")
    if isinstance(summary, Mapping):
        kept: dict[str, Any] = {k: summary[k] for k in SUMMARY_KEYS if k in summary}
        if isinstance(deep, Mapping):
            kept["deep_walk_forward"] = deep.get("walk_forward")
            learned = _learned(deep)
            if learned:
                kept["deep_learned"] = learned
            if deep.get("recalled") is not None:
                kept["deep_recalled"] = deep["recalled"]
        out["summary"] = kept
    return out


def _direction(knob: Mapping[str, Any]) -> str | None:
    """Where the best value sat, moving this weight alone: above, below or at the model's.
    "same" also when the model's own value does as well as the best (a flat curve: the
    search reports the first of several equal values, which isn't a direction)."""
    best, base = knob.get("best"), knob.get("base")
    if not isinstance(best, int | float) or not isinstance(base, int | float):
        return None
    if abs(best - base) < 1e-9:
        return "same"
    values, ics = knob.get("values") or [], knob.get("ic") or []
    at_base = [
        ic
        for v, ic in zip(values, ics, strict=False)
        if isinstance(v, int | float) and abs(v - base) < 1e-9 and isinstance(ic, int | float)
    ]
    top = max((ic for ic in ics if isinstance(ic, int | float)), default=None)
    if at_base and top is not None and top - at_base[0] < 1e-9:
        return "same"
    return "higher" if best > base else "lower"


def _pair(p: Mapping[str, Any]) -> dict[str, Any] | None:
    """A pair of weights moved together: the best combination, how much the result spread,
    and whether the best value of one depends on the other (they interact)."""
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


def _learned(deep: Mapping[str, Any]) -> dict[str, Any] | None:
    """What one deep search learned on the design years, in short (ADR 0022)."""
    knobs = [k for k in deep.get("knobs") or [] if isinstance(k, Mapping)]
    if not knobs:
        return None
    one = [
        {
            "weight": k.get("label"),
            "kind": k.get("kind"),
            "model": k.get("base_label"),
            "best": k.get("best_label"),
            "direction": _direction(k),
            "spread": k.get("range"),
            "curve": [
                [lab, ic] for lab, ic in zip(k.get("labels") or [], k.get("ic") or [], strict=False)
            ],
        }
        for k in knobs[:LEARN_KNOBS]
    ]
    chosen = deep.get("chosen") if isinstance(deep.get("chosen"), Mapping) else {}
    return {
        "one_at_a_time": one,
        "pairs": [x for x in (_pair(p) for p in deep.get("pairs") or []) if x],
        "chosen_changes": [
            {k: c.get(k) for k in ("label", "from_label", "to_label")}
            for c in (chosen or {}).get("changes") or []
        ],
        "used": deep.get("supported"),
        "why_not": deep.get("why_not"),
    }


def weight_findings(runs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Across every optimizer run's deep search (design years): for each weight, in how many
    runs it was tried, how much moving it alone changed the result on average, and which way
    its best value pointed. The most influential first."""
    acc: dict[str, dict[str, Any]] = {}
    for r in runs:
        summary = r.get("summary")
        deep = summary.get("deep") if isinstance(summary, Mapping) else None
        if not isinstance(deep, Mapping):
            continue
        for k in deep.get("knobs") or []:
            if not isinstance(k, Mapping) or not isinstance(k.get("range"), int | float):
                continue
            a = acc.setdefault(
                str(k.get("label")),
                {
                    "weight": k.get("label"),
                    "kind": k.get("kind"),
                    "runs": 0,
                    "spreads": [],
                    "higher": 0,
                    "lower": 0,
                    "same": 0,
                },
            )
            a["runs"] += 1
            a["spreads"].append(float(k["range"]))
            d = _direction(k)
            if d:
                a[d] += 1
    out = []
    for a in acc.values():
        spreads = a.pop("spreads")
        out.append({**a, "mean_spread": round(sum(spreads) / len(spreads), 4)})
    out.sort(key=lambda x: -x["mean_spread"])
    return out[:FINDINGS]


def compact_review(export: Mapping[str, Any]) -> dict[str, Any]:
    """The review file from a full export (pure)."""
    about = export.get("about") or {}
    champ = export.get("champion") or {}
    versions = champ.get("versions") or []
    cands = export.get("candidates") or []
    runs = export.get("optimizer_runs") or []
    return {
        "about": {
            "review_version": REVIEW_VERSION,
            "exported_at": about.get("exported_at"),
            "what": ABOUT,
            "rules": about.get("rules"),
        },
        "settings": export.get("settings"),
        "data": export.get("data"),
        "trials_total": export.get("trials_total"),
        "progress": export.get("progress"),
        "digest": export.get("digest"),
        "champion": {
            "overview": champ.get("overview"),
            "weights": versions[-1].get("weights") if versions else None,
            "versions": [
                {k: v.get(k) for k in ("version", "saved_at", "note", "weight_moves_from_previous")}
                for v in versions
            ],
            "paper_record": champ.get("paper_record"),
        },
        "candidates_recent": [_candidate(c) for c in cands[-RECENT:]],
        "candidates_older": [_short_candidate(c) for c in cands[:-RECENT]],
        "running": export.get("running"),
        "optimizer_runs_recent": [_run(r) for r in runs[-RUNS:]],
        "weight_findings": weight_findings(runs),
        "research_runs": [
            {k: r.get(k) for k in ("id", "name", "status", "error", "created_at", "minutes")}
            for r in export.get("research_runs") or []
        ],
        "log": (export.get("log") or [])[-LOG:],
    }


def _same(a: Mapping[str, Any] | None, b: Mapping[str, Any]) -> bool:
    """Equal apart from when it was made (no commit when nothing changed)."""
    if a is None:
        return False

    def strip(d: Mapping[str, Any]) -> dict[str, Any]:
        out = dict(d)
        out["about"] = {k: v for k, v in (d.get("about") or {}).items() if k != "exported_at"}
        return out

    return strip(a) == strip(b)


async def publish(
    db: AsyncSession, user_id: int, files: GitHubFiles, now: datetime | None = None
) -> str:
    """Build the review file and commit it if anything changed. Returns what happened."""
    if not await files.is_private():
        raise ProviderError(f"{files.repo} is public; the review file only goes to a private repo")
    review = compact_review(await build_export(db, user_id, now))
    current = await files.read_json(PATH)
    if _same(current, review):
        return "unchanged"
    stamp = (review["about"].get("exported_at") or "")[:16]
    await files.write_json(PATH, review, f"Autopilot review {stamp}")
    return "published"
