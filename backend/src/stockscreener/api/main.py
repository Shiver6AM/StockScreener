import logging

from fastapi import FastAPI

from stockscreener import DISCLAIMER, __version__
from stockscreener.api.routers import (
    alerts,
    auth,
    autopilot,
    backtests,
    fundamentals,
    health,
    news,
    optimizer,
    paper,
    research,
    scoring,
    securities,
    social,
    system,
    watchlists,
)
from stockscreener.config import get_settings


def create_app() -> FastAPI:
    logging.basicConfig(level=get_settings().log_level)
    app = FastAPI(
        title="StockScreener API",
        version=__version__,
        description=DISCLAIMER,
    )
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(securities.router)
    app.include_router(watchlists.router)
    app.include_router(system.router)
    app.include_router(fundamentals.router)
    app.include_router(news.router)
    app.include_router(social.router)
    app.include_router(scoring.router)
    app.include_router(backtests.router)
    app.include_router(research.router)
    app.include_router(optimizer.router)
    app.include_router(alerts.router)
    app.include_router(paper.router)
    app.include_router(autopilot.router)

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        return {"name": "StockScreener API", "version": __version__, "disclaimer": DISCLAIMER}

    return app


app = create_app()
