"""24-hour hourly forecasting: persistence baseline + shared XGBoost with prediction intervals.

Leakage controls
  * every feature at origin time t uses only data at or before t (lags/rolling use shift/past windows);
  * the target is the value at t+h (shifted backwards), never a feature;
  * chronological split with a purge gap >= max horizon between train and test origins.
One shared model across locations (location-level climatology enters via lag/rolling features),
with `horizon` as a feature. Intervals come from q10/q90 quantile models (nominal 80%).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb

from etl import db

HORIZONS = list(range(1, 25))
FEATURE_VERSION = "v1"
LAGS = [0, 1, 2, 3, 6, 12, 24]
ROLL = [6, 24]


def make_features(df: pd.DataFrame, target: str = "temperature_c") -> pd.DataFrame:
    """Per-location origin-time features. Requires columns: location_id, observed_at, <target>."""
    out = []
    for loc, g in df.sort_values(["location_id", "observed_at"]).groupby("location_id"):
        g = g.set_index("observed_at").asfreq("1h")           # expose gaps as NaN, never fill from future
        f = pd.DataFrame(index=g.index)
        f["location_id"] = loc
        for lag in LAGS:
            f[f"{target}_lag{lag}"] = g[target].shift(lag)
        for w in ROLL:
            f[f"{target}_rmean{w}"] = g[target].rolling(w, min_periods=max(3, w // 2)).mean()
            f[f"{target}_rstd{w}"] = g[target].rolling(w, min_periods=max(3, w // 2)).std()
        for c in ("humidity_pct", "pressure_hpa", "wind_speed_kmh", "precipitation_mm", "cloud_cover_pct"):
            if c in g and c != target:
                f[c] = g[c]
        if "pressure_hpa" in g and target != "pressure_hpa":
            f["pressure_delta3"] = g["pressure_hpa"].diff(3)
        hour = f.index.hour
        doy = f.index.dayofyear
        f["hour_sin"], f["hour_cos"] = np.sin(2 * np.pi * hour / 24), np.cos(2 * np.pi * hour / 24)
        f["doy_sin"], f["doy_cos"] = np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25)
        f["dow"] = f.index.dayofweek
        f["_y"] = g[target]
        f["origin"] = f.index
        out.append(f.reset_index(drop=True))
    return pd.concat(out, ignore_index=True)


def stack_horizons(feat: pd.DataFrame, horizons=HORIZONS) -> pd.DataFrame:
    """Long format: one row per (origin, horizon) with target = y at origin+h."""
    parts = []
    for loc, g in feat.groupby("location_id"):
        g = g.set_index("origin")
        for h in horizons:
            part = g.drop(columns=["_y"]).copy()
            part["horizon"] = h
            part["y"] = g["_y"].shift(-h).values        # future value, aligned to origin row
            part["valid_at"] = part.index + pd.Timedelta(hours=h)
            part["baseline"] = g["_y"].values           # persistence: last observed value
            parts.append(part.reset_index())
    return pd.concat(parts, ignore_index=True)


def chronological_split(long: pd.DataFrame, test_frac: float = 0.2, gap_hours: int = max(HORIZONS)):
    """Split by origin time with a purge gap so no train target overlaps the test period."""
    cut = long["origin"].quantile(1 - test_frac)
    train = long[long["valid_at"] < cut - pd.Timedelta(hours=gap_hours - 1)]
    train = train[train["origin"] < cut - pd.Timedelta(hours=gap_hours)]
    test = long[long["origin"] >= cut]
    return train, test, cut


def feature_columns(long: pd.DataFrame) -> list[str]:
    drop = {"origin", "y", "valid_at", "baseline"}
    return [c for c in long.columns if c not in drop]


def metrics(y, pred) -> dict:
    y, pred = np.asarray(y, float), np.asarray(pred, float)
    m = ~(np.isnan(y) | np.isnan(pred))
    e = pred[m] - y[m]
    return {"mae": float(np.mean(np.abs(e))), "rmse": float(np.sqrt(np.mean(e ** 2))),
            "bias": float(np.mean(e)), "n": int(m.sum())}


def _fit(X, y, objective="reg:squarederror", **kw):
    model = xgb.XGBRegressor(n_estimators=300, max_depth=6, learning_rate=0.05, subsample=0.8,
                             colsample_bytree=0.8, tree_method="hist", n_jobs=2, random_state=42,
                             objective=objective, **kw)
    model.fit(X, y)
    return model


def train_and_evaluate(df: pd.DataFrame, target: str = "temperature_c", test_frac: float = 0.2) -> dict:
    """Train mean + q10/q90 models; evaluate vs persistence on the chronological test set."""
    long = stack_horizons(make_features(df, target)).dropna(subset=["y"])
    cols = feature_columns(long)
    train, test, cut = chronological_split(long, test_frac)
    if train["origin"].nunique() < 24 * 14 or test["origin"].nunique() < 24:
        raise ValueError("Not enough history to train. Ingest at least ~30 days per location.")
    train = train.dropna(subset=["baseline"])
    X_tr, y_tr = train[cols], train["y"]
    mean = _fit(X_tr, y_tr)
    lo = _fit(X_tr, y_tr, objective="reg:quantileerror", quantile_alpha=0.1)
    hi = _fit(X_tr, y_tr, objective="reg:quantileerror", quantile_alpha=0.9)

    test = test.dropna(subset=["baseline"]).copy()
    test["pred"] = mean.predict(test[cols])
    lower, upper = lo.predict(test[cols]), hi.predict(test[cols])
    test["lower"], test["upper"] = np.minimum(lower, test["pred"]), np.maximum(upper, test["pred"])

    result = {
        "target": target, "feature_version": FEATURE_VERSION, "cut": str(cut), "n_train": len(train), "n_test": len(test),
        "model": metrics(test["y"], test["pred"]), "persistence_baseline": metrics(test["y"], test["baseline"]),
        "interval_coverage_80": float(((test["y"] >= test["lower"]) & (test["y"] <= test["upper"])).mean()),
        "by_horizon": {int(h): {"model_mae": metrics(g["y"], g["pred"])["mae"],
                                "baseline_mae": metrics(g["y"], g["baseline"])["mae"]}
                       for h, g in test.groupby("horizon")},
        "train_start": str(train["origin"].min()), "train_end": str(train["origin"].max()),
    }
    return {"models": {"mean": mean, "lo": lo, "hi": hi}, "columns": cols, "report": result, "test": test}


def explain(bundle: dict, sample: int = 500) -> pd.DataFrame:
    """Global importance from XGBoost's native SHAP (pred_contribs): mean |contribution| per feature."""
    cols, model = bundle["columns"], bundle["models"]["mean"]
    X = bundle["test"][cols].sample(min(sample, len(bundle["test"])), random_state=0)
    contrib = model.get_booster().predict(xgb.DMatrix(X), pred_contribs=True)[:, :-1]
    return (pd.DataFrame({"feature": cols, "mean_abs_shap": np.abs(contrib).mean(axis=0),
                          "gain_importance": model.feature_importances_})
            .sort_values("mean_abs_shap", ascending=False).reset_index(drop=True))


def save_model(bundle: dict, version: str, directory: str = "models") -> Path:
    path = Path(directory) / f"{bundle['report']['target']}_{version}"
    path.mkdir(parents=True, exist_ok=True)
    for k, m in bundle["models"].items():
        m.save_model(path / f"{k}.json")
    (path / "meta.json").write_text(json.dumps({"columns": bundle["columns"], "report": bundle["report"]}, indent=2))
    return path


def register_model_run(bundle: dict, version: str, artifact: Path) -> None:
    r = bundle["report"]
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO model_runs (model_name, model_version, target, train_start, train_end, test_start,
                   feature_version, parameters, metrics, artifact_path)
               VALUES ('xgboost_shared', %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (model_name, model_version, target) DO UPDATE
               SET metrics = EXCLUDED.metrics, artifact_path = EXCLUDED.artifact_path, trained_at = now()""",
            (version, r["target"], r["train_start"], r["train_end"], r["cut"], r["feature_version"],
             json.dumps({"n_estimators": 300, "max_depth": 6, "learning_rate": 0.05}),
             json.dumps({k: r[k] for k in ("model", "persistence_baseline", "interval_coverage_80")}), str(artifact)),
        )


def predict_next_24h(bundle: dict, df: pd.DataFrame, location_id: int, version: str, target: str = "temperature_c") -> int:
    """Forecast 24h from the latest complete observation and store in model_predictions. Returns rows written."""
    g = df[df["location_id"] == location_id]
    feat = make_features(g, target)
    last = feat.dropna(subset=[c for c in bundle["columns"] if c.startswith(f"{target}_lag") or c == f"{target}_rmean24"]).tail(1)
    if last.empty:
        raise ValueError("No complete recent observations for this location.")
    origin = last["origin"].iloc[0]
    rows = []
    for h in HORIZONS:
        x = last.drop(columns=["_y", "origin"]).copy()
        x["horizon"] = h
        x = x[bundle["columns"]]
        p = float(bundle["models"]["mean"].predict(x)[0])
        lo, hi = float(bundle["models"]["lo"].predict(x)[0]), float(bundle["models"]["hi"].predict(x)[0])
        rows.append((location_id, origin + pd.Timedelta(hours=h), target, "xgboost_shared", version, p, min(lo, p), max(hi, p), origin))
    with db.connect() as conn, conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO model_predictions (location_id, valid_at, target, model_name, model_version, prediction,
                   lower_bound, upper_bound, issued_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT DO NOTHING""", rows)
    return len(rows)
