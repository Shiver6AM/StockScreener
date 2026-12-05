# 0002: Market data choices in Phase 1

**Status:** accepted (Phase 1)

## Prices
- **Yahoo Finance (via `yfinance`) is the default source for US and TSX daily bars.** It's unofficial: requests are batched (40 symbols), spaced out, retried, and isolated behind `PriceProvider`.
- **Tiingo** is used for US stocks only when `TIINGO_API_KEY` is set (free key), with Yahoo as fallback.
- **Alpha Vantage was not implemented.** Its free tier gives ~25 requests/day and only unadjusted daily data without split information, so it can't serve as a reliable fallback for split-adjusted history. It can be added behind the same interface later if a use appears.
- **Storage:** split-adjusted OHLCV, plus the dividend and split ratio on their ex-dates. Dividend-adjusted (total-return) closes are computed on read (`prices.with_adjusted_close`), so dividends never require re-downloading history. A new split, or a >0.5% change in an overlapping close, triggers a full re-fetch for that security.

## Index membership
- From Wikipedia (MediaWiki API, CC BY-SA), refreshed weekly, with retries on HTTP 429.
- The S&P 500 page lists current members with their "date added", but **no longer lists removed members**. History therefore starts complete only from our first sync. Stocks that left the index earlier are missing: a known survivorship bias, to be surfaced in backtests (Phase 5).
- Membership changes close the old row (`valid_to`) instead of deleting it.
- *Update (R7, ADR 0011):* past members since 1996 are now rebuilt from other free sources, and `TIINGO_API_KEY` alone no longer makes Tiingo the daily source (`TIINGO_DAILY=true` does).

## Markets and symbols
- `securities.exchange` (MIC) was replaced by `securities.market` (`US` / `TSX`). NYSE and NASDAQ share a calendar, and per-listing exchange codes weren't available from free sources.
- Stored symbols have no suffix (`RY`, `BRK.B`). The display form adds `.TO` for TSX. Provider-specific forms (e.g. Yahoo `BRK-B`, `BBD-B.TO`) are derived in `markets.py`.
- Calendars come from `exchange_calendars` (XNYS, XTSE). The last completed session is the most recent session whose close was at least 30 minutes ago.

## Technical signals
- Standard indicators and candlestick patterns come from TA-Lib (arm64 wheels available). Relative strength, CMF, 52-week range and relative volume are computed in Polars.
- All signals are causal. A unit test checks that values on day *t* don't change when later data is appended.
- Continuous signals are momentum/trend oriented (score −1..+1). Mean-reversion ideas (RSI leaving oversold/overbought) are separate events, so the Phase 4 model can weight the two styles independently.
- `signals.available_at` = the session's close time. Phase 4 scoring must filter on it.
- Event "hit rates" use future prices by design. They're descriptive only and never feed scoring.
