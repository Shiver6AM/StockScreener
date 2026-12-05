"""Finding a stock by name or ticker (Yahoo search), limited to US exchanges and the TSX."""

import json
from typing import Any

import pytest

from stockscreener.markets import Market
from stockscreener.providers import search as search_mod
from stockscreener.providers.base import ProviderError
from stockscreener.providers.search import YahooSearch, parse_quotes
from tests.helpers import FIXTURES

QUOTES: dict[str, list[dict[str, Any]]] = json.loads((FIXTURES / "yahoo_search.json").read_text())


def keys(q: str) -> list[tuple[str, Market, str]]:
    return [(h.symbol, h.market, h.kind) for h in parse_quotes(QUOTES[q])]


def test_both_listings_of_a_cross_listed_company() -> None:
    hits = parse_quotes(QUOTES["shopify"])
    assert keys("shopify")[:2] == [("SHOP", Market.US, "stock"), ("SHOP", Market.TSX, "stock")]
    assert hits[0].exchange == "NASDAQ" and hits[1].exchange == "Toronto"
    assert hits[1].name == "Shopify Inc." and hits[1].sector == "Technology"
    assert ("SHPD", Market.TSX, "ETF") in keys("shopify")


def test_otc_foreign_and_futures_are_dropped() -> None:
    assert keys("royal bank") == [
        ("RY", Market.TSX, "stock"),
        ("RY", Market.US, "stock"),
        ("RY.PS", Market.TSX, "stock"),  # Yahoo's RY-PS.TO, stored like other share classes
    ]
    assert [k[0] for k in keys("ry")] == ["RY", "RY", "RYTM"]  # no RY=F, no OTC RYCEY
    assert [k[0] for k in keys("apple")] == ["AAPL", "APLE"]


def test_bad_rows_are_skipped() -> None:
    rows = [
        {"symbol": "", "exchange": "NMS", "quoteType": "EQUITY"},
        {"symbol": "BAD SYMBOL", "exchange": "NYQ", "quoteType": "EQUITY"},
        {"symbol": "VOD.L", "exchange": "NYQ", "quoteType": "EQUITY"},  # mislabelled
        {"symbol": "XYZ", "exchange": "NYQ", "quoteType": "MUTUALFUND"},
        {"symbol": "ABC", "exchange": "NYQ", "quoteType": "EQUITY"},
        {"symbol": "ABC", "exchange": "NYQ", "quoteType": "EQUITY"},  # duplicate
    ]
    hits = parse_quotes(rows)
    assert [(h.symbol, h.name) for h in hits] == [("ABC", "ABC")]


async def test_search_is_cached_and_errors_are_provider_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class FakeSearch:
        def __init__(self, text: str, **_: object) -> None:
            calls.append(text)
            if text == "boom":
                raise RuntimeError("blocked")
            self.quotes = QUOTES["shopify"]

    monkeypatch.setattr(search_mod.yf, "Search", FakeSearch)
    s = YahooSearch(min_interval=0)
    first = await s.search("Shopify", limit=3)
    assert [h.symbol for h in first] == ["SHOP", "SHOP", "SHPD"]
    assert await s.search("  shopify ", limit=3) == first
    assert calls == ["Shopify"] and s.requests == 1
    with pytest.raises(ProviderError):
        await s.search("boom")
