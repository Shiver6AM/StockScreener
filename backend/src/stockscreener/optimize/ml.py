"""Training the machine-learning challenger (A3, ADR 0018).

Gradient-boosted trees learn, from the design years only, which stocks went on to beat the
others (the forward-return percentile within each date and market), reading every signal
with history. The trees are copied out of scikit-learn into `scoring.ml.MlModel` (plain
numbers) and checked against scikit-learn's own predictions before they are used.
"""

from typing import Any

import numpy as np
import polars as pl

from stockscreener.research.config import Splits
from stockscreener.research.stats import pct_rank
from stockscreener.scoring.catalog import NO_HISTORY_CATEGORIES, signal_catalog
from stockscreener.scoring.config import ModelConfig, weighted
from stockscreener.scoring.ml import MlModel, tree_from_nodes

SIG = "sig:"
MAX_TRAIN_ROWS = 200_000
MIN_TRAIN_ROWS = 1_000
SEED = 7
PARAMS: dict[str, Any] = {
    "max_iter": 150,
    "learning_rate": 0.05,
    "max_leaf_nodes": 8,
    "l2_regularization": 1.0,
}
MIN_LEAF = 500  # rows per leaf (fewer on small trial runs: a twentieth of the rows)
SCALE_SDS = 3.0  # a prediction this many standard deviations from average = 0 or 100
IMPORTANCE_ROWS = 5_000


class TrainingError(ValueError):
    """Why no model could be trained (shown to the user)."""


def candidate_features() -> list[str]:
    """Every signal with history (news and social have none, so they can't be learned)."""
    return [e.signal_type for e in signal_catalog() if e.category not in NO_HISTORY_CATEGORIES]


def matrix(rows: pl.DataFrame, features: list[str]) -> np.ndarray:
    """The readings as stored (4 decimals), missing = NaN, in `features` order."""
    cols = [
        (pl.col(SIG + f).cast(pl.Float64).round(4) if SIG + f in rows.columns else pl.lit(None))
        .cast(pl.Float64)
        .fill_null(float("nan"))
        .alias(f)
        for f in features
    ]
    return rows.select(cols).to_numpy().astype(np.float64)


def design_rows(rows: pl.DataFrame, splits: Splits, target: str) -> pl.DataFrame:
    dates = rows.get_column("date").unique()
    lookup = pl.DataFrame(
        {"date": dates, "period": [splits.period(d) for d in dates.to_list()]},
        schema={"date": pl.Date, "period": pl.Utf8},
    )
    return (
        rows.join(lookup, on="date")
        .filter((pl.col("period") == "design") & pl.col("in_universe"))
        .drop_nulls(target)
        .with_columns((pct_rank(target) - 0.5).alias("_y"))
        .drop_nulls("_y")
        .sort("date", "market", "security_id")  # the same order whatever the input order
    )


def train(
    rows: pl.DataFrame, splits: Splits, target: str, horizon: int, seed: int = SEED
) -> MlModel:
    from sklearn.ensemble import HistGradientBoostingRegressor

    df = design_rows(rows, splits, target)
    if df.height < MIN_TRAIN_ROWS:
        raise TrainingError(
            f"Only {df.height} design-year rows with a forward return: too few to train a "
            f"machine-learning model (needs {MIN_TRAIN_ROWS})."
        )
    if df.height > MAX_TRAIN_ROWS:
        df = df.sample(MAX_TRAIN_ROWS, seed=seed).sort("date", "market", "security_id")
    feats = [
        f
        for f in candidate_features()
        if SIG + f in df.columns and df.get_column(SIG + f).null_count() < df.height
    ]
    if not feats:
        raise TrainingError("No signal had readings on the design years.")
    x = matrix(df, feats)
    y = df.get_column("_y").to_numpy().astype(np.float64)
    leaf = max(20, min(MIN_LEAF, df.height // 20))
    est: Any = HistGradientBoostingRegressor(
        **PARAMS, min_samples_leaf=leaf, early_stopping=False, random_state=seed
    )
    est.fit(x, y)
    trees = []
    for it in est._predictors:
        nodes = it[0].nodes
        names = nodes.dtype.names
        trees.append(tree_from_nodes([{n: r[n] for n in names} for r in nodes]))
    model = MlModel(
        features=feats,
        trees=trees,
        baseline=float(np.ravel(est._baseline_prediction)[0]),
        scale=1.0,
    )
    check = x[: min(len(x), 2_000)]
    ours, theirs = model.predict(check), est.predict(check)
    if not np.allclose(ours, theirs, rtol=0, atol=1e-9):
        raise TrainingError(
            "The copied trees didn't reproduce scikit-learn's predictions "
            f"(largest gap {float(np.max(np.abs(ours - theirs))):.2e}); not used."
        )
    pred = model.predict(x)
    sd = float(np.std(pred))
    if not sd > 1e-9:
        raise TrainingError("The trees found nothing to tell stocks apart on the design years.")
    rng = np.random.default_rng(seed)
    sample = x if len(x) <= IMPORTANCE_ROWS else x[rng.choice(len(x), IMPORTANCE_ROWS, False)]
    totals = np.zeros(len(feats))
    for r in sample.tolist():
        totals += np.abs(model.attribute(r)[1])
    share = totals / totals.sum() if totals.sum() > 0 else np.full(len(feats), 1 / len(feats))
    importance = {f: round(float(v), 4) for f, v in zip(feats, share, strict=True)}
    return model.model_copy(
        update={
            "scale": SCALE_SDS * sd,
            "importance": dict(sorted(importance.items(), key=lambda kv: -kv[1])),
            "trained": {
                "design_years": f"{splits.first.year}-{splits.design_end}",
                "rows": int(df.height),
                "horizon": horizon,
                "target": f"{horizon}-session forward return, percentile within date and market",
                "trees": len(trees),
                "min_samples_leaf": leaf,
                **{k: v for k, v in PARAMS.items() if k != "max_iter"},
                "features": len(feats),
                "seed": seed,
            },
        }
    )


def ml_config(base: ModelConfig, model: MlModel) -> ModelConfig:
    desc = (
        f"Machine-learning model: {len(model.trees)} gradient-boosted trees reading "
        f"{len(model.features)} signals, trained on {model.trained.get('design_years')}."
    )
    return weighted(base).model_copy(update={"ml": model, "description": desc[:1000]})


def composites(rows: pl.DataFrame, model: MlModel) -> pl.Series:
    """The model's composite for each row: the same numbers `score()` gives."""
    pred = model.predict(matrix(rows, model.features))
    return pl.Series([model.composite(float(p)) for p in pred], dtype=pl.Float64)


def describe(model: MlModel, top: int = 15) -> dict[str, Any]:
    return {
        "trained": model.trained,
        "importance": dict(list(model.importance.items())[:top]),
        "scale": round(model.scale, 5),
    }
