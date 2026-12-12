"""Machine-learning models (A3, ADR 0018): gradient-boosted trees stored inside a model
config as plain numbers, so `score()` runs them the same way live, in backtests and in paper
trading, with no pickled objects.

The trees read the same signal readings a model with every signal switched on would use
(`all_on`), take the forward-return percentile as their target, and their prediction becomes
the composite: 50 + 50 x (prediction - expected) / scale, clipped to 0..100, where expected
is the prediction with no information (the trees' average on their training rows).

Each prediction is split into per-signal parts by following its path through every tree:
each split credits the change in the node's average to the signal it tested (Saabas). The
parts add up to the prediction minus the trees' average, so the score breakdown still adds
up to composite - 50.
"""

import math
from collections.abc import Mapping, Sequence

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

LEAF = -1
# scikit-learn marks a split that only separates missing readings with an infinite
# threshold; JSON (and Postgres) can't store infinity, and every real reading is far below
# this, so it behaves the same.
BIG = 1e300


class Tree(BaseModel):
    """One tree: node 0 is the root; `feature` is -1 on leaves. A reading goes left when it is
    at most `threshold`, or (when missing) when `missing_left`. `value` is the average target
    of the training rows that reached the node (on leaves: the tree's output)."""

    model_config = ConfigDict(extra="forbid")

    feature: list[int]
    threshold: list[float]
    missing_left: list[bool]
    left: list[int]
    right: list[int]
    value: list[float]

    @field_validator("threshold")
    @classmethod
    def _finite_threshold(cls, v: list[float]) -> list[float]:
        if any(math.isnan(x) for x in v):
            raise ValueError("tree threshold is NaN")
        return [x if math.isfinite(x) else math.copysign(BIG, x) for x in v]

    @field_validator("value")
    @classmethod
    def _finite_value(cls, v: list[float]) -> list[float]:
        if not all(math.isfinite(x) for x in v):
            raise ValueError("tree values must be finite")
        return v

    @model_validator(mode="after")
    def _check(self) -> "Tree":
        n = len(self.feature)
        if n == 0 or any(
            len(x) != n
            for x in (self.threshold, self.missing_left, self.left, self.right, self.value)
        ):
            raise ValueError("tree arrays must have the same, non-zero length")
        for i, f in enumerate(self.feature):
            if f != LEAF and not (0 < self.left[i] < n and 0 < self.right[i] < n):
                raise ValueError("tree child out of range")
        return self

    def leaf(self, x: Sequence[float]) -> int:
        i = 0
        while self.feature[i] != LEAF:
            v = x[self.feature[i]]
            go_left = self.missing_left[i] if math.isnan(v) else v <= self.threshold[i]
            i = self.left[i] if go_left else self.right[i]
        return i


class MlModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = "gradient_boosted_trees"
    features: list[str]  # signal types, in the trees' column order
    trees: list[Tree]
    baseline: float  # added to the trees' outputs
    scale: float = Field(gt=0)  # prediction - expected that maps to 0 or 100
    # share of the breakdown each signal carried on the training rows (sums to 1)
    importance: dict[str, float] = Field(default_factory=dict)
    trained: dict[str, object] = Field(default_factory=dict)  # years, rows, horizon, settings

    _root: float | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _check(self) -> "MlModel":
        if len(set(self.features)) != len(self.features):
            raise ValueError("duplicate feature")
        for t in self.trees:
            if any(f >= len(self.features) for f in t.feature):
                raise ValueError("tree uses an unknown feature")
        return self

    # -- prediction ------------------------------------------------------------------------

    def vector(self, readings: Mapping[str, float | None]) -> list[float]:
        out = []
        for f in self.features:
            v = readings.get(f)
            out.append(float("nan") if v is None or not math.isfinite(v) else float(v))
        return out

    def predict_one(self, x: Sequence[float]) -> float:
        total = self.baseline
        for t in self.trees:
            total += t.value[t.leaf(x)]
        return total

    def predict(self, rows: np.ndarray) -> np.ndarray:
        """Same arithmetic as `predict_one`, for a matrix (rows x features)."""
        return np.array([self.predict_one(r) for r in rows.tolist()], dtype=np.float64)

    def composite(self, prediction: float) -> float:
        raw = 50 + 50 * (prediction - self.expected()) / self.scale
        return round(max(0.0, min(100.0, raw)), 1)

    def attribute(self, x: Sequence[float]) -> tuple[float, list[float]]:
        """(prediction, the part of it each feature explains); the parts add up to
        prediction - (baseline + every tree's root average)."""
        parts = [0.0] * len(self.features)
        for t in self.trees:
            i = 0
            while t.feature[i] != LEAF:
                f = t.feature[i]
                v = x[f]
                go_left = t.missing_left[i] if math.isnan(v) else v <= t.threshold[i]
                j = t.left[i] if go_left else t.right[i]
                parts[f] += t.value[j] - t.value[i]
                i = j
        return self.predict_one(x), parts

    def expected(self) -> float:
        """The prediction with no information (baseline + every tree's root average)."""
        if self._root is None:
            self._root = self.baseline + sum(t.value[0] for t in self.trees)
        return self._root


def tree_from_nodes(nodes: Sequence[Mapping[str, object]]) -> Tree:
    """A tree from scikit-learn's predictor nodes (fields value, count, feature_idx,
    num_threshold, missing_go_to_left, left, right, is_leaf). Internal nodes get the
    count-weighted average of their leaves, so the per-signal parts are exact."""
    n = len(nodes)
    feature = [LEAF if nodes[i]["is_leaf"] else int(nodes[i]["feature_idx"]) for i in range(n)]  # type: ignore[call-overload]
    left = [int(nodes[i]["left"]) if feature[i] != LEAF else 0 for i in range(n)]  # type: ignore[call-overload]
    right = [int(nodes[i]["right"]) if feature[i] != LEAF else 0 for i in range(n)]  # type: ignore[call-overload]
    count = [float(nodes[i]["count"]) for i in range(n)]  # type: ignore[arg-type]
    value = [float(nodes[i]["value"]) for i in range(n)]  # type: ignore[arg-type]

    def fill(i: int) -> tuple[float, float]:  # (sum of value x count, count) below node i
        if feature[i] == LEAF:
            return value[i] * count[i], count[i]
        a, ca = fill(left[i])
        b, cb = fill(right[i])
        total, c = a + b, ca + cb
        value[i] = total / c if c > 0 else 0.0
        return total, c

    fill(0)
    return Tree(
        feature=feature,
        threshold=[
            float(nodes[i]["num_threshold"]) if feature[i] != LEAF else 0.0  # type: ignore[arg-type]
            for i in range(n)
        ],
        missing_left=[bool(nodes[i]["missing_go_to_left"]) for i in range(n)],
        left=left,
        right=right,
        value=value,
    )
