"""Scoring model: model configs, the point-in-time view and the pure `score()` function.

Live scoring, score history and (Phase 5) backtests all call the same `score()`, and it
reads data only through `PointInTimeView`, which hides anything not yet public at `as_of`.
"""
