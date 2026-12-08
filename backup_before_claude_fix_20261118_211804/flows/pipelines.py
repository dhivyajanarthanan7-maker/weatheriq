"""Prefect orchestration for WeatherIQ.

daily_ingestion_flow : ingest every saved location -> detect anomalies -> refresh 24h predictions
weekly_retraining_flow: retrain the shared model, register it, write fresh predictions

Design: one failing location never blocks the others (every location is attempted, then the flow
fails loudly if any failed, so the failure is visible and retried on the next run). Tasks retry with
backoff for transient API errors. Everything is idempotent, so a re-run or backfill is always safe.
"""

from __future__ import annotations

from datetime import datetime, timezone

from prefect import flow, get_run_logger, task

from etl import db
from etl.open_meteo import ingest_location
from ml.anomalies import run as run_anomalies
from ml.train import refresh_predictions, run_training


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
    return refresh_predictions(target)


def _retry_unless_data_problem(task, task_run, state) -> bool:
    """Retry transient failures only; 'not enough data' (ValueError) will not fix itself in two minutes."""
    try:
        state.result()
    except ValueError:
        return False
    except Exception:  # noqa: BLE001
        return True
    return False


@task(retries=1, retry_delay_seconds=120, retry_condition_fn=_retry_unless_data_problem)
def train_task(target: str, version: str, model_dir: str) -> dict:
    out = run_training(target, version, model_dir)
    out.pop("drivers", None)          # DataFrame: keep task results JSON-serialisable
    return out


@flow(name="weatheriq-daily-ingestion", log_prints=True)
def daily_ingestion_flow(history_days: int = 7, forecast_days: int = 7, detect_anomalies: bool = True,
                         refresh: bool = True, target: str = "temperature_c") -> dict:
    """history_days=7 re-fetches a week of archive data each day: upserts make the overlap harmless
    and let late-arriving ERA5 corrections replace the provisional 'recent' values."""
    log = get_run_logger()
    ids = list_location_ids()
    if not ids:
        log.warning("No locations saved; nothing to ingest.")
        return {"locations": 0}

    ok, failed = {}, {}
    for loc in ids:
        state = ingest_task(loc, history_days, forecast_days, return_state=True)
        if state.is_completed():
            ok[loc] = state.result()
        else:
            failed[loc] = str(state.result(raise_on_failure=False))
            log.error("Ingestion failed for location %s: %s", loc, failed[loc])

    summary: dict = {"locations": len(ids), "succeeded": len(ok), "failed": failed}
    if ok:                                 # downstream steps only need *some* fresh data
        if detect_anomalies:
            summary["anomalies_written"] = anomaly_task()
        if refresh:
            summary["predictions"] = refresh_predictions_task(target)
    if failed:
        raise RuntimeError(f"Ingestion failed for {len(failed)}/{len(ids)} locations: {sorted(failed)}")
    return summary


@flow(name="weatheriq-weekly-retraining", log_prints=True)
def weekly_retraining_flow(target: str = "temperature_c", version: str | None = None, model_dir: str = "models") -> dict:
    version = version or datetime.now(timezone.utc).strftime("auto-%Y%m%d")
    result = train_task(target, version, model_dir)
    report = result["report"]
    m, b = report["model"]["mae"], report["persistence_baseline"]["mae"]
    print(f"{version}: MAE {m:.3f} vs persistence {b:.3f}; 80% interval coverage {report['interval_coverage_80']:.0%}")
    if m >= b:                             # quality gate: surface a model that is no better than persistence
        raise RuntimeError(f"Model {version} does not beat the persistence baseline (MAE {m:.3f} >= {b:.3f}).")
    return {"version": version, "mae": m, "baseline_mae": b, "predictions_written": result["predictions_written"]}
