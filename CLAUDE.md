# CLAUDE.md

Personal stock research tool: news/social sentiment + technical + fundamental analysis → composite buy/sell rating, with an editable weight model, backtesting, alerts and (later) paper/auto trading. US + TSX stocks. Swing (days–weeks) and long-term (~18 months) horizons.

**Read first:** `docs/SPEC.md` (requirements; §1a = decisions), `docs/ARCHITECTURE.md` (design), `docs/PLAN.md` (phased tasks; tick boxes as work lands).

## Status

Pre-code. Architecture and plan are drafts awaiting the owner's approval. **Don't start a phase until the owner approves it.**

## Stack

Python 3.12 (uv), FastAPI, SQLAlchemy 2 + Alembic, Pydantic v2, Polars, TA-Lib/pandas-ta, FinBERT (PyTorch CPU), ARQ + Redis, PostgreSQL 16 + TimescaleDB + pgvector, Streamlit (MVP UI, talks only to the API), Docker Compose. Deployed on Oracle Cloud Always Free (**ARM64**), private access via Tailscale.

## Commands (planned; update once scaffolded)

```bash
docker compose -f infra/docker-compose.yml up -d     # full stack
cd backend && uv sync                                 # install deps
uv run pytest                                         # all tests
uv run pytest tests/lookahead                         # look-ahead-bias suite (must pass)
uv run ruff check . && uv run ruff format --check .   # lint/format
uv run mypy src                                       # types
uv run alembic upgrade head                           # migrations
```

## Non-negotiable rules

1. **No look-ahead bias.** Scoring code reads data only through `PointInTimeView` (filters on `available_at <= as_of`). Fundamentals are keyed by filing date, not period end. Live scoring and backtests use the same `score()` function. Any change to scoring, PIT or backtest code needs look-ahead tests.
2. **Timestamps:** store UTC, timezone-aware. Use exchange calendars (XNYS, XTSE) for trading days. Display in market time.
3. **Currencies:** every security has a currency. Convert with point-in-time Bank of Canada USD/CAD rates. Never mix currencies silently.
4. **External sources go through provider interfaces** (`providers/`), with rate limiting, caching, retries and quota tracking. Free tiers only unless the owner approves otherwise. Respect terms of service. No scraping that a site forbids, no paywall bypassing.
5. **Secrets** only in `.env` (never committed). Keep `.env.example` updated.
6. **ARM64:** every new dependency/image must work on linux/arm64.
7. **Multi-user:** user-owned data (watchlists, model configs, portfolios, alerts) is always scoped by `user_id`. Market data is shared.
8. **Trading safety:** never place real orders. Live broker code (Phase 8) must go through the risk-limit layer and kill switch and needs explicit owner opt-in.
9. **Model configs are versioned and never overwritten.**
10. The Claude API is optional, behind `LLMClient`, off by default, with a spend cap.

## Conventions

- Type hints everywhere. mypy strict on `src/`. Pydantic for config and external payloads.
- Polars for analytics. pandas only where a library requires it.
- Tests next to the behaviour: unit for pure logic, integration with a dockerized Postgres, fixtures recorded from providers (no live API calls in CI).
- Small, focused commits. Update `docs/` and this file when commands or architecture change. Significant decisions go in `docs/decisions/` as short ADRs.
- UI text and the app must show "Personal research tool, not investment advice."
