
"""24-hour hourly forecasting with shared XGBoost and calibrated prediction intervals.

Leakage controls:
- Features use observations available at or before the origin.
- Targets are future observations at origin + horizon.
- Chronological train/test split uses a purge gap.
- Interval calibration uses a separate chronological period.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb

from etl import db

HORIZONS = list(range(1, 25))
DAILY_HORIZONS = list(range(1, 8))
DAILY_MODEL_NAME = "xgboost_daily_7d"
DAILY_TARGET = "temperature_max_c"
FEATURE_VERSION = "v1"
LAGS = [0, 1, 2, 3, 6, 12, 24]
DAILY_LAGS = [0, 1, 2, 3, 7]
ROLL = [6, 24]


def make_features(df: pd.DataFrame, target: str = "temperature_c") -> pd.DataFrame:
    """Create per-location features using observations available at each origin."""
    out = []

    for loc, g in df.sort_values(
        ["location_id", "observed_at"]
    ).groupby("location_id"):
        g = g.set_index("observed_at").asfreq("1h")
        f = pd.DataFrame(index=g.index)

        f["location_id"] = loc

        for lag in LAGS:
            f[f"{target}_lag{lag}"] = g[target].shift(lag)

        for w in ROLL:
            f[f"{target}_rmean{w}"] = g[target].rolling(
                w, min_periods=max(3, w // 2)
            ).mean()
            f[f"{target}_rstd{w}"] = g[target].rolling(
                w, min_periods=max(3, w // 2)
            ).std()

        for c in (
            "humidity_pct",
            "pressure_hpa",
            "wind_speed_kmh",
            "precipitation_mm",
            "cloud_cover_pct",
        ):
            if c in g and c != target:
                f[c] = g[c]

        if "pressure_hpa" in g and target != "pressure_hpa":
            f["pressure_delta3"] = g["pressure_hpa"].diff(3)

        hour = f.index.hour
        doy = f.index.day_of_year

        f["hour_sin"] = np.sin(2 * np.pi * hour / 24)
        f["hour_cos"] = np.cos(2 * np.pi * hour / 24)
        f["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
        f["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
        f["dow"] = f.index.day_of_week

        f["_y"] = g[target]
        f["origin"] = f.index

        out.append(f.reset_index(drop=True))

    return pd.concat(out, ignore_index=True)


def stack_horizons(feat: pd.DataFrame, horizons=HORIZONS) -> pd.DataFrame:
    """Create one row per origin and forecast horizon."""
    parts = []

    for loc, g in feat.groupby("location_id"):
        g = g.set_index("origin")

        for h in horizons:
            part = g.drop(columns=["_y"]).copy()
            part["horizon"] = h
            part["y"] = g["_y"].shift(-h).values
            part["valid_at"] = part.index + pd.Timedelta(hours=h)
            part["baseline"] = g["_y"].values

            parts.append(part.reset_index())

    return pd.concat(parts, ignore_index=True)


def chronological_split(
    long: pd.DataFrame,
    test_frac: float = 0.2,
    gap_hours: int = max(HORIZONS),
):
    """Chronological split with a purge gap to avoid target overlap."""
    cut = long["origin"].quantile(1 - test_frac)

    train = long[
        long["valid_at"] < cut - pd.Timedelta(hours=gap_hours - 1)
    ]
    train = train[
        train["origin"] < cut - pd.Timedelta(hours=gap_hours)
    ]
    test = long[long["origin"] >= cut]

    return train, test, cut


def feature_columns(long: pd.DataFrame) -> list[str]:
    drop = {"origin", "y", "valid_at", "baseline"}
    return [c for c in long.columns if c not in drop]


def metrics(y, pred) -> dict:
    y = np.asarray(y, float)
    pred = np.asarray(pred, float)

    valid = ~(np.isnan(y) | np.isnan(pred))
    errors = pred[valid] - y[valid]

    return {
        "mae": float(np.mean(np.abs(errors))),
        "rmse": float(np.sqrt(np.mean(errors ** 2))),
        "bias": float(np.mean(errors)),
        "n": int(valid.sum()),
    }


def _fit(X, y, objective="reg:squarederror", **kw):
    model = xgb.XGBRegressor(
        n_estimators=300,
        max_depth=6,
        learning_rate=0.05,
        subsample=0.8,
        colsample_bytree=0.8,
        tree_method="hist",
        n_jobs=2,
        random_state=42,
        objective=objective,
        **kw,
    )
    model.fit(X, y)
    return model


def _fit_and_calibrate(
    long: pd.DataFrame,
    cols: list[str],
    target: str,
    test_frac: float,
    gap_hours: int,
    min_train_origins: int,
    min_test_origins: int,
    min_fit_origins: int,
    min_cal_origins: int,
    insufficient_msg: str,
    model_name: str = "xgboost_shared",
) -> dict:
    """Shared leakage-safe chronological split, conformal calibration, and evaluation."""
    train, test, cut = chronological_split(long, test_frac, gap_hours=gap_hours)

    if train["origin"].nunique() < min_train_origins or test["origin"].nunique() < min_test_origins:
        raise ValueError(insufficient_msg)

    train = train.dropna(subset=["baseline"]).copy()
    test = test.dropna(subset=["baseline"]).copy()
    if train.empty or test.empty:
        raise ValueError(insufficient_msg)

    # Reserve the latest 20% of training origins for calibration.
    calibration_cut = train["origin"].quantile(0.8)
    gap = pd.Timedelta(hours=gap_hours)

    fit_data = train[
        (train["origin"] < calibration_cut - gap)
        & (train["valid_at"] < calibration_cut - gap)
    ].copy()
    calibration = train[train["origin"] >= calibration_cut].copy()

    if fit_data["origin"].nunique() < min_fit_origins or calibration["origin"].nunique() < min_cal_origins:
        raise ValueError("Not enough data for chronological interval calibration.")

    cal_mean = _fit(fit_data[cols], fit_data["y"])
    cal_lo = _fit(fit_data[cols], fit_data["y"], objective="reg:quantileerror", quantile_alpha=0.1)
    cal_hi = _fit(fit_data[cols], fit_data["y"], objective="reg:quantileerror", quantile_alpha=0.9)

    cal_pred = cal_mean.predict(calibration[cols])
    cal_lower = np.minimum(cal_lo.predict(calibration[cols]), cal_pred)
    cal_upper = np.maximum(cal_hi.predict(calibration[cols]), cal_pred)
    cal_y = calibration["y"].to_numpy()

    scores = np.maximum.reduce([cal_lower - cal_y, cal_y - cal_upper, np.zeros(len(calibration))])
    n_cal = len(scores)
    rank = min(n_cal, int(np.ceil((n_cal + 1) * 0.8)))
    interval_adjustment = float(np.sort(scores)[rank - 1])

    mean = _fit(train[cols], train["y"])
    lo = _fit(train[cols], train["y"], objective="reg:quantileerror", quantile_alpha=0.1)
    hi = _fit(train[cols], train["y"], objective="reg:quantileerror", quantile_alpha=0.9)

    test["pred"] = mean.predict(test[cols])
    lower = lo.predict(test[cols])
    upper = hi.predict(test[cols])
    test["lower"] = np.minimum(lower, test["pred"]) - interval_adjustment
    test["upper"] = np.maximum(upper, test["pred"]) + interval_adjustment

    result = {
        "model_name": model_name,
        "target": target,
        "feature_version": FEATURE_VERSION,
        "cut": str(cut),
        "n_train": len(train),
        "n_calibration": len(calibration),
        "n_test": len(test),
        "model": metrics(test["y"], test["pred"]),
        "persistence_baseline": metrics(test["y"], test["baseline"]),
        "interval_coverage_80": float(((test["y"] >= test["lower"]) & (test["y"] <= test["upper"])).mean()),
        "interval_adjustment": interval_adjustment,
        "by_horizon": {
            int(h): {
                "model_mae": metrics(g["y"], g["pred"])["mae"],
                "baseline_mae": metrics(g["y"], g["baseline"])["mae"],
            }
            for h, g in test.groupby("horizon")
        },
        "train_start": str(train["origin"].min()),
        "train_end": str(train["origin"].max()),
        "calibration_start": str(calibration["origin"].min()),
        "calibration_end": str(calibration["origin"].max()),
    }

    return {
        "models": {"mean": mean, "lo": lo, "hi": hi},
        "columns": cols,
        "report": result,
        "interval_adjustment": interval_adjustment,
        "test": test,
    }


def train_and_evaluate(
    df: pd.DataFrame,
    target: str = "temperature_c",
    test_frac: float = 0.2,
) -> dict:
    """Train final 24h models on all training data and calibrate intervals separately."""
    long = stack_horizons(make_features(df, target)).dropna(subset=["y"])
    cols = feature_columns(long)
    return _fit_and_calibrate(
        long, cols, target,
        test_frac=test_frac,
        gap_hours=max(HORIZONS),
        min_train_origins=24 * 14,
        min_test_origins=24,
        min_fit_origins=24 * 7,
        min_cal_origins=24,
        insufficient_msg="Not enough history to train. Ingest at least ~30 days per location.",
        model_name="xgboost_shared",
    )


def make_daily_features(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate hourly observations to daily UTC features per location (requires >=18h/day)."""
    out = []
    for loc, g in df.sort_values(["location_id", "observed_at"]).groupby("location_id"):
        g = g.set_index("observed_at")
        counts = g["temperature_c"].resample("1D").count()
        daily = pd.DataFrame(index=counts.index)
        daily["tmax"] = g["temperature_c"].resample("1D").max().where(counts >= 18)
        daily["tmin"] = g["temperature_c"].resample("1D").min().where(counts >= 18)
        for col, name, fn in (
            ("humidity_pct", "humidity_mean", "mean"),
            ("pressure_hpa", "pressure_mean", "mean"),
            ("wind_speed_kmh", "wind_mean", "mean"),
            ("precipitation_mm", "rain_sum", "sum"),
            ("cloud_cover_pct", "cloud_mean", "mean"),
        ):
            if col in g:
                daily[name] = getattr(g[col].resample("1D"), fn)().where(counts >= 18)

        f = pd.DataFrame(index=daily.index)
        f["location_id"] = loc
        for lag in DAILY_LAGS:
            f[f"tmax_lag{lag}"] = daily["tmax"].shift(lag)
        f["tmin_lag0"] = daily["tmin"]
        f["tmin_lag1"] = daily["tmin"].shift(1)
        f["tmax_rmean7"] = daily["tmax"].rolling(7, min_periods=4).mean()
        f["tmax_rstd7"] = daily["tmax"].rolling(7, min_periods=4).std()
        f["tmax_rmean14"] = daily["tmax"].rolling(14, min_periods=7).mean()
        for col in ("humidity_mean", "pressure_mean", "wind_mean", "rain_sum", "cloud_mean"):
            if col in daily:
                f[col] = daily[col]
        if "pressure_mean" in daily:
            f["pressure_delta1"] = daily["pressure_mean"].diff(1)

        doy = f.index.day_of_year
        f["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
        f["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
        f["dow"] = f.index.day_of_week
        f["_y"] = daily["tmax"]
        f["origin"] = f.index
        out.append(f.reset_index(drop=True))
    return pd.concat(out, ignore_index=True)


def stack_daily_horizons(feat: pd.DataFrame, horizons=DAILY_HORIZONS) -> pd.DataFrame:
    """Create one row per daily origin and forecast horizon (1..7 days)."""
    parts = []
    for _, g in feat.groupby("location_id"):
        g = g.set_index("origin")
        for h in horizons:
            part = g.drop(columns=["_y"]).copy()
            part["horizon"] = h
            part["y"] = g["_y"].shift(-h).values
            part["valid_at"] = part.index + pd.Timedelta(days=h)
            part["baseline"] = g["_y"].values
            parts.append(part.reset_index())
    return pd.concat(parts, ignore_index=True)


def train_and_evaluate_7d(df: pd.DataFrame, test_frac: float = 0.2) -> dict:
    """Train 7-day daily max temperature model with 7-day purge gap and conformal intervals."""
    long = stack_daily_horizons(make_daily_features(df)).dropna(subset=["y"])
    cols = feature_columns(long)
    return _fit_and_calibrate(
        long, cols, DAILY_TARGET,
        test_frac=test_frac,
        gap_hours=max(DAILY_HORIZONS) * 24,
        min_train_origins=21,
        min_test_origins=5,
        min_fit_origins=10,
        min_cal_origins=3,
        insufficient_msg="Not enough daily history for 7-day model. Ingest at least ~45 days per location.",
        model_name=DAILY_MODEL_NAME,
    )


def explain(bundle: dict, sample: int = 500) -> pd.DataFrame:
    """Global feature importance from XGBoost native SHAP contributions."""
    cols = bundle["columns"]
    model = bundle["models"]["mean"]

    X = bundle["test"][cols].sample(
        min(sample, len(bundle["test"])),
        random_state=0,
    )

    contrib = model.get_booster().predict(
        xgb.DMatrix(X),
        pred_contribs=True,
    )[:, :-1]

    return (
        pd.DataFrame({
            "feature": cols,
            "mean_abs_shap": np.abs(contrib).mean(axis=0),
            "gain_importance": model.feature_importances_,
        })
        .sort_values("mean_abs_shap", ascending=False)
        .reset_index(drop=True)
    )


def save_model(
    bundle: dict,
    version: str,
    directory: str = "models",
) -> Path:
    """Save model files and interval calibration metadata."""
    path = Path(directory) / f"{bundle['report']['target']}_{version}"
    path.mkdir(parents=True, exist_ok=True)

    for key, model in bundle["models"].items():
        model.save_model(path / f"{key}.json")

    drivers: list[dict] = []
    if "test" in bundle and not bundle["test"].empty:
        drivers = explain(bundle).head(10).to_dict(orient="records")

    metadata = {
        "columns": bundle["columns"],
        "report": bundle["report"],
        "interval_adjustment": bundle.get("interval_adjustment", 0.0),
        "drivers": drivers,
    }

    (path / "meta.json").write_text(
        json.dumps(metadata, indent=2)
    )

    return path


def register_model_run(
    bundle: dict,
    version: str,
    artifact: Path,
    model_name: str | None = None,
) -> None:
    """Register model version and metrics in PostgreSQL."""
    report = bundle["report"]
    name = model_name or report.get("model_name", "xgboost_shared")

    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO model_runs (
                model_name,
                model_version,
                target,
                train_start,
                train_end,
                test_start,
                feature_version,
                parameters,
                metrics,
                artifact_path
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            ON CONFLICT (model_name, model_version, target)
            DO UPDATE SET
                metrics = EXCLUDED.metrics,
                artifact_path = EXCLUDED.artifact_path,
                trained_at = now()
            """,
            (
                name,
                version,
                report["target"],
                report["train_start"],
                report["train_end"],
                report["cut"],
                report["feature_version"],
                json.dumps({
                    "n_estimators": 300,
                    "max_depth": 6,
                    "learning_rate": 0.05,
                }),
                json.dumps({
                    key: report[key]
                    for key in (
                        "model",
                        "persistence_baseline",
                        "interval_coverage_80",
                        "interval_adjustment",
                    )
                }),
                str(artifact),
            ),
        )


def _write_horizon_predictions(
    bundle: dict,
    feat: pd.DataFrame,
    required: list[str],
    horizons: list[int],
    step_td: pd.Timedelta,
    location_id: int,
    version: str,
    target: str,
    model_name: str,
) -> int:
    """Generate and store calibrated multi-horizon predictions for one location."""
    last = feat.dropna(subset=required).tail(1)
    if last.empty:
        raise ValueError("No complete recent observations for this location.")

    origin = last["origin"].iloc[0]
    interval_adjustment = float(bundle.get("interval_adjustment", 0.0))
    rows = []

    for h in horizons:
        x = last.drop(columns=["_y", "origin"]).copy()
        x["horizon"] = h
        x = x[bundle["columns"]]

        prediction = float(bundle["models"]["mean"].predict(x)[0])
        lo = float(bundle["models"]["lo"].predict(x)[0])
        hi = float(bundle["models"]["hi"].predict(x)[0])

        rows.append((
            location_id,
            origin + step_td * h,
            target,
            model_name,
            version,
            prediction,
            min(lo, prediction) - interval_adjustment,
            max(hi, prediction) + interval_adjustment,
            origin,
        ))

    with db.connect() as conn, conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO model_predictions (
                location_id, valid_at, target, model_name, model_version,
                prediction, lower_bound, upper_bound, issued_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT DO NOTHING
            """,
            rows,
        )
    return len(rows)


def predict_next_24h(
    bundle: dict,
    df: pd.DataFrame,
    location_id: int,
    version: str,
    target: str = "temperature_c",
) -> int:
    """Generate and store 24-hour predictions with calibrated intervals."""
    g = df[df["location_id"] == location_id]
    feat = make_features(g, target)
    required = [c for c in bundle["columns"] if c.startswith(f"{target}_lag") or c == f"{target}_rmean24"]
    return _write_horizon_predictions(
        bundle, feat, required, HORIZONS, pd.Timedelta(hours=1),
        location_id, version, target, "xgboost_shared",
    )


def predict_next_7d(
    bundle: dict,
    df: pd.DataFrame,
    location_id: int,
    version: str,
) -> int:
    """Generate and store 7-day daily max temperature predictions with calibrated intervals."""
    g = df[df["location_id"] == location_id]
    feat = make_daily_features(g)
    required = [c for c in bundle["columns"] if c.startswith("tmax_lag") or c == "tmax_rmean7"]
    return _write_horizon_predictions(
        bundle, feat, required, DAILY_HORIZONS, pd.Timedelta(days=1),
        location_id, version, DAILY_TARGET, DAILY_MODEL_NAME,
    )


def load_model(
    target: str,
    version: str,
    directory: str = "models",
) -> dict:
    """Load saved XGBoost models and their interval calibration metadata."""
    path = Path(directory) / f"{target}_{version}"
    meta_file = path / "meta.json"

    if not meta_file.is_file():
        raise FileNotFoundError(f"No saved model at {path}")

    meta = json.loads(meta_file.read_text())
    models = {}

    for key in ("mean", "lo", "hi"):
        model = xgb.XGBRegressor()
        model.load_model(path / f"{key}.json")
        models[key] = model

    return {
        "models": models,
        "columns": meta["columns"],
        "report": meta["report"],
        # Backward compatibility with older model artifacts.
        "interval_adjustment": float(
            meta.get("interval_adjustment", 0.0)
        ),
        "drivers": meta.get("drivers", []),
    }


def latest_model_version(
    target: str = "temperature_c",
    model_name: str = "xgboost_shared",
) -> str | None:
    """Return the latest registered model version for a target and model name."""
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT model_version
            FROM model_runs
            WHERE model_name = %s
              AND target = %s
            ORDER BY trained_at DESC, model_run_id DESC
            LIMIT 1
            """,
            (model_name, target),
        )
        row = cur.fetchone()

    return row[0] if row else None
