# StockScreener

Personal stock research tool (US + TSX) that combines news and social sentiment, technical analysis and fundamentals into a composite buy/sell rating, with an adjustable model and backtesting.

- [docs/SPEC.md](docs/SPEC.md): requirements and decisions
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): design (draft)
- [docs/PLAN.md](docs/PLAN.md): phased plan (draft)

## Quick start (local)

Needs Docker.

```bash
cp .env.example .env            # set POSTGRES_PASSWORD
docker compose -f infra/docker-compose.yml --env-file .env up -d --build
docker compose -f infra/docker-compose.yml --env-file .env exec api stockscreener create-user --admin
```

Then open http://localhost:8501 (dashboard) or http://localhost:8000/docs (API).

To deploy on Oracle Cloud's free tier, follow [infra/oracle/README.md](infra/oracle/README.md).

> Personal research tool only, not investment advice.
