# 0012: New signals (R3) and how new signals join saved models

**Status:** accepted (2026-12-05)

## Why
The research review (`docs/MODEL_OPTIMIZATION.md` §2) found the model missing the
best-documented effects: 12-month momentum, short-term reversal, valuation against sector
peers, gross profitability, and the difference between routine and opportunistic insider
trades. The owner approved R3 on 2026-12-05. Analyst estimate revisions wait until the R1
snapshots have a year or more of history.

## The signals
| Signal | Group | Reading | Score |
|---|---|---|---|
| `longmom.ret_12_1` | 12-month momentum (new, technical) | price change from 252 to 21 sessions ago, % | +40% = +1 |
| `reversal.ret_21` | Short-term reversal (new, technical) | last 21 sessions, % | −15% = +1 (sign flipped) |
| `fundamental.gross_profitability` | Profitability | gross profit TTM / total assets | 40% = +1, 15% = 0, −10% = −1; blank for banks/insurers |
| `fundamental.value_vs_sector` | Valuation | average within-sector percentile of earnings yield (profitable only) and sales yield, same day, ≥5 peers | cheapest +1 … dearest −1 |
| `insider.opportunistic_90d` | Insiders | net buying (as `insider.net_buying_90d`) without routine traders | 0.05% of market value = ±1 |

Momentum and reversal get their own groups because they point in opposite directions; the
research kit and optimizer judge them separately. A trade is *routine* when the same insider
traded in the same calendar month in each of the three previous years (Cohen, Malloy &
Pomorski 2012), counting only trades public before it. Insiders with shorter histories count
as opportunistic. `INSIDER_HISTORY_DAYS` now defaults to 4 years; `securities.insider_history_from`
records how far back Form 4s were requested, so a longer window fetches the skipped older
filings once (as far back as SEC's recent-filings list goes).

## Valuation vs sector peers is cross-sectional
Every other signal is computed one stock at a time; this one needs all stocks' valuations on
the day. It's computed from each stock's point-in-time daily panel and **stored**:
- nightly (`sec_daily` → `store_recent`): the last 30 days, peers = tracked stocks;
- weekly (`sector_history`, Sundays, `stockscreener data sector-history`): the full history,
  peers = every stock with financial data, including former index members.
Stored rows have `available_at` = that session's close and are kept for the full history.
Backtests, research and the optimizer read them through `load_inputs` like earnings events,
so live and historical scoring see the same values. Yahoo sector names are mapped to GICS
names so US and Canadian peers aren't split.

Technical recomputes used to delete every stored signal of a stock (also fundamental, news
and these rows). They now delete only technical signal types.

## Saved models keep scoring as before
`ModelConfig.schema_version` is now 2, and catalog groups and signals carry `added_in`. A model
saved at an older version gets every newer group and signal written in at weight 0 when it's
loaded (a config without a version counts as version 1), so it scores exactly as before and
the model editor shows the new signals at 0 for the owner to switch on. The API returns the
upgraded config, so saving from the editor doesn't switch them on by accident. Configs at the
current version follow the old rule (an unlisted signal has weight 1). The default profiles
(templates for new models) use the new signals: Long-term leans on 12-month momentum, sector
valuation, gross profitability and opportunistic insiders; Swing gives reversal and momentum
small weights.

## Look-ahead
The technical and fundamental causality tests cover the new signals (with routine and
late-reported insider trades added), and a new test checks that a day's sector rank doesn't
change when later days are cut off or altered.
