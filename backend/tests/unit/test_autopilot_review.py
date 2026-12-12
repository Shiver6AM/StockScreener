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
