import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "streamlit"))

from finder import hit_label


def test_hit_label_says_which_listing() -> None:
    us = {"symbol": "SHOP", "name": "Shopify Inc.", "market": "US", "exchange": "NASDAQ"}
    tsx = {"symbol": "SHOP.TO", "name": "Shopify Inc.", "market": "TSX", "exchange": "Toronto"}
    etf = {"symbol": "XIU.TO", "name": "iShares", "market": "TSX", "kind": "ETF", "tracked": True}
    assert hit_label(us) == "SHOP · Shopify Inc. — NASDAQ (US)"
    assert hit_label(tsx) == "SHOP.TO · Shopify Inc. — Toronto (TSX)"
    assert hit_label(etf) == "XIU.TO · iShares — Toronto (TSX) — ETF — ✓ has data"
