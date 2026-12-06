"""The bad-market rule only uses index closes up to the decision session: changing the
index after a day can't change any order decided by that day."""

from tests.risk_helpers import DAYS, run, sec, strategy


def test_market_rule_ignores_later_index_prices() -> None:
    n = len(DAYS)
    cut = 45
    index = [100.0 + i * 0.1 for i in range(30)] + [92.0] * (n - 30)
    other = index[: cut + 1] + [200.0 if i % 2 else 50.0 for i in range(n - cut - 1)]
    secs = [sec(1, 80.0), sec(2, 70.0), sec(3, 65.0)]
    rules = strategy(market_filter_days=20)
    a = [o for o in run(secs, rules, index).orders if o.decision_date <= DAYS[cut]]
    b = [o for o in run(secs, rules, other).orders if o.decision_date <= DAYS[cut]]
    assert a == b and any(o.reason == "market" for o in a)
