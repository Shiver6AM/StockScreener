# 0014: Alerts and the daily briefing (Phase 7, part 1)

**Status:** accepted (2026-12-05)

## Why
SPEC §1a asks for alerts through Discord webhooks first, with each user setting their own
webhook, behind an interface so push notifications can come later. Feature list items 1 and 2
ask for alerts (score threshold, rating change, pattern, major news, insider buying) and a
daily briefing. The owner approved Phase 7 on 2026-12-05. This part covers alerts and the
briefing. Portfolio, paper trading and the journal come in part 2.

## Design
- **Pure logic** in `alerts/`:
  - `rules.py`: seven rule kinds (`rating_change`, `score_cross`, `pattern`, `insider_buying`,
    `news_event`, `pump_warning`, `earnings_soon`), each with a Pydantic params model, plus
    `evaluate` (facts → candidates).
  - `delivery.py`: quiet hours, the hourly message limit, expiry and Discord-sized messages.
  - `briefing.py`: the briefing template.
  - `channels.py`: the `AlertChannel` protocol and `DiscordWebhookChannel`.
  - `service.py`: database loading, storing and delivery.
- **Facts, not rules, are deduplicated.** Every candidate's `key` names the fact, for example
  `rating:<profile>:<security>:<date>` or `news:<item>`. `alert_events` has a unique
  `(user_id, key)`, so a fact alerts once even if two rules match it or the job runs again.
- **Only recent, public facts.** Rules read scores, signals, Form 4 purchases and news that
  were public at `now` (`available_at <= now`) and no older than 4 days. A new rule therefore
  covers the last weekend, not old history. Scores come from the stored nightly `scores` of
  the model's latest version. Nothing new is computed and `score()` is unchanged.
- **Scope.** A rule watches one watchlist, or all of the user's watchlists. Holdings will be
  added with the portfolio (part 2), together with "sell signal on a holding".
- **Delivery** (`alert_settings`, one row per user):
  - The webhook URL must be a Discord webhook link.
  - Quiet hours are local times in the user's time zone and may wrap midnight. Alerts wait
    and arrive when quiet hours end.
  - At most `max_per_hour` messages an hour. Alerts found together go into one message, at
    most 25 alerts per delivery.
  - Alerts expire after 24 hours, or 12 hours for a briefing, instead of arriving late.
  - A failed send keeps the alert pending, up to 5 attempts, and the error is shown on the
    settings tab.
  - Messages turn off mentions (`allowed_mentions: {parse: []}`), so a headline can't ping
    anyone. Each message ends with the disclaimer.
- **Daily briefing**, template-only: rating changes, the biggest score moves over 1 and 5
  days, earnings within 7 days, notable news from the last 24 hours, insider buying and pump
  warnings. It is stored as an `alert_events` row (`briefing:<local date>`) so it goes
  through the same delivery rules and appears in the history. Users choose the hour, the
  model, which sections to include (`briefing_sections`, empty = all) and whether it also
  comes on weekends (`briefing_weekdays_only`, on by default). A Claude-written version
  waits for `LLMClient` (rule 10).
- **Jobs**:
  - `evaluate_alerts` runs every 15 minutes, raising alerts, queueing due briefings and
    delivering.
  - It is also queued right after `score_universe_job`, so rating alerts don't wait.
  - A briefing is due from its local hour for three hours, so a missed run catches up.
  - CLI: `stockscreener data alerts`.

## Webhook secrecy
The webhook URL is a credential: anyone who has it can post to the channel. It is stored in
`alert_settings` like other user data and never returned by the API (only `…` plus the last
4 digits of the webhook id). It isn't encrypted at rest: the database is private to the
server, and an encryption key on the same server would add little. If a link leaks, the user
deletes the webhook in Discord and adds a new one.

## Not done
- Rate limiting per alert kind or per stock. The per-hour message limit and batching have
  been enough in tests.
- Push and email channels. `AlertChannel` is the place to add them (Phase 8 PWA).
