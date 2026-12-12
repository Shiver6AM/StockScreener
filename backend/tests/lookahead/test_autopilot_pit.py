"""Autopilot never decides with what it couldn't have known: paper verdicts use only days up
to the decision day, and the backtest gate reads only validation-year results."""

from datetime import date, timedelta

from stockscreener.autopilot import gates


def _series(start: date, n: int, daily: float) -> list[tuple[date, float]]:
    out, v = [], 100.0
    for i in range(n):
        out.append((start + timedelta(days=i), v))
        v *= 1 + daily + (0.004 if i % 2 else -0.004)
    return out


def test_paper_verdict_ignores_days_after_the_decision() -> None:
    d0 = date(2027, 1, 1)
    as_of = d0 + timedelta(days=99)
    champ, idx, ch = (_series(d0, 100, r) for r in (0.0002, 0.0001, 0.002))
    base = gates.paper_verdict(ch, champ, idx, 10, as_of)
    later = as_of + timedelta(days=1)
    # wild "future" days: a crash for the challenger, a boom for the champion and the index
    ch2 = ch + [(later + timedelta(days=i), 1.0) for i in range(30)]
    champ2 = champ + [(later + timedelta(days=i), 1e6) for i in range(30)]
    idx2 = idx + [(later + timedelta(days=i), 1e6) for i in range(30)]
    again = gates.paper_verdict(ch2, champ2, idx2, 10, as_of)
    assert again.decision == base.decision == "promote"
    assert again.metrics == base.metrics


def test_validation_gate_never_reads_the_holdout() -> None:
    acc = [{"check": f"c{i}", "passed": True, "value": 1} for i in range(8)]
    s = {
        "acceptance": acc,
        "checks": {"validation": {"max_drawdown": -10.0, "excess_cagr": 2.0, "trades_per_year": 9}},
        "spec": {},
    }
    a = gates.validation_gate(s)
    s["checks"]["holdout"] = {"max_drawdown": -90.0, "excess_cagr": -50.0}  # type: ignore[index]
    b = gates.validation_gate(s)
    assert a.passed and b.passed and a.score == b.score and a.checks == b.checks
