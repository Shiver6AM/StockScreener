"""From a research dataset to the scorecard, model comparison, suggestion and report.

Needs only the dataset file and its settings, so it can run anywhere (the server, or a
home PC with `stockscreener research analyze`), no database required."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import polars as pl

from stockscreener.research.config import ResearchError, ResearchSpec, Splits
from stockscreener.research.models import interactions, walk_forward
from stockscreener.research.report import (
    SURVIVORSHIP_YEAR,
    build_report,
    build_summary,
    data_profile,
    dumps,
)
from stockscreener.research.scorecard import kept, part, scorecard, with_period
from stockscreener.research.suggest import flipped, suggest
from stockscreener.scoring.config import ModelConfig

MIN_STOCKS_PER_DATE = 30


@dataclass
class Meta:
    """Saved next to the dataset (`<name>.json`)."""

    spec: ResearchSpec
    config: ModelConfig
    config_name: str
    trials: int
    created: datetime
    membership: dict[str, Any] | None = None  # S&P 500 coverage per year (R7)

    def dump(self) -> str:
        return json.dumps(
            {
                "spec": self.spec.model_dump(mode="json"),
                "config": self.config.model_dump(mode="json"),
                "config_name": self.config_name,
                "trials": self.trials,
                "created": self.created.isoformat(),
                "membership": self.membership,
            }
        )

    @classmethod
    def load(cls, text: str) -> "Meta":
        raw = json.loads(text)
        return cls(
            spec=ResearchSpec.model_validate(raw["spec"]),
            config=ModelConfig.model_validate(raw["config"]),
            config_name=raw.get("config_name", "model"),
            trials=int(raw.get("trials", 0)),
            created=datetime.fromisoformat(raw["created"]),
            membership=raw.get("membership"),
        )


@dataclass
class Outcome:
    summary: dict[str, Any]
    report: str
    suggested: ModelConfig
    changes: list[str]


def warnings_for(
    df: pl.DataFrame,
    spec: ResearchSpec,
    splits: Splits,
    membership: dict[str, Any] | None = None,
) -> list[str]:
    out: list[str] = []
    first = df.get_column("date").min()
    if membership and membership.get("history"):
        if membership.get("warning"):
            out.append(str(membership["warning"]))
    elif (
        isinstance(first, date)
        and first.year < SURVIVORSHIP_YEAR
        and spec.universe not in ("tsx60", "tsxcomp")
    ):
        out.append(
            f"Before {SURVIVORSHIP_YEAR} the S&P 500 list lacks companies that were later removed "
            "(survivorship bias): early years look better than they really were."
        )
    if spec.universe in ("tsx60", "tsxcomp", "both"):
        out.append(
            "TSX lists use today's members for every year (no join/leave history): Canadian "
            "results are flattered by survivorship."
        )
    if spec.include_holdout:
        out.append(
            "This run includes the final holdout years. Use that only once, at the very end; "
            "after that, every result is in-sample."
        )
    per_date = df.group_by("date", "market").len()
    thin = per_date.filter(pl.col("len") < MIN_STOCKS_PER_DATE).height
    if per_date.height and thin / per_date.height > 0.2:
        out.append(f"Many dates have fewer than {MIN_STOCKS_PER_DATE} stocks: results are noisy.")
    return out


def analyze(
    df: pl.DataFrame, meta: Meta, progress: Callable[[float, str], None] | None = None
) -> Outcome:
    spec, config = meta.spec, meta.config
    h = spec.main_horizon(config)
    first, last = df.get_column("date").min(), df.get_column("date").max()
    if not isinstance(first, date) or not isinstance(last, date):
        raise ResearchError("The dataset is empty.")
    splits = Splits(first, last, spec, h)
    data = with_period(df, splits)
    if not spec.include_holdout:
        data = data.filter(pl.col("period") != "holdout")
    if progress:
        progress(0.0, "Signal scorecard")
    card = scorecard(data, splits, h, spec.step)
    if progress:
        progress(0.3, "Walk-forward model comparison")
    last_year = last.year if spec.include_holdout else splits.validation_end

    def wf_progress(frac: float, stage: str) -> None:
        if progress:
            progress(0.3 + 0.6 * frac, stage)

    wf = walk_forward(
        data.filter(pl.col("period") != "gap"),
        h,
        spec.step,
        splits.embargo,
        last_year,
        splits.design_end,
        ml=spec.ml,
        progress=wf_progress,
    )
    inter = interactions(
        part(data, "design"), {c: float(s) for c, s in kept(card).items()}, h, spec.step
    )
    suggested, changes = suggest(config, card)
    flips = flipped(card)
    profile = data_profile(data)
    if meta.membership:
        profile["membership"] = meta.membership.get("years")
    warnings = warnings_for(data, spec, splits, meta.membership)
    common: dict[str, Any] = {
        "horizon": h,
        "splits": splits.describe(),
        "profile": profile,
        "card": card,
        "wf": wf,
        "inter": inter,
        "changes": changes,
        "flips": flips,
        "trials": meta.trials,
        "warnings": warnings,
    }
    summary = build_summary(
        spec=spec.model_dump(mode="json"), config_name=meta.config_name, **common
    )
    report = build_report(title=meta.config_name, created=meta.created.date(), **common)
    if progress:
        progress(1.0, "Done")
    return Outcome(summary, report, suggested, changes)


def analyze_files(dataset: Path, out_dir: Path) -> Outcome:
    """`research analyze`: reads `<x>.parquet` and `<x>.json`, writes the three outputs."""
    meta = Meta.load(dataset.with_suffix(".json").read_text())
    df = pl.read_parquet(dataset)
    outcome = analyze(df, meta, lambda f, s: print(f"{f:5.0%}  {s}"))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(dumps(outcome.summary))
    (out_dir / "report.md").write_text(outcome.report)
    (out_dir / "suggested_model.json").write_text(outcome.suggested.model_dump_json(indent=1))
    return outcome


def now() -> datetime:
    return datetime.now(UTC)
