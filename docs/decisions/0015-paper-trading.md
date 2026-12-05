# 0015: Paper trading, portfolio view and trade journal (Phase 7, part 2)

**Status:** accepted (2026-12-05)

## Why
Phase 7 lists a portfolio view with sell-signal flags, a `PaperBroker` paper-trading mode that
runs a chosen model forward, and a trade journal. The owner chose to keep their real
portfolio out of the app, so the TD/Wealthsimple CSV import is skipped. The portfolio view
covers paper accounts only.

## Design
- **Pure engine** (`paper/engine.py`): `run_session` processes one trading day and
  `decide` makes the model's choices at the close. They use the same order of events as the
  Backtest Lab's `simulate`:
  1. Corporate actions: splits rescale holdings; dividends are paid as cash.
  2. Fills at the open, sells first. Only orders placed **before** that open fill; an order
     placed during the day waits for the next open.
  3. Stops and profit targets, checked against the day's high and low (auto accounts).
  4. Holdings are valued at the close.
  5. Auto accounts decide at the close using that day's scores; their orders fill at the
     next open.
  - Slot sizing, cooldowns and rebalancing match the backtest:
    - each new buy gets `min(previous equity / max_positions, cash)`;
    - a sold stock can't be bought again until `k - last_exit > cooldown`;
    - new buys are only looked for on sessions where `k % rebalance_every == 0`.
  - Whole shares are bought unless the account allows fractional shares.
- **Strategy reuse.** Auto accounts store a `backtest.config.StrategyConfig` in
  `paper_accounts.strategy`, and the UI shows the same rule inputs as the Backtest Lab.
  Decisions use the stored nightly `scores` of the model's latest version. Nothing is
  re-scored, so `score()` is unchanged.
- **Currencies (rule 3).**
  - Each account holds cash in CAD or USD.
  - A trade in the other currency converts at the Bank of Canada rate known at the fill
    time (`FxTable`), plus an optional conversion fee.
  - Valuations use the rate known at that day's close.
  - If no rate is known yet, the order is rejected; nothing is silently mixed.
- **Session runner** (`paper/service.process_account`):
  - Walks the sessions after `processed_through` for the markets the account touches (US
    and/or TSX).
  - Stops at a day whose close (plus 30 minutes) hasn't passed, or whose bars aren't stored
    yet. After 4 days without bars it processes the day anyway: holdings keep their last
    price and orders wait for the next session.
  - For auto accounts it also waits for that day's scores. A day that was never scored
    makes no new decisions.
  - Positions, cash, `sessions_done` and `last_exit` are saved after each run.
- **Tables:**
  - `paper_accounts` (user-scoped, rule 7);
  - `paper_positions`;
  - `paper_orders`: orders plus account events. Stop and target sells are auto orders, and
    dividends use `side = 'dividend'`;
  - `paper_equity`: one row per session;
  - `journal_entries`: the user's notes. A note written with an order becomes a `trade`
    entry. Model trades get an `auto` entry with the score, rating and top drivers.
- **Jobs:**
  - `paper_trading` is queued after `score_universe_job` and then queues `evaluate_alerts`.
  - Cron fallbacks run at 23:05 on weekdays and 12:35 on Saturdays (Toronto time).
  - CLI: `stockscreener data paper`.
  - "Update now" on the page runs one account straight away.
- **Portfolio view.**
  - Positions are valued at the latest stored close and today's rate.
  - Each position shows the latest public rating from the account's model, or the user's
    default model.
  - A holding is flagged 🚩 when that rating is one of the account's exit ratings (Sell or
    Strong Sell for manual accounts).
  - Performance compares the account with SPY and XIU bought on day one, converted to the
    account's currency.

## Look-ahead
`tests/lookahead/test_paper_pit.py` checks:
- no fill at or before the order's own open;
- the FX rate used is the one known at the fill;
- decisions use only the scores they are given.

`tests/integration/test_paper_flow.py` checks that a score made public after the close is
never used for that day's decisions.

## Not done
- No real broker. Nothing here can place a real order (rule 8).
- No alert kind for paper fills or holding sell signals yet. The portfolio page shows the
  flags. An alert rule can be added later with the alerts engine.
- No limit or stop orders entered by hand: only market orders at the next open.
