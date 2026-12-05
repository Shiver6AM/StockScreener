import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "streamlit"))

from page_screener import symbol_to_open

ROWS = [{"symbol": "AAPL"}, {"symbol": "RY.TO"}]


def _event(cells: list[tuple[int, str]] | None = None, rows: list[int] | None = None) -> object:
    return SimpleNamespace(selection=SimpleNamespace(cells=cells or [], rows=rows or []))


def test_clicking_a_symbol_opens_it_right_away() -> None:
    assert symbol_to_open(_event(cells=[(1, "Symbol")]), ROWS) == ("RY.TO", True)


def test_clicking_another_cell_or_selecting_a_row_offers_a_button() -> None:
    assert symbol_to_open(_event(cells=[(0, "Score")]), ROWS) == ("AAPL", False)
    assert symbol_to_open(_event(rows=[1]), ROWS) == ("RY.TO", False)


def test_nothing_selected() -> None:
    assert symbol_to_open(_event(), ROWS) is None
    assert symbol_to_open(None, ROWS) is None
    assert symbol_to_open(_event(cells=[(9, "Symbol")]), ROWS) is None
