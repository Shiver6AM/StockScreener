"""Walk-forward model comparison (docs/MODEL_OPTIMIZATION.md §6-§7).

Each year is predicted by models fitted only on earlier years (expanding window, with an
embargo so training returns don't reach into the test year). Which signals to use is also
decided inside each fold, from training data only, so the comparison is honest.

Models: the current model as it is; equal weights of the kept signals; IC-weighted;
ridge regression (weights kept positive after flipping); gradient-boosted trees, and the same
trees without interactions (the gap shows whether combinations of signals add anything).
"""

import math
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import numpy as np
import polars as pl

from stockscreener.research.dataset import SIG, fwd_col, signal_columns
from stockscreener.research.scorecard import DOCUMENTED, T_DOCUMENTED, T_STRONG, min_coverage
from stockscreener.research.stats import (
    KEYS,
    ic_series,
    paired_t,
    pct_rank,
    summarize_ic,
)
from stockscreener.scoring.catalog import catalog_by_type, is_event_type

MIN_TRAIN_YEARS = 4
MAX_TRAIN_ROWS = 200_000
CONTEXT = ("bench_above_200", "bench_vol_high")
RANKED_CONTEXT = ("vol63", "adv_usd")
MODELS = ("current", "equal", "ic_weighted", "ridge", "gbt", "gbt_additive")
LINEAR = ("equal", "ic_weighted", "ridge")
# "clearly better" for the trees: at least this much higher IC, and reliably so
ML_MIN_GAIN, ML_MIN_T = 0.01, 2.0


def ranked_features(df: pl.DataFrame, cols: list[str]) -> pl.DataFrame:
    """Each feature as a percentile within its date and market, centred on 0 (-0.5..+0.5);
    missing = 0 (neutral). Ranks make markets, years and scales comparable."""
    exprs = [(pct_rank(c) - 0.5).fill_null(0.0).alias(c) for c in cols if c in df.columns]
    return df.with_columns(exprs)


def select_signals(train: pl.DataFrame, cols: list[str], h: int, step: int) -> dict[str, float]:
    """Signal -> signed ICIR, for the signals that pass the keep/flip rule on `train`."""
    catalog = catalog_by_type()
    target = fwd_col(h)
    out: dict[str, float] = {}
    for c in cols:
        if train.filter(pl.col(c).is_not_null() & (pl.col(c) != 0)).height < min_coverage(c) * max(
            train.height, 1
        ):
            continue
        ics = ic_series(train, c, target)
        s = summarize_ic(ics, h, step)
        t = s.get("t")
        if t is None or (s.get("dates") or 0) < 20:
            continue
        entry = catalog.get(c[len(SIG) :])
        need = T_DOCUMENTED if entry and entry.group in DOCUMENTED else T_STRONG
        if abs(t) > need:
            vals = ics.get_column("ic").to_numpy()
            sd = float(vals.std()) or 1.0
            out[c] = float(vals.mean()) / sd
    return out


def mean_of(df: pl.DataFrame, col: str = "ic") -> float | None:
    if df.is_empty():
        return None
    v = df.get_column(col).mean()
    return float(v) if isinstance(v, int | float) and math.isfinite(v) else None


def _years(df: pl.DataFrame) -> list[int]:
    return sorted(df.get_column("date").dt.year().unique().to_list())


def _ic_of(pred: np.ndarray, test: pl.DataFrame, target: str) -> pl.DataFrame:
    t = test.select(*KEYS, target).with_columns(pl.Series("_p", pred))
    return ic_series(t, "_p", target)


def _spread(pred: np.ndarray, test: pl.DataFrame, target: str) -> pl.DataFrame:
    """Per date: average return of the top fifth minus the bottom fifth by prediction."""
    t = (
        test.select(*KEYS, target)
        .with_columns(pl.Series("_p", pred))
        .drop_nulls()
        .with_columns(pct_rank("_p").alias("_r"))
        .drop_nulls("_r")
    )
    return (
        t.group_by(*KEYS)
        .agg(
            (
                pl.col(target).filter(pl.col("_r") >= 0.8).mean()
                - pl.col(target).filter(pl.col("_r") <= 0.2).mean()
            ).alias("spread")
        )
        .drop_nulls()
    )


def _gbt(additive: bool, seed: int) -> Any:
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(
        max_iter=200,
        learning_rate=0.05,
        max_leaf_nodes=15,
        min_samples_leaf=500,
        l2_regularization=1.0,
        interaction_cst="no_interactions" if additive else None,
        random_state=seed,
    )


def _subsample(train: pl.DataFrame, seed: int) -> pl.DataFrame:
    if train.height <= MAX_TRAIN_ROWS:
        return train
    return train.sample(MAX_TRAIN_ROWS, seed=seed)


def _target_rank(df: pl.DataFrame, target: str) -> np.ndarray:
    return df.select((pct_rank(target) - 0.5).alias("_y")).get_column("_y").to_numpy()


def permutation_importance(
    model: Any, test: pl.DataFrame, features: list[str], target: str, seed: int
) -> dict[str, float]:
    """How much the test IC drops when one feature is shuffled (bigger = more important)."""
    rng = np.random.default_rng(seed)
    x = test.select(features).to_numpy()
    base = mean_of(_ic_of(model.predict(x), test, target)) or 0.0
    out: dict[str, float] = {}
    for j, f in enumerate(features):
        xs = x.copy()
        xs[:, j] = rng.permutation(xs[:, j])
        ic = mean_of(_ic_of(model.predict(xs), test, target)) or 0.0
        out[f] = round(base - ic, 4)
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def interactions(
    df: pl.DataFrame, signs: dict[str, float], h: int, step: int, top: int = 6
) -> list[dict[str, Any]]:
    """Conditional IC: does signal A work better when signal B is high than when it is low?
    Checked for pairs among the strongest kept signals and against the market regime."""
    target = fwd_col(h)
    cols = sorted(signs, key=lambda c: -abs(signs[c]))[:top]
    # B can be any continuous signal with data: one useless alone can still steer another
    others = [
        c
        for c in signal_columns(df)
        if not is_event_type(c.removeprefix(SIG))
        and df.get_column(c).null_count() < 0.95 * max(df.height, 1)
    ]
    conds: list[tuple[str, pl.Expr, pl.Expr]] = [
        (b, pl.col("_rb") >= 0.5, pl.col("_rb") < 0.5) for b in others
    ]
    if "bench_above_200" in df.columns:
        conds.append(
            ("market above 200-day", pl.col("bench_above_200"), ~pl.col("bench_above_200"))
        )
    if "bench_vol_high" in df.columns:
        conds.append(("market volatile", pl.col("bench_vol_high"), ~pl.col("bench_vol_high")))
    out: list[dict[str, Any]] = []
    for a in cols:
        for name, hi, lo in conds:
            if name == a:
                continue
            sub = df
            if name in df.columns and name.startswith(SIG):
                sub = df.with_columns(pct_rank(name).alias("_rb")).drop_nulls("_rb")
            ih = summarize_ic(ic_series(sub.filter(hi), a, target), h, step)
            il = summarize_ic(ic_series(sub.filter(lo), a, target), h, step)
            if ih.get("ic") is None or il.get("ic") is None:
                continue
            diff = float(ih["ic"]) - float(il["ic"])  # type: ignore[arg-type]
            out.append(
                {
                    "signal": a[len(SIG) :],
                    "when": name[len(SIG) :] if name.startswith(SIG) else name,
                    "ic_high": ih["ic"],
                    "ic_low": il["ic"],
                    "diff": round(diff, 4),
                }
            )
    out.sort(key=lambda r: -abs(r["diff"]))
    return out[:12]


Predictor = Callable[[pl.DataFrame], np.ndarray]


def _linear(weights: dict[str, float]) -> Predictor:
    cols, w = list(weights), np.array(list(weights.values()))

    def predict(test: pl.DataFrame) -> np.ndarray:
        if not cols:
            return np.zeros(test.height)
        return np.asarray(test.select(cols).to_numpy() @ w)

    return predict


def fit_fold(
    train: pl.DataFrame, cols: list[str], h: int, step: int, ml: bool, seed: int
) -> tuple[dict[str, Predictor], dict[str, Any]]:
    """Fits every model on `train` (already ranked). Returns predictors and what was chosen."""
    raw_selected = select_signals(train, cols, h, step)
    signs = {c: (1.0 if v > 0 else -1.0) for c, v in raw_selected.items()}
    preds: dict[str, Predictor] = {}
    info: dict[str, Any] = {"kept": {c[len(SIG) :]: int(s) for c, s in signs.items()}}
    n = len(signs) or 1
    preds["equal"] = _linear({c: s / n for c, s in signs.items()})
    tot = sum(abs(v) for v in raw_selected.values()) or 1.0
    preds["ic_weighted"] = _linear(
        {c: 0.5 * v / tot + 0.5 * signs[c] / n for c, v in raw_selected.items()}
    )
    sample = _subsample(train, seed)
    y = _target_rank(sample, fwd_col(h))
    ok = np.isfinite(y)
    if signs:
        from sklearn.linear_model import Ridge

        sel = list(signs)
        x = sample.select(sel).to_numpy() * np.array([signs[c] for c in sel])
        ridge = Ridge(alpha=max(1.0, 0.001 * ok.sum()), positive=True).fit(x[ok], y[ok])
        rw = {c: float(ridge.coef_[i]) * signs[c] for i, c in enumerate(sel)}
        preds["ridge"] = _linear(rw)
        info["ridge"] = {c[len(SIG) :]: round(v, 4) for c, v in rw.items() if v != 0}
    else:
        preds["ridge"] = _linear({})
    if ml:
        feats = [*cols, *[c for c in (*CONTEXT, *RANKED_CONTEXT) if c in train.columns]]
        x = sample.select(feats).to_numpy().astype(float)
        for name, additive in (("gbt", False), ("gbt_additive", True)):
            model = _gbt(additive, seed).fit(x[ok], y[ok])
            preds[name] = _tree_predictor(model, feats)
            info[name] = model
        info["features"] = feats
    return preds, info


def _tree_predictor(model: Any, feats: list[str]) -> Predictor:
    def predict(test: pl.DataFrame) -> np.ndarray:
        return np.asarray(model.predict(test.select(feats).to_numpy().astype(float)))

    return predict


def prepare(df: pl.DataFrame, cols: list[str]) -> pl.DataFrame:
    """Rank features once; context flags as 0/1."""
    out = ranked_features(df, [*cols, *[c for c in RANKED_CONTEXT if c in df.columns]])
    for c in CONTEXT:
        if c in out.columns:
            out = out.with_columns(pl.col(c).cast(pl.Float64).fill_null(0.5))
    return out


def walk_forward(
    df: pl.DataFrame,
    h: int,
    step: int,
    embargo: timedelta,
    last_year: int,
    design_end: int,
    ml: bool = True,
    seed: int = 7,
    progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    """df: the dataset with `period`, index members only, years up to `last_year`."""
    target = fwd_col(h)
    cols = [c for c in signal_columns(df) if not c.startswith(SIG + "news.")]
    data = prepare(df.filter(pl.col("date").dt.year() <= last_year), cols)
    data = data.filter(pl.col(target).is_not_null())
    years = _years(data)
    if len(years) <= MIN_TRAIN_YEARS:
        return {"error": f"needs more than {MIN_TRAIN_YEARS} years of data"}
    test_years = years[MIN_TRAIN_YEARS:]
    ics: dict[str, list[pl.DataFrame]] = {m: [] for m in MODELS}
    spreads: dict[str, list[pl.DataFrame]] = {m: [] for m in MODELS}
    folds: list[dict[str, Any]] = []
    last_info: dict[str, Any] = {}
    last_test: pl.DataFrame | None = None
    models = MODELS if ml else tuple(m for m in MODELS if not m.startswith("gbt"))
    for k, year in enumerate(test_years):
        cut = date(year, 1, 1) - embargo
        train = data.filter(pl.col("date") < cut)
        test = data.filter(pl.col("date").dt.year() == year)
        if train.is_empty() or test.is_empty():
            continue
        preds, info = fit_fold(train, cols, h, step, ml, seed)
        cur = test.get_column("composite").fill_null(0.0).to_numpy()
        fold: dict[str, Any] = {"year": year, "kept": len(info["kept"])}
        for m in models:
            p = cur if m == "current" else preds[m](test)
            ic = _ic_of(p, test, target)
            ics[m].append(ic)
            spreads[m].append(_spread(p, test, target))
            mic = mean_of(ic)
            fold[m] = round(mic, 4) if mic is not None else None
        folds.append(fold)
        last_info, last_test = info, test
        if progress:
            progress((k + 1) / len(test_years), f"Walk-forward: {year}")
    return _summarize(ics, spreads, folds, models, h, step, design_end, last_info, last_test, seed)


def _summarize(
    ics: dict[str, list[pl.DataFrame]],
    spreads: dict[str, list[pl.DataFrame]],
    folds: list[dict[str, Any]],
    models: tuple[str, ...],
    h: int,
    step: int,
    design_end: int,
    info: dict[str, Any],
    test: pl.DataFrame | None,
    seed: int,
) -> dict[str, Any]:
    target = fwd_col(h)
    joined = {m: pl.concat(v) if v else pl.DataFrame() for m, v in ics.items() if m in models}
    result: dict[str, Any] = {"folds": folds, "models": {}}
    for m, ic in joined.items():
        if ic.is_empty():
            continue
        row: dict[str, Any] = {}
        for label, sub in (
            ("all", ic),
            ("design", ic.filter(pl.col("date").dt.year() <= design_end)),
            ("validation", ic.filter(pl.col("date").dt.year() > design_end)),
        ):
            row[label] = summarize_ic(sub, h, step)
        sp = pl.concat(spreads[m]) if spreads[m] else pl.DataFrame()
        spread = mean_of(sp, "spread")
        row["top_minus_bottom"] = round(spread, 4) if spread is not None else None
        if m != "current" and not joined["current"].is_empty():
            row["vs_current"] = paired_t(ic, joined["current"], h, step)
        result["models"][m] = row
    best_linear = max(
        (m for m in LINEAR if m in result["models"]),
        key=lambda m: result["models"][m]["all"].get("ic") or -1,
        default=None,
    )
    result["best_linear"] = best_linear
    if "gbt" in joined and best_linear:
        vs = paired_t(joined["gbt"], joined[best_linear], h, step)
        add = paired_t(joined["gbt"], joined["gbt_additive"], h, step)
        result["gbt_vs_linear"] = vs
        result["interactions_add"] = add
        result["ml_clearly_better"] = bool(
            vs["diff"] is not None
            and vs["t"] is not None
            and vs["diff"] >= ML_MIN_GAIN
            and vs["t"] > ML_MIN_T
        )
        if test is not None and "gbt" in info:
            imp = permutation_importance(
                info["gbt"], _subsample(test, seed), info["features"], target, seed
            )
            result["importance"] = {
                k.removeprefix(SIG): v for k, v in list(imp.items())[:15] if not math.isnan(v)
            }
    if info.get("ridge"):
        result["ridge_last_fold"] = info["ridge"]
    result["kept_last_fold"] = info.get("kept", {})
    return result
