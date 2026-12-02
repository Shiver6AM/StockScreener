from datetime import UTC, datetime

from stockscreener.resources import percentile, summarize


def test_percentile_nearest_rank() -> None:
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 95) == 95.0
    assert percentile(values, 100) == 100.0
    assert percentile([7.0], 95) == 7.0


def test_summarize_empty() -> None:
    s = summarize([], [], None)
    assert s.samples == 0
    assert not s.at_risk


def test_at_risk_only_when_cpu_and_memory_both_low() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    low, high = [5.0] * 100, [60.0] * 100
    assert summarize(low, low, start, min_samples=50).at_risk
    assert not summarize(low, high, start, min_samples=50).at_risk  # memory keeps it non-idle
    assert not summarize(high, low, start, min_samples=50).at_risk


def test_no_verdict_without_enough_data() -> None:
    s = summarize([5.0] * 10, [5.0] * 10, None, min_samples=50)
    assert not s.enough_data
    assert not s.at_risk


def test_summary_values() -> None:
    s = summarize([10.0, 20.0, 90.0], [40.0, 50.0, 60.0], None)
    assert s.samples == 3
    assert s.cpu_p95 == 90.0
    assert s.mem_avg == 50.0
