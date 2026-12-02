# 0006: Backtesting (Phase 5)

**Status:** accepted (Phase 5)

## Same scores as live, rebuilt from full history
Stored signals only cover the last ~400 days (`SIGNAL_HISTORY_DAYS`), so a backtest
(`backtest.history.prepare`) recomputes every technical and fundamental signal from the full
price and filing history with the same functions the nightly jobs use
(`technicals.signals.signal_frame`, `fundamentals.signals.daily_panel` +
`fundamental_signal_frame`). Earnings surprises and news events come from the `signals` table;
news sentiment from the articles. Each session is then scored with the unchanged
`PointInTimeView` + `score()`.

This is only safe because every signal is **causal**: `tests/lookahead/test_signal_causality.py`
computes each signal with and without everything after a cut-off and requires identical values.
Writing it found one leak: fundamentals used a day's Bank of Canada rate, which is published after
the close; `daily_metrics` now uses the previous day's rate. An integration test checks that a
rebuilt score equals the live (stored-signal) score on the same day.

## Simulation (`backtest.simulate`)
- Decide at a session's close with that day's scores; fill at the **next session's open** (sells
  first, then buys). Stops and profit targets are checked against the day's range; a gap through
  the stop fills at the open.
- Long only, equal weight (portfolio value ÷ max positions, capped by cash), fractional shares.
- Prices are dividend-adjusted (total return); the adjustment factor uses later dividends, but it
  scales all earlier prices equally, so returns and every signal are unaffected (tested).
- Cash in the base currency (CAD or USD). Foreign stocks convert at the previous business day's
  Bank of Canada rate, plus an optional conversion fee. Costs: commission, slippage (bps), FX fee.
- A held stock with no price for 5 sessions in a row is closed at its last price ("no_data"),
  decided only after those 5 sessions (no peeking at the delisting).
- Positions still open at the end are valued at the last close (no exit costs).

## Universe and survivorship
S&P 500 members are only eligible between their published join date and the date they left
(`universe_members`). TSX 60 join dates aren't published, so today's members are used throughout.
Companies that left before we started tracking can't be recovered from free data: every report
says so, with the likely direction of the bias.

## Reports (`backtest.report`)
Metrics (CAGR, Sharpe, Sortino, max drawdown, Calmar, win rate, profit factor, exposure,
turnover, beta/alpha vs SPY or XIU in the base currency), equity and drawdown curves, year by
year, an earlier/later (in-/out-of-sample) split, attribution (information coefficient of the
composite, each category and group; average excess return by rating; trades by main driver),
data coverage per year and category, and warnings: too few trades, results fading out of sample,
model version saved after the start (tuned on the test period), many runs on the same period
(multiple testing), missing news/fundamentals, one trade making most of the profit.

Other modes: **event study** (average return after an event, bought at the next open, vs the
benchmark, split bullish/bearish) and **time machine** (the screener at a past close and what
followed). True walk-forward re-optimisation doesn't apply to hand-set weights; the split and
the per-year table are the honest substitute.

## Running
`backtest_runs` stores the request, a copy of the model config, status/progress and the JSON
report. An ARQ job (`backtest_job`) runs one at a time per worker, loading stocks in batches of 25
and scoring them in `BACKTEST_WORKERS` processes (spawn). Measured: S&P 500 × 5 years
(~620k stock-days) in ~2 minutes with 2 processes. Runs interrupted by a restart are re-queued.
