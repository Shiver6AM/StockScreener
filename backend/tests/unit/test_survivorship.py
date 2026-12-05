"""R7: rebuilding past S&P 500 membership, ticker changes, and coverage per year."""

from datetime import date

import pytest

from stockscreener.markets import Market
from stockscreener.providers.base import ProviderError, UniverseEntry
from stockscreener.providers.index_history import Change, parse_changes, parse_snapshots
from stockscreener.survivorship import (
    _years,
    build_runs,
    coverage_by_year,
    coverage_lines,
    coverage_warning,
    merge_renames,
    sample_days,
    weak_years,
)
from tests.helpers import FIXTURES

D = date


def snaps(*rows: tuple[date, str]) -> list[tuple[date, frozenset[str]]]:
    return [(d, frozenset(t.split())) for d, t in rows]


def entry(sym: str, added: date | None) -> UniverseEntry:
    return UniverseEntry(sym, Market.US, sym, None, None, None, added)


def test_parse_snapshots_and_changes() -> None:
    rows = parse_snapshots('date,tickers\n2001-01-02,"B,A,BRK-B"\n2000-01-03,"A"\n')
    assert rows == [
        (D(2000, 1, 3), frozenset({"A"})),
        (D(2001, 1, 2), frozenset({"A", "B", "BRK.B"})),
    ]
    with pytest.raises(ProviderError):
        parse_snapshots("x,y\n")
    ch = parse_changes((FIXTURES / "wiki_sp500_changes.html").read_text())
    assert ch == sorted(ch, key=lambda c: c.effective)
    leh = next(c for c in ch if c.removed == "LEH")
    assert leh.effective == D(2008, 9, 16) and leh.removed_name == "Lehman Brothers"
    assert any(c.added is None and c.removed == "CTVA" for c in ch)  # removal only
    assert any(c.removed is None and c.added == "VYLR" for c in ch)  # addition only


def test_runs_from_snapshots_then_changes() -> None:
    s = snaps(
        (D(2005, 1, 3), "A B C"),
        (D(2008, 9, 16), "A C D"),  # B leaves, D joins
        (D(2012, 5, 1), "A B C D"),  # B is back
    )
    changes = [
        Change(D(2008, 9, 16), "D", "Dee", "B", "Bee Corp"),  # before the last snapshot: names only
        Change(D(2015, 3, 2), "E", "Eee", "C", "Cee"),
        Change(D(2016, 1, 4), None, None, "D", "Dee"),
    ]
    h = build_runs(s, changes)
    assert h.first == D(2005, 1, 3) and h.last == D(2016, 1, 4)
    assert h.runs["B"] == [(D(2005, 1, 3), D(2008, 9, 16)), (D(2012, 5, 1), None)]
    assert h.runs["C"] == [(D(2005, 1, 3), D(2015, 3, 2))]
    assert h.runs["D"] == [(D(2008, 9, 16), D(2016, 1, 4))]
    assert h.runs["E"] == [(D(2015, 3, 2), None)]
    assert h.names["B"] == "Bee Corp" and h.names["E"] == "Eee"


def test_ticker_change_is_merged() -> None:
    # FB joined in 2013 and became META in 2022; X replaced Y the same day (not a rename)
    s = snaps(
        (D(2010, 1, 4), "A Y"),
        (D(2013, 12, 23), "A Y FB"),
        (D(2022, 6, 9), "A META X"),
    )
    h = merge_renames(
        build_runs(s, []),
        [entry("A", D(1990, 1, 1)), entry("META", D(2013, 12, 23)), entry("X", D(2022, 6, 9))],
    )
    assert h.renamed == {"FB": "META"}
    assert "FB" not in h.runs and h.runs["META"] == [(D(2013, 12, 23), None)]
    assert h.runs["Y"] == [(D(2010, 1, 4), D(2022, 6, 9))]  # a real removal stays
    assert h.runs["X"] == [(D(2022, 6, 9), None)]


def test_ambiguous_ticker_change_is_left_alone() -> None:
    # two tickers that joined around NEW's "date added" left the day NEW's run starts
    s = snaps((D(2010, 1, 4), "A"), (D(2013, 2, 1), "A P Q"), (D(2020, 3, 2), "A NEW R"))
    cur = [entry("A", None), entry("NEW", D(2013, 2, 1)), entry("R", D(2020, 3, 2))]
    h = merge_renames(build_runs(s, []), cur)
    assert h.renamed == {} and "P" in h.runs and "Q" in h.runs


def test_rename_needs_a_matching_join_date() -> None:
    # OLD left the day NEW's run started, but joined years before NEW's "date added"
    s = snaps((D(2001, 6, 29), "A OLD"), (D(2004, 4, 29), "A NEW"))
    h = merge_renames(build_runs(s, []), [entry("A", None), entry("NEW", D(2002, 12, 20))])
    assert h.renamed == {}


def test_missed_ticker_change() -> None:
    # the changes table missed PSKY -> SKYD: one stale open run, one member with no run
    s = snaps((D(2020, 1, 2), "A PSKY"))
    h = merge_renames(build_runs(s, []), [entry("A", None), entry("SKYD", D(2025, 8, 8))])
    assert h.renamed == {"PSKY": "SKYD"} and h.runs["SKYD"] == [(D(2020, 1, 2), None)]


def test_coverage_by_year() -> None:
    assert sample_days(D(2020, 1, 15), D(2020, 4, 1)) == [
        D(2020, 2, 1),
        D(2020, 3, 1),
        D(2020, 4, 1),
    ]
    members = {
        1: [(D(2018, 1, 1), None)],
        2: [(D(2018, 1, 1), D(2019, 7, 1))],  # left mid-2019, no prices at all
        3: [(D(2019, 7, 1), None)],
    }
    priced = {1: (D(2010, 1, 1), D(2020, 12, 31)), 3: (D(2019, 6, 3), D(2020, 12, 31))}
    cov = {c["year"]: c for c in coverage_by_year(members, priced, D(2018, 1, 1), D(2020, 12, 31))}
    assert cov[2018] == {"year": 2018, "members": 2, "with_prices": 1, "coverage": 0.5}
    assert cov[2020]["coverage"] == 1.0
    assert weak_years(list(cov.values())) == [2018, 2019]
    w = coverage_warning(list(cov.values()), history=True)
    assert w and "2018-2019" in w and "50%" in w
    assert coverage_warning([cov[2020]], history=True) is None
    assert "haven't been loaded" in (coverage_warning([cov[2020]], history=False) or "")
    lines = coverage_lines({"history": True, "years": list(cov.values()), "warning": w})
    assert "| 2018 | 2 | 1 | 50% |" in lines
    assert _years([2007, 2008, 2009, 2012, 2014, 2015]) == "2007-2009, 2012 and 2014-2015"
