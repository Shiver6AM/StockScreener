# StockScreener guide content

This file feeds the "How to read this" pop-ups and the Glossary page. Edit freely: each block
starts with an HTML comment header and runs until the next header.

- `section` blocks power the ⓘ pop-ups on the stock page (keys are used in the code).
- `term` blocks are glossary entries. `covers` lists the app's internal names each entry
  explains (indicators `ind:`, events `event:`, candlesticks `candle:`, signals `signal:`,
  metrics `metric:`). A test fails if anything shown in the app isn't covered.

<!-- section: chart.price | title: Price chart -->
### What it shows
Each **candle** is one trading day. The body runs from the open to the close: **green** if the
stock closed higher than it opened, **red** if lower. The thin wicks show the day's high and low.

Optional overlays:
- **Moving averages (SMA 20/50/200)**: the average close over the last 20, 50 or 200 days.
  They smooth out noise and show the trend.
- **Bollinger bands**: a channel two standard deviations around the 20-day average. About 95% of
  closes fall inside it.

**Markers**: solid triangles are chart events (crosses, breakouts, gaps…); hollow triangles are
candlestick patterns. Pointing **up** (below the candle) = bullish; pointing **down** (above) =
bearish. Hover a marker for its name.

### How to read it
- **Trend:** price above a rising 200-day average is generally considered a long-term uptrend;
  below a falling one, a downtrend. The 50-day does the same for the medium term.
- **50 vs 200:** when the 50-day is above the 200-day the medium-term trend is stronger than the
  long-term one (and vice versa).
- **Bollinger bands:** touching the upper band means price is high relative to its recent range,
  not automatically "too high". Narrowing bands (a "squeeze") often come before a big move, in
  either direction.

### Signals to watch for
- **Golden cross** (50-day crosses above 200-day) and **death cross** (below): slow, widely
  watched trend-change signals.
- **Breakouts** above a recent high on **above-average volume** are more convincing than those on
  light volume.
- **Pullbacks to the 50-day or 200-day** in an uptrend: traders often watch whether those
  averages act as support.
- **New 52-week highs**: strength tends to persist in the short term (momentum), even though it
  feels "expensive".

### Pitfalls
- Moving averages **lag**: crosses confirm a move that has already happened.
- In sideways markets, prices criss-cross the averages and produce many false signals.
- No chart pattern predicts the future reliably on its own. Combine with volume, trend and
  fundamentals.

<!-- section: chart.volume | title: Volume -->
### What it shows
The number of shares traded each day. Green bars are days the stock closed above its open, red
bars below.

### How to read it
Volume shows **conviction**. A price move on heavy volume means many participants agreed; a move
on light volume is easier to reverse.

### Signals to watch for
- **Volume spikes** (2.5× the 20-day average or more) often mark news, earnings or the start or
  end of a move.
- **Breakouts with rising volume** are more trustworthy than breakouts on fading volume.
- **Rising price with falling volume** can mean the trend is losing participation.

### Pitfalls
- Volume is naturally higher around earnings, index rebalancing days and option expiries; a spike
  isn't always meaningful.
- Volumes aren't comparable between stocks; compare a stock with its own average.

<!-- section: chart.rsi | title: RSI (Relative Strength Index) -->
### What it shows
A momentum gauge from 0 to 100 based on the size of recent up days versus down days (14 days).

### How to read it
- **Above 70:** "overbought", meaning strong recent buying.
- **Below 30:** "oversold", meaning strong recent selling.
- Around **50** is neutral; staying above 50 is typical of uptrends, below 50 of downtrends.

### Signals to watch for
- **Leaving oversold** (crossing back above 30) and **leaving overbought** (crossing back below
  70): shown as events on the chart. These are *mean-reversion* ideas.
- **Divergence:** price makes a new high but RSI makes a lower high (or the reverse at lows). It
  suggests momentum is fading.

### Pitfalls
- In strong trends RSI can stay above 70 (or below 30) for weeks. "Overbought" is not a sell
  signal by itself.
- The app's RSI *score* treats high RSI as positive momentum; the "leaving oversold/overbought"
  *events* represent the opposite, mean-reversion view. Phase 4 lets you weight the two styles.

<!-- section: chart.macd | title: MACD -->
### What it shows
- **MACD line (blue):** the 12-day minus the 26-day exponential moving average, a measure of
  short-term trend strength.
- **Signal line (orange):** a 9-day average of the MACD line.
- **Histogram (bars):** MACD minus signal. Green above zero, red below.

### How to read it
- MACD **above zero** means the short-term average is above the longer one (upward momentum).
- **Growing bars** mean momentum is strengthening; **shrinking bars** mean it's fading.

### Signals to watch for
- **Bullish cross:** MACD crosses above its signal line. **Bearish cross:** below. Both appear as
  chart events.
- Crosses that happen **far from zero** (very stretched) are more prone to reverse.

### Pitfalls
- MACD lags price, and gives many whipsaw crosses in sideways markets.
- Works best together with the trend (e.g. bullish crosses while above the 200-day).

<!-- section: signals.readings | title: Signal readings -->
### What it shows
Each row is one technical reading for the latest day, translated into a **score from −1
(bearish) to +1 (bullish)**. 🟢 ≥ +0.33, 🔴 ≤ −0.33, ⚪ in between.

### How to read it
- Scores are **trend/momentum** oriented: strength scores positive, weakness negative.
- Groups: **Trend** (moving averages, MACD, ADX), **Momentum** (RSI, stochastic, rate of change),
  **Volatility** (Bollinger position), **Volume** (money flow, on-balance volume),
  **Relative strength** (versus SPY or XIU), **52-week range**.
- Agreement across groups is more meaningful than any single reading.

### Signals to watch for
- Most groups green with **volume** confirming: a broad-based uptrend.
- **Relative strength** turning positive: the stock is starting to beat the market.

### Pitfalls
- These are descriptive readings, not a recommendation. The weighted composite rating arrives in
  Phase 4, where you'll be able to change how much each reading counts.

<!-- section: signals.events | title: Recent events -->
### What it shows
Chart events and candlestick patterns detected in the last 90 days, newest first, plus earnings
surprises and insider cluster buys. 🟢 bullish, 🔴 bearish.

### How to read it
Events are moments when a known pattern occurred. Several bullish events close together (e.g. a
breakout, a volume spike and a MACD cross) carry more weight than one in isolation.

### Pitfalls
Repetitive events (breakouts, 52-week highs) are only counted once per 10 trading days, so a
long rally shows the first one, not every day.

<!-- section: signals.hit_rates | title: How these events played out -->
### What it shows
For each event type, how often in **this stock's own history** the price moved in the event's
direction over the following **10 trading days**, and the average move.

### How to read it
- **Hit rate** above 50% means the event "worked" more often than not for this stock.
- **Times** is the sample size. Fewer than ~10 occurrences is too few to trust.
- **Avg move** shows how big the typical follow-through was (in the event's direction).

### Pitfalls
- This looks backward and uses later prices on purpose. It's a description of the past, **not a
  prediction**, and it's never used inside the model's signals.
- Results in one stock and period may not repeat.

<!-- section: fundamentals | title: Fundamentals -->
### What it shows
The company's business results and valuation, from SEC filings (with exact publication times)
or, for Canadian companies that don't file with the SEC, from Yahoo.

- **TTM** = trailing twelve months: the last four quarters added up.
- **Growth** compares TTM with the year before (or the latest quarter with the same quarter last
  year when history is short).
- **Valuation** uses today's price.

### How to read it
- **vs own 5-yr history** (percentile): 20th means the value is higher than only 20% of the past
  five years. For **P/E and P/S**, a low percentile means **cheaper than usual**.
- **vs sector peers**: where the stock ranks among tracked stocks in the same sector.
- Good quality usually shows as **steady growth, healthy margins, solid ROE and manageable debt**.

### Signals to watch for
- Growth **accelerating** quarter after quarter.
- A good business trading at a **low percentile of its own valuation history**.
- **Free cash flow** consistently positive and growing.

### Pitfalls
- Cheap can be cheap for a reason (shrinking business, one-off profits).
- Banks and insurers: free cash flow, debt/equity and EV/EBITDA are hidden because their cash flows
  and borrowings (deposits, loans) make these ratios misleading.
- Different sectors have very different "normal" valuations, which is why history and sector
  comparisons are shown.

<!-- section: insiders | title: Insider trades -->
### What it shows
Purchases and sales by a company's executives, directors and large shareholders, reported to the
SEC on Form 4 within two business days.

### How to read it
- **Open-market buys** are the meaningful signal: insiders spending their own money.
- **Sales** are much more common and usually routine (diversifying, paying taxes, buying a house).
  **Planned (10b5-1)** sales were scheduled months in advance and say little.
- **Awards, option exercises and tax withholding** are compensation mechanics, not opinions.

### Signals to watch for
- **Cluster buys:** several insiders buying within about a month (shown as an event).
- **Large buys by the CEO or CFO** relative to their existing holdings.
- Heavy **unplanned** selling by several senior insiders.

### Pitfalls
- Only available for companies that file with the SEC; Canadian insider filings (SEDI) aren't
  freely available.
- Insiders can be early by months.

<!-- section: earnings | title: Earnings -->
### What it shows
The next expected earnings date and analyst estimates, and past results versus estimates.

### How to read it
- **Surprise %** = how far reported EPS beat (+) or missed (−) the average analyst estimate.
- Dates marked **~** are estimated (no SEC timestamp, e.g. Canadian-only companies).

### Signals to watch for
- A pattern of **consistent beats**, and especially beats followed by raised guidance.
- **Post-earnings drift:** stocks with big surprises often keep drifting in the surprise's
  direction for weeks.

### Pitfalls
- Prices often move sharply around earnings, in either direction, even on a beat. Many traders
  avoid opening new short-term positions just before an announcement.
- Estimates can be "managed" lower so companies beat them; the size and trend of surprises
  matter more than a single beat.

<!-- section: news | title: News -->
### What it shows
Headlines about this stock from financial news feeds and Yahoo Finance, newest first, each with
a **sentiment** score from −1 (negative) to +1 (positive). The bar chart shows the average
sentiment of the previous 3 days, day by day.

### How to read it
- Sentiment is scored automatically from the headline and summary by a finance-trained language
  model (FinBERT). It reads tone, not facts, and can misread sarcasm or complex stories.
- Tags such as `Earnings beat` or `Analyst downgrade` are detected from the headline wording.
- **Duplicates** (the same story syndicated across sites) are hidden and counted once.
- Stories mentioning many companies (market wraps) count less for each of them.

### Signals to watch for
- A **shift in tone**: sentiment turning from negative to positive (or the reverse) over days.
- **Unusual attention** (much more news than normal) together with clear sentiment.
- Concrete events: guidance changes, upgrades/downgrades, regulatory decisions.

### Pitfalls
- News often follows the price move rather than leading it.
- Headlines can be sensational; one story is weak evidence on its own.
- Coverage depends on the configured sources (see **News sources**); smaller Canadian companies
  get less coverage.

<!-- term: moving_averages | title: Moving averages (SMA, EMA) | group: Trend | covers: ind:sma_20, ind:sma_50, ind:sma_200, ind:ema_12, ind:ema_26, signal:trend.price_vs_sma200, signal:trend.sma50_vs_sma200 -->
The average closing price over a number of days. Simple averages (SMA) weigh each day equally;
exponential averages (EMA) weigh recent days more. Price above a rising 200-day SMA is the
classic definition of a long-term uptrend. The app scores **price vs the 200-day** and **the
50-day vs the 200-day**.

<!-- term: golden_cross | title: Golden cross / death cross | group: Events | covers: event:golden_cross, event:death_cross -->
The 50-day average crossing above (golden) or below (death) the 200-day average. A slow,
widely followed signal of a medium-term trend change.

<!-- term: macd | title: MACD | group: Trend | covers: ind:macd, ind:macd_signal, ind:macd_hist, signal:trend.macd_hist, event:macd_bull_cross, event:macd_bear_cross -->
Moving Average Convergence Divergence: the 12-day EMA minus the 26-day EMA, with a 9-day
signal line. Crosses of the two lines are events; the histogram (difference) is scored in units
of ATR so stocks of any price compare fairly.

<!-- term: adx | title: ADX and directional indicators (+DI, −DI) | group: Trend | covers: ind:adx_14, ind:plus_di_14, ind:minus_di_14, signal:trend.adx -->
ADX measures trend **strength** (not direction) on a 0–100 scale; above ~25 is a strong trend.
+DI and −DI show whether up or down moves dominate. The app's score combines them: strong trend
with +DI on top scores positive.

<!-- term: rsi | title: RSI (Relative Strength Index) | group: Momentum | covers: ind:rsi_14, signal:momentum.rsi14, event:rsi_oversold_exit, event:rsi_overbought_exit -->
Momentum from 0 to 100 over 14 days. Above 70 = overbought, below 30 = oversold. Crossing back
out of those zones is shown as an event (a mean-reversion idea); the RSI score itself treats
strength as positive.

<!-- term: stochastic | title: Stochastic oscillator and Williams %R | group: Momentum | covers: ind:stoch_k, ind:stoch_d, ind:willr_14, signal:momentum.stoch -->
Where today's close sits within the high–low range of the last 14 days (0–100). Above 80 is near
the top of the range, below 20 near the bottom. Williams %R is the same idea on a −100 to 0 scale.

<!-- term: roc | title: Rate of change (ROC) | group: Momentum | covers: ind:roc_20, signal:momentum.roc20 -->
The percentage change in price over the last 20 trading days. +20% or more scores +1.

<!-- term: cci | title: Commodity Channel Index (CCI) | group: Momentum | covers: ind:cci_20 -->
How far the typical price is from its 20-day average, in units of average deviation. Readings
beyond ±100 indicate unusually strong moves.

<!-- term: atr | title: Average True Range (ATR) | group: Volatility | covers: ind:atr_14 -->
The average daily trading range (including gaps) over 14 days, in price units. Used to size
stops and to compare moves across stocks: a 2-ATR move is large for any stock.

<!-- term: bollinger | title: Bollinger bands, %B and bandwidth | group: Volatility | covers: ind:bb_upper, ind:bb_middle, ind:bb_lower, ind:bb_pctb, ind:bb_width, signal:volatility.bb_pctb -->
Bands two standard deviations above and below the 20-day average. **%B** says where the close is
within them (0 = lower band, 1 = upper band); **bandwidth** measures how wide they are. Narrow
bands ("squeeze") often precede big moves.

<!-- term: keltner | title: Keltner channels | group: Volatility | covers: ind:keltner_upper, ind:keltner_lower -->
A channel two ATRs around the 20-day EMA. Similar to Bollinger bands but based on average range
rather than standard deviation.

<!-- term: obv | title: On-balance volume (OBV) | group: Volume | covers: ind:obv, signal:volume.obv_trend -->
A running total that adds a day's volume when the stock closes up and subtracts it when it closes
down. A rising OBV suggests buying pressure. The app scores the 20-day change in OBV relative to
volume traded.

<!-- term: money_flow | title: Accumulation/distribution and Chaikin Money Flow | group: Volume | covers: ind:ad_line, ind:cmf_20, signal:volume.cmf20 -->
Both weigh volume by where the close falls within the day's range: closes near the high count as
buying ("accumulation"), near the low as selling. CMF averages this over 20 days (−1 to +1).

<!-- term: rel_volume | title: Relative volume and volume spikes | group: Volume | covers: ind:rel_volume_20, event:volume_spike -->
Today's volume divided by the average of the previous 20 days. 1.0 is normal; 2.5 or more is
flagged as a **volume spike** (bullish if the stock closed up that day, bearish if down).

<!-- term: range_52w | title: 52-week high/low and range position | group: Range | covers: ind:high_52w, ind:low_52w, ind:range_pos_52w, signal:range.pos52w, event:new_52w_high, event:new_52w_low -->
The highest and lowest closes of the last 252 trading days, and where today's close sits between
them (0 = at the low, 1 = at the high). New highs and lows are events, counted once per 10 days.

<!-- term: breakout | title: Breakout / breakdown | group: Events | covers: event:breakout_20d, event:breakdown_20d -->
A close above the highest high (breakout) or below the lowest low (breakdown) of the previous 20
trading days: price leaving its recent range. More convincing on heavy volume. Counted once per
10 days.

<!-- term: gaps | title: Gap up / gap down | group: Events | covers: event:gap_up, event:gap_down -->
The stock opens at least 2% above the previous day's high (gap up) or below its low (gap down),
usually after news or earnings. Gaps on heavy volume often mark a lasting change in sentiment.

<!-- term: relative_strength | title: Relative strength vs benchmark | group: Relative strength | covers: ind:rs_63, signal:relative.rs63 -->
The stock's return over 63 trading days (about 3 months) minus the return of its market benchmark
(SPY for US stocks, XIU for Canadian), in percentage points. Positive = beating the market.

<!-- term: candle_engulfing | title: Engulfing | group: Candlesticks | covers: candle:engulfing -->
A candle whose body completely covers the previous day's body in the opposite direction. Bullish
after a decline, bearish after a rise.

<!-- term: candle_hammer | title: Hammer and hanging man | group: Candlesticks | covers: candle:hammer, candle:hanging_man -->
A small body with a long lower wick: sellers pushed price down but buyers pulled it back. A
**hammer** after a decline is bullish; the same shape after a rise (**hanging man**) is bearish.

<!-- term: candle_shooting | title: Inverted hammer and shooting star | group: Candlesticks | covers: candle:inverted_hammer, candle:shooting_star -->
A small body with a long upper wick. After a decline (**inverted hammer**) it can hint at a
bottom; after a rise (**shooting star**) it's bearish: buyers failed to hold the highs.

<!-- term: candle_stars | title: Morning star and evening star | group: Candlesticks | covers: candle:morning_star, candle:evening_star -->
Three-candle reversal patterns: a big candle, a small indecisive one, then a big candle the other
way. **Morning star** (bullish) after a decline; **evening star** (bearish) after a rise.

<!-- term: candle_harami | title: Harami | group: Candlesticks | covers: candle:harami -->
A small candle contained within the previous day's large body. Signals hesitation; a possible
reversal that needs confirmation.

<!-- term: candle_piercing | title: Piercing line and dark cloud cover | group: Candlesticks | covers: candle:piercing, candle:dark_cloud_cover -->
Two-candle reversals. **Piercing line**: after a down day, the stock opens lower but closes above
the middle of the previous body (bullish). **Dark cloud cover** is the bearish mirror image.

<!-- term: candle_soldiers | title: Three white soldiers and three black crows | group: Candlesticks | covers: candle:three_white_soldiers, candle:three_black_crows -->
Three strong candles in a row in the same direction, each closing near its extreme. Soldiers are
bullish, crows bearish.

<!-- term: candle_doji | title: Doji | group: Candlesticks | covers: candle:doji -->
Open and close are almost equal: indecision. Neutral on its own, so it isn't drawn on the chart
or counted as bullish or bearish.

<!-- term: ttm | title: TTM, revenue, net income, free cash flow | group: Fundamentals | covers: metric:revenue_ttm, metric:net_income_ttm, metric:fcf_ttm -->
**TTM** (trailing twelve months) adds up the last four quarters. **Revenue** is total sales,
**net income** is profit after all expenses and taxes, **free cash flow** is operating cash flow
minus capital spending: the cash the business actually generates.

<!-- term: growth | title: Revenue and earnings growth | group: Fundamentals | covers: metric:revenue_growth, metric:earnings_growth, signal:fundamental.revenue_growth, signal:fundamental.earnings_growth -->
TTM revenue or net income versus the TTM a year earlier (or latest quarter vs the same quarter
last year when history is short). Scores: +25% revenue growth or +30% earnings growth = +1.

<!-- term: margins | title: Gross, operating and net margin | group: Fundamentals | covers: metric:gross_margin, metric:operating_margin, metric:net_margin, signal:fundamental.net_margin -->
The share of revenue left after the cost of goods (gross), after operating expenses (operating)
and after everything including taxes (net). Higher and stable margins suggest pricing power.
A 20% net margin scores +1.

<!-- term: roe | title: Return on equity (ROE) | group: Fundamentals | covers: metric:roe, signal:fundamental.roe -->
TTM net income divided by average shareholders' equity: how much profit the company makes with
shareholders' money. 15%+ is generally strong; 25% scores +1. Very high ROE can also come from
heavy borrowing or buybacks.

<!-- term: debt_to_equity | title: Debt / equity | group: Fundamentals | covers: metric:debt_to_equity, signal:fundamental.debt_to_equity -->
Total borrowings divided by shareholders' equity. No debt scores +1, 1.5× scores 0, 3× or more −1.
Hidden for banks and insurers, where borrowing (deposits) is the business itself.

<!-- term: valuation | title: Market cap, P/E, P/S, P/B, EV/EBITDA | group: Valuation | covers: metric:market_cap, metric:pe, metric:ps, metric:pb, metric:ev_ebitda, signal:fundamental.pe_vs_history, signal:fundamental.ps_vs_history -->
**Market cap** = share price × shares. **P/E** = market cap ÷ net income (how many years of
current profit you pay for). **P/S** = ÷ revenue, **P/B** = ÷ book value (equity), **EV/EBITDA** =
(market cap + debt − cash) ÷ operating profit before depreciation. The app scores P/E and P/S
against the stock's **own 5-year range**: cheapest = +1, most expensive = −1.

<!-- term: fcf_yield | title: Free-cash-flow yield | group: Valuation | covers: metric:fcf_yield, signal:fundamental.fcf_yield -->
TTM free cash flow divided by market cap: the cash "return" the business generates at today's
price. 8% or more scores +1. Hidden for financial companies.

<!-- term: insider_buying | title: Insider net buying and cluster buys | group: Insiders | covers: signal:insider.net_buying_90d, event:insider_cluster_buy -->
Open-market purchases minus sales by insiders over 90 days (excluding pre-planned 10b5-1 sales),
as a share of the company's market value; 0.05% of market value scores ±1. A **cluster buy** is
two or more insiders buying within 30 days.

<!-- term: earnings_surprise | title: Earnings surprise | group: Earnings | covers: event:earnings_surprise -->
How much reported EPS beat or missed the average analyst estimate, in percent. A 10% beat scores
+1 on the announcement date.

<!-- term: news_sentiment | title: News sentiment (3 and 14 days) | group: News | covers: signal:news.sentiment_3d, signal:news.sentiment_14d -->
The weighted average sentiment (−1 to +1) of news about the stock published in the last 3 or 14
days. Each story counts by how central the stock is to it, the source's and author's weights, and
the model's confidence. Only stories published before each day's close count for that day.

<!-- term: news_buzz | title: News attention (buzz) | group: News | covers: signal:news.buzz -->
The number of stories in the last 3 days compared with the stock's normal pace over the previous
month (1.0 = normal). High attention amplifies the direction of the current sentiment; with
neutral sentiment it scores 0.

<!-- term: news_events | title: News events | group: News | covers: event:news_earnings_beat, event:news_earnings_miss, event:news_guidance_raise, event:news_guidance_cut, event:news_upgrade, event:news_downgrade, event:news_price_target_raise, event:news_price_target_cut, event:news_buyback, event:news_dividend_raise, event:news_dividend_cut, event:news_acquisition, event:news_regulatory_approval, event:news_regulatory_setback, event:news_lawsuit, event:news_executive_change, event:news_layoffs, event:news_offering, event:news_bankruptcy, event:news_recall -->
Events detected from headline wording: earnings beats/misses, guidance raised/cut, analyst
upgrades/downgrades and price-target changes, buybacks, dividend changes, M&A, regulatory
approvals/setbacks, lawsuits and investigations, executive changes, layoffs, share offerings,
bankruptcy risk and recalls. Directional ones (e.g. upgrade +, downgrade −) become signals on the
day they're published; neutral ones (M&A, executive changes, layoffs) are shown as tags only.
