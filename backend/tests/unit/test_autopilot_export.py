"""The Autopilot review export's pure parts."""

from stockscreener.autopilot.export import (
    compact_config,
    digest,
    sample_curve,
    weight_moves,
    weights_of,
)
from stockscreener.scoring.config import long_term_default, swing_default


def test_compact_config_drops_trees_only() -> None:
    cfg = {"horizon": "swing", "ml": {"features": ["a"], "trees": [{}, {}], "trained": {"rows": 9}}}
    out = compact_config(cfg)
    assert out is not None
    assert out["ml"] == {"features": ["a"], "trained": {"rows": 9}, "tree_count": 2}
    assert out["horizon"] == "swing" and "trees" in cfg["ml"]  # the input is untouched
    assert compact_config(None) is None
    assert compact_config({"horizon": "swing"}) == {"horizon": "swing"}


def test_weights_of_is_short() -> None:
    w = weights_of(swing_default().model_dump(mode="json"))
    assert w is not None
    assert set(w) >= {"technical", "fundamental"}
    assert isinstance(w["technical"]["weight"], float)
    assert weights_of(None) is None


def test_weight_moves_lists_the_biggest_changes() -> None:
    a = swing_default().model_dump(mode="json")
    b = long_term_default().model_dump(mode="json")
    moves = weight_moves(a, b)
    assert moves and all(abs(m["to"] - m["from"]) >= 0.005 for m in moves)
    sizes = [abs(m["to"] - m["from"]) for m in moves]
    assert sizes == sorted(sizes, reverse=True)
    assert weight_moves(a, a) == []
    assert weight_moves(None, b) == []


def test_sample_curve_keeps_the_last_point() -> None:
    pts = [{"date": str(i)} for i in range(12)]
    assert [p["date"] for p in sample_curve(pts, 5)] == ["0", "5", "10", "11"]
    assert [p["date"] for p in sample_curve(pts[:11], 5)] == ["0", "5", "10"]
    assert sample_curve([], 5) == []


def _cand(i: int, source: str, status: str, failed: int, score: float | None) -> dict:  # type: ignore[type-arg]
    gates = [{"check": f"c{k}", "passed": k >= failed} for k in range(10)]
    return {
        "id": i,
        "source": source,
        "status": status,
        "gates": gates,
        "score": score,
        "created_at": f"2026-12-0{i}",
    }


def test_digest_finds_patterns() -> None:
    cands = [
        _cand(1, "tweak", "rejected", 3, -1.0),
        _cand(2, "fresh", "rejected", 1, 0.5),
        _cand(3, "tweak", "paper", 0, 2.0),
        {"id": 4, "source": "classic", "status": "optimizing", "gates": None, "score": None},
    ]
    d = digest(cands)
    assert d["by_source"] == {
        "tweak": {"rejected": 1, "paper": 1},
        "fresh": {"rejected": 1},
        "classic": {"optimizing": 1},
    }
    assert d["judged_by_checks"] == 3
    assert d["check_failures"] == {"c0": 2, "c1": 1, "c2": 1}
    assert [n["id"] for n in d["near_misses"]] == [2]
    assert [b["score"] for b in d["best_validation_excess_over_time"]] == [-1.0, 0.5, 2.0]
