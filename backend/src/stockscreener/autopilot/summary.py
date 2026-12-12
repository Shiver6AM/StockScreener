"""Daily, weekly and monthly Autopilot summaries for Discord (pure text)."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

PERIOD_WORD = {"daily": "Today", "weekly": "This week", "monthly": "This month"}


@dataclass
class Standing:
    name: str
    status: str
    note: str


@dataclass
class SummaryData:
    period: str  # daily | weekly | monthly
    label: str  # 2026-12-07 | 2026-W49 | 2026-11
    champion: str  # "Autopilot v3"
    currency: str
    index_symbol: str | None
    ret_period: float | None  # % champion paper account
    ret_since: float | None
    index_period: float | None
    index_since: float | None
    trades_period: int
    holdings: int
    drawdown: float | None
    challengers: Sequence[Standing] = ()
    events: Sequence[str] = ()
    running: str | None = None
    readiness: Sequence[dict[str, Any]] = ()
    weights: Sequence[str] = field(default_factory=list)
    progress: Sequence[str] = field(default_factory=list)  # autopilot/progress.summary_lines


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:+.2f}%"


def _vs(a: float | None, b: float | None) -> str:
    if a is None or b is None:
        return ""
    gap = a - b
    return f" ({'ahead of' if gap >= 0 else 'behind'} the index by {abs(gap):.2f} pts)"


def build(d: SummaryData) -> tuple[str, str]:
    title = {
        "daily": f"Autopilot daily {d.label}",
        "weekly": f"Autopilot weekly {d.label}",
        "monthly": f"Autopilot monthly {d.label}",
    }[d.period]
    idx = d.index_symbol or "index"
    blocks = [f"**{title}** · champion: {d.champion}"]
    word = PERIOD_WORD[d.period]
    perf = [
        f"{word}: {_pct(d.ret_period)} vs {idx} {_pct(d.index_period)}"
        + _vs(d.ret_period, d.index_period),
        f"Since start: {_pct(d.ret_since)} vs {idx} {_pct(d.index_since)}"
        + _vs(d.ret_since, d.index_since),
        f"Trades {word.lower()}: {d.trades_period} · holdings: {d.holdings}"
        + (f" · worst drop so far: {d.drawdown:.1f}%" if d.drawdown is not None else ""),
    ]
    blocks.append("\n".join(perf))
    if d.events:
        blocks.append("**What Autopilot did**\n" + "\n".join(f"• {e}" for e in d.events[:12]))
    if d.challengers:
        blocks.append(
            "**Challengers**\n"
            + "\n".join(f"• {c.name} ({c.status}): {c.note}" for c in d.challengers[:8])
        )
    if d.running:
        blocks.append(f"Running now: {d.running}")
    if d.period != "daily" and d.readiness:
        done = sum(1 for r in d.readiness if r.get("passed") is True)
        lines = [f"{'✅' if r.get('passed') else '⬜'} {r['check']}" for r in d.readiness]
        blocks.append(f"**Ready for real money? {done}/{len(d.readiness)}**\n" + "\n".join(lines))
    if d.period != "daily" and d.progress:
        blocks.append("**Is it working?**\n" + "\n".join(d.progress))
    if d.period == "monthly" and d.weights:
        blocks.append("**How the champion weighs things**\n" + "\n".join(d.weights))
    return title, "\n\n".join(blocks)
