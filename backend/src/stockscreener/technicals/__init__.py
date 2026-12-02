"""Technical analysis: indicators, pattern/event detection and normalized signals.

Every calculation here is causal: the value on day t uses only data up to and including
day t (tested in tests/unit/test_technicals.py::test_no_lookahead).
"""
