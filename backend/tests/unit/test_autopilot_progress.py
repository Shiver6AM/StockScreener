"""Autopilot's progress checks (pure): is it working toward the goal?"""

from datetime import UTC, datetime, timedelta

from stockscreener.autopilot import progress as prog
from stockscreener.autopilot.summary import SummaryData, build

NOW = datetime(2027, 3, 1, 12, tzinfo=UTC)


def rec(i: int, days_ago: float, **kw: object) -> prog.Record:
    at = NOW - timedelta(days=days_ago)
    base: dict[str, object] = {
        "id": i,
        "created_at": at,
        "source": "tweak",
        "status": "rejected",
        "judged": True,
        "finished_at": at + timedelta(hours=2),
        "score": -3.0,
        "design_excess": 1.0,
        "random_median": 0.3,
        "failed_checks": ("Doesn't beat the index",),
        "shares": {"trend": 0.3, "valuation": 0.4, "quality": 0.3},
    }
    base.update(kw)
    return prog.Record(**base)  # type: ignore[arg-type]


def finding(out: dict[str, object], key: str) -> dict[str, str]:
    return next(f for f in out["findings"] if f["key"] == key)  # type: ignore[attr-defined]


def test_on_track_when_results_improve() -> None:
    recs = [rec(i, 20 - i, score=-6.0 + i * 0.3) for i in range(20)]
    out = prog.assess(recs, prog.Champion(validation_excess=-7.0), NOW)
    goal = finding(out, "goal")
    assert goal["status"] == "ok" and goal["title"] == "Getting closer to the index"
    assert "the champion" in goal["detail"].lower()
    assert out["verdict"].startswith("On track")
    assert [t["best"] for t in out["best_over_time"]] == sorted(
        t["best"] for t in out["best_over_time"]
    )


def test_a_model_beating_the_index_is_the_goal() -> None:
    recs = [rec(1, 5), rec(2, 1, score=1.2, status="validated", passed=True, tier="index")]
    assert finding(prog.assess(recs, prog.Champion(), NOW), "goal")["status"] == "ok"


def test_stalls_are_problems() -> None:
    recs = [rec(i, 40 - i, score=-2.0) for i in range(35)]
    out = prog.assess(recs, prog.Champion(), NOW)
    assert finding(out, "goal")["status"] == "problem"
    passing = finding(out, "passing")
    assert passing["status"] == "problem" and "Doesn't beat the index" in passing["detail"]
    assert out["status"] == "problem" and out["verdict"].startswith("Needs attention")


def test_swinging_weights_and_fading_edge() -> None:
    a = {"trend": 0.8, "valuation": 0.1, "quality": 0.1}
    b = {"trend": 0.1, "valuation": 0.8, "quality": 0.1}
    recs = [rec(i, 10 - i, shares=a if i % 2 else b, design_excess=12.0) for i in range(6)]
    out = prog.assess(recs, prog.Champion(), NOW)
    assert finding(out, "weights")["status"] == "problem"
    assert finding(out, "overfit")["status"] == "problem"  # 12 vs -3: 15 points
    assert prog.swing(a, a) == 0 and abs(prog.swing(a, b) - 0.7) < 1e-9
    steady = [rec(i, 10 - i) for i in range(6)]
    assert finding(prog.assess(steady, prog.Champion(), NOW), "weights")["status"] == "ok"


def test_running_failures_and_broken_checks() -> None:
    old = [rec(i, 5, finished_at=NOW - timedelta(days=4)) for i in range(3)]
    out = prog.assess(old, prog.Champion(), NOW, enabled_at=NOW - timedelta(days=10))
    assert finding(out, "running")["status"] == "problem"  # nothing for 4 days
    failing = [rec(i, 1, failed_run=True, judged=False) for i in range(6)]
    assert finding(prog.assess(failing, prog.Champion(), NOW), "running")["title"] == (
        "Experiments keep failing"
    )
    broken = [rec(1, 1, random_median=-3.1)]
    assert finding(prog.assess(broken, prog.Champion(), NOW), "sanity")["status"] == "problem"


def test_champion_on_paper() -> None:
    early = prog.Champion(sessions=20, return_pct=1.0, index_return_pct=3.0)
    assert finding(prog.assess([], early, NOW), "paper")["status"] == "ok"
    behind = prog.Champion(sessions=100, return_pct=2.0, index_return_pct=9.0)
    assert finding(prog.assess([], behind, NOW), "paper")["status"] == "problem"
    ahead = prog.Champion(sessions=100, return_pct=9.0, index_return_pct=2.0)
    assert finding(prog.assess([], ahead, NOW), "paper")["status"] == "ok"


def test_few_signals_in_play() -> None:
    narrow = {"trend": 0.995, **{f"g{i}": 0.001 for i in range(9)}}
    out = prog.assess([rec(1, 1, shares=narrow)], prog.Champion(), NOW)
    assert finding(out, "signals")["status"] == "watch"


def test_weekly_summary_includes_progress() -> None:
    out = prog.assess([rec(1, 1)], prog.Champion(), NOW)
    d = SummaryData(
        "weekly",
        "2027-W09",
        "Autopilot v1",
        "CAD",
        "SPY",
        1.0,
        2.0,
        0.5,
        1.5,
        3,
        10,
        -4.0,
        progress=prog.summary_lines(out),
    )
    _, body = build(d)
    assert "**Is it working?**" in body and out["verdict"] in body
    daily = SummaryData(
        "daily",
        "2027-03-01",
        "Autopilot v1",
        "CAD",
        "SPY",
        1.0,
        2.0,
        0.5,
        1.5,
        3,
        10,
        -4.0,
        progress=prog.summary_lines(out),
    )
    assert "Is it working?" not in build(daily)[1]
