# StockScreener guide content

This file feeds the "How to read this" pop-ups and the Glossary page. Edit freely: each block
starts with an HTML comment header and runs until the next header.

Writing style: plain words first, then the proper term in context ("…this is called
*overbought*"), so readers can both understand the idea and recognise the term elsewhere.

- `section` blocks power the ⓘ pop-ups on the stock page (keys are used in the code).
- `term` blocks are glossary entries. `covers` lists the app's internal names each entry
  explains (indicators `ind:`, events `event:`, candlesticks `candle:`, signals `signal:`,
  metrics `metric:`). A test fails if anything shown in the app isn't covered.
- A line containing only `[[visual:name]]` inserts an example chart (see `guide_visuals.py`).
  Example charts use made-up data to show a pattern clearly.

<!-- section: chart.price | title: Price chart -->
### What you're looking at
Each little bar is one trading day. Its thick part shows where the price **started and ended**
the day; the thin lines above and below show the **highest and lowest** price it reached. Green
means the stock ended the day higher than it started, red means lower. These bars are called
*candles* (or *candlesticks*).

[[visual:candle_anatomy]]

The smooth lines you can switch on are **averages of the last 20, 50 or 200 days' closing
prices**. They iron out day-to-day noise so you can see the direction of travel. They're called
*moving averages* (SMA 20/50/200). The 200-day line shows the long-term direction, the 50-day the
medium-term one.

[[visual:trend_averages]]

The little triangles mark moments worth noticing. **Solid** triangles are price events (for
example the stock breaking out of its recent range); **hollow** ones are candle shapes that
traders read as hints. Pointing **up** = a hopeful sign, pointing **down** = a warning sign.
Hover over one to see what it is.

### How to read it
- **Is the stock generally going up or down?** If the price stays above a 200-day line that is
  itself rising, the stock is in a long-term *uptrend*. Below a falling 200-day line, a
  *downtrend*.
- **Is the recent direction stronger or weaker than the long-term one?** When the 50-day line is
  above the 200-day line, the last few months have been stronger than the last year.

### What to look for
- **The 50-day line crossing the 200-day line.** Crossing above is a slow but widely watched sign
  that the trend is turning up (a *golden cross*); crossing below is the opposite (a *death
  cross*).

[[visual:golden_cross]]

- **The price escaping its recent range.** Closing above the highest point of the last few weeks
  is a *breakout*; it's more believable when lots of shares change hands that day (see Volume).
- **Quiet periods.** With Bollinger bands switched on (an envelope around the price), bands that
  pinch together mean the stock has gone unusually calm, which often comes before a big move,
  up or down. This is called a *squeeze*.

[[visual:bollinger_squeeze]]

- **New 52-week highs.** Counter-intuitively, stocks hitting new highs often keep going for a
  while (this tendency is called *momentum*).

### Watch out for
- Averages describe the past, so their crosses always come **after** the move has started.
- When a stock is going sideways, the price keeps crossing its averages and produces lots of
  false signals.
- No single shape or line predicts the future on its own. Look for several signs agreeing, and
  check the business itself (Fundamentals tab).

<!-- section: chart.volume | title: Volume -->
### What you're looking at
How many shares changed hands each day (*volume*). Green bars are days the stock ended higher than
it started, red bars lower.

### How to read it
Volume tells you **how many people cared**. A big price move on heavy trading means lots of
buyers (or sellers) agreed; the same move on light trading is easier to reverse.

[[visual:breakout_volume]]

### What to look for
- **Sudden bursts of trading**, 2.5 times normal or more (marked as a *volume spike*). They often
  come with news or earnings, or at the start or end of a move.
- **A breakout with a surge in trading** is more convincing than one on quiet trading.
- **Price rising while trading dries up** can mean fewer people are buying into the rise.

### Watch out for
- Trading is naturally heavier around earnings and certain calendar days, so not every burst
  means something.
- Compare a stock's volume with **its own** usual level, never with another stock's.

<!-- section: chart.rsi | title: RSI (Relative Strength Index) -->
### What you're looking at
A gauge from 0 to 100 showing **how strongly the stock has been bought or sold over about the
last three weeks**. It's called the *RSI* (Relative Strength Index).

[[visual:rsi_zones]]

### How to read it
- **Above 70:** buyers have been in strong control lately. Traders call this *overbought*:
  the stock may be due for a breather.
- **Below 30:** sellers have been in strong control. This is called *oversold*: the selling may
  be overdone.
- **Around 50:** balanced. Stocks in a healthy uptrend tend to stay above 50; in a downtrend,
  below.

### What to look for
- **Climbing back above 30** (or falling back below 70). It suggests the heavy selling (or
  buying) is easing. The chart marks these as events.
- **Price and RSI disagreeing.** If the price makes a new high but RSI makes a lower high, the
  push behind the rise is fading. This is called *divergence*.

[[visual:rsi_divergence]]

### Watch out for
- In a strong rally RSI can stay above 70 for weeks. "Overbought" doesn't mean "sell now".
- The app's RSI **score** treats a high RSI as good (strength), while the "climbing back above
  30" **event** looks for bounces after a fall. They're two different styles; in Phase 4 you'll
  choose how much each counts.

<!-- section: chart.macd | title: MACD -->
### What you're looking at
Two lines that track **whether the stock's recent movement is speeding up or slowing down**:
- the blue line reacts quickly to recent prices (the *MACD line*),
- the orange line is a slower, smoothed copy of it (the *signal line*),
- the bars show **the gap between them** (the *histogram*): green when the fast line is above,
  red when below.

[[visual:macd_cross]]

### How to read it
- **Fast line above zero:** prices have been rising faster lately than over the past month or so.
- **Bars getting taller:** the move is gaining strength. **Bars shrinking:** it's losing steam.

### What to look for
- **The fast line crossing above the slow line:** momentum turning up (a *bullish crossover*).
  Crossing below is the opposite (*bearish crossover*). The chart marks both.
- Crosses work best in the direction of the bigger trend, for example an upward cross while the
  price is above its 200-day average.

### Watch out for
- MACD reacts after prices move, and in sideways markets it crosses back and forth a lot.

<!-- section: signals.readings | title: Signal readings -->
### What you're looking at
Each row takes one of the chart measures and turns it into a simple score from **−1 (bad sign)
to +1 (good sign)**: 🟢 good, ⚪ neutral, 🔴 bad.

[[visual:score_scale]]

### How to read it
- Rows are grouped by what they measure: **Trend** (which way the stock is heading), **Momentum**
  (how fast), **Volatility** (where the price sits within its normal swings), **Volume** (whether
  buying or selling dominates), **Relative strength** (how it's doing compared with the whole
  market) and the **52-week range** (how close it is to its yearly high or low).
- These scores reward **strength**: a stock that is rising scores well.
- **Many rows agreeing** matters more than any single row.

### What to look for
- Most rows green, including Volume: a broad, well-supported rise.
- Relative strength turning green: the stock has started beating the market.

### Watch out for
- These are readings, not a recommendation. The overall rating, with your own weights for each
  reading, comes in Phase 4.

<!-- section: signals.events | title: Recent events -->
### What you're looking at
Notable moments in the last 90 days, newest first: chart events (like breakouts or crosses),
candle shapes, earnings surprises, insider buying and news events. 🟢 hopeful sign, 🔴 warning
sign.

### How to read it
One event on its own is weak evidence. **Several hopeful events close together** (say a breakout,
a surge in trading and a momentum cross in the same week) carry more weight.

### Watch out for
Events that tend to repeat day after day during a rally (breakouts, new highs) are only counted
once per 10 trading days, so a long rally shows the first one, not every day.

<!-- section: signals.hit_rates | title: How these events played out -->
### What you're looking at
For each type of event, **how often the price moved the way the event suggested over the next 10
trading days**, looking back over this stock's own history, and how big the move was on average.

[[visual:hit_rate]]

### How to read it
- **Hit rate above 50%** means that event pointed the right way more often than not for this
  stock.
- **Times** is how often it happened. Under about 10 times is too few to trust.

### Watch out for
- This looks backwards on purpose (it uses later prices), so it only describes the past. It's
  **not** a prediction, and the app never uses it inside its signals.

<!-- section: fundamentals | title: Fundamentals -->
### What you're looking at
How the **business** is doing, and how expensive the stock is compared with that. The figures come
from official SEC filings (with the exact time they were published) or, for Canadian companies
that don't file with the SEC, from Yahoo.

- Most figures cover the **last four quarters added together**, called *trailing twelve months*
  or *TTM*. That smooths out seasonal ups and downs.
- **Growth** compares the last twelve months with the twelve months before.
- **Valuation** (how much you pay for the business) uses today's share price.

### How to read it
- **"vs own 5-yr history"** shows how today's number compares with the company's own last five
  years. For example "20th" means it's higher than only 20% of those days. For **P/E and P/S**
  (price compared with profits or sales) a **low** number means the stock is **cheaper than
  usual**.

[[visual:valuation_history]]

- **"vs sector peers"** compares it with similar companies we track.
- A healthy business usually shows **steady growth, good profit margins, a solid return on
  shareholders' money and debt it can handle**.

### What to look for
- Growth **speeding up** quarter after quarter.
- A good business whose share price is **cheap compared with its own history**.
- **Free cash flow** (cash left after running and investing in the business) that is positive and
  growing.

### Watch out for
- Cheap can be cheap for a reason: shrinking sales, or one-off profits.
- For banks and insurers some ratios (free cash flow, debt/equity, EV/EBITDA) are hidden, because
  deposits and loans make them misleading.
- "Normal" valuations differ a lot between industries, which is why the comparisons matter more
  than the raw numbers.

<!-- section: insiders | title: Insider trades -->
### What you're looking at
Purchases and sales of the company's shares by its own **executives, directors and big
shareholders** (*insiders*). They must report them to the SEC within two business days, on a
form called *Form 4*.

### How to read it
- **Buying shares on the open market with their own money** is the meaningful part: they expect
  the price to rise.
- **Selling** is far more common and usually ordinary (paying taxes, buying a house, spreading out
  their savings). Sales marked **planned** were scheduled months in advance under an official
  *10b5-1 plan*, so they say little.
- Rows like awards, option exercises and tax withholding are just pay mechanics, not opinions.

### What to look for
- **Several insiders buying around the same time** (called a *cluster buy*; the app marks it as an
  event).

[[visual:insider_cluster]]

- **Large purchases by the CEO or CFO** compared with what they already own.
- Heavy **unplanned** selling by several senior people.

### Watch out for
- Only available for companies that report to the SEC. Canadian insider filings (on *SEDI*) aren't
  freely available.
- Insiders can be early by months.

<!-- section: earnings | title: Earnings -->
### What you're looking at
When the company next reports its results, what analysts expect, and how past results compared
with expectations.

### How to read it
- Companies report their profit per share (*earnings per share*, or *EPS*) every quarter.
  Analysts publish estimates beforehand.
- **Surprise %** is how far the actual result landed above (a *beat*) or below (a *miss*) the
  average estimate.

[[visual:earnings_surprise]]

- Dates marked **~** are estimates (no official timestamp was available).

### What to look for
- A habit of **beating** estimates, especially when the company also raises its forecasts.
- After a big surprise, prices often **keep drifting the same way for weeks** (called
  *post-earnings drift*).

### Watch out for
- Prices can jump or drop sharply on results day, even on a beat. Many traders avoid opening new
  short-term positions right before results.
- Companies sometimes steer estimates low so they can beat them; the size and trend of surprises
  matter more than any single beat.

<!-- section: news | title: News -->
### What you're looking at
Recent headlines about this stock from financial news sites and Yahoo Finance. Each gets a **mood
score from −1 (negative) to +1 (positive)** (its *sentiment*). The bar chart shows the average
mood of the previous three days, day by day.

[[visual:news_sentiment]]

### How to read it
- The mood score is worked out automatically by a finance-trained language model (*FinBERT*). It
  reads the tone of the wording, not the facts, so it can misjudge sarcasm or complicated stories.
- Labels like `Earnings beat` or `Analyst downgrade` are spotted from the headline's wording.
- When many sites carry the same story, it's shown and counted **once**.
- Round-up stories that mention many companies count less for each of them.

### What to look for
- **A change in mood** over several days, from negative to positive or the reverse.
- **Much more news than usual** together with a clear mood.
- Concrete events: forecasts raised or cut, analyst upgrades or downgrades, regulators' decisions.

### Watch out for
- News often follows the price move instead of leading it.
- Headlines can be sensational; one story is weak evidence.
- Smaller (especially Canadian) companies get less coverage. You can add sources on the **News
  sources** page.

<!-- section: social | title: Social -->
### What you're looking at
Recent **Reddit posts** about this stock, from investing communities such as r/stocks,
r/investing, r/wallstreetbets, r/SecurityAnalysis and r/CanadianInvestor. Each post gets a
**tone from −1 (bearish) to +1 (bullish)**, worked out the same way as for news. The bar chart
shows the average tone of the previous three days.

### How to read it
- Not every account counts the same. Each account (and each community) has a **track record**:
  how often its bullish or bearish posts were followed by the stock beating or lagging the market
  over the next week. Good records count up to twice as much, poor ones as little as a quarter.
  New accounts start at normal weight.
- Posts get **warnings** (⚠️) for signs of spam or hype: a brand-new account, very low karma, pump
  wording ("to the moon", "load up"), a title in capitals, many tickers at once, or a near-copy of
  another account's post. Posts with several warnings are **ignored**; others count less.
- A **pump warning** appears when chatter suddenly jumps well above normal, mostly from flagged
  posts or poor-record accounts, while the tone is bullish. It pulls the score down.
- Small companies (under about $300 million, adjustable by the admin) get **no social signals**:
  that's where coordinated hype is easiest.

### What to look for
- A **change in tone** that holds over several days, backed by accounts with good records.
- Chatter much higher than usual, together with news or a price move that explains it.

### Watch out for
- Reddit reacts to price moves more often than it predicts them.
- A crowd can be loud and wrong; treat social as a weak signal next to the chart and the finances.
- Without Reddit API keys the app reads Reddit's public feeds, which don't show votes or account
  age, so fewer spam checks run.

<!-- section: social.page | title: Social page -->
### What you're looking at
Three tabs: **Recent posts** about tracked stocks, the **Leaderboard** of accounts and communities
by track record, and the **Communities** the app reads.

### How to read it
- **Track record** is the share of an account's clear bullish or bearish calls that turned out
  right over the next 5 trading days, compared with the market (S&P 500 for US stocks, TSX 60 for
  Canadian ones). It's pulled toward 50% for accounts with few calls, so a lucky streak of three
  doesn't put anyone on top. It's recomputed every Sunday.
- **Weight used** is how much the account counts in the social signals: from its track record, or
  the admin's override.
- Admins can **mute** an account (its posts are ignored), set an **override** weight, switch
  communities on or off, change their weight, or add a subreddit.

### Watch out for
- A good record over a few dozen calls can still be luck.
- Past posts keep the weight known when they were made, so a backtest never uses a record that
  was only known later.

<!-- section: alerts | title: Alerts -->
### What you're looking at
Messages sent to **your own Discord channel** when something happens to a stock on your
watchlists. Four tabs: the **Rules** that decide what to tell you, the **History** of alerts, the
**Delivery settings** (webhook, quiet hours, limits) and a preview of the **Daily briefing**.

### How to read it
- **Rules**: each rule watches one watchlist, or all of them. You can be alerted when:
  - a stock's **rating changes** (for example Hold → Buy) in the nightly scores;
  - its **score moves above or below a level** you pick (0-100);
  - a **chart pattern** happens: golden cross, new 52-week high, breakout and so on;
  - a company **insider buys shares** on the open market (US stocks; from SEC Form 4 filings);
  - a **major news** headline about it appears (earnings beat or miss, guidance change, upgrade
    or downgrade, share offering…);
  - a **pump warning** starts on social media (a burst of hype from doubtful accounts);
  - its **earnings report** is a few days away.
- Each fact is sent **once**, even if two rules match it. Only things from the **last 4 days**
  count, so a new rule doesn't flood you with old history.
- Score and rating alerts arrive right after the evening scoring run (about 21:45 Toronto time on
  weekdays). News, social and other rules are checked every 15 minutes.
- **Quiet hours**: alerts raised then wait and arrive when quiet hours end. Alerts that can't be
  delivered within 24 hours (12 hours for a briefing) expire instead of arriving late.
- **Message limit**: at most this many Discord messages an hour. Several alerts found together go
  into one message. The rest wait for the next check.
- **Daily briefing**: one message each morning at the hour you choose, with rating changes, the
  biggest score moves over 1 and 5 days, earnings in the next week, notable news from the last
  24 hours, insider buying and pump warnings for your watched stocks. It's built from a fixed
  template, not written by AI. You choose which sections to include, and whether it also comes
  on Saturdays and Sundays (it's weekdays only at first).
- **Editing a rule**: open **Edit** under it, change its settings or watchlist, then **Save
  changes**. The toggle switches a rule off without deleting it.
- **Setting up Discord**: in a Discord server you own, open *Server Settings → Integrations →
  Webhooks → New Webhook*, choose a private channel, then *Copy Webhook URL* and paste it in
  Delivery settings. Press **Send a test message** to check it.

### Watch out for
- An alert is a prompt to look, not a signal to trade. Check the stock page before acting.
- Anyone with the webhook link can post to that channel. Keep it private. The app only shows its
  last digits after you save it. If it leaks, delete the webhook in Discord and add a new one.
- If Discord rejects the webhook (for example because it was deleted), the error appears at the
  top of Delivery settings and alerts wait until you fix it.

<!-- section: paper | title: Paper trading -->
### What you're looking at
**Practice accounts with pretend money.** You can trade one yourself, or let one of your models
trade it automatically with the same rules as the Backtest Lab. It is never connected to a real
brokerage account and never places a real order. Five tabs:
- **Portfolio**: what the account holds, what it's worth, the profit or loss on each stock and
  the model's latest rating for it. A 🚩 means the model now rates a holding as a sell.
- **Orders**: place a buy or sell, see orders waiting to fill, and the history of every fill,
  stop, dividend and rejected order.
- **Performance**: the account's value after each trading day, next to simply buying the index
  fund (SPY for US stocks, XIU for Canadian stocks) with the same starting cash.
- **Settings**: update now, pause, and (for a model account) change the model, the stocks it may
  buy and its trading rules.
- **Journal**: your notes on trades. A note you write with an order is saved here, and a model
  account writes down why it bought or sold each stock (its score and biggest drivers).

### How to read it
- **When orders fill**: every order is a market order filled at the **next market open** after
  you place it. An order placed while the market is open fills at the next day's open. The
  account's slippage (a small extra cost, 0.1% by default) is added to each fill.
- **Two currencies**: the account keeps its cash in CAD or USD. Buying a stock in the other
  currency converts at the Bank of Canada rate known at that moment, plus the conversion fee you
  set (0% by default; some brokers charge about 1.5%).
- **Model accounts** look at that day's scores after the close (about 21:45 Toronto time on
  weekdays) and decide what to buy or sell; those orders fill at the next open, just like in a
  backtest. Each new buy gets an equal slice of the account (account value ÷ the most stocks held
  at once). Stop-losses, trailing stops and profit targets are checked against each day's high
  and low.
- **Dividends** are paid into cash. Stock splits adjust the number of shares.
- Accounts update once the day's prices are in. If prices are late, the account waits (up to
  four days) rather than guessing. **Update now** runs this straight away.

### Watch out for
- Real fills can be worse than the open price, especially for small or thinly traded stocks, and
  real brokers have their own fees. Paper results are usually a bit better than real ones.
- A few weeks of results say very little. Compare with the index line and give it months.
- Changing a model account's rules applies from the next session; past trades stay as they were.

<!-- section: autopilot | title: Autopilot -->
### What you're looking at
**A system that keeps looking for a better model without being asked.** Each night it starts
one experiment (a new version of the model), tests it on years of past prices, and puts the
ones that pass on paper. Only one that keeps beating the current model on paper replaces it.
Beating the index is the goal, and the bar for real money. Pretend money only: it never
places a real order.
- **Champion**: the model Autopilot currently trusts, and its paper account against simply
  holding the index fund.
- **Why trust it**: the checks the champion passed, with their numbers. If it is still the
  model you started with, it hasn't earned its place yet.
- **How it weighs things**: how much of the score comes from technical, fundamental, news and
  social, and which signals count most.
- **Ready for real money?**: four things that should all be true before you copy its trades.
- **Challengers**: every experiment, where it came from, and why it passed or failed.
- **Decision log**: everything Autopilot started, rejected or promoted.

### How it decides
1. **Where ideas come from**, in turn: fine-tune the champion; apply what the searches keep
   learning (every weight at the value that did best on its own, re-worked out for each
   test year from earlier years only); a fresh search starting with
   every indicator switched on (so ideas dropped earlier get another chance); a research run
   (weekends); and classic recipes (momentum, quality and value, trend following).
2. **Backtest checks** on years the search never saw, with your real costs ($9.99 a trade,
   currency conversion on US stocks). It must beat 95% of random portfolios, pass the
   overfitting checks (which get stricter the more experiments have been run), trade no more
   than about 20 times a year (a buy and its sale count as one), and not fall more than 25%.
   In a crash the whole market goes through, it may fall as much as the index plus 5 points.
   Then either it beats the index and an equal-weight portfolio after costs, even with costs
   doubled, or it is a clear step up from the champion (at least 1% a year more, with costs
   doubled too).
3. **Paper trading** for at least about three months, in its own account, next to the champion.
4. **Promotion** when it has beaten the champion with 90% probability (judged by reshuffling
   its daily results thousands of times), with at least 5 trades. Whether it beats the index
   is shown too. A challenger with almost no chance is dropped; one with no clear result after
   a year retires. The old champion's settings stay in the model's history.
5. **Steady steps**: a search moves the weights only half way toward what it found, only if
   it also held up year by year, and every group of signals keeps some weight. The model
   improves in steps instead of swinging from one extreme to another.
6. **Broad to narrow**: each search remembers its best weightings and which settings mattered
   most. Later searches start from them. As more searches finish, they spend more time near
   those weightings and less on the whole range, always keeping a third for exploring. Only
   results from the years being studied are remembered. Results from the test years never
   steer a search, so the test stays fair.
7. **Judged year by year**: a search is also tested as if it had been run every year in the
   past. Each year it uses only what was known before that year, then trades the year with
   plain rules and your costs. A challenger "beats the index" when that record beats it on
   average, in at least half the years, steadily, and the most recent years aren't more than
   2% a year behind. One lucky or unlucky four-year stretch doesn't decide anymore.

### Watch out for
- **Beating the index is hard**: most professional funds don't manage it over long periods.
  Autopilot's job is to find out honestly; keeping the starting model for a long time is a
  normal result.
- **News and social** have no history to test, so they are kept to 10% of the score at most
  and judged on paper.
- **Changes are slow on purpose**: every switch needs months of paper results.
- **How often**: experiments run back to back, about 6 to 8 full runs a day, pausing while the
  app downloads prices and scores stocks in the evening. They use the server's own
  processors, not your internet allowance.

### Is it working?
At the top of the page, Autopilot checks its own progress every half hour, the way a reviewer
would:
- is the best result getting closer to (or past) the index;
- are challengers getting through the checks, and what stops them most;
- are the weights settling down instead of swinging;
- do backtest results hold on years the search never saw;
- does the model use a broad mix of signals;
- is the champion keeping up with the index on paper;
- are experiments running without errors;
- do the checks themselves look sane.

✅ fine · 👀 worth watching · ⚠️ a problem. Problems are also sent to Discord (once a week
each), and the weekly and monthly summaries include the whole list.
- **TFSA**: trading often inside a TFSA can lead the CRA to treat it as a business and tax the
  gains. Autopilot looks for models that review monthly or quarterly and hold for months.
- **Ready for real money** still needs the champion to beat the index on paper. If no model
  does after costs, simply holding an index fund is the honest answer.

### Export for review
**Prepare export** at the bottom of the page makes one file
(`autopilot_export.json`). It holds the champion's versions and weights, every challenger's
checks and paper record, each optimizer and research run's results, paper trading against the
index, the decision log and a short digest (which checks fail most, near misses, the best
result so far). Upload it to Claude to have the outcomes analysed. It holds no passwords or
webhook links.

<!-- section: score.overview | title: The rating -->
### What you're looking at
One number from 0 to 100 that sums up **everything the app tracks about this stock**: the chart,
the company's finances and the news. 50 means the evidence is balanced. Above 50 it leans
positive, below 50 negative. This number is called the *composite score*.

The score is turned into a label, the *rating*: Strong Sell, Sell, Hold, Buy or Strong Buy.

[[visual:score_history_bands]]

### How to read it
- The **model** decides how much each kind of evidence counts. The app starts you with two:
  - **Swing** (days to weeks) leans on the chart and recent news.
  - **Long-term** (about 18 months) leans on the company's finances.
  - You can change either, or make your own, on the **Models** page.
- **Confidence** (0 to 100) says how much to trust the score. It's high when most of the data
  is there and the different kinds of evidence point the same way. It's low when data is
  missing (for example, no recent news) or when the chart says one thing and the finances
  another.
- Under the rating you may see a warning such as "Earnings in 2 days: Buy held back to Hold".
  These come from the model's *rules*, which can hold a rating back to Hold whatever the
  score says.
- The change shown next to the score is how far it moved over the last week.

### What to look for
- **A high score with high confidence**: many independent signs agree.
- **A rating that has just changed**, especially from Hold to Buy or Sell.
- **Which category drives it.** A Buy carried only by one strong news day is weaker than one
  backed by the trend and the finances together.

### Watch out for
- It's a summary of past and present data, **not a forecast**. Nothing here knows the future.
- A stock with little data (new listings, small Canadian companies) can get an extreme score
  from a few readings. The confidence number warns you about this.
- Personal research tool, not investment advice.

<!-- section: score.breakdown | title: What moved the score -->
### What you're looking at
The chart starts at **50 (neutral)**. Each bar is one signal **pushing the score up (green) or
down (red)**, by the number of points shown. The last bar is the final score. This kind of chart
is called a *waterfall*.

[[visual:score_waterfall]]

### How to read it
- The longest bars matter most. Small signals are grouped together at the bottom.
- A signal's push depends on two things: **how strong it is right now** (from −1 to +1) and
  **how much the model lets it count** (its *weight*).
- One-off events, like a breakout or an analyst upgrade, **fade over time**. The model sets how
  fast. How long it takes to lose half its push is called its *half-life*.
- Open **Evidence** to see what's behind each bar: the actual articles, events and readings.

### What to look for
- **Several categories pushing the same way** (chart, finances and news all green).
- **One huge bar**: check its evidence. If it's a single headline, be sceptical.

### Watch out for
- Points add up exactly to the score, but each one depends on the model's weights. Change a
  weight on the Models page and the bars change.
- Missing data doesn't count as bad: it's left out, which lowers the confidence instead.

<!-- section: score.history | title: Score history -->
### What you're looking at
The **blue line is the score** on each past trading day, and the grey line is the price. The
coloured bands behind show where each rating starts.

[[visual:score_history_bands]]

### How to read it
- Each day's score uses **only data that was public by that day's close**, so it shows what the
  app would really have said at the time. Using later data by mistake is called *look-ahead
  bias*; the app is built and tested to avoid it.
- Compare the line with the price: did rising scores come before rising prices for this stock?

### What to look for
- **Turning points**: the score crossing into a new band.
- **Scores that led the price**, which suggest the model suits this stock.

### Watch out for
- News history only starts when the app began collecting it, so older points lean on the chart
  and finances alone.
- A good past match is not proof it will keep working. Backtests (coming next) test this
  properly across many stocks.

<!-- section: models.editor | title: Editing a model -->
### What you're looking at
The model's **settings**: how much each kind of evidence counts, how fast old events fade, where
the ratings start, and the rules that can hold a rating back.

### How to read it
- Weights are **relative** at each level. Categories are compared with each other, then groups
  inside a category, then signals inside a group. A weight of 0 switches something off.
- **Half-life** (days): how long an event or news item takes to lose half its push. Short
  half-lives suit swing trading; long ones suit long-term investing.
- **Cut-offs** decide which scores count as Buy, Sell and so on.
- **Rules**:
  - *Earnings blackout*: no Buy within this many days of an earnings report.
  - *Minimum trading value*: thinly traded stocks are rated Hold.
  - *Minimum confidence*: low-confidence scores are rated Hold.
- **News sources and authors**: boost or mute them for this model only. Admins set the
  default weights for everyone on the News sources page.
- **Social** (Reddit) is its own category. Models saved before it existed have it at 0 (off);
  raise its weight to use it. Accounts and communities are weighted by their track record on
  the **Social** page.

### What to look for
- The **preview** table shows how your watchlist would score with the unsaved settings, next to
  the saved ones. Use it to see the effect of a change before saving.

### Watch out for
- Tuning weights until past winners look good is called *overfitting*. A model that explains the
  past perfectly often predicts the future badly. Keep changes few and reasoned.
- Saving never overwrites: it creates a new version, and you can roll back at any time.

<!-- section: models.indicators | title: Indicator settings -->
### What you're looking at
The lengths and thresholds the technical signals are computed with: how many days the RSI looks
back, the three MACD averages, the long moving average, the "52-week" window, how big a gap or
a volume spike has to be, and so on. The defaults are the usual textbook settings.

### How to read it
- Each setting changes only its own signals. For example the RSI length changes the RSI reading
  and the RSI exit events, nothing else. Signal names stay the same ("RSI" is the RSI at the
  model's length).
- Shorter lengths react faster and give more, noisier signals. Longer ones are slower and
  steadier.
- A changed setting shows its default next to it. **Back to the defaults** resets them all.

### What to look for
- Let the optimizer's **deep search** with **Also try indicator settings** suggest changes. It
  shows what each setting does on past data, one at a time, so you can see whether a change
  is a real slope or one lucky value.
- Backtest a new setting before relying on it. Backtests always rebuild the signals with the
  model's own settings.

### Watch out for
- Every setting tried is another chance to fit the past by luck. Change few, and prefer a change
  whose neighbours also do well.
- The nightly job stores signals with the defaults. A model with other settings recomputes its
  technical signals from prices whenever it scores, so its pages load a little slower.
- The stock page's charts always show the default settings.

<!-- section: screener | title: Screener -->
### What you're looking at
Every tracked stock (S&P 500, S&P/TSX Composite, which includes the TSX 60, and your watchlists) ranked by its score under the
chosen model. Scores are updated each evening after the day's data comes in, and soon after you
save a model.

### How to read it
- Filter by rating, minimum confidence, sector or index to narrow the list.
- **Top driver** is the single biggest push behind each score.

### What to look for
- High scores with high confidence, then open the stock to check the evidence.

### Watch out for
- A screen is a starting point for research, not a list of trades.
- Scores are from the last evening update. The stock page shows the live score, including news
  since the close.

<!-- section: backtest.setup | title: Running a backtest -->
### What it does
A backtest replays the past: every trading day it scores each stock with your model, using
**only what was public by that day's close**, then "trades" by your rules at the **next day's
open**. At the end you see how that would have worked out, against simply buying and holding the
index (SPY for US stocks, XIU for Canadian ones).

### The choices
- **Model and version**: test the current settings, or an older version to see if a change
  helped.
- **Stocks**: S&P 500, S&P/TSX 60, S&P/TSX Composite (about 220 Canadian stocks), everything
  tracked, your watchlists, or a few symbols.
- **Rules**: which ratings to buy on and sell on, the most stocks held at once (each gets an equal
  share), how often to look for new buys, stop-loss, trailing stop, profit target and a maximum
  holding time. The defaults suit the model's horizon.
- **Costs**: commission, *slippage* (paying a little more than the open price when buying, getting
  a little less when selling) and currency conversion fees. Leaving costs out makes results look
  better than they could have been. A conversion fee is charged on every buy *and* sale of a stock
  in the other currency, so with frequent trading it can swamp everything else.
- **Risk rules (optional)**: the *bad-market rule* stops new buys while the market's index is
  below its long-term average (and sells the weakest part of the portfolio the day that starts);
  a cap on how big one buy can be; a limit on stocks from the same sector; a minimum holding time
  before a rating sell (fewer trades, lower costs); and the 15% tax a TFSA loses on US dividends.
  See *Risk rules* in the glossary.

### Good to know
- A 5-year test of the S&P 500 takes a few minutes; it runs in the background, so you can leave
  the page.
- Long only: it never sells short.
- Prices include dividends.

<!-- section: backtest.results | title: Backtest results -->
### What you're looking at
- **Top numbers**: total return, the yearly rate (*CAGR*), the *Sharpe ratio* (return for the
  ups and downs endured), the worst drop from a high (*max drawdown*), number of trades and the
  share that made money, and how much of the time money was invested.
- **The chart**: the portfolio's value (blue) against the index bought and held with the same
  money (grey), and the same stocks held in equal amounts (dotted). Below it, how far the
  portfolio was under its previous high at each point.

[[visual:backtest_example]]

### What to look for
- Beating the index **after costs**, with drops you could live with.
- Beating the **equal-weight line** too. The strategy splits its money equally, but the index
  weights by company size, so in years when a few giants lead (like 2023–2024), any
  equal-weight portfolio lags the index. Beating the dotted line means the picks were good, not
  just the weighting.
- Results that hold up in the **later part** of the period and in most years (Year by year tab),
  not just one lucky stretch.
- Enough trades (dozens, ideally hundreds) for the result to mean something.

### Watch out for
- **Read the notes at the top.** They flag the usual ways a backtest flatters itself: too few
  trades, stocks missing from the past (*survivorship bias*), news only covering recent months,
  and settings tuned on the same period they're tested on.
- For the S&P 500, the **Data coverage** tab shows each year's real index members and how many
  have prices. Companies that left the index often did badly, so years under 95% look better
  than they were.
- A strategy that holds cash part of the time should be judged on risk too, not just return.
- Past results don't predict future ones.

<!-- section: backtest.walk_forward | title: Earlier vs later part, and year by year -->
### What it shows
The period is split in two. If you shaped the model while looking at recent charts, the earlier
part is where it "learned"; the **later part** is a rough check on whether it still works on data
it wasn't fitted to. The bars show each calendar year against the index.

### What to look for
- Similar results in both parts, and beating the index in most years.

### Watch out for
- A strategy that only shines in the earlier part (or in one year) is probably fitted to the past.
- Only days after a model version was saved are truly unseen by it.

<!-- section: backtest.attribution | title: What worked -->
### What it shows
- **Did higher ratings do better?** For every scored stock on sample days, its return over the
  following weeks compared with the average stock that day, grouped by rating. A working model
  shows Strong Buy on the left above zero and Strong Sell below.

[[visual:rating_returns]]
- **Which parts predicted returns?** The *information coefficient* (IC) of the overall score and
  of each category: did higher scores line up with higher later returns? Above zero helps; 0.02 to
  0.05 is already useful in practice; below zero means that part pointed the wrong way.
- **Trades by main driver**: how trades went, grouped by what pushed the score most when bought.

### How to use it
- Raise the weight of parts that predicted well, lower or switch off those that didn't, save a new
  version and test again, ideally on a different period.

### Watch out for
- With few stocks or a short period these numbers are noisy. The hover text shows how many days
  each one is based on.

<!-- section: backtest.compare | title: Comparing runs -->
### What it shows
Up to six finished backtests side by side: value curves starting at 100, the key numbers, and a
list of every setting that differs between them.

### What to look for
- Whether a change (a new model version, a tighter stop, fewer stocks) helped on the same period
  and the same stocks, and still helps in the later part.

### Watch out for
- Trying many variations and keeping the best one flatters it. Confirm a winner on a period you
  haven't tested yet.

<!-- section: backtest.events | title: Event studies -->
### What it shows
What usually happened to prices after a kind of event: a chart pattern, an earnings surprise, an
insider buying cluster, or a stock's rating changing to Strong Buy. Each case is bought at the next
open after the event and measured after 1, 5, 10, 20 and 60 trading days, on its own and against
the index over the same days. *Bullish* and *bearish* versions are shown separately.

### What to look for
- A consistent edge against the market across horizons, from many cases.

### Watch out for
- Few cases means a noisy average. Events often cluster in time (for example during a crash), so
  hundreds of cases can still reflect only a few market moods.

<!-- section: backtest.time_machine | title: Time machine -->
### What it shows
The screener as it would have looked at the close of a past day, scored only with what was known
then, and what each stock did over the next week, month and three months.

### What to look for
- Whether the Strong Buys went on to beat the Sells, and the index, on that day. Try several dates
  in different market conditions.

### Watch out for
- One date is one sample. Use full backtests for conclusions.

<!-- section: research | title: Research runs -->
### What it shows
A research run takes years of history and, on sample days, records every signal's reading and
what each stock returned over the following days, weeks and months. From that it works out:
- **Which signals worked on their own** (the scorecard): each signal's information coefficient
  (IC) and how sure we can be it isn't luck (t-stat). Verdicts: *keep*, *works backwards*, or
  *drop*. A signal has to work in the US and in Canada the same way.
- **Whether another weighting would do better** (the model comparison): each year is predicted by
  models fitted only on earlier years. The current model is compared with equal weights,
  IC-weighted, ridge regression and gradient-boosted trees (machine learning).
- **Interactions**: whether one signal works better when another one is high (or when the market
  is rising or volatile).
- **A suggested model**: new weights from the signals that passed. You decide whether to save it.

### How to use it
- Read the headline findings in the report. Download `report.md` and `summary.json` and upload them
  to Claude for a second opinion; they're small on purpose.
- Save the suggestion as a new version, then backtest it before trusting it.

### Watch out for
- The years are split into **design** (used to judge signals), **validation** (checked once) and
  a final **holdout** that stays unseen until you've settled on a model. Look at the holdout once.
- Every run and backtest is another try at the same history; the report counts them. The more
  you try, the more likely the best result is luck.
- The S&P 500 uses its real past members, including companies that later left (once the
  membership history has loaded). Check the **Index membership** table in the report: years where
  fewer than 95% of members have prices are flattered (survivorship bias). The TSX 60 has no
  join/leave history at all.
- News signals have little history, so news weights are left alone.

<!-- section: optimizer | title: Optimizer runs -->
### What it does
The optimizer is the "leave it running overnight" search. On the **design years** only, it:
- Tries about two dozen **weightings**: the current model, the research suggestion (if you pick a
  research run), technical/fundamental mixes, and the model with one group taken out. Each is
  judged by its information coefficient (IC): how well its scores ranked stocks by what they
  returned next.
- Keeps the current weights unless another weighting is clearly better (by at least 0.005 IC,
  with a t-stat above 2).
- Tries many **trading rules** (how many stocks to hold, how often to look for new buys, stop
  loss, longest hold) and **buy/sell score cutoffs**, each as a full day-by-day simulation with
  trading costs. Rules are judged by the Sharpe ratio after costs.
- Picks the rules from a **plateau**: a setting whose neighbours also did well, not a lone peak.

Then it checks the winner on the **validation years**, which it never tuned on, and runs the
overfitting tests: deflated Sharpe, probability of overfitting (PBO), costs doubled, random
portfolios, a bootstrap and leave-one-year-out. The final holdout years stay unseen.

### How to read it
- **Acceptance checks**: eight pass/fail rows. Many failures mean the edge probably isn't real.
- **Heatmaps**: a broad bright area is reassuring. A single bright cell is probably luck.
- **Weightings**: the design IC is what chose the weights. Validation IC shows whether the
  choice held up.

### How to use it
- Start with **Trial on 40 stocks**: it takes minutes and shows whether a full run will work
  (or what stops it). Don't judge or save a model from a trial.
- If the checks look good, save the suggestion as a new model version (old versions are kept),
  then backtest it with the recommended rules. The page can start that backtest for you.
- Download `report.md` and `summary.json` and upload them to Claude for a second opinion.

### Deep search of the weights
Tick **Deep search of the weights** to also try thousands of weightings inside technical and
fundamental: every group's weight, every signal's weight inside its group, technical's share
against fundamental, and how fast old chart, candle, insider and earnings events fade. It:
- Moves **one knob at a time** (the rest as your current model) and charts what each one does.
- Tries **random combinations**, then improves the best of them one knob at a time.
- Shows **pairs** of the most influential knobs as heatmaps.
- Picks a weighting from a **plateau** (its neighbours do well too), then pulls the weights
  **halfway back toward equal**, which usually holds up better on new data.
- Runs a **walk-forward** test: for each later design year, it picks the best weighting from
  the years before and checks it on that year. That's the honest estimate of what the search
  adds.

The chosen weighting then joins the other weightings ("Deep search") and goes through the
same rules search and checks. Every weighting tried counts toward the run's tries. Expect it to fail checks more often: that's the price of a big search, and the
point of the checks. News isn't searched (it has no history).

Also tick **Also try indicator settings** to search the indicators' own lengths and thresholds
too (RSI length, MACD lengths, the long moving average, the 52-week window, breakout window,
gap and volume-spike sizes, and more). Each has a handful of usual choices. They go through the
same steps as the weights: one at a time (with a chart each, labelled with the actual lengths),
in the random and guided search, and in the walk-forward. Changed settings are listed first in
the suggestion. Saving the suggestion saves them with the model (see *Indicator settings* in the
model editor).

### Machine-learning model
Tick **Machine-learning model** to train decision trees instead of searching weights. The
trees learn from the design years which stocks went on to beat the others, reading every
signal with history. Then they get the same rules search and checks as any model. The
**Machine learning** tab shows what the model leans on most. Its design-year numbers flatter
it, because it learned from those years: only the validation years count. Saving the
suggestion saves the trees with the model. The model editor then shows only its ratings and
rules, because its weights aren't used. To change what it learned, train it again here.

### Watch out for
- Every setting tried is another look at the same history. The report counts these tries, and
  the deflated Sharpe allows for them.
- A quick run on the S&P 500 takes roughly one to three hours, and a full run several hours
  (leave it overnight). Only one runs at a time.
- News only exists from when the app started collecting it, so for past years confidence is
  measured on technicals and fundamentals only. Saved versions keep their news weights.
- Good past results don't promise future ones. Paper-trade before trusting a model.

<!-- term: moving_averages | title: Moving averages (SMA, EMA) | group: Trend | covers: ind:sma_20, ind:sma_50, ind:sma_200, ind:ema_12, ind:ema_26, signal:trend.price_vs_sma200, signal:trend.sma50_vs_sma200 -->
The average closing price over the last 20, 50 or 200 trading days, redrawn every day so it
"moves" with the price. It smooths out daily noise to show the direction. A *simple* average
(SMA) treats each day equally; an *exponential* one (EMA) gives recent days more say. Price above
a rising 200-day average is the classic sign of a long-term uptrend. The app scores how far the
price is above or below its 200-day average, and the 50-day versus the 200-day.

[[visual:trend_averages]]

<!-- term: golden_cross | title: Golden cross / death cross | group: Events | covers: event:golden_cross, event:death_cross -->
When the 50-day average climbs above the 200-day average (*golden cross*), the medium-term trend
has turned stronger than the long-term one, a slow but widely watched bullish sign. Dropping below
is a *death cross*, the bearish version.

[[visual:golden_cross]]

<!-- term: macd | title: MACD | group: Trend | covers: ind:macd, ind:macd_signal, ind:macd_hist, signal:trend.macd_hist, event:macd_bull_cross, event:macd_bear_cross -->
Short for *Moving Average Convergence Divergence*: a fast line and a slow line that show whether
the stock's recent movement is speeding up or slowing down, plus bars for the gap between them.
The fast line crossing above the slow one is a *bullish crossover*; below, a *bearish crossover*.

[[visual:macd_cross]]

<!-- term: adx | title: ADX and directional indicators (+DI, −DI) | group: Trend | covers: ind:adx_14, ind:plus_di_14, ind:minus_di_14, signal:trend.adx -->
*ADX* measures **how strong** a trend is (0–100; above about 25 is a strong trend), but not its
direction. Two companion lines, *+DI* and *−DI*, show whether up days or down days dominate. The
app's score is positive for a strong trend with up days dominating, negative for a strong
downtrend.

<!-- term: rsi | title: RSI (Relative Strength Index) | group: Momentum | covers: ind:rsi_14, signal:momentum.rsi14, event:rsi_oversold_exit, event:rsi_overbought_exit -->
A 0–100 gauge of how strongly a stock has been bought or sold over about three weeks. Above 70
(*overbought*) means heavy recent buying; below 30 (*oversold*) heavy selling. Climbing back above
30, or falling back below 70, is marked as an event.

[[visual:rsi_zones]]

<!-- term: stochastic | title: Stochastic oscillator and Williams %R | group: Momentum | covers: ind:stoch_k, ind:stoch_d, ind:willr_14, signal:momentum.stoch -->
Where today's price sits between the highest and lowest prices of the last 14 days. Near the top
(above 80) means it closed near its recent high; near the bottom (below 20), near its recent low.
*Williams %R* is the same idea on a −100 to 0 scale.

<!-- term: roc | title: Rate of change (ROC) | group: Momentum | covers: ind:roc_20, signal:momentum.roc20 -->
How much the price has changed over the last 20 trading days, in percent. A 20% rise or more
scores +1.

<!-- term: momentum_12_1 | title: 12-month momentum | group: Momentum | covers: ind:ret_12_1, signal:longmom.ret_12_1 -->
The price change from 12 months ago to 1 month ago, in percent, leaving out the most recent month.
Stocks that rose most over the past year have tended to keep doing better over the next months,
one of the best-tested effects in finance (US, Canada and most other markets). The last month is
left out because it tends to reverse (see *1-month reversal*). A 40% rise or more scores +1.
Models saved before this signal existed have it switched off.

<!-- term: reversal_1m | title: 1-month reversal | group: Momentum | covers: ind:ret_21, signal:reversal.ret_21 -->
The price change over the last month (21 trading days), scored the *opposite* way: a 15% drop
scores +1 and a 15% rise −1, because over a few weeks big moves have tended to partly undo
themselves. The effect is real but weaker in large, heavily traded stocks, and trading costs eat
part of it. It points the other way from the momentum signals, so keep it in its own group and
let a research run tell you whether it helps. Off in models saved before it existed.

<!-- term: cci | title: Commodity Channel Index (CCI) | group: Momentum | covers: ind:cci_20 -->
How unusually far the price is from its 20-day average. Readings beyond +100 or −100 mean an
unusually strong move up or down.

<!-- term: atr | title: Average True Range (ATR) | group: Volatility | covers: ind:atr_14 -->
How much the price typically moves in a day (over the last 14 days), in dollars. Useful for
judging whether a move is big for *this* stock, and for setting stop-loss distances.

<!-- term: bollinger | title: Bollinger bands, %B and bandwidth | group: Volatility | covers: ind:bb_upper, ind:bb_middle, ind:bb_lower, ind:bb_pctb, ind:bb_width, signal:volatility.bb_pctb -->
An envelope drawn around the 20-day average that widens when prices swing a lot and narrows when
they're calm. Most closes stay inside it. *%B* says where the price sits in the envelope (0 =
bottom edge, 1 = top edge); *bandwidth* says how wide it is. A very narrow envelope (*squeeze*)
often comes before a big move.

[[visual:bollinger_squeeze]]

<!-- term: keltner | title: Keltner channels | group: Volatility | covers: ind:keltner_upper, ind:keltner_lower -->
Another envelope around the price, based on its typical daily range rather than its swings.
Similar use to Bollinger bands.

<!-- term: obv | title: On-balance volume (OBV) | group: Volume | covers: ind:obv, signal:volume.obv_trend -->
A running total that adds each day's trading volume when the stock closes up and subtracts it when
it closes down. If it rises, more shares are trading on up days than on down days, a sign of
buying pressure. The app scores its change over the last 20 days.

<!-- term: money_flow | title: Accumulation/distribution and Chaikin Money Flow | group: Volume | covers: ind:ad_line, ind:cmf_20, signal:volume.cmf20 -->
Both look at **where the price closes within each day's range**, weighted by volume. Closing near
the day's high on heavy trading suggests buyers are building positions (*accumulation*); near the
low suggests selling (*distribution*). *Chaikin Money Flow* (CMF) averages this over 20 days, from
−1 to +1.

<!-- term: rel_volume | title: Relative volume and volume spikes | group: Volume | covers: ind:rel_volume_20, event:volume_spike -->
Today's trading volume compared with the previous 20 days' average (1.0 = normal). 2.5 or more is
marked as a *volume spike*: hopeful if the stock closed up that day, a warning if it closed down.

[[visual:breakout_volume]]

<!-- term: range_52w | title: 52-week high/low and range position | group: Range | covers: ind:high_52w, ind:low_52w, ind:range_pos_52w, signal:range.pos52w, event:new_52w_high, event:new_52w_low -->
The highest and lowest closing prices of the past year, and where today's price sits between them
(0 = at the yearly low, 1 = at the yearly high). New highs and lows are marked as events, at most
once every 10 trading days.

<!-- term: breakout | title: Breakout / breakdown | group: Events | covers: event:breakout_20d, event:breakdown_20d -->
The price closing above the highest point of the last 20 trading days (*breakout*) or below the
lowest point (*breakdown*): leaving its recent range. More believable on heavy trading.

[[visual:breakout_volume]]

<!-- term: gaps | title: Gap up / gap down | group: Events | covers: event:gap_up, event:gap_down -->
The stock opening at least 2% above yesterday's highest price (*gap up*) or below its lowest
(*gap down*), leaving an empty space on the chart. Usually caused by news or results overnight.

[[visual:gap_up]]

<!-- term: relative_strength | title: Relative strength vs benchmark | group: Relative strength | covers: ind:rs_63, signal:relative.rs63 -->
How the stock did over the last three months compared with the whole market (the S&P 500 for US
stocks, the TSX 60 for Canadian ones), in percentage points. Positive means it beat the market.

<!-- term: candle_engulfing | title: Engulfing | group: Candlesticks | covers: candle:engulfing -->
A day whose body completely covers the previous day's body, in the opposite colour. After a fall,
a big green day swallowing a red one hints that buyers are taking over (*bullish engulfing*); the
reverse after a rise is *bearish engulfing*.

[[visual:candle_engulfing]]

<!-- term: candle_hammer | title: Hammer and hanging man | group: Candlesticks | covers: candle:hammer, candle:hanging_man -->
A small body with a long lower tail: sellers pushed the price well down during the day, but
buyers pushed it back up. After a fall it's a hopeful sign (*hammer*); the same shape after a rise
is a warning (*hanging man*).

[[visual:candle_hammer]]

<!-- term: candle_shooting | title: Inverted hammer and shooting star | group: Candlesticks | covers: candle:inverted_hammer, candle:shooting_star -->
A small body with a long upper tail: buyers pushed the price up but couldn't hold it. After a rise
it's a warning (*shooting star*); after a fall it can hint at a bottom (*inverted hammer*).

[[visual:candle_shooting_star]]

<!-- term: candle_stars | title: Morning star and evening star | group: Candlesticks | covers: candle:morning_star, candle:evening_star -->
A three-day turnaround: a big move, a small indecisive day, then a big move the other way. After a
fall it's hopeful (*morning star*); after a rise, a warning (*evening star*).

[[visual:candle_morning_star]]

<!-- term: candle_harami | title: Harami | group: Candlesticks | covers: candle:harami -->
A small day that fits inside the previous day's big body: the strong move has paused. A possible
turnaround that needs confirming over the next days.

[[visual:candle_harami]]

<!-- term: candle_piercing | title: Piercing line and dark cloud cover | group: Candlesticks | covers: candle:piercing, candle:dark_cloud_cover -->
Two-day turnarounds. After a down day, the stock opens even lower but recovers past the middle of
the previous day's drop (*piercing line*, hopeful). The mirror image after an up day is *dark cloud
cover* (a warning).

[[visual:candle_piercing]]

<!-- term: candle_soldiers | title: Three white soldiers and three black crows | group: Candlesticks | covers: candle:three_white_soldiers, candle:three_black_crows -->
Three strong days in a row in the same direction, each closing near its best (or worst) level:
*three white soldiers* (up, hopeful) or *three black crows* (down, a warning).

[[visual:candle_soldiers]]

<!-- term: candle_doji | title: Doji | group: Candlesticks | covers: candle:doji -->
A day where the price ended almost exactly where it started: buyers and sellers tied. It signals
indecision, so it's neither hopeful nor a warning on its own, and isn't drawn on the chart.

[[visual:candle_doji]]

<!-- term: ttm | title: TTM, revenue, net income, free cash flow | group: Fundamentals | covers: metric:revenue_ttm, metric:net_income_ttm, metric:fcf_ttm -->
*TTM* (trailing twelve months) means the last four quarters added together. *Revenue* is total
sales, *net income* is the profit left after every cost and tax, and *free cash flow* is the cash
the business actually brings in after paying to run and invest in itself.

<!-- term: growth | title: Revenue and earnings growth | group: Fundamentals | covers: metric:revenue_growth, metric:earnings_growth, signal:fundamental.revenue_growth, signal:fundamental.earnings_growth -->
How much sales (revenue) or profit (earnings) grew compared with a year earlier. Sales growing 25%
or profit growing 30% scores +1.

<!-- term: margins | title: Gross, operating and net margin | group: Fundamentals | covers: metric:gross_margin, metric:operating_margin, metric:net_margin, signal:fundamental.net_margin -->
How many cents of each sales dollar are left after paying for the products (*gross margin*), after
running the company (*operating margin*), and after everything including taxes (*net margin*).
Higher, steady margins suggest a business that can charge well for what it sells. A 20% net
margin scores +1.

<!-- term: roe | title: Return on equity (ROE) | group: Fundamentals | covers: metric:roe, signal:fundamental.roe -->
Profit compared with the money shareholders have in the company: how hard the business makes that
money work. 15% or more is generally strong; 25% scores +1. Very high figures can also come from
heavy borrowing.

<!-- term: debt_to_equity | title: Debt / equity | group: Fundamentals | covers: metric:debt_to_equity, signal:fundamental.debt_to_equity -->
How much the company has borrowed compared with what shareholders own. No debt scores +1, 1.5
times scores 0, 3 times or more −1. Hidden for banks and insurers, where borrowing (customer
deposits) is the business itself.

<!-- term: valuation | title: Market cap, P/E, P/S, P/B, EV/EBITDA | group: Valuation | covers: metric:market_cap, metric:pe, metric:ps, metric:pb, metric:ev_ebitda, signal:fundamental.pe_vs_history, signal:fundamental.ps_vs_history -->
Ways to judge how expensive a stock is:
- *Market cap*: the value of all its shares together.
- *P/E* (price/earnings): how many years of today's profit you're paying for.
- *P/S* (price/sales): the same against sales, useful when profits are small or negative.
- *P/B* (price/book): against what the company owns minus what it owes.
- *EV/EBITDA*: the whole company's value (including debt) against its operating profit.

The app compares P/E and P/S with the stock's **own last five years**: cheapest = +1, most
expensive = −1.

[[visual:valuation_history]]

<!-- term: value_vs_sector | title: Valuation vs sector peers | group: Valuation | covers: signal:fundamental.value_vs_sector -->
How cheap the stock is compared with the other stocks in its sector on the same day, using
earnings yield (profit ÷ price, the opposite of P/E) and sales yield (sales ÷ price). The
cheapest in its sector scores +1, the most expensive −1. A P/E of 25 is cheap for software and
expensive for a bank, so this compares like with like. Needs at least 5 peers with data; only
profitable companies get an earnings-yield rank. Off in models saved before it existed.

<!-- term: gross_profitability | title: Gross profit on assets | group: Fundamentals | covers: signal:fundamental.gross_profitability, metric:gross_profitability -->
Yearly gross profit (sales minus the direct cost of what was sold) divided by everything the
company owns. Research (Novy-Marx, 2013) found it predicts returns about as well as cheapness, and
works best together with it. 40% or more scores +1, 15% scores 0, −10% or less −1. Not used for
banks and insurers. Off in models saved before it existed.

<!-- term: fcf_yield | title: Free-cash-flow yield | group: Valuation | covers: metric:fcf_yield, signal:fundamental.fcf_yield -->
The business's yearly free cash flow as a percentage of the share price's total value: roughly the
cash "return" you buy at today's price. 8% or more scores +1. Hidden for banks and insurers.

<!-- term: insider_buying | title: Insider net buying and cluster buys | group: Insiders | covers: signal:insider.net_buying_90d, event:insider_cluster_buy -->
Shares bought minus shares sold by the company's own executives and directors over 90 days (leaving
out pre-planned sales), compared with the company's total value. Two or more insiders buying
within 30 days is marked as a *cluster buy*.

[[visual:insider_cluster]]

<!-- term: insider_opportunistic | title: Insider buying, routine traders left out | group: Insiders | covers: signal:insider.opportunistic_90d -->
The same as insider net buying, but leaving out insiders who traded in the same calendar month in
each of the previous three years: those trades are usually routine (yearly bonuses, planned
sales) and say little. The remaining "opportunistic" trades have been much more informative
(Cohen, Malloy & Pomorski, 2012). Insiders with less than three years of known trades count as
opportunistic. Off in models saved before it existed.

<!-- term: earnings_surprise | title: Earnings surprise | group: Earnings | covers: event:earnings_surprise -->
How far the company's reported profit per share landed above (*beat*) or below (*miss*) what
analysts expected, in percent. A 10% beat scores +1 on the day of the announcement.

[[visual:earnings_surprise]]

<!-- term: news_sentiment | title: News sentiment (3 and 14 days) | group: News | covers: signal:news.sentiment_3d, signal:news.sentiment_14d -->
The average mood of news about the stock over the last 3 or 14 days, from −1 (negative) to +1
(positive). Stories count more when they're mainly about this company, come from sources you
trust more, and when the model is confident about the mood. A story only counts from the trading
day after it was published if it came out after the market closed.

[[visual:news_sentiment]]

<!-- term: news_buzz | title: News attention (buzz) | group: News | covers: signal:news.buzz -->
How many stories appeared in the last 3 days compared with the stock's usual pace (1.0 = normal).
Lots of attention strengthens whatever the current mood is; with a neutral mood it scores 0.

<!-- term: news_events | title: News events | group: News | covers: event:news_earnings_beat, event:news_earnings_miss, event:news_guidance_raise, event:news_guidance_cut, event:news_upgrade, event:news_downgrade, event:news_price_target_raise, event:news_price_target_cut, event:news_buyback, event:news_dividend_raise, event:news_dividend_cut, event:news_acquisition, event:news_regulatory_approval, event:news_regulatory_setback, event:news_lawsuit, event:news_executive_change, event:news_layoffs, event:news_offering, event:news_bankruptcy, event:news_recall -->
Things spotted from headline wording: results beating or missing expectations, forecasts (*guidance*)
raised or cut, analysts upgrading or downgrading the stock or changing their *price target*,
share buybacks, dividend changes, takeovers (*M&A*), regulator approvals or setbacks, lawsuits and
investigations, leadership changes, layoffs, new share sales (*offerings*, which dilute existing
shareholders), bankruptcy risk and product recalls. Hopeful or warning events become signals on
the day they're published; neutral ones (takeovers, leadership changes, layoffs) are shown as
labels only.

<!-- term: social_sentiment | title: Social sentiment (3 and 7 days) | group: Social | covers: signal:social.sentiment_3d, signal:social.sentiment_7d -->
The average tone of Reddit posts about the stock over the last 3 or 7 days, from −1 (bearish) to
+1 (bullish). Each post counts by how relevant it is to the stock, the community's weight and
track record, the account's track record, and fewer points for spam warnings. Posts made after a
day's close count from the next day.

<!-- term: social_buzz | title: Social chatter vs normal | group: Social | covers: signal:social.buzz -->
The number of posts in the last 3 days compared with the usual rate over the 30 days before.
Unusually heavy chatter counts in the direction of its tone: lots of bullish posts is positive,
lots of bearish ones negative.

<!-- term: pump_risk | title: Pump warning | group: Social | covers: signal:social.pump_risk -->
A warning that only ever pulls a score down (0 to −1). It fires when bullish chatter jumps to at
least three times normal (with at least 5 posts), and at least half of it comes from posts with
spam warnings or from accounts with a poor track record. That pattern is typical of
*pump-and-dump* schemes, where a group hypes a stock to sell it to the people who buy in.

<!-- term: social_credibility | title: Track record (credibility) | group: Social | covers: social:credibility, social:spam -->
How often an account's or community's clear calls were right: after a bullish post, did the stock
beat the market over the next 5 trading days; after a bearish one, did it lag? The share of right
calls is pulled toward 50% as if every account started with 5 right and 5 wrong, so few calls mean
little. It sets the account's weight in the signals (from 0.25 to 2). Spam warnings are separate:
new accounts, low karma, pump wording, capitals, many tickers, copied posts.

<!-- term: composite_score | title: Composite score and rating | group: Rating | covers: score:composite, score:rating -->
One number from 0 to 100 that combines the chart, the company's finances and the news, using the
weights of the chosen model. 50 is neutral. The model's cut-offs turn it into a rating: Strong
Sell, Sell, Hold, Buy or Strong Buy. Rules can hold a rating back to Hold (for example, right
before earnings).

<!-- term: confidence | title: Confidence | group: Rating | covers: score:confidence, score:coverage, score:agreement -->
How much to trust a score, from 0 to 100. It goes up when most of the model's data is present
(*coverage*) and when the categories point the same way (*agreement*).

<!-- term: half_life | title: Half-life (fading) | group: Rating | covers: score:half_life -->
How many days a one-off event or news story takes to lose half its effect on the score. After
two half-lives it has a quarter of its effect, and so on.

<!-- term: model_profile | title: Model (profile and version) | group: Rating | covers: score:model, score:version -->
A saved set of weights, half-lives, cut-offs and rules. Each save creates a new numbered
version; old versions are kept so you can compare or roll back. Each person has their own models.

<!-- term: look_ahead_bias | title: Look-ahead bias | group: Rating | covers: score:look_ahead -->
Accidentally using information that wasn't public yet when judging a past day, which makes past
results look far better than they could really have been. The app only lets the scoring code see
data by the time it was published.

<!-- term: backtest_cagr | title: CAGR (yearly growth rate) | group: Backtesting | covers: backtest:cagr, backtest:total_return -->
*Compound annual growth rate*: the steady yearly return that would turn the starting amount into
the final amount. 100,000 growing to 200,000 over 5 years is a total return of +100% but a CAGR of
about 14.9% a year.

<!-- term: sharpe_ratio | title: Sharpe ratio | group: Backtesting | covers: backtest:sharpe, backtest:sortino, backtest:volatility -->
Average return divided by how much returns jumped around (*volatility*), per year. Higher means
more return for the bumpiness endured: around 0.5 to 0.8 is typical of the stock market over long
periods, above 1 is strong. The *Sortino ratio* is similar but only counts the down moves.

<!-- term: max_drawdown | title: Maximum drawdown | group: Backtesting | covers: backtest:max_drawdown, backtest:calmar -->
The biggest drop from a high point to a later low, in percent. It's the pain you would have had to
sit through. The *Calmar ratio* is the yearly return divided by this drop.

<!-- term: risk_rules | title: Risk rules (bad-market rule, sector limit, minimum hold, dividend tax) | group: Backtesting | covers: backtest:market_filter, backtest:max_per_sector, backtest:min_hold, backtest:withholding -->
Optional rules on top of the buy and sell ratings, the same in backtests, paper trading and
Autopilot:
- *Bad-market rule*: while the market's index (SPY for US stocks, XIU for Canadian ones) closes
  below its average of the last 200 days, buy nothing new there; on the day it first dips below,
  sell the weakest part of the holdings (half by default). A classic way to sit out long slides;
  it costs a little in choppy markets that dip and recover.
- *Largest buy*: no single buy above this share of the account.
- *Most stocks per sector*: keeps the portfolio from piling into one industry.
- *Minimum hold*: rating and score sells wait this many days (stops still work). Fewer round
  trips, lower costs.
- *US dividend tax*: Canada's TFSA doesn't shield US dividends from the 15% US tax; an RRSP does.
The optimizer tries the first three and keeps one only if it clearly helps on the design years.

<!-- term: ml_model | title: Machine-learning model (decision trees) | group: Backtesting | covers: optimizer:ml -->
A model that learns from past data instead of using weights you set. Here it is a set of
*gradient-boosted decision trees*: each tree asks a few yes/no questions about a stock's signals
("is the 12-month momentum above 0.3? is the RSI below 40?") and adds a small push up or down.
The pushes from all the trees make the score. Trees can spot combinations a weighted sum can't,
but they also memorize noise more easily. That's why the app judges them only on years they
never saw, and paper-trades them before trusting them. Each score is split into the push each
signal gave, so you can still see why a stock scored what it did.

<!-- term: win_rate | title: Win rate and profit factor | group: Backtesting | covers: backtest:win_rate, backtest:profit_factor, backtest:avg_win, backtest:avg_loss -->
*Win rate*: the share of trades that made money. A strategy can win less than half the time and
still do well if the wins are bigger than the losses. *Profit factor*: money made on winning trades
divided by money lost on losing ones; above 1 means it made money overall.

<!-- term: exposure_turnover | title: Time invested and turnover | group: Backtesting | covers: backtest:exposure, backtest:turnover -->
*Time invested* (exposure): on average, how much of the portfolio was in stocks rather than cash.
*Turnover*: how much was bought per year, as a share of the portfolio. High turnover means more
trading costs and, in a taxable account, more taxable gains.

<!-- term: slippage | title: Slippage and trading costs | group: Backtesting | covers: backtest:slippage, backtest:commission, backtest:fx_fee -->
*Slippage* is the gap between the price you hoped for and the price you got, from the bid/ask
spread and your own order moving the price. It's set in *basis points* (1 bp = 0.01%). Add the
broker's commission and, for stocks in the other currency, the conversion fee. Small per trade,
but they add up fast with frequent trading. Example: with a 1.5% conversion fee, buying a US
stock from a CAD account and selling it again costs about 3%. A swing strategy making dozens of
round trips a year loses most of its money to that fee alone. Holding US stocks in a USD account
avoids it.

<!-- term: survivorship_bias | title: Survivorship bias | group: Backtesting | covers: backtest:survivorship -->
Testing only on companies that still exist (or are still in an index) today. Companies that went
bankrupt or shrank out of the index are missing from the past, and they're often the ones a model
would have bought on the way down, so results look better than they really were. For the S&P 500
the app rebuilds the index's real members on every date since 1996 and fetches prices for the
companies that left (Yahoo, then Tiingo for delisted ones). *Coverage* is the share of a year's
members with prices: trust years with 95% or more. The TSX 60 still uses today's members.

<!-- term: out_of_sample | title: In-sample, out-of-sample and overfitting | group: Backtesting | covers: backtest:out_of_sample, backtest:walk_forward, backtest:overfitting -->
*In-sample* data is what you looked at while choosing the settings; *out-of-sample* data is data
you didn't. *Overfitting* is tuning settings until they fit the past's random wiggles: they look
great in-sample and disappoint afterwards. The fix is to judge a model on data it hasn't seen, and
to be suspicious of the best of many tries.

<!-- term: information_coefficient | title: Information coefficient (IC) | group: Backtesting | covers: backtest:ic -->
On a given day, rank all stocks by a score and by their return over the next weeks, and measure how
well the two rankings agree (from −1 to +1). The average over many days is the IC. 0 means the
score was no help; even 0.03 to 0.05 is a meaningful edge in practice. The *t-stat* in the hover
text says how reliable that average is: above about 2 is a hint, above 3 is convincing. It's
corrected for overlap: returns over 20 days measured every 5 days share most of their days,
which would otherwise make the t-stat look about twice as sure as it should.

<!-- term: event_study | title: Event study | group: Backtesting | covers: backtest:event_study -->
Measuring what prices did, on average, in the days after a kind of event, across many stocks and
dates, usually compared with the market over the same days.

<!-- term: benchmark_alpha_beta | title: Benchmark, alpha and beta | group: Backtesting | covers: backtest:benchmark, backtest:alpha, backtest:beta -->
The *benchmark* is what you'd have earned by simply buying the index (SPY for US stocks, XIU for
Canadian ones). *Beta* says how much the strategy moved with the market (1 = in step). *Alpha* is
the yearly return beyond what that market exposure explains.

<!-- term: research_splits | title: Design, validation and holdout years | group: Research | covers: research:design, research:validation, research:holdout -->
Research splits history by date. *Design* years are used freely to judge signals. *Validation*
years check the conclusions a few times. The *holdout* (the most recent years) stays unseen until
the very end, so there's one honest test left. A short gap (embargo) before each boundary stops
returns from reaching into the next period.

<!-- term: gradient_boosting | title: Gradient-boosted trees | group: Research | covers: research:gbt, research:interactions -->
A machine-learning model made of many small decision trees, each correcting the errors of the
ones before. It can find combinations (for example "momentum only works in a rising market").
The research run compares it with the same trees forbidden to combine signals: if both score
about the same, combinations add nothing and a simple weighted model is just as good.

<!-- term: ridge_regression | title: Ridge regression and IC weighting | group: Research | covers: research:ridge, research:ic_weighted -->
Two simple ways to weight signals. *IC-weighted* gives each signal a weight in line with how
reliably it predicted returns. *Ridge regression* finds the weights that best predict returns
while keeping them small and steady. Both are easy to understand and hard to overfit.

<!-- term: deflated_sharpe | title: Deflated Sharpe ratio | group: Research | covers: optimizer:deflated_sharpe, optimizer:trials -->
If you try enough strategies, one will look great by luck. The *deflated Sharpe* asks how
likely the winner's Sharpe ratio is to be real, given how many settings were tried and how
uneven the returns were. Near 1 = probably real. Below 0.95 = it could easily be luck.
Autopilot also counts the trading rules its earlier runs tried on the same history, so the bar
rises as it searches more.

<!-- term: pbo | title: Probability of backtest overfitting (PBO) | group: Research | covers: optimizer:pbo -->
History is cut into pieces, and each setting is ranked on half of them. PBO counts how often
the best setting on one half then lands in the bottom half on the other half. A low PBO
(below 0.2) means the winner tends to stay good. Around 0.5 means picking the winner was
no better than a coin flip.

<!-- term: plateau | title: Plateau (choosing robust settings) | group: Research | covers: optimizer:plateau, optimizer:heatmap -->
Each setting is scored by the average of itself and its neighbours (one step up or down on
one setting). The winner is the middle of a broad good area rather than a lone peak. A lone
peak usually comes from luck in a few trades.

<!-- term: deep_search | title: Deep search and sensitivity | group: Research | covers: optimizer:deep_search, optimizer:sensitivity, optimizer:walk_forward -->
A *sensitivity* chart moves one setting through its values while everything else stays as it
is, and shows the IC at each value. A smooth slope or a flat top is an effect you can rely on.
One tall bar among short ones is probably luck. *Walk-forward* repeats the search's choice
year by year, using only the years before, and scores it on the year after: it estimates what
the search would really have added.

<!-- term: random_portfolios | title: Random portfolios and bootstrap | group: Research | covers: optimizer:random, optimizer:bootstrap, optimizer:leave_year_out -->
*Random portfolios* use the same stocks and the same rules, but deal the scores out at random
each day. The real model should beat about 95% of them. The *bootstrap* reshuffles blocks of
the strategy's own days to give a range of likely results. *Leave-one-year-out* shows the
result with each year removed, so you can see if one lucky year carried everything.
