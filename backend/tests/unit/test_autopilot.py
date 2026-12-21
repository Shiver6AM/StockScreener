"""Autopilot's pure parts: gates, the luck test, what to try next, explanations, summaries."""

from datetime import date, datetime, timedelta

import pytest

from stockscreener.autopilot import explain, gates, plan
from stockscreener.autopilot.summary import Standing, SummaryData, build
from stockscreener.scoring.catalog import GROUPS
from stockscreener.scoring.config import swing_default
from stockscreener.scoring.pit import TORONTO

GOAL = sorted(gates.GOAL_CHECKS)


def _summary(**over: object) -> dict[str, object]:
    acc = [{"check": f"c{i}", "passed": True, "value": 1} for i in range(4)]
    acc += [{"check": c, "passed": True, "value": 1} for c in GOAL]
    s: dict[str, object] = {
        "acceptance": acc,
        "checks": {
            "validation": {
                "max_drawdown": -18.0,
                "excess_cagr": 3.2,
                "sharpe": 1.1,
                "trades_per_year": 12.0,
            }
        },
        "spec": {"max_stocks": None},
        "trials_total": 900,
    }
    s.update(over)
    return s


def _check(g: gates.GateResult, start: str) -> dict[str, object]:
    return next(c for c in g.checks if str(c["check"]).startswith(start))


def test_validation_gate_passes_and_fails() -> None:
    g = gates.validation_gate(_summary())
    assert g.passed and g.tier == "index" and g.score == 3.2
    assert g.metrics["trials_total"] == 900
    assert len(g.checks) == 11
    deep = gates.validation_gate(
        _summary(checks={"validation": {"max_drawdown": -31.0, "trades_per_year": 12.0}})
    )
    assert not deep.passed
    assert _check(deep, "Validation drawdown")["passed"] is False
    trial = gates.validation_gate(_summary(spec={"max_stocks": 40}))
    assert not trial.passed
    acc = [{"check": "x", "passed": None, "value": None}]
    assert not gates.validation_gate(_summary(acceptance=acc)).passed  # unknown = fail


def test_drawdown_is_judged_against_the_index() -> None:
    """In a crash the whole market goes through, the limit is the index's own drop plus a
    margin; otherwise the owner's 25%."""
    assert gates.drawdown_limit(None) == 25.0
    assert gates.drawdown_limit(-12.0) == 25.0
    assert gates.drawdown_limit(-34.0) == 39.0
    val = {"max_drawdown": -31.0, "trades_per_year": 12.0, "bench_max_drawdown": -34.0}
    g = gates.validation_gate(_summary(checks={"validation": val}))
    assert g.passed and "-39%" in str(_check(g, "Validation drawdown")["check"])
    worse = {**val, "max_drawdown": -40.5}
    assert not gates.validation_gate(_summary(checks={"validation": worse})).passed


def test_trading_pace_is_required() -> None:
    val = {"max_drawdown": -18.0, "trades_per_year": 35.0}
    g = gates.validation_gate(_summary(checks={"validation": val}))
    assert not g.passed and _check(g, "Validation trades a year")["passed"] is False
    # the optimizer's own pace check (when it had a limit) isn't repeated
    acc = [
        *_summary()["acceptance"],
        {"check": "Validation trades a year at most 20 (low costs)", "passed": True, "value": 9},
    ]  # type: ignore[misc]
    g2 = gates.validation_gate(_summary(acceptance=acc))
    assert sum("trades a year" in str(c["check"]) for c in g2.checks) == 1


def test_a_clear_step_up_from_the_champion_passes_before_the_index_is_beaten() -> None:
    acc = [{"check": f"c{i}", "passed": True, "value": 1} for i in range(4)]
    acc += [{"check": c, "passed": False, "value": -0.5} for c in GOAL]
    ck = {
        "baseline": "champion",
        "validation": {
            "max_drawdown": -20.0,
            "trades_per_year": 10.0,
            "cagr": 11.6,
            "sharpe": 0.56,
        },
        "current_validation": {"cagr": 5.2, "sharpe": 0.3},
        "validation_costs2": {"cagr": 9.1},
    }
    g = gates.validation_gate(_summary(acceptance=acc, checks=ck))
    assert g.passed and g.tier == "champion"
    assert g.metrics["champion_cagr"] == 5.2
    # not compared with the champion: the goal is needed
    no = gates.validation_gate(_summary(acceptance=acc, checks={**ck, "baseline": "start"}))
    assert not no.passed and no.tier is None
    # too small a step
    small = {**ck, "current_validation": {"cagr": 11.0, "sharpe": 0.3}}
    assert not gates.validation_gate(_summary(acceptance=acc, checks=small)).passed
    # costs doubled wipe out the gain
    costly = {**ck, "validation_costs2": {"cagr": 4.0}}
    assert not gates.validation_gate(_summary(acceptance=acc, checks=costly)).passed
    # a required check still fails it
    bad = [*acc[:3], {"check": "c3", "passed": False, "value": 0}, *acc[4:]]
    assert not gates.validation_gate(_summary(acceptance=bad, checks=ck)).passed


def test_cap_untested() -> None:
    cfg = swing_default()  # technical .55, fundamental .15, news .30, social .10
    capped, changed = gates.cap_untested(cfg)
    assert changed
    assert gates.untested_share(capped) == pytest.approx(0.10, abs=1e-3)
    # news and social keep their ratio; tested categories don't move
    assert capped.category_weight("news") / capped.category_weight("social") == pytest.approx(
        3.0, rel=1e-2
    )
    assert capped.category_weight("technical") == cfg.category_weight("technical")
    again, changed2 = gates.cap_untested(capped)
    assert not changed2 and again is capped


def test_prob_better_is_repeatable_and_sensible() -> None:
    up = [0.002 + (0.01 if i % 2 else -0.01) for i in range(100)]
    down = [-x for x in up]
    assert gates.prob_better(up) == gates.prob_better(up)
    p_up, p_down = gates.prob_better(up), gates.prob_better(down)
    assert p_up is not None and p_up > 0.9
    assert p_down is not None and p_down < 0.1
    assert gates.prob_better([0.0] * 50) == 0.5  # a tie is a coin flip, not a loss
    assert gates.prob_better([0.01] * 5) is None  # too short


def _series(start: date, n: int, daily: float, v0: float = 100.0) -> list[tuple[date, float]]:
    out, v = [], v0
    for i in range(n):
        out.append((start + timedelta(days=i), v))
        v *= 1 + daily + (0.004 if i % 2 else -0.004)
    return out


def test_paper_verdict_waits_promotes_rejects() -> None:
    d0 = date(2027, 1, 1)
    champ = _series(d0, 100, 0.0002)
    idx = _series(d0, 100, 0.0001)
    good = _series(d0, 100, 0.002)
    bad = _series(d0, 100, -0.002)
    early = gates.paper_verdict(good[:30], champ, idx, 10, d0 + timedelta(days=200))
    assert early.decision == "wait" and "30 of 63" in early.reasons[0]
    win = gates.paper_verdict(good, champ, idx, 10, d0 + timedelta(days=200))
    assert win.decision == "promote", win.reasons
    few = gates.paper_verdict(good, champ, idx, 2, d0 + timedelta(days=200))
    assert few.decision == "wait" and "closed trades" in few.reasons[-1]
    lose = gates.paper_verdict(bad, champ, idx, 10, d0 + timedelta(days=200))
    assert lose.decision == "reject"
    crash = [(d, v * (0.6 if i > 20 else 1)) for i, (d, v) in enumerate(good[:40])]
    assert gates.paper_verdict(crash, champ, idx, 10, d0 + timedelta(days=200)).decision == "reject"
    # better than the champion but not the index: still promoted, and said so
    weak_idx = _series(d0, 100, 0.004)
    step = gates.paper_verdict(good, champ, weak_idx, 10, d0 + timedelta(days=200))
    assert step.decision == "promote" and "isn't beating the index" in step.reasons[0]
    # a drop the index shared is judged against the index's drop
    both = [(d, v * (0.7 if i > 20 else 1)) for i, (d, v) in enumerate(good)]
    idx_crash = [(d, v * (0.66 if i > 20 else 1)) for i, (d, v) in enumerate(idx)]
    v = gates.paper_verdict(both, champ, idx_crash, 10, d0 + timedelta(days=200))
    assert v.decision != "reject" and v.metrics["index_drawdown_pct"] < -30


def test_paper_verdict_retires_after_a_year_without_result() -> None:
    d0 = date(2027, 1, 1)
    flat = _series(d0, 300, 0.0003)
    v = gates.paper_verdict(flat, flat, flat, 50, d0 + timedelta(days=400))
    assert v.decision == "retire"


def test_readiness() -> None:
    r = gates.readiness(130, 31, 0.85, 4.0, 6.0)
    assert all(x["passed"] for x in r)
    r = gates.readiness(20, 3, None, None, None)
    assert [x["passed"] for x in r] == [False, False, False, None]
    assert gates.readiness(130, 31, 0.85, -8.0, 6.0)[3]["passed"] is False


def test_next_experiment_rotates_and_respects_weeknights() -> None:
    weeknight = datetime(2026, 12, 8, 23, 40, tzinfo=TORONTO)  # Tuesday
    weekend = datetime(2026, 12, 12, 13, 5, tzinfo=TORONTO)  # Saturday
    # every run is full, with indicator settings
    assert plan.next_experiment([], weeknight) == plan.Experiment("tweak", "full", True)
    assert plan.next_experiment(["tweak"], weeknight).source == "lessons"
    assert plan.next_experiment(["lessons"], weeknight).source == "fresh"
    assert plan.next_experiment(["tweak", "fresh"], weeknight).source == "ml"
    assert plan.next_experiment(["fresh", "ml"], weeknight).source == "classic"  # no research
    e = plan.next_experiment(["tweak", "fresh", "ml"], weekend)
    assert e == plan.Experiment("research", "full", True)
    assert plan.next_experiment(["tweak", "fresh", "ml"], weeknight).source == "classic"
    assert plan.next_experiment(["classic"], weeknight).source == "tweak"
    assert plan.is_weekend(datetime(2026, 12, 11, 19, 0, tzinfo=TORONTO))  # Friday evening


def test_next_experiment_skips_repeats() -> None:
    weeknight = datetime(2026, 12, 8, 23, 40, tzinfo=TORONTO)  # Tuesday
    e = plan.next_experiment(["tweak", "fresh"], weeknight, frozenset({"ml"}))
    assert e is not None and e.source == "classic"
    assert plan.next_experiment([], weeknight, frozenset(plan.SOURCES)) is None


def test_inputs_key_ignores_seed_and_trials_but_not_settings() -> None:
    snap = swing_default().model_dump(mode="json")
    ml = {"ml": True, "size": "full", "seed": 36, "prior_trials": 10, "memory": None}
    key = plan.inputs_key(ml, snap)
    assert key is not None
    # the seed and the earlier trials don't change a machine-learning run's result
    assert plan.inputs_key({**ml, "seed": 40, "prior_trials": 99}, snap) == key
    # its settings and starting model do
    assert plan.inputs_key({**ml, "size": "quick"}, snap) != key
    other = swing_default()
    other.categories["technical"].weight = 0.8
    assert plan.inputs_key(ml, other.model_dump(mode="json")) != key
    # deep-search runs depend on their seed: never repeats
    assert plan.inputs_key({**ml, "ml": False}, snap) is None
    # ... except lessons, which has no random points (ADR 0026)
    lessons = {**ml, "ml": False, "deep": True, "deep_pick": "lessons"}
    key = plan.inputs_key(lessons, snap)
    assert key is not None and plan.inputs_key({**lessons, "seed": 1}, snap) == key
    assert plan.inputs_key({**lessons, "deep_pick": "plateau"}, snap) is None


def test_repeat_of_finds_the_newest_recent_run_with_the_same_inputs() -> None:
    now = datetime(2026, 12, 18, 6, 0, tzinfo=TORONTO)
    runs = [
        plan.Finished(36, "a", now - timedelta(days=1)),
        plan.Finished(40, "a", now - timedelta(hours=12)),
        plan.Finished(41, "b", now - timedelta(hours=10)),
        plan.Finished(20, "c", now - timedelta(days=8)),  # too old: data or code may differ
    ]
    found = plan.repeat_of("a", runs, now)
    assert found is not None and found.candidate_id == 40
    assert plan.repeat_of("c", runs, now) is None
    assert plan.repeat_of(None, runs, now) is None
    assert plan.repeat_of("z", runs, now) is None


def test_classic_recipes_switch_off_unnamed_groups() -> None:
    base = swing_default()
    names = [n for n, _ in plan.classic_recipes(base)]
    assert names == ["Momentum", "Quality and value", "Trend following"]
    _, mom = plan.classic_pick(base, 0)
    assert mom.category_weight("fundamental") == 0 and mom.category_weight("news") == 0
    assert mom.group("technical", "longmom").weight == 2.0
    assert mom.group("technical", "candles").weight == 0
    assert all(cfg.horizon == "long_term" for _, cfg in plan.classic_recipes(base))
    assert all(g.key in mom.categories[g.category].groups for g in GROUPS)
    assert plan.classic_pick(base, 4)[0] == "Quality and value"


def test_explain_weights() -> None:
    w = explain.weights(swing_default())
    assert sum(c["share"] for c in w["categories"]) == pytest.approx(1.0, abs=1e-3)
    assert w["groups"][0]["share"] >= w["groups"][-1]["share"]
    assert w["switched_on"] > 10
    s = explain.sentences(swing_default())
    assert s[0].startswith("Score made of technical")
    assert any("Buy at a score of 58" in x for x in s)


def test_summary_text() -> None:
    d = SummaryData(
        period="weekly",
        label="2026-W50",
        champion="Autopilot v2",
        currency="CAD",
        index_symbol="SPY",
        ret_period=1.2,
        ret_since=4.0,
        index_period=0.5,
        index_since=5.0,
        trades_period=3,
        holdings=9,
        drawdown=-6.1,
        challengers=[
            Standing("#4 Fresh search", "paper trading", "20 of 63 paper sessions so far.")
        ],
        events=["#5 started: Classic recipe: Momentum"],
        running="Autopilot #5 (Searching)",
        readiness=gates.readiness(20, 3, None, None, None),
        weights=["Score made of technical 70%."],
    )
    title, body = build(d)
    assert title == "Autopilot weekly 2026-W50"
    assert "ahead of the index by 0.70 pts" in body and "behind the index by 1.00 pts" in body
    assert "Ready for real money? 0/4" in body and "How the champion" not in body
    daily = build(SummaryData(**{**d.__dict__, "period": "daily"}))[1]
    assert "Ready for real money" not in daily and "Today:" in daily
    monthly = build(SummaryData(**{**d.__dict__, "period": "monthly"}))[1]
    assert "How the champion weighs things" in monthly


def test_explain_a_machine_learning_model() -> None:
    from stockscreener.autopilot import explain
    from tests.ml_helpers import ml_config

    cfg = ml_config()
    w = explain.weights(cfg)
    assert w["kind"] == "ml"
    assert sum(c["share"] for c in w["categories"]) == pytest.approx(1.0, abs=0.01)
    assert w["signals"] and w["switched_on"] == len(cfg.ml.features)  # type: ignore[union-attr]
    text = " ".join(explain.sentences(cfg))
    assert "machine-learning" in text and "Buy at" in text


def test_runs_fit_between_the_apps_own_jobs() -> None:
    tue_morning = datetime(2026, 12, 8, 9, 0, tzinfo=TORONTO)
    assert plan.fits(tue_morning, 180)  # done by noon
    assert not plan.fits(tue_morning, 8 * 60 + 30)  # would run into the 17:00 jobs
    assert not plan.fits(datetime(2026, 12, 8, 19, 0, tzinfo=TORONTO), 60)  # inside
    late = datetime(2026, 12, 8, 23, 35, tzinfo=TORONTO)
    assert plan.fits(late, 300)  # overnight, after the chain
    sat = datetime(2026, 12, 12, 9, 0, tzinfo=TORONTO)
    assert plan.fits(sat, 120) and not plan.fits(sat, 180)  # Saturday scoring at 11:15
    sun = datetime(2026, 12, 13, 8, 0, tzinfo=TORONTO)
    assert not plan.fits(sun, 180)  # Sunday index-history rebuild at 10:45
    fri_night = datetime(2026, 12, 11, 23, 59, 30, tzinfo=TORONTO)
    assert plan.fits(fri_night, 600)  # into Saturday morning, before 11:15
    assert plan.expected_minutes([]) == pytest.approx(180 * plan.RUN_MARGIN)
    assert plan.expected_minutes([100, 140, 120]) == pytest.approx(120 * plan.RUN_MARGIN)
