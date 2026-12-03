"""Bank of Canada Valet API: official daily USD/CAD rate (free, no key).

FXUSDCAD (published ~16:30 ET) starts on 2017-01-03. Earlier years come from the legacy noon
rate IEXE0101 (2007-05-01 to 2017-04-28), published at noon, so it is never later than the
availability the app assumes for a day's rate.
"""

from datetime import date
from typing import Any

import httpx
import polars as pl

from stockscreener.providers.base import USER_AGENT, ProviderError, RateLimiter, with_retries

URL = "https://www.bankofcanada.ca/valet/observations/{series}/json"
SERIES = "FXUSDCAD"
NOON_SERIES = "IEXE0101"


def parse_observations(payload: dict[str, Any], series: str = SERIES) -> pl.DataFrame:
    try:
        obs = payload["observations"]
    except (KeyError, TypeError) as exc:
        raise ProviderError("Unexpected Bank of Canada response") from exc
    dates, rates = [], []
    for o in obs:
        value = (o.get(series) or {}).get("v")
        if value in (None, ""):
            continue
        dates.append(date.fromisoformat(o["d"]))
        rates.append(float(value))
    return pl.DataFrame(
        {"date": dates, "rate": rates}, schema={"date": pl.Date, "rate": pl.Float64}
    )


class BankOfCanadaFx:
    name = "bankofcanada"

    def __init__(self) -> None:
        self._limiter = RateLimiter(1.0)

    async def _series(self, series: str, start: date, end: date) -> pl.DataFrame:
        async def call() -> dict[str, Any]:
            await self._limiter.wait()
            async with httpx.AsyncClient(timeout=30, headers={"User-Agent": USER_AGENT}) as c:
                r = await c.get(
                    URL.format(series=series),
                    params={"start_date": start.isoformat(), "end_date": end.isoformat()},
                )
                r.raise_for_status()
                data: dict[str, Any] = r.json()
                return data

        return parse_observations(await with_retries(call, what="Bank of Canada FX"), series)

    async def usd_cad(self, start: date, end: date) -> pl.DataFrame:
        return await self._series(SERIES, start, end)

    async def usd_cad_noon(self, start: date, end: date) -> pl.DataFrame:
        return await self._series(NOON_SERIES, start, end)
