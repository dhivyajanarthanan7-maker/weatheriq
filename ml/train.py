"""CLI: python -m ml.train [--target temperature_c] [--version v1] [--horizon-mode 24h|7d|all]"""
import argparse
import json

import pandas as pd

from ml.data import load_hourly
from ml.forecast import (
    DAILY_MODEL_NAME,
    DAILY_TARGET,
    explain,
    latest_model_version,
    load_model,
    predict_next_24h,
    predict_next_7d,
    register_model_run,
    save_model,
    train_and_evaluate,
    train_and_evaluate_7d,
)


def _run_and_register(df: pd.DataFrame, bundle: dict, target: str, version: str, model_dir: str, predict_fn, model_name: str) -> dict:
    path = save_model(bundle, version, model_dir)
    register_model_run(bundle, version, path, model_name=model_name)
    written = 0
    for loc in df["location_id"].unique():
        try:
            written += predict_fn(bundle, df, int(loc), version)
        except ValueError:
            pass
    return {"report": bundle["report"], "artifact": str(path), "predictions_written": written, "drivers": explain(bundle).head(10)}


def run_training(target: str = "temperature_c", version: str = "v1", model_dir: str = "models") -> dict:
    """Train, evaluate, save, register and write 24h predictions. Used by the CLI and the Prefect flow."""
    df = load_hourly()
    if df.empty:
        raise ValueError("No observations found. Run ingestion first.")
    bundle = train_and_evaluate(df, target)
    return _run_and_register(
        df, bundle, target, version, model_dir,
        lambda b, d, loc, ver: predict_next_24h(b, d, loc, ver, target),
        "xgboost_shared",
    )


def run_training_7d(version: str = "v1", model_dir: str = "models") -> dict:
    """Train, evaluate, save, register and write 7-day daily max temperature predictions."""
    df = load_hourly()
    if df.empty:
        raise ValueError("No observations found. Run ingestion first.")
    bundle = train_and_evaluate_7d(df)
    return _run_and_register(df, bundle, DAILY_TARGET, version, model_dir, predict_next_7d, DAILY_MODEL_NAME)


def _refresh_for_model(target: str, model_name: str, predict_fn, model_dir: str, max_age_hours: float) -> dict:
    version = latest_model_version(target, model_name=model_name)
    if version is None:
        return {"skipped": "no trained model registered yet", "predictions_written": 0, "failed_locations": {}}
    try:
        bundle = load_model(target, version, model_dir)
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"Model {version} ({model_name}) is registered but its files are missing in '{model_dir}' "
            "(was the models volume removed?). Run the weekly-retraining flow."
        ) from exc
    df = load_hourly()
    if df.empty:
        return {"model_version": version, "predictions_written": 0, "failed_locations": {}, "skipped": "no observations stored"}
    now = pd.Timestamp.now(tz="UTC")
    written, failed = 0, {}
    for loc, newest in df.groupby("location_id")["observed_at"].max().items():
        loc = int(loc)
        age_h = (now - newest).total_seconds() / 3600
        if age_h > max_age_hours:
            failed[loc] = f"latest observation is {age_h:.0f}h old (limit {max_age_hours:g}h); not forecasting from stale data"
            continue
        try:
            written += predict_fn(bundle, df, loc, version)
        except ValueError as exc:
            failed[loc] = str(exc)
    return {"model_version": version, "predictions_written": written, "failed_locations": failed}


def refresh_predictions(target: str = "temperature_c", model_dir: str = "models", max_age_hours: float = 12.0) -> dict:
    """Re-issue 24h predictions from the latest registered model without retraining."""
    return _refresh_for_model(
        target, "xgboost_shared",
        lambda b, d, loc, ver: predict_next_24h(b, d, loc, ver, target),
        model_dir, max_age_hours,
    )


def refresh_predictions_7d(model_dir: str = "models", max_age_hours: float = 36.0) -> dict:
    """Re-issue 7-day daily max predictions from the latest registered 7-day model."""
    return _refresh_for_model(DAILY_TARGET, DAILY_MODEL_NAME, predict_next_7d, model_dir, max_age_hours)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="temperature_c")
    ap.add_argument("--version", default="v1")
    ap.add_argument("--horizon-mode", choices=["24h", "7d", "all"], default="24h")
    a = ap.parse_args()
    try:
        if a.horizon_mode in ("24h", "all"):
            out = run_training(a.target, a.version)
            print(json.dumps(out["report"], indent=2, default=str))
            print("\nTop drivers 24h (mean |SHAP|):\n", out["drivers"].to_string(index=False))
            print(f"\nSaved 24h model to {out['artifact']}; wrote {out['predictions_written']} predictions.")
        if a.horizon_mode in ("7d", "all"):
            out7 = run_training_7d(a.version)
            print(json.dumps(out7["report"], indent=2, default=str))
            print("\nTop drivers 7d (mean |SHAP|):\n", out7["drivers"].to_string(index=False))
            print(f"\nSaved 7d model to {out7['artifact']}; wrote {out7['predictions_written']} predictions.")
    except ValueError as exc:
        raise SystemExit(str(exc))


if __name__ == "__main__":
    main()
