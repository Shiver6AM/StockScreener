"""A small trained machine-learning model for tests (A3): real scikit-learn trees on
synthetic readings, copied into `MlModel` the way `optimize.ml.train` does."""

from typing import Any

import numpy as np

from stockscreener.optimize.ml import candidate_features
from stockscreener.scoring.config import ModelConfig, swing_default
from stockscreener.scoring.ml import MlModel, tree_from_nodes


def fitted(n_features: int = 6, seed: int = 3) -> tuple[Any, np.ndarray, list[str]]:
    from sklearn.ensemble import HistGradientBoostingRegressor

    rng = np.random.default_rng(seed)
    x = np.round(rng.uniform(-1, 1, size=(3000, n_features)), 4)
    x[rng.random(x.shape) < 0.15] = np.nan
    y = np.nan_to_num(x[:, 0]) * 0.3 - np.nan_to_num(x[:, 1]) * np.nan_to_num(x[:, 2]) * 0.2
    y += rng.normal(0, 0.1, len(y))
    est = HistGradientBoostingRegressor(
        max_iter=40, max_leaf_nodes=8, min_samples_leaf=40, early_stopping=False, random_state=0
    ).fit(x, y)
    return est, x, candidate_features()[:n_features]


def copied(est: Any, feats: list[str]) -> MlModel:
    trees = [
        tree_from_nodes([{k: r[k] for k in it[0].nodes.dtype.names} for r in it[0].nodes])
        for it in est._predictors
    ]
    return MlModel(
        features=feats,
        trees=trees,
        baseline=float(np.ravel(est._baseline_prediction)[0]),
        scale=0.3,
        importance={f: 1 / len(feats) for f in feats},
    )


def ml_config(base: ModelConfig | None = None) -> ModelConfig:
    est, _, feats = fitted()
    return (base or swing_default()).model_copy(update={"ml": copied(est, feats)})
