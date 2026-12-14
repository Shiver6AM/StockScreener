"""Search memory (ADR 0022): what earlier deep searches found, carried into the next one.

Each deep search remembers its best few weightings (by design-year IC, plateau first) and how
much each knob moved results one at a time. The next run on the same data starts extra guided
searches from those weightings and looks at the knobs that have mattered before first, so runs
build on each other instead of starting over.

Only design-year numbers are kept: a validation result never steers a later search (that would
make the validation years part of the search, run after run). Weightings are stored compactly
(one list of knob names, one list of values per weighting) so a run's summary stays small.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel, Field

REMEMBER = 5  # weightings each run passes on
KEEP = 10  # weightings the memory holds (the best, from the latest runs)
RUNS = 10  # earlier runs the memory is built from (newest first)


class Remembered(BaseModel):
    point: dict[str, float]  # knob -> value
    design_ic: float
    plateau_ic: float
    run_id: int | None = None


class SearchMemory(BaseModel):
    points: list[Remembered] = Field(default_factory=list)
    influence: dict[str, float] = Field(default_factory=dict)  # knob -> average IC range
    runs: list[int] = Field(default_factory=list)  # optimizer runs it came from

    def empty(self) -> bool:
        return not self.points and not self.influence


def pack(points: Sequence[tuple[Mapping[str, float], float, float]]) -> dict[str, Any]:
    """A run's best weightings in the compact stored form:
    {"keys": [...], "points": [[v, ...], ...], "design_ic": [...], "plateau_ic": [...]}."""
    keys = sorted({k for p, _, _ in points for k in p})
    return {
        "keys": keys,
        # a knob a weighting lacks is stored as null (and left out again when read)
        "points": [
            [None if k not in p else round(float(p[k]), 4) for k in keys] for p, _, _ in points
        ],
        "design_ic": [round(float(d), 5) for _, d, _ in points],
        "plateau_ic": [round(float(q), 5) for _, _, q in points],
    }


def _unpack(block: Mapping[str, Any]) -> list[tuple[dict[str, float], float, float]]:
    keys = list(block.get("keys") or [])
    out = []
    for vals, d, q in zip(
        block.get("points") or [],
        block.get("design_ic") or [],
        block.get("plateau_ic") or [],
        strict=False,
    ):
        if len(vals) != len(keys) or d is None or q is None:
            continue
        point = {k: float(v) for k, v in zip(keys, vals, strict=True) if v is not None}
        out.append((point, float(d), float(q)))
    return out


def build(runs: Iterable[tuple[int, Mapping[str, Any]]]) -> SearchMemory | None:
    """The memory from earlier runs' deep-search summaries, newest first: (run id, the
    summary's "deep" block). Reads only the stored best weightings with their design-year
    ICs and the knobs' design-year IC ranges; anything else in the summary is ignored."""
    seen: dict[tuple[tuple[str, float], ...], Remembered] = {}
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    used: list[int] = []
    for run_id, deep in list(runs)[:RUNS]:
        if not isinstance(deep, Mapping) or "error" in deep:
            continue
        block = deep.get("memory")
        took = False
        if isinstance(block, Mapping):
            for point, d, q in _unpack(block):
                key = tuple(sorted(point.items()))
                if key not in seen or q > seen[key].plateau_ic:
                    seen[key] = Remembered(point=point, design_ic=d, plateau_ic=q, run_id=run_id)
                took = True
            for k, v in (block.get("influence") or {}).items():
                if v is not None:
                    sums[k] = sums.get(k, 0.0) + float(v)
                    counts[k] = counts.get(k, 0) + 1
                    took = True
        if took:
            used.append(run_id)
    if not used:
        return None
    best = sorted(seen.values(), key=lambda r: (-r.plateau_ic, -r.design_ic))[:KEEP]
    return SearchMemory(
        points=best,
        influence={k: round(sums[k] / counts[k], 5) for k in sorted(sums)},
        runs=used,
    )
