"""A small review file for automatic second opinions (ADR 0021).

The full export (`export.build_export`) is several hundred KB, mostly optimizer and research
summaries. `compact_review` keeps what a reviewer needs to judge whether Autopilot is moving
toward its goal, at a size that is cheap to read often (~50 KB):

- the progress checks, digest, settings and rules as they are;
- the champion's current weights, its version history (notes and weight moves only) and
  its paper record;
- the last `RECENT` challengers in full (minus the stored config), older ones in one line;
- the last `RUNS` optimizer runs with their checks, without the deep-search details;
- research runs and the log in short form.

`publish` sends it to a private GitHub repository (`providers/github.py`), one commit per
change, so each review can compare with the previous file. Nothing secret is in it.
"""

from collections.abc import Mapping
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
            if deep.get("recalled") is not None:
                kept["deep_recalled"] = deep["recalled"]
        out["summary"] = kept
    return out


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
