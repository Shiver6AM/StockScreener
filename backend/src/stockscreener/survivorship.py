"""Survivorship (R7): rebuild past index membership, and measure how much of it we can test.

Pure functions; the database side is `ingestion/membership_history.py` and `load_coverage`.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from stockscreener.providers.base import UniverseEntry
from stockscreener.providers.index_history import Change

Run = tuple[date, date | None]  # member from start until end (exclusive); None = still a member
MIN_COVERAGE = 0.95  # years below this get a warning (docs/MODEL_OPTIMIZATION.md §4b)
RENAME_SLACK = timedelta(days=45)


@dataclass
class History:
    runs: dict[str, list[Run]]  # ticker -> runs, oldest first
    first: date  # the first snapshot: runs starting here may have started earlier
    last: date  # the last change applied
    renamed: dict[str, str] = field(default_factory=dict)  # old ticker -> current ticker
    names: dict[str, str] = field(default_factory=dict)  # ticker -> company name


def build_runs(
    snapshots: Sequence[tuple[date, frozenset[str]]], changes: Iterable[Change]
) -> History:
    """Runs of membership from the snapshots, then rolled forward with the changes dated
    after the last snapshot."""
    if not snapshots:
        raise ValueError("no snapshots")
    runs: dict[str, list[Run]] = defaultdict(list)
    open_: dict[str, date] = {}
    prev: frozenset[str] = frozenset()
    for d, members in snapshots:
        for t in members - prev:
            open_[t] = d
        for t in prev - members:
            runs[t].append((open_.pop(t), d))
        prev = members
    last = snapshots[-1][0]
    names: dict[str, str] = {}
    for c in changes:
        if c.removed and c.removed_name:
            names.setdefault(c.removed, c.removed_name)
        if c.added and c.added_name:
            names[c.added] = c.added_name
        if c.effective <= snapshots[-1][0]:
            continue
        if c.removed and c.removed in open_:
            runs[c.removed].append((open_.pop(c.removed), c.effective))
        if c.added and c.added not in open_:
            open_[c.added] = c.effective
        last = max(last, c.effective)
    for t, start in open_.items():
        runs[t].append((start, None))
    return History({t: sorted(r) for t, r in runs.items()}, snapshots[0][0], last, names=names)


def merge_renames(h: History, current: Sequence[UniverseEntry]) -> History:
    """Ticker changes (e.g. FB -> META) show up in the history as one ticker leaving and
    another joining. Merged onto the current ticker when:
    - a current member's published "date added" is well before its run in the history, and
      exactly one ticker left on the day that run starts, having joined around that "date
      added"; or
    - after that, exactly one current member has no open run and exactly one ticker still
      open in the history isn't a current member (a change the changes table missed)."""
    runs = {t: list(r) for t, r in h.runs.items()}
    renamed: dict[str, str] = {}
    ended_on: dict[date, list[str]] = defaultdict(list)
    for t, trs in runs.items():
        for _, end in trs:
            if end is not None:
                ended_on[end].append(t)
    for e in sorted(current, key=lambda x: x.symbol):
        rs = runs.get(e.symbol)
        if not rs or rs[-1][1] is not None or e.added_on is None:
            continue
        start = rs[-1][0]
        if start <= h.first or e.added_on + RENAME_SLACK >= start:
            continue
        olds = [t for t in ended_on.get(start, []) if t != e.symbol and t in runs]
        olds = [
            t
            for t in olds
            if any(abs((a - e.added_on).days) <= RENAME_SLACK.days for a, _ in runs[t])
        ]
        if len(olds) != 1:
            continue
        runs[e.symbol] = _join(runs.pop(olds[0]), rs)
        renamed[olds[0]] = e.symbol
    cur = {e.symbol for e in current}
    no_run = [t for t in sorted(cur) if not (runs.get(t) and runs[t][-1][1] is None)]
    stale = [t for t, rs in sorted(runs.items()) if rs[-1][1] is None and t not in cur]
    if len(no_run) == 1 and len(stale) == 1:
        new, old = no_run[0], stale[0]
        runs[new] = _join(runs.pop(old), runs.get(new, []))
        renamed[old] = new
    return History(runs, h.first, h.last, renamed, h.names)


def _join(a: list[Run], b: list[Run]) -> list[Run]:
    """Runs of two tickers of one company; a run ending the day the next starts is one run.
    An open run followed by another (a missed ticker change) continues into it."""
    merged: list[Run] = []
    for s, e in sorted(a + b):
        if merged and (merged[-1][1] is None or merged[-1][1] >= s):
            prev_s, prev_e = merged[-1]
            end = None if prev_e is None or e is None else max(prev_e, e)
            merged[-1] = (prev_s, end)
        else:
            merged.append((s, e))
    return merged


# --- coverage ---------------------------------------------------------------------------


def sample_days(start: date, end: date) -> list[date]:
    """The first of each month (membership and prices are checked on these days)."""
    out, d = [], date(start.year, start.month, 1)
    while d <= end:
        if d >= start:
            out.append(d)
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return out


def coverage_by_year(
    members: dict[int, list[Run]],
    priced: dict[int, tuple[date, date]],
    start: date,
    end: date,
) -> list[dict[str, object]]:
    """Per year: the average number of index members and how many of them have prices.

    `members`: security id -> membership runs. `priced`: security id -> (first, last) bar."""
    years: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for d in sample_days(start, end):
        on = [i for i, rs in members.items() if any(a <= d and (b is None or d < b) for a, b in rs)]
        n_priced = 0
        for i in on:
            span = priced.get(i)
            if span and span[0] <= d <= span[1] + timedelta(days=7):
                n_priced += 1
        years[d.year].append((len(on), n_priced))
    out: list[dict[str, object]] = []
    for y, pts in sorted(years.items()):
        n = sum(p[0] for p in pts) / len(pts)
        p = sum(p[1] for p in pts) / len(pts)
        out.append(
            {
                "year": y,
                "members": round(n),
                "with_prices": round(p),
                "coverage": round(p / n, 3) if n else None,
            }
        )
    return out


def weak_years(cov: Sequence[dict[str, object]]) -> list[int]:
    return [
        int(str(c["year"]))
        for c in cov
        if c.get("coverage") is not None and float(str(c["coverage"])) < MIN_COVERAGE
    ]


def coverage_warning(cov: Sequence[dict[str, object]], history: bool) -> str | None:
    """Plain-language warning about index-membership coverage (None if all years are fine)."""
    if not cov:
        return None
    if not history:
        return (
            "The S&P 500's past members haven't been loaded yet (run the membership history "
            "job), so companies that left the index are missing: results are probably too good."
        )
    weak = weak_years(cov)
    if not weak:
        return None
    worst = min(cov, key=lambda c: float(str(c.get("coverage") or 1)))
    return (
        f"Prices are missing for some past S&P 500 members in {_years(weak)} (worst: "
        f"{round(100 * float(str(worst['coverage'])))}% of members in {worst['year']}). Those "
        "are often companies that failed or were taken over, so results for those years are "
        "probably a little too good. Trust years with 95% or more."
    )


def _years(ys: list[int]) -> str:
    """[2007, 2008, 2009, 2012] -> '2007-2009 and 2012'"""
    parts: list[str] = []
    i = 0
    while i < len(ys):
        j = i
        while j + 1 < len(ys) and ys[j + 1] == ys[j] + 1:
            j += 1
        parts.append(str(ys[i]) if i == j else f"{ys[i]}-{ys[j]}")
        i = j + 1
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def coverage_lines(mem: dict[str, object] | None) -> list[str]:
    """A Markdown section on index-membership coverage for report.md (empty if none)."""
    if not mem:
        return []
    years = mem.get("years")
    rows = years if isinstance(years, list) else []
    lines = ["## Index membership (survivorship)", ""]
    if not mem.get("history"):
        lines += [str(mem.get("warning") or ""), ""]
        return lines
    lines += [
        "Uses the S&P 500's real members on each date, including companies that later left. "
        "Coverage = share of that year's members with prices. Trust years with 95% or more.",
        "",
    ]
    if mem.get("warning"):
        lines += [f"**{mem['warning']}**", ""]
    lines += ["| Year | Members | With prices | Coverage |", "|---|---|---|---|"]
    for c in rows:
        cov = c.get("coverage")
        pct = f"{round(100 * float(str(cov)))}%" if cov is not None else "-"
        lines.append(f"| {c['year']} | {c['members']} | {c['with_prices']} | {pct} |")
    return [*lines, ""]
