# 0003: Fundamentals, insider trades and earnings (Phase 2)

**Status:** accepted (Phase 2)

## Sources
- **SEC EDGAR** (free, official): XBRL company facts (financial statements), the filing list (with EDGAR acceptance timestamps), Form 4 insider trades, 8-K item 2.02 earnings releases, and the ticker→CIK list. Requests carry `SEC_USER_AGENT` (the SEC requires a contact) and stay under 7 requests/second (limit 10).
- **Yahoo Finance** (yfinance): upcoming earnings date and estimates, the last 4 quarters' EPS actual vs estimate, and financial statements (5 quarters / 4–5 years) for companies that don't file with the SEC (most TSX-only issuers).
- **Not used:** Finnhub (needs a key) and Yahoo's earnings-calendar web page (not an API).

## Point-in-time rules
- Each fact keeps the time it became public: the EDGAR acceptance time, interpreted as US Eastern wall-clock (if it were really UTC, that only delays availability, so it's never look-ahead). When unknown, the end of the filing date (Eastern) is used.
- Restatements are stored as new versions. The original value stays visible for dates before the restatement.
- Derived quarters (from year-to-date or annual figures) become available only when their latest input was published.
- Yahoo statement dates are estimated (+45 days after quarter end, +90 after fiscal year end) and flagged `date_estimated`. Yahoo-only earnings dates are likewise estimated and shown with "~".
- A filing accepted after the 16:00 close first affects the next session (signals compare `available_at` to the session close).

## Metrics and signals
- TTM sums of 4 consecutive quarters (falling back to the latest fiscal year). Growth is TTM vs prior-year TTM, falling back to latest quarter vs the same quarter a year earlier when history is short.
- Valuation uses net income (not EPS) and diluted weighted shares, with prices converted to the reporting currency using point-in-time Bank of Canada USD/CAD.
- Valuation signals compare P/E and P/S with the stock's own 5-year history (sectors have different normal levels). Sector percentiles are shown in the UI, computed on request.
- Financial companies (banks, insurers): free cash flow, debt/equity and EV/EBITDA are hidden. Their cash flows and borrowings make these ratios misleading.
- Insider signal: net open-market buying (code P minus S, excluding 10b5-1 planned sales) over 90 days as a share of market cap. Cluster-buy event: 2+ insiders buying within 30 days. Form 4s where the company is the reporting owner (not the issuer) are skipped.

## Matching TSX companies to SEC filers
- Same base ticker on a US exchange **and** a matching company name, else a strong name match. Required because short tickers collide across borders (TSX L = Loblaw vs NYSE L = Loews; TSX T = Telus vs NYSE T = AT&T).

## Known limits
- Canadian insider trades (SEDI) aren't available for free.
- EPS surprise history covers ~4 recent quarters (Yahoo). Older announcements only have dates.
- Tests use synthetic SEC fixtures in the exact EDGAR formats. The first live SEC run happens on the server.
