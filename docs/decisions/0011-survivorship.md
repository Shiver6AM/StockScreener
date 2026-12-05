# 0011: Survivorship fix: past S&P 500 members and their prices (R7)

**Status:** accepted (2026-12-05)

## Why
Backtests, research and the optimizer only knew today's S&P 500 members (with their join
dates). Companies that left the index (often after doing badly: Lehman, Washington Mutual,
…) were missing, which flatters every year before the app started tracking, more so the
further back you go (`docs/MODEL_OPTIMIZATION.md` §4b). The owner approved R7 on 2026-12-05.

## Membership
Sources (both free):
- **fja05680/sp500** on GitHub (MIT licence): the complete member list on every date the
  index changed, from 1996 to its last update (about every few months).
- **Wikipedia, "Historical components of the S&P 500"** (CC BY-SA): the change table moved
  there from the main list in August 2026. It has effective dates and company names but is a
  "selected" list (few rows before 2011), so it's used only after the CSV's last date and
  for names.

`survivorship.build_runs` turns the snapshots into runs (joined, left) per ticker and rolls
them forward with the later changes. `merge_renames` joins ticker changes onto one company
(FB → META, ANTM → ELV, …): when a current member's published "date added" is well before its
run in the history, and exactly one ticker left the day that run started having joined
around that "date added". A leftover pair (one stale open run, one current member with no
run) is also treated as a ticker change. Ambiguous cases are left alone; a missed rename
shows up as a coverage gap, not as wrong data.

Storage: `universe_members.source` is "sync" (the weekly list sync, unchanged) or "history"
(closed runs from the import, deleted and rebuilt on each weekly import). Current members
keep their sync row, with its start corrected from the history. Former members become
ordinary `securities` rows; the daily jobs don't track them (no open membership).

## Prices of former members
`backfill_prices` (nightly until done): Yahoo first in batches (many former members still
trade elsewhere), then Tiingo, which keeps delisted tickers, one symbol at a time. Tiingo's
free tier allows about 50 requests an hour and 500 different symbols a month, so the backfill
spaces requests 75 s apart and stops at `BACKFILL_TIINGO_MONTHLY` (400) symbols a month and
`BACKFILL_TIINGO_PER_RUN` (40) a night. Prices are kept only if they cover at least half the
sessions the company was in the index (so a ticker now used by another company isn't taken
for the old one). A last bar more than 30 days old sets `delisted_on`.

`TIINGO_API_KEY` used to make Tiingo the main daily US source, which the free tier can't
sustain for 500 stocks. That now needs `TIINGO_DAILY=true`; by default the key is only used
for this backfill.

A held stock whose prices stop is closed at its last price after five sessions (the
simulator's existing rule). That's right for buyouts and approximate for bankruptcies.

## Coverage per year
`load_coverage` measures, on the first of each month, how many S&P 500 members there were and
how many have prices that day, averaged per year. Backtests (Data coverage tab and notes),
research runs and optimizer runs (summary, report and warnings) show it. Years under 95% get
a warning; they are not excluded automatically.

## Limits
- Fundamentals: the SEC mapping only knows current tickers, so most former members have
  prices and technical signals but no fundamentals (lower confidence, scored on technicals).
- The TSX 60 has no free membership history; it still uses today's members, with a warning.
- Research and optimizer runs on the S&P 500 now include several hundred more stocks over
  20 years: expect them to take longer.
