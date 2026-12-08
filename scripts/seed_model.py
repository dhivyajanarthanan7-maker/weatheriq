"""Boot-time model seed — train a baseline if no model is registered.

Run as: python -m scripts.seed_model
Called automatically by flows/serve.py before the Prefect serve() loop so a fresh
volume wipe is self-healing as long as >=30 days of observations exist.
"""
from __future__ import annotations

import sys

from ml.forecast import latest_model_version
from ml.train import run_training


def main() -> None:
    version = latest_model_version()
    if version is not None:
        print(f"Model already registered (version={version!r}); skipping seed.")
        return
    print("No model registered — training baseline model (requires >=30 days of ingested data)…")
    try:
        out = run_training(version="auto-seed")
    except ValueError as exc:
        print(f"Seed training skipped: {exc}")
        sys.exit(0)   # not fatal — flow can still serve schedules
    print(
        f"Baseline model registered; version=auto-seed; "
        f"MAE={out['report']['model']['mae']:.3f}; "
        f"predictions_written={out['predictions_written']}"
    )


if __name__ == "__main__":
    main()
