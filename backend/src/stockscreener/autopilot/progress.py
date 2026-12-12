"""Is Autopilot working toward the goal? (pure)

Every challenger and run leaves a record. These checks read them the way a reviewer would
and say, in plain words, whether things are moving the right way: experiments keep
running, results get closer to (and past) the index, challengers get through, the weights
settle instead of swinging, backtest results hold on years the search never saw, the
checks themselves look sane, and the champion keeps up with the index on paper.

Each finding is "ok", "watch" or "problem". Problems are sent to Discord once a week.
"""

import itertools
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

OK, WATCH, PROBLEM = "ok", "watch", "problem"
RANK = {OK: 0, WATCH: 1, PROBLEM: 2}

RECENT = 20  # judged challengers looked at for patterns
STALL_RUNS = 30  # this many judged challengers with none passing: a problem
QUIET_HOURS = 30  # no finished experiment for this long (while on): a problem
TREND_DAYS = 14
WEIGHT_SWING_WATCH, WEIGHT_SWING_PROBLEM = 0.15, 0.30  # share of the score that moved
GAP_WATCH, GAP_PROBLEM = 4.0, 8.0  # design minus validation excess return (%/yr points)
RANDOM_SANE = -1.0  # random portfolios' median Sharpe below this: the check looks broken
PAPER_MIN_SESSIONS = 63
PAPER_BEHIND_PROBLEM = 5.0  # points behind the index on paper
GROUPS_IN_PLAY = 0.5  # share of signal groups with at least 1% of the score


@dataclass(frozen=True)
class Record:
    """One challenger, as far as it got."""

    id: int
    created_at: datetime
    source: str
    status: str  # optimizing | researching | validated | paper | promoted | rejected | retired
    reason: str = ""
    failed_run: bool = False  # its research or optimizer run failed
    judged: bool = False  # went through the backtest checks
    passed: bool = False  # passed them
    tier: str | None = None  # index | champion
    score: float | None = None  # validation excess return vs the index (%/yr)
    design_excess: float | None = None
    random_median: float | None = None  # random portfolios' median Sharpe
    failed_checks: Sequence[str] = ()
    shares: Mapping[str, float] = field(default_factory=dict)  # group -> share of score
    finished_at: datetime | None = None


@dataclass(frozen=True)
class Champion:
    sessions: int = 0
    return_pct: float | None = None
    index_return_pct: float | None = None
    validation_excess: float | None = None  # from the latest run that compared with it


def _f(key: str, status: str, title: str, detail: str) -> dict[str, str]:
    return {"key": key, "status": status, "title": title, "detail": detail}


def _pts(v: float) -> str:
    return f"{abs(v):.1f} points {'ahead of' if v >= 0 else 'behind'}"


def running(recs: Sequence[Record], now: datetime, enabled_at: datetime | None) -> dict[str, str]:
    done = [r for r in recs if r.finished_at is not None]
    week = [r for r in done if r.finished_at and now - r.finished_at <= timedelta(days=7)]
    last10 = [r for r in recs if r.judged or r.failed_run][-10:]
    failed = sum(1 for r in last10 if r.failed_run)
    if last10 and failed * 2 >= len(last10):
        return _f(
            "running",
            PROBLEM,
            "Experiments keep failing",
            f"{failed} of the last {len(last10)} runs failed. Look at the decision log for the "
            "error.",
        )
    last = max((r.finished_at for r in done if r.finished_at), default=None)
    started = enabled_at or (recs[0].created_at if recs else None)
    quiet = timedelta(hours=QUIET_HOURS)
    if started and now - started > quiet and (last is None or now - last > quiet):
        return _f(
            "running",
            PROBLEM,
            "No experiment has finished lately",
            f"Nothing finished in the last {QUIET_HOURS} hours. Check that the worker is "
            "running (Settings → system status).",
        )
    return _f(
        "running",
        OK,
        "Experiments are running",
        f"{len(week)} finished in the last 7 days"
        + (f", {failed} failed of the last {len(last10)}." if failed else "."),
    )


def closing_in(recs: Sequence[Record], champ: Champion, now: datetime) -> dict[str, str]:
    scored = [r for r in recs if r.score is not None]
    if not scored:
        return _f("goal", WATCH, "Progress toward the index", "No experiment has finished yet.")
    best = max(scored, key=lambda r: r.score or -1e9)
    cut = now - timedelta(days=TREND_DAYS)
    before = [r.score for r in scored if r.created_at < cut and r.score is not None]
    recent = [r.score for r in scored if r.created_at >= cut and r.score is not None]
    best_score = best.score if best.score is not None else 0.0
    lines = [f"Best challenger so far (#{best.id}): {_pts(best_score)} the index a year."]
    if champ.validation_excess is not None:
        lines.append(f"The champion: {_pts(champ.validation_excess)} the index on the same years.")
    if any(r.passed and r.tier == "index" for r in scored):
        return _f("goal", OK, "A model beats the index in backtests", " ".join(lines))
    if before and recent:
        if max(recent) > max(before) + 0.25:
            lines.append(f"Better in the last {TREND_DAYS} days than before.")
            return _f("goal", OK, "Getting closer to the index", " ".join(lines))
        lines.append(f"No better in the last {TREND_DAYS} days than before.")
        status = PROBLEM if len(scored) >= STALL_RUNS else WATCH
        return _f("goal", status, "Not getting closer to the index", " ".join(lines))
    return _f("goal", WATCH, "Progress toward the index", " ".join(lines))


def getting_through(recs: Sequence[Record]) -> dict[str, str]:
    judged = [r for r in recs if r.judged]
    if not judged:
        return _f("passing", WATCH, "Challengers passing the checks", "None judged yet.")
    window = judged[-STALL_RUNS:]
    n_pass = sum(1 for r in window if r.passed)
    fails: Counter[str] = Counter()
    for r in judged[-RECENT:]:
        fails.update(r.failed_checks)
    top = ", ".join(f"{c} ({n})" for c, n in fails.most_common(3))
    detail = f"{n_pass} of the last {len(window)} passed."
    if top:
        detail += f" Most common reasons: {top}."
    if n_pass:
        return _f("passing", OK, "Challengers are getting through", detail)
    if len(window) >= STALL_RUNS:
        return _f(
            "passing",
            PROBLEM,
            "Nothing gets through the checks",
            detail + " The signals may have no edge left to find, or a check may be too strict.",
        )
    return _f("passing", WATCH, "No challenger has passed yet", detail)


def swing(a: Mapping[str, float], b: Mapping[str, float]) -> float:
    """The share of the score that moved between two weightings (0 = same, 1 = nothing
    in common)."""
    keys = set(a) | set(b)
    return 0.5 * sum(abs(a.get(k, 0.0) - b.get(k, 0.0)) for k in keys)


def settling(recs: Sequence[Record]) -> dict[str, str]:
    tweaks = [r for r in recs if r.source == "tweak" and r.shares and r.judged][-RECENT:]
    if len(tweaks) < 3:
        return _f("weights", WATCH, "How much the weights move", "Too few fine-tuning runs yet.")
    moves = [swing(a.shares, b.shares) for a, b in itertools.pairwise(tweaks)]
    avg = sum(moves) / len(moves)
    detail = (
        f"Between fine-tuning runs, on average {avg:.0%} of the score changed hands "
        "between signal groups."
    )
    if avg >= WEIGHT_SWING_PROBLEM:
        return _f("weights", PROBLEM, "The weights swing from run to run", detail)
    if avg >= WEIGHT_SWING_WATCH:
        return _f("weights", WATCH, "The weights still move a lot", detail)
    return _f("weights", OK, "The weights are settling", detail)


def in_play(recs: Sequence[Record]) -> dict[str, str]:
    latest = next((r for r in reversed(recs) if r.shares), None)
    if latest is None:
        return _f("signals", WATCH, "Signals in use", "No weights to look at yet.")
    on = sum(1 for v in latest.shares.values() if v >= 0.01)
    total = len(latest.shares)
    detail = f"The latest challenger (#{latest.id}) uses {on} of {total} signal groups."
    if total and on / total < GROUPS_IN_PLAY:
        return _f("signals", WATCH, "Few signals in use", detail)
    return _f("signals", OK, "A broad mix of signals", detail)


def holding_up(recs: Sequence[Record]) -> dict[str, str]:
    pairs = [
        (r.design_excess, r.score)
        for r in recs
        if r.design_excess is not None and r.score is not None
    ][-10:]
    if not pairs:
        return _f("overfit", WATCH, "Backtests vs unseen years", "Nothing to compare yet.")
    gap = sum(d - v for d, v in pairs) / len(pairs)
    detail = (
        f"On average the results were {gap:.1f} points a year worse on the years the search "
        "never saw than on the years it learned from."
    )
    if gap >= GAP_PROBLEM:
        return _f("overfit", PROBLEM, "Backtests don't hold on unseen years", detail)
    if gap >= GAP_WATCH:
        return _f("overfit", WATCH, "Some of the backtest edge fades", detail)
    return _f("overfit", OK, "Backtests hold on unseen years", detail)


def checks_sane(recs: Sequence[Record]) -> dict[str, str]:
    latest = next((r for r in reversed(recs) if r.random_median is not None), None)
    if latest is None:
        return _f("sanity", OK, "The checks look sane", "No random-portfolio result yet.")
    m = latest.random_median or 0.0
    if m < RANDOM_SANE:
        return _f(
            "sanity",
            PROBLEM,
            "The random-portfolio check looks broken",
            f"Random picks had a median Sharpe of {m:.2f} (#{latest.id}); about 0 to 0.5 is "
            "normal. The comparison means little until this is fixed.",
        )
    return _f("sanity", OK, "The checks look sane", f"Random picks' median Sharpe {m:.2f}.")


def on_paper(champ: Champion) -> dict[str, str]:
    if champ.sessions < PAPER_MIN_SESSIONS or None in (
        champ.return_pct,
        champ.index_return_pct,
    ):
        return _f(
            "paper",
            OK,
            "Champion on paper",
            f"{champ.sessions} of {PAPER_MIN_SESSIONS} sessions so far: too early to judge.",
        )
    gap = (champ.return_pct or 0.0) - (champ.index_return_pct or 0.0)
    detail = f"Since it started on paper: {_pts(gap)} the index ({champ.sessions} sessions)."
    if gap >= 0:
        return _f("paper", OK, "The champion keeps up with the index", detail)
    if -gap >= PAPER_BEHIND_PROBLEM:
        return _f("paper", PROBLEM, "The champion trails the index on paper", detail)
    return _f("paper", WATCH, "The champion is a little behind the index", detail)


def assess(
    recs: Sequence[Record],
    champ: Champion,
    now: datetime,
    enabled_at: datetime | None = None,
) -> dict[str, Any]:
    """Every check, the overall verdict and the best result as time goes on."""
    recs = sorted(recs, key=lambda r: r.id)
    findings = [
        closing_in(recs, champ, now),
        getting_through(recs),
        settling(recs),
        holding_up(recs),
        in_play(recs),
        on_paper(champ),
        running(recs, now, enabled_at),
        checks_sane(recs),
    ]
    worst = max((RANK[f["status"]] for f in findings), default=0)
    problems = [f["title"] for f in findings if f["status"] == PROBLEM]
    if worst == RANK[PROBLEM]:
        verdict = "Needs attention: " + "; ".join(problems) + "."
    elif findings[0]["status"] == OK:
        verdict = "On track: " + findings[0]["title"].lower() + "."
    else:
        verdict = "Working, too early to tell: no problems found, no clear progress yet."
    trend: list[dict[str, Any]] = []
    top: float | None = None
    for r in recs:
        if r.score is not None and (top is None or r.score > top):
            top = r.score
            trend.append({"at": r.created_at.isoformat(), "id": r.id, "best": round(top, 2)})
    return {
        "verdict": verdict,
        "status": next(k for k, v in RANK.items() if v == worst),
        "findings": findings,
        "best_over_time": trend,
        "challengers": len(recs),
    }


def summary_lines(progress: Mapping[str, Any]) -> list[str]:
    """For the weekly and monthly Discord summaries."""
    icon = {OK: "✅", WATCH: "👀", PROBLEM: "⚠️"}
    out = [str(progress.get("verdict", ""))]
    for f in progress.get("findings") or []:
        out.append(f"{icon.get(f['status'], '•')} {f['title']}: {f['detail']}")
    return out
