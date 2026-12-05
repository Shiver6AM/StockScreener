from datetime import UTC, date, datetime

import pytest

from stockscreener.markets import (
    Market,
    SymbolError,
    display_symbol,
    last_completed_session,
    parse_symbol,
    session_close_utc,
    sessions,
    yahoo_symbol,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("aapl", ("AAPL", Market.US)),
        (" BRK-B ", ("BRK.B", Market.US)),
        ("BRK.B", ("BRK.B", Market.US)),
        ("ry.to", ("RY", Market.TSX)),
        ("BBD-B.TO", ("BBD.B", Market.TSX)),
        ("BIP.UN.TO", ("BIP.UN", Market.TSX)),
    ],
)
def test_parse_symbol(text: str, expected: tuple[str, Market]) -> None:
    assert parse_symbol(text) == expected


@pytest.mark.parametrize("bad", ["", "  ", "AA PL", ".TO", "TOOLONGSYMBOL1", "A$B"])
def test_parse_symbol_rejects(bad: str) -> None:
    with pytest.raises(SymbolError):
        parse_symbol(bad)


def test_display_and_yahoo_symbols() -> None:
    assert display_symbol("RY", Market.TSX) == "RY.TO"
    assert display_symbol("AAPL", "US") == "AAPL"
    assert yahoo_symbol("BRK.B", Market.US) == "BRK-B"
    assert yahoo_symbol("BBD.B", Market.TSX) == "BBD-B.TO"


def test_calendars_know_national_holidays() -> None:
    tsx = sessions(Market.TSX, date(2026, 6, 29), date(2026, 7, 6))
    us = sessions(Market.US, date(2026, 6, 29), date(2026, 7, 6))
    assert date(2026, 7, 1) not in tsx  # Canada Day
    assert date(2026, 7, 1) in us
    assert date(2026, 7, 3) not in us  # US Independence Day observed (Jul 4 is Saturday)
    assert date(2026, 7, 3) in tsx


def test_last_completed_session() -> None:
    # Wed 2026-12-02 15:00 ET (20:00 UTC): market still open -> previous day
    assert last_completed_session(Market.US, datetime(2026, 12, 2, 20, 0, tzinfo=UTC)) == date(
        2026, 12, 1
    )
    # 17:00 ET (22:00 UTC): close + 30 min passed -> today
    assert last_completed_session(Market.US, datetime(2026, 12, 2, 22, 0, tzinfo=UTC)) == date(
        2026, 12, 2
    )
    # Sunday -> Friday
    assert last_completed_session(Market.TSX, datetime(2026, 12, 6, 12, 0, tzinfo=UTC)) == date(
        2026, 12, 4
    )


def test_session_close_utc() -> None:
    assert session_close_utc(Market.US, date(2026, 12, 2)) == datetime(
        2026, 12, 2, 21, 0, tzinfo=UTC
    )


def test_calendars_cover_old_price_history() -> None:
    # the library's default range starts 20 years before today (a moving edge): bars older
    # than that used to raise DateOutOfBounds (optimizer run #6)
    assert session_close_utc(Market.US, date(1999, 6, 1)) == datetime(1999, 6, 1, 20, tzinfo=UTC)
    assert session_close_utc(Market.TSX, date(2001, 3, 1)).date() == date(2001, 3, 1)
    assert len(sessions(Market.US, date(2000, 1, 1), date(2000, 12, 31))) == 252
    # before the calendar's start: a plain 16:00 local fallback, no error
    assert session_close_utc(Market.US, date(1965, 1, 4)).hour == 21
