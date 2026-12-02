"""Synthetic point-in-time data for scoring tests (no database)."""

from datetime import UTC, date, datetime, time, timedelta

from stockscreener.scoring.pit import (
    BarObs,
    EarningsObs,
    FxObs,
    NewsRecord,
    PitData,
    SecurityRef,
    SignalObs,
)

SEC = SecurityRef(1, "TEST", "US", "USD")
CAD_SEC = SecurityRef(2, "TCAD", "TSX", "CAD")


def close_of(d: date) -> datetime:
    return datetime.combine(d, time(21, 0), UTC)  # 16:00 New York in winter


def days(end: date, n: int) -> list[date]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return sorted(out)


def continuous(signal_type: str, dates: list[date], score: float) -> list[SignalObs]:
    return [SignalObs(signal_type, d, score, score, close_of(d)) for d in dates]


def event(signal_type: str, d: date, score: float, label: str = "") -> SignalObs:
    return SignalObs(
        signal_type, d, score, abs(score), close_of(d), {"label": label} if label else None
    )


def news(item_id: int, at: datetime, sentiment: float, **kw: object) -> NewsRecord:
    base: dict[str, object] = {
        "item_id": item_id,
        "title": f"Story {item_id}",
        "url": f"https://example.com/{item_id}",
        "source_id": 1,
        "source_name": "Wire",
        "author_id": None,
        "author_name": None,
        "available_at": at,
        "sentiment": sentiment,
        "confidence": 0.9,
        "relevance": 1.0,
        "source_weight": 1.0,
        "author_weight": 1.0,
        "author_muted": False,
        "events": (),
    }
    base.update(kw)
    return NewsRecord(**base)  # type: ignore[arg-type]


def bars(dates: list[date], close: float = 100.0, volume: float = 1_000_000) -> list[BarObs]:
    return [BarObs(d, close, volume, close_of(d)) for d in dates]


def full_data(end: date, *, bullish: bool = True, security: SecurityRef = SEC) -> PitData:
    """Every continuous technical + fundamental signal for 30 sessions up to `end`."""
    from stockscreener.scoring.catalog import signal_catalog

    sign = 1.0 if bullish else -1.0
    ds = days(end, 30)
    sigs: list[SignalObs] = []
    for e in signal_catalog():
        if e.kind == "continuous" and e.category != "news":
            sigs += continuous(e.signal_type, ds, 0.5 * sign)
    return PitData(
        security,
        signals=sigs,
        bars=bars(ds),
        fx=[FxObs(d, 1.4, close_of(d)) for d in ds],
        earnings=[],
    )


__all__ = ["EarningsObs", "SignalObs"]
