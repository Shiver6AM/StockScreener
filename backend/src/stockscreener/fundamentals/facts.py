"""Turn an SEC company-facts payload into point-in-time quarterly/annual/instant facts.

Key rules:
- Every value keeps the time it became public (`available_at`, from the filing's EDGAR
  acceptance time when known, else the end of the filing date).
- Duration facts are classified by length: ~3 months (Q), ~12 months (FY), or year-to-date
  (6/9 months). Missing quarters are derived from year-to-date differences
  (Q2 = 6M - Q1, Q3 = 9M - 6M, Q4 = FY - 9M); a derived value is available only when the
  later of its inputs was published.
- Each (metric, period) keeps its first published value, plus later restatements whose
  value differs.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import pairwise
from typing import Any

from stockscreener.fundamentals.concepts import FINANCIAL_REPORT_FORMS, METRICS, MetricDef
from stockscreener.providers.sec import fallback_available_at

ALLOWED_MONEY_UNITS = {"USD", "CAD", "EUR", "GBP", "CHF", "JPY", "AUD"}


@dataclass(frozen=True)
class Fact:
    metric: str
    period_type: str  # Q | FY | I
    period_start: date | None
    period_end: date
    value: float
    unit: str
    form: str | None
    accession: str | None
    available_at: datetime


@dataclass(frozen=True)
class _Raw:
    start: date | None
    end: date
    value: float
    unit: str
    form: str
    accession: str
    available_at: datetime
    priority: int


def _days(start: date, end: date) -> int:
    return (end - start).days + 1


def _kind(start: date, end: date) -> str | None:
    d = _days(start, end)
    if 80 <= d <= 100:
        return "Q"
    if 170 <= d <= 195:
        return "6M"
    if 260 <= d <= 285:
        return "9M"
    if 350 <= d <= 380:
        return "FY"
    return None


def _unit_ok(m: MetricDef, unit: str) -> bool:
    if m.unit_kind == "money":
        return unit in ALLOWED_MONEY_UNITS
    if m.unit_kind == "per_share":
        return unit.endswith("/shares")
    return unit == "shares"


def _raw_facts(payload: dict[str, Any], m: MetricDef, accepted: dict[str, datetime]) -> list[_Raw]:
    out: list[_Raw] = []
    facts = payload.get("facts") or {}
    for priority, qualified in enumerate(m.concepts):
        taxonomy, concept = qualified.split(":", 1)
        node = (facts.get(taxonomy) or {}).get(concept)
        if not node:
            continue
        for unit, entries in (node.get("units") or {}).items():
            if not _unit_ok(m, unit):
                continue
            for e in entries:
                form = e.get("form") or ""
                if m.key != "shares_outstanding" and form not in FINANCIAL_REPORT_FORMS:
                    continue
                try:
                    end = date.fromisoformat(e["end"])
                    start = date.fromisoformat(e["start"]) if e.get("start") else None
                    filed = date.fromisoformat(e["filed"])
                    value = float(e["val"])
                except (KeyError, ValueError, TypeError):
                    continue
                accn = str(e.get("accn") or "")
                avail = accepted.get(accn) or fallback_available_at(filed)
                out.append(_Raw(start, end, value, unit, form, accn, avail, priority))
    return out


def _versions(candidates: list[_Raw]) -> list[_Raw]:
    """For one period: first publication + later restatements with a different value.
    At equal times the higher-priority concept wins."""
    ordered = sorted(candidates, key=lambda r: (r.available_at, r.priority))
    kept: list[_Raw] = []
    for r in ordered:
        if kept and r.available_at == kept[-1].available_at:
            continue  # same filing, lower-priority concept
        if kept and abs(r.value - kept[-1].value) <= 1e-9 * max(1.0, abs(kept[-1].value)):
            continue  # same value repeated in a later filing
        kept.append(r)
    return kept


def _dominant_unit(raws: list[_Raw]) -> str | None:
    if not raws:
        return None
    counts: dict[str, int] = defaultdict(int)
    latest: dict[str, date] = {}
    for r in raws:
        counts[r.unit] += 1
        latest[r.unit] = max(latest.get(r.unit, r.end), r.end)
    # most recent reporting currency wins (companies sometimes switch)
    return max(counts, key=lambda u: (latest[u], counts[u]))


def extract_facts(payload: dict[str, Any], accepted: dict[str, datetime]) -> list[Fact]:
    """All metrics for one company. `accepted` maps accession -> acceptance time (UTC)."""
    out: list[Fact] = []
    for m in METRICS.values():
        raws = _raw_facts(payload, m, accepted)
        unit = _dominant_unit(raws)
        raws = [r for r in raws if r.unit == unit]
        if not raws:
            continue
        if m.kind == "instant":
            by_end: dict[date, list[_Raw]] = defaultdict(list)
            for r in raws:
                if r.start is None:
                    by_end[r.end].append(r)
            for end, cands in by_end.items():
                for v in _versions(cands):
                    out.append(
                        Fact(
                            m.key,
                            "I",
                            None,
                            end,
                            v.value,
                            v.unit,
                            v.form,
                            v.accession,
                            v.available_at,
                        )
                    )
            continue
        out.extend(_duration_facts(m, raws))
    return out


def _duration_facts(m: MetricDef, raws: list[_Raw]) -> list[Fact]:
    by_period: dict[tuple[date, date], list[_Raw]] = defaultdict(list)
    for r in raws:
        if r.start is not None and _kind(r.start, r.end):
            by_period[(r.start, r.end)].append(r)
    versions = {p: _versions(c) for p, c in by_period.items()}

    out: list[Fact] = []
    quarters: dict[date, tuple[date, list[_Raw]]] = {}
    for (start, end), vs in versions.items():
        kind = _kind(start, end)
        if kind == "FY":
            for v in vs:
                out.append(
                    Fact(
                        m.key,
                        "FY",
                        start,
                        end,
                        v.value,
                        v.unit,
                        v.form,
                        v.accession,
                        v.available_at,
                    )
                )
        if kind == "Q":
            quarters[end] = (start, vs)

    # Derive missing quarters from year-to-date figures sharing a fiscal-year start.
    # Per-share values and share counts can't be differenced.
    if m.unit_kind == "money":
        by_start: dict[date, list[tuple[date, list[_Raw]]]] = defaultdict(list)
        for (start, end), vs in versions.items():
            if _kind(start, end) in ("Q", "6M", "9M", "FY"):
                by_start[start].append((end, vs))
        for periods in by_start.values():
            periods.sort(key=lambda p: p[0])
            for (prev_end, prev_vs), (end, vs) in pairwise(periods):
                if end in quarters:
                    continue
                q_start = prev_end + timedelta(days=1)
                if _kind(q_start, end) != "Q":
                    continue
                cur, prev = vs[0], prev_vs[0]  # first publications
                quarters[end] = (
                    q_start,
                    [
                        _Raw(
                            q_start,
                            end,
                            cur.value - prev.value,
                            cur.unit,
                            cur.form,
                            cur.accession,
                            max(cur.available_at, prev.available_at),
                            cur.priority,
                        )
                    ],
                )
        # Q4 from the annual figure minus three reported quarters (filers that report only
        # standalone quarters, not year-to-date figures).
        for (fy_start, fy_end), fy_vs in versions.items():
            if _kind(fy_start, fy_end) != "FY" or fy_end in quarters:
                continue
            inside = sorted((e, q) for e, q in quarters.items() if fy_start <= q[0] and e < fy_end)
            if len(inside) != 3 or inside[0][1][0] != fy_start:
                continue
            q3_end = inside[-1][0]
            q4_start = q3_end + timedelta(days=1)
            if _kind(q4_start, fy_end) != "Q":
                continue
            parts = [q[1][0] for _, q in inside]
            fy = fy_vs[0]
            quarters[fy_end] = (
                q4_start,
                [
                    _Raw(
                        q4_start,
                        fy_end,
                        fy.value - sum(p.value for p in parts),
                        fy.unit,
                        fy.form,
                        fy.accession,
                        max([fy.available_at, *(p.available_at for p in parts)]),
                        fy.priority,
                    )
                ],
            )
    for end, (start, vs) in quarters.items():
        for v in vs:
            out.append(
                Fact(m.key, "Q", start, end, v.value, v.unit, v.form, v.accession, v.available_at)
            )
    return out
