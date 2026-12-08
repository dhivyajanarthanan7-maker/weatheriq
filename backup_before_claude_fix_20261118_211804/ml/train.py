"""CLI: python -m ml.train [--target temperature_c] [--version v1]"""
import argparse
import json

from ml.data import load_hourly
from ml.forecast import (explain, predict_next_24h, register_model_run, save_model, train_and_evaluate)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="temperature_c")
    ap.add_argument("--version", default="v1")
    a = ap.parse_args()
    df = load_hourly()
    if df.empty:
        raise SystemExit("No observations found. Run ingestion first (python -m etl.run_ingestion).")
    bundle = train_and_evaluate(df, a.target)
    path = save_model(bundle, a.version)
    register_model_run(bundle, a.version, path)
    n = sum(predict_next_24h(bundle, df, int(loc), a.version, a.target) for loc in df["location_id"].unique())
    print(json.dumps(bundle["report"], indent=2, default=str))
    print("\nTop drivers (mean |SHAP|):\n", explain(bundle).head(10).to_string(index=False))
    print(f"\nSaved model to {path}; wrote {n} predictions.")


if __name__ == "__main__":
    main()
