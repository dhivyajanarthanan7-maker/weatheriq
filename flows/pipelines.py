"""Prefect orchestration for WeatherIQ.

daily_ingestion_flow : ingest every saved location -> detect anomalies -> refresh 24h predictions
weekly_retraining_flow: retrain the shared model, register it, write fresh predictions

Design: one failing location never blocks the others (every location is attempted concurrently,
then the flow fails loudly if any failed so the failure is visible and retried on the next run).
Tasks retry with backoff for transient API errors. Everything is idempotent, so a re-run or
backfill is always safe.
"""

from __future__ import annotations

from datetime import datetime, timezone

from prefect import flow, get_run_logger, task
from prefect.futures import wait

from etl import db
from etl.open_meteo import ingest_location
from ml.anomalies import run as run_anomalies
from ml.train import refresh_predictions, refresh_predictions_7d, run_training, run_training_7d


@task
def list_location_ids() -> list[int]:
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT location_id FROM locations ORDER BY location_id")
        return [r[0] for r in cur.fetchall()]


@task(retries=3, retry_delay_seconds=[30, 120, 300], task_run_name="ingest-location-{location_id}")
def ingest_task(location_id: int, history_days: int, forecast_days: int) -> dict:
    return ingest_location(location_id, history_days=history_days, forecast_days=forecast_days)


@task(retries=1, retry_delay_seconds=60)
def anomaly_task() -> int:
    return run_anomalies()


@task
def refresh_predictions_task(target: str) -> dict:
    out = refresh_predictions(target)
    failed = out.get("failed_locations") or {}
    if out.get("skipped"):
        get_run_logger().warning("Prediction refresh skipped: %s", out["skipped"])
    elif failed and out.get("predictions_written", 0) == 0:
        # Fail loudly: every location lacked fresh/complete data (stale ingestion or too little history)
        raise ValueError(f"No predictions written; insufficient fresh data: {failed}")
    elif failed:
        get_run_logger().warning("Predictions skipped for some locations: %s", failed)
    return out


def _retry_unless_data_problem(task, task_run, state) -> bool:
    """Retry transient failures only; 'not enough data' (ValueError) will not fix itself in two minutes."""
    try:
        state.result()
    except ValueError:
        return False
    except Exception:  # noqa: BLE001
        return True
    return False


@task
def refresh_predictions_7d_task() -> dict:
    out = refresh_predictions_7d()
    if out.get("skipped"):
        get_run_logger().info("7-day prediction refresh skipped: %s", out["skipped"])
    elif out.get("failed_locations"):
        get_run_logger().warning("7-day predictions skipped for some locations: %s", out["failed_locations"])
    return out


@task(retries=1, retry_delay_seconds=120, retry_condition_fn=_retry_unless_data_problem)
def train_task(target: str, version: str, model_dir: str) -> dict:
    out = run_training(target, version, model_dir)
    out.pop("drivers", None)          # DataFrame: keep task results JSON-serialisable
    return out


@task(retries=1, retry_delay_seconds=120, retry_condition_fn=_retry_unless_data_problem)
def train_7d_task(version: str, model_dir: str) -> dict:
    out = run_training_7d(version, model_dir)
    out.pop("drivers", None)
    return out


@flow(name="weatheriq-daily-ingestion", log_prints=True)
def daily_ingestion_flow(history_days: int = 7, forecast_days: int = 7, detect_anomalies: bool = True,
                         refresh: bool = True, target: str = "temperature_c") -> dict:
    """history_days=7 re-fetches a week of archive data each day: upserts make the overlap harmless
    and let late-arriving ERA5 corrections replace the provisional 'recent' values.

    All location ingest tasks are submitted concurrently via Prefect futures so that one slow or
    failing city API call does not block the others. Anomaly detection and prediction refresh run
    after all ingest tasks complete (at least one must succeed).
    """
    log = get_run_logger()
    ids = list_location_ids()
    if not ids:
        log.warning("No locations saved; nothing to ingest.")
        return {"locations": 0}

    # Submit all locations concurrently; Prefect's task runner schedules them.
    # Set a ConcurrencyLimit on 'ingest_task' in the Prefect UI to cap parallel API calls.
    futures = {loc: ingest_task.submit(loc, history_days, forecast_days) for loc in ids}
    wait(list(futures.values()))       # wait for every task (completed or failed) before proceeding

    ok, failed = {}, {}
    for loc, fut in futures.items():
        if fut.state.is_completed():
            ok[loc] = fut.result()
        else:
            failed[loc] = str(fut.state.result(raise_on_failure=False))
            log.error("Ingestion failed for location %s: %s", loc, failed[loc])

    summary: dict = {"locations": len(ids), "succeeded": len(ok), "failed": failed}
    if ok:                                 # downstream steps only need *some* fresh data
        if detect_anomalies:
            summary["anomalies_written"] = anomaly_task()
        if refresh:
            summary["predictions"] = refresh_predictions_task(target)
            if not summary["predictions"].get("skipped"):
                summary["predictions_7d"] = refresh_predictions_7d_task()
    if failed:
        raise RuntimeError(f"Ingestion failed for {len(failed)}/{len(ids)} locations: {sorted(failed)}")
    return summary


@flow(name="weatheriq-weekly-retraining", log_prints=True)
def weekly_retraining_flow(target: str = "temperature_c", version: str | None = None, model_dir: str = "models") -> dict:
    version = version or datetime.now(timezone.utc).strftime("auto-%Y%m%d")
    result = train_task(target, version, model_dir)
    report = result["report"]
    m, b = report["model"]["mae"], report["persistence_baseline"]["mae"]
    print(f"{version} (24h): MAE {m:.3f} vs persistence {b:.3f}; 80% interval coverage {report['interval_coverage_80']:.0%}")
    if m >= b:                             # quality gate: surface a model that is no better than persistence
        raise RuntimeError(f"Model {version} does not beat the persistence baseline (MAE {m:.3f} >= {b:.3f}).")

    summary = {"version": version, "mae": m, "baseline_mae": b, "predictions_written": result["predictions_written"]}
    try:
        res7 = train_7d_task(version, model_dir)
        r7 = res7["report"]
        m7, b7 = r7["model"]["mae"], r7["persistence_baseline"]["mae"]
        print(f"{version} (7d): MAE {m7:.3f} vs persistence {b7:.3f}; 80% interval coverage {r7['interval_coverage_80']:.0%}")
        summary["7d"] = {"mae": m7, "baseline_mae": b7, "predictions_written": res7["predictions_written"]}
    except ValueError as exc:
        get_run_logger().info("7-day retraining skipped (insufficient daily history): %s", exc)
    return summary
