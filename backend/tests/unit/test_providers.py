import json
from datetime import date
from typing import Any

import httpx
import polars as pl
import pytest

from stockscreener.markets import Market
from stockscreener.providers import base
from stockscreener.providers.bankofcanada import parse_observations
from stockscreener.providers.base import ProviderError, SymbolRef, with_retries
from stockscreener.providers.router import PriceRouter
from stockscreener.providers.tiingo import parse_prices, split_adjust
from stockscreener.providers.wikipedia import parse_sp500, parse_tsx, parse_tsx60
from stockscreener.providers.yahoo import frame_from_yf, split_download

from ..helpers import FIXTURES, FakePriceProvider, synthetic_bars, yf_fixture


def test_yahoo_frame_conversion() -> None:
    bars = frame_from_yf(yf_fixture("AAPL"))
    assert bars.columns == list(base.BAR_SCHEMA)
    assert bars.height > 700
    split = bars.filter(pl.col("split_ratio") != 1.0)
    assert split.get_column("date").to_list() == [date(2020, 8, 31)]
    assert split.get_column("split_ratio").item() == 4.0
    assert bars.filter(pl.col("dividend") > 0).height == 12
    # prices are split-adjusted: no 4x jump around the split
    around = bars.filter(pl.col("date").is_between(date(2020, 8, 28), date(2020, 8, 31)))
    c = around.get_column("close").to_list()
    assert 0.9 < c[1] / c[0] < 1.1


def test_yahoo_empty_and_split_download() -> None:
    import pandas as pd

    assert frame_from_yf(pd.DataFrame()).is_empty()
    single = yf_fixture("SPY")
    assert set(split_download(single, ["SPY"])) == {"SPY"}
    assert split_download(pd.DataFrame(), ["SPY"]) == {}


def test_tiingo_split_adjust() -> None:
    raw = pl.DataFrame(
        {
            "date": [date(2020, 8, 27), date(2020, 8, 28), date(2020, 8, 31)],
            "open": [500.0, 504.0, 127.0],
            "high": [510.0, 508.0, 131.0],
            "low": [495.0, 498.0, 126.0],
            "close": [500.0, 499.2, 129.0],
            "volume": [100, 200, 800],
            "dividend": [0.0, 0.82, 0.0],
            "split_ratio": [1.0, 1.0, 4.0],
        }
    )
    adj = split_adjust(raw)
    assert adj.get_column("close").to_list() == [125.0, 124.8, 129.0]
    assert adj.get_column("volume").to_list() == [400, 800, 800]
    assert adj.get_column("dividend").to_list()[1] == pytest.approx(0.205)


def test_tiingo_parse() -> None:
    rows = [
        {
            "date": "2024-01-02T00:00:00.000Z",
            "open": 1,
            "high": 2,
            "low": 0.5,
            "close": 1.5,
            "volume": 10,
            "divCash": 0.0,
            "splitFactor": 1.0,
        },
    ]
    bars = parse_prices(rows)
    assert bars.get_column("date").to_list() == [date(2024, 1, 2)]
    assert parse_prices([]).is_empty()


def test_bank_of_canada_parse() -> None:
    payload = json.loads((FIXTURES / "boc_usdcad.json").read_text())
    df = parse_observations(payload)
    assert df.height == 8
    assert all(1.0 < r < 2.0 for r in df.get_column("rate").to_list())
    with pytest.raises(ProviderError):
        parse_observations({"nope": 1})


def test_wikipedia_sp500_parse() -> None:
    entries = parse_sp500((FIXTURES / "wiki_sp500.html").read_text())
    assert len(entries) == 6
    mmm = entries[0]
    assert (mmm.symbol, mmm.market, mmm.name) == ("MMM", Market.US, "3M")
    assert mmm.added_on == date(1957, 3, 4)
    assert mmm.cik == "0000066740"


def test_wikipedia_tsx60_parse() -> None:
    entries = parse_tsx60((FIXTURES / "wiki_tsx60.html").read_text())
    assert len(entries) == 6
    assert all(e.market == Market.TSX and e.symbol and "." not in e.symbol[-3:] for e in entries)


def test_wikipedia_tsx_composite_parse() -> None:
    entries = parse_tsx((FIXTURES / "wiki_tsx_composite.html").read_text())
    by = {e.symbol: e for e in entries}
    assert len(entries) == 24 and all(e.market == Market.TSX for e in entries)
    assert {"RY", "BBD.B", "GIB.A", "TECK.B", "AP.UN"} <= set(by)
    assert by["BBD.B"].name == "Bombardier Inc." and by["BBD.B"].sector == "Industrials"
    assert by["RY"].industry


def test_wikipedia_missing_table() -> None:
    with pytest.raises(ProviderError):
        parse_sp500("<table><tr><th>Foo</th></tr><tr><td>1</td></tr></table>")


async def test_with_retries_recovers_from_429(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(base.asyncio, "sleep", no_sleep)
    calls = {"n": 0}
    req = httpx.Request("GET", "https://example.test")

    async def flaky() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.HTTPStatusError(
                "busy", request=req, response=httpx.Response(429, request=req)
            )
        return "ok"

    assert await with_retries(flaky) == "ok"
    assert calls["n"] == 3

    async def not_found() -> Any:
        raise httpx.HTTPStatusError("nf", request=req, response=httpx.Response(404, request=req))

    with pytest.raises(ProviderError, match="404"):
        await with_retries(not_found)


async def test_router_falls_back_and_counts() -> None:
    ref = SymbolRef("AAPL", Market.US)
    bars = synthetic_bars(Market.US, date(2024, 1, 1), date(2024, 2, 1))

    class Broken(FakePriceProvider):
        async def daily_bars(self, refs, start, end):  # type: ignore[no-untyped-def]
            raise ProviderError("down")

    router = PriceRouter(
        {Market.US: [Broken({}, name="primary"), FakePriceProvider({ref: bars}, name="backup")]}
    )
    got, used = await router.daily_bars([ref], date(2024, 1, 1), date(2024, 2, 1))
    assert used[ref] == "backup"
    assert got[ref].height == bars.height
    assert router.errors["primary"] == 1
    assert router.requests["backup"] == 1
