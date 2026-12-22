"""Compact review file and its GitHub publisher (ADR 0021). No live GitHub calls."""

import base64
import json
from typing import Any

import httpx
import pytest

from stockscreener.autopilot import review
from stockscreener.providers.base import ProviderError
from stockscreener.providers.github import GitHubFiles


def _export(n_candidates: int = 12) -> dict[str, Any]:
    cand = {
        "source": "tweak",
        "status": "rejected",
        "score": -0.5,
        "reason": "Failed",
        "gates": [{"check": "x", "value": 1, "passed": True}],
        "config": {"big": "x" * 5000},
        "started_from": {"big": 1},
        "weights": {"technical": 0.5},
    }
    return {
        "about": {"exported_at": "2026-12-12T15:30:00+00:00", "rules": {"r": 1}, "sections": "…"},
        "settings": {"enabled": True},
        "data": {"latest_price_date": "2026-12-11"},
        "trials_total": 100,
        "progress": {"verdict": "On track", "findings": []},
        "digest": {"candidates": n_candidates},
        "champion": {
            "overview": {"name": "Autopilot"},
            "versions": [
                {"version": 1, "weights": {"a": 1}, "config": {"big": 1}, "note": "start"},
                {"version": 2, "weights": {"a": 2}, "config": {"big": 2}, "note": "promoted"},
            ],
            "paper_record": {"stats": {}},
        },
        "candidates": [{**cand, "id": i} for i in range(1, n_candidates + 1)],
        "running": [],
        "optimizer_runs": [
            {
                "id": i,
                "status": "done",
                "spec": {"size": "full", "champion": {"big": 1}},
                "summary": {
                    "checks": [1],
                    "deep": {"chosen": "x" * 9000, "walk_forward": {"t": 1}},
                },
            }
            for i in range(1, 8)
        ],
        "research_runs": [{"id": 1, "status": "done", "summary": {"big": "x" * 9000}}],
        "log": [{"message": str(i)} for i in range(100)],
    }


def test_compact_review_keeps_what_a_reviewer_needs() -> None:
    r = review.compact_review(_export())
    json.dumps(r, allow_nan=False)
    assert r["progress"]["verdict"] == "On track"
    assert [c["id"] for c in r["candidates_recent"]] == list(range(5, 13))
    assert all("config" not in c and "started_from" not in c for c in r["candidates_recent"])
    assert [c["id"] for c in r["candidates_older"]] == [1, 2, 3, 4]
    assert r["champion"]["weights"] == {"a": 2}
    assert all("config" not in v for v in r["champion"]["versions"])
    runs = r["optimizer_runs_recent"]
    assert [x["id"] for x in runs] == [4, 5, 6, 7]
    assert "champion" not in runs[0]["spec"]
    assert runs[0]["summary"] == {"checks": [1], "deep_walk_forward": {"t": 1}}
    assert "summary" not in r["research_runs"][0]
    assert len(r["log"]) == review.LOG
    assert len(json.dumps(r)) < len(json.dumps(_export())) / 4


def test_few_candidates_are_all_recent() -> None:
    r = review.compact_review(_export(3))
    assert len(r["candidates_recent"]) == 3 and r["candidates_older"] == []


class FakeGitHub:
    """GitHub's contents API in memory."""

    def __init__(self, private: bool = True) -> None:
        self.private = private
        self.files: dict[str, tuple[str, str]] = {}  # path -> (sha, base64 content)
        self.puts: list[dict[str, Any]] = []
        self.auth: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.auth.add(request.headers.get("Authorization", ""))
        path = request.url.path
        if path == "/repos/me/review":
            return httpx.Response(200, json={"private": self.private})
        name = path.removeprefix("/repos/me/review/contents/")
        if request.method == "GET":
            if name not in self.files:
                return httpx.Response(404, json={"message": "Not Found"})
            sha, content = self.files[name]
            return httpx.Response(200, json={"sha": sha, "content": content})
        body = json.loads(request.content)
        self.puts.append(body)
        if name in self.files and body.get("sha") != self.files[name][0]:
            return httpx.Response(409, json={"message": "sha mismatch"})
        self.files[name] = (f"sha{len(self.puts)}", body["content"])
        return httpx.Response(201, json={})

    def files_api(self) -> GitHubFiles:
        return GitHubFiles("me/review", "tok", transport=httpx.MockTransport(self.handler))


async def test_github_files_round_trip() -> None:
    gh = FakeGitHub()
    files = gh.files_api()
    assert await files.read_json("a/b.json") is None
    await files.write_json("a/b.json", {"x": 1}, "first")
    await files.write_json("a/b.json", {"x": 2}, "second")  # sends the current sha
    assert await files.read_json("a/b.json") == {"x": 2}
    assert gh.puts[1]["sha"] == "sha1" and "sha" not in gh.puts[0]
    assert gh.auth == {"Bearer tok"}
    assert json.loads(base64.b64decode(gh.files["a/b.json"][1])) == {"x": 2}
    with pytest.raises(ValueError):
        GitHubFiles("not-a-repo", "tok")


async def test_publish_commits_only_changes_and_never_to_a_public_repo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exports = [_export(), _export(), _export(13)]
    exports[1]["about"]["exported_at"] = "2026-12-13T03:00:00+00:00"  # only the time differs

    async def fake_export(db: Any, user_id: int, now: Any = None) -> dict[str, Any]:
        return exports.pop(0)

    monkeypatch.setattr(review, "build_export", fake_export)
    gh = FakeGitHub()
    files = gh.files_api()
    assert await review.publish(None, 1, files) == "published"  # type: ignore[arg-type]
    assert await review.publish(None, 1, files) == "unchanged"  # type: ignore[arg-type]
    assert await review.publish(None, 1, files) == "published"  # type: ignore[arg-type]
    assert len(gh.puts) == 2 and gh.puts[0]["message"].startswith("Autopilot review 2026-12-12")
    stored = await files.read_json(review.PATH)
    assert stored is not None and stored["digest"] == {"candidates": 13}

    public = FakeGitHub(private=False)
    exports.append(_export())
    with pytest.raises(ProviderError, match="public"):
        await review.publish(None, 1, public.files_api())  # type: ignore[arg-type]
    assert public.puts == []


def _deep(trend_best: float, ic: list[float | None]) -> dict[str, object]:
    return {
        "knobs": [
            {
                "knob": "technical:trend",
                "label": "Trend (technical)",
                "kind": "group",
                "base": 1.0,
                "values": [0.0, 1.0, 2.0],
                "labels": ["0", "1", "2"],
                "base_label": "1",
                "ic": ic,
                "range": 0.02,
                "best": trend_best,
                "best_label": f"{trend_best:g}",
            },
            {
                "knob": "fundamental:valuation",
                "label": "Valuation (fundamental)",
                "kind": "group",
                "base": 1.0,
                "values": [0.0, 1.0, 2.0],
                "labels": ["0", "1", "2"],
                "base_label": "1",
                "ic": [0.03, 0.031, 0.03],
                "range": 0.001,
                "best": 1.0,
                "best_label": "1",
            },
        ],
        "pairs": [
            {
                "x": "Trend (technical)",
                "y": "Valuation (fundamental)",
                "x_values": [0.0, 1.0, 2.0],
                "y_values": [0.0, 2.0],
                # with no valuation weight, trend is best at 2; with a lot, at 0: they interact
                "ic": [[0.01, 0.02, 0.03], [0.04, 0.02, 0.01]],
            }
        ],
        "chosen": {"changes": [{"label": "Trend (technical)", "from_label": "1", "to_label": "2"}]},
        "supported": False,
        "why_not": "The year-by-year check doesn't back it.",
    }


def test_deep_learned_describes_weights_alone_and_in_pairs() -> None:
    out = review._learned(_deep(2.0, [0.01, 0.02, 0.03]))
    assert out is not None
    trend = out["one_at_a_time"][0]
    assert trend["weight"] == "Trend (technical)" and trend["direction"] == "higher"
    assert trend["curve"] == [["0", 0.01], ["1", 0.02], ["2", 0.03]]
    assert out["one_at_a_time"][1]["direction"] == "same"
    pair = out["pairs"][0]
    assert pair["best"] == {"x": 0.0, "y": 2.0, "ic": 0.04}
    assert pair["best_x_by_y"] == [[0.0, 2.0], [2.0, 0.0]] and pair["interact"] is True
    assert pair["spread"] == 0.03
    assert out["chosen_changes"] == [
        {"label": "Trend (technical)", "from_label": "1", "to_label": "2"}
    ]
    assert out["used"] is False and "year-by-year" in out["why_not"]
    assert review._learned({"walk_forward": {}}) is None


def test_weight_findings_across_runs() -> None:
    runs = [
        {"summary": {"deep": _deep(2.0, [0.01, 0.02, 0.03])}},
        {"summary": {"deep": _deep(0.0, [0.03, 0.02, 0.01])}},
        {"summary": {"checks": []}},  # no deep search (machine learning)
        {"summary": None},
    ]
    found = review.weight_findings(runs)
    assert [f["weight"] for f in found] == ["Trend (technical)", "Valuation (fundamental)"]
    trend = found[0]
    assert trend["runs"] == 2 and trend["higher"] == 1 and trend["lower"] == 1
    assert trend["mean_spread"] == 0.02
    assert found[1]["same"] == 2


def test_compact_review_carries_the_weight_findings() -> None:
    ex = _export()
    for r in ex["optimizer_runs"]:  # type: ignore[union-attr]
        r["summary"]["deep"] = {**_deep(2.0, [0.01, 0.02, 0.03]), "walk_forward": {"t": 1}}  # type: ignore[index]
    r = review.compact_review(ex)
    assert r["weight_findings"][0]["runs"] == 7
    learned = r["optimizer_runs_recent"][0]["summary"]["deep_learned"]
    assert learned["one_at_a_time"][0]["best"] == "2"


def test_a_flat_curve_is_not_a_direction() -> None:
    # every value from 0.25 up scores the same: the search names 0.25, but the model's own
    # value does just as well
    knob = {
        "base": 3.0,
        "best": 0.25,
        "values": [0.0, 0.25, 1.0, 3.0],
        "ic": [-0.02, 0.0137, 0.0137, 0.0137],
    }
    assert review._direction(knob) == "same"
    assert review._direction({**knob, "ic": [-0.02, 0.02, 0.0137, 0.0137]}) == "lower"
    # no reading at the model's value: fall back to where the best sits
    assert review._direction({**knob, "base": 2.0}) == "lower"


def test_deep_learned_falls_back_to_pair_briefs() -> None:
    # the stored summary dropped the full pair grids for size; the briefs are kept
    deep = _deep(2.0, [0.01, 0.02, 0.03])
    briefs = [review.pair_brief(p) for p in deep.pop("pairs")]  # type: ignore[attr-defined]
    out = review._learned({**deep, "pair_briefs": briefs})
    assert out is not None and out["pairs"] == briefs and out["pairs"][0]["interact"] is True
