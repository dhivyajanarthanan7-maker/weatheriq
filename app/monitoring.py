"""Health checks and Prometheus metrics computed from PostgreSQL (no extra state to keep in sync)."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Gauge, generate_latest

from etl import db

STALE_INGESTION_HOURS = 36        # daily job + one missed run of slack


def _scalar(cur, sql, params=()):
    cur.execute(sql, params)
    r = cur.fetchone()
    return r[0] if r else None


def collect() -> dict:
    """Snapshot of pipeline/model health. Raises if the database is unreachable."""
    with db.connect() as conn, conn.cursor() as cur:
        age = lambda col, tbl, where="TRUE": _scalar(cur, f"SELECT extract(epoch FROM now() - max({col})) FROM {tbl} WHERE {where}")
        snap = {
            "locations": _scalar(cur, "SELECT count(*) FROM locations"),
            "anomalies": _scalar(cur, "SELECT count(*) FROM anomaly_events"),
            "last_success_ingestion_age_s": age("finished_at", "ingestion_runs", "status='success'"),
            "ingestion_runs": dict(cur.execute("SELECT status, count(*) FROM ingestion_runs GROUP BY status").fetchall()),
            "latest_prediction_age_s": age("issued_at", "model_predictions"),
            "observation_age_s": {r[0]: r[1] for r in cur.execute(
                """SELECT l.name, extract(epoch FROM now() - max(o.observed_at)) FROM locations l
                   LEFT JOIN weather_observations o ON o.location_id = l.location_id AND o.observed_at <= now() GROUP BY l.name""").fetchall()},
        }
        row = cur.execute(
            "SELECT model_version, metrics FROM model_runs "
            "ORDER BY (model_name = 'xgboost_shared') DESC, trained_at DESC, model_run_id DESC LIMIT 1"
        ).fetchone()
        snap["model"] = None if row is None else {
            "version": row[0], "mae": row[1]["model"]["mae"], "baseline_mae": row[1]["persistence_baseline"]["mae"],
            "interval_coverage_80": row[1]["interval_coverage_80"]}
    return snap


def status_from(snap: dict) -> tuple[str, list[str]]:
    problems = []
    age = snap["last_success_ingestion_age_s"]
    if age is None:
        problems.append("no successful ingestion yet")
    elif age > STALE_INGESTION_HOURS * 3600:
        problems.append(f"last successful ingestion {age / 3600:.0f}h ago")
    if snap["model"] is None:
        problems.append("no trained model registered")
    elif snap["model"]["mae"] >= snap["model"]["baseline_mae"]:
        problems.append("latest model does not beat persistence baseline")
    return ("ok" if not problems else "degraded"), problems


def render_metrics() -> bytes:
    reg = CollectorRegistry()
    try:
        snap = collect()
        up = 1
    except Exception:  # noqa: BLE001 - report DB down as a metric rather than failing the scrape
        snap, up = None, 0
    Gauge("weatheriq_database_up", "1 if PostgreSQL is reachable", registry=reg).set(up)
    if snap:
        Gauge("weatheriq_locations", "Saved locations", registry=reg).set(snap["locations"])
        Gauge("weatheriq_anomaly_events", "Stored anomaly events", registry=reg).set(snap["anomalies"])
        if snap["last_success_ingestion_age_s"] is not None:
            Gauge("weatheriq_last_successful_ingestion_age_seconds", "Age of last successful ingestion", registry=reg).set(snap["last_success_ingestion_age_s"])
        if snap["latest_prediction_age_s"] is not None:
            Gauge("weatheriq_latest_prediction_age_seconds", "Age of newest model prediction batch", registry=reg).set(snap["latest_prediction_age_s"])
        g = Gauge("weatheriq_ingestion_runs", "Ingestion runs by status", ["status"], registry=reg)
        for k, v in snap["ingestion_runs"].items():
            g.labels(status=k).set(v)
        g = Gauge("weatheriq_observation_age_seconds", "Age of newest observation per location", ["location"], registry=reg)
        for k, v in snap["observation_age_s"].items():
            if v is not None:
                g.labels(location=k).set(v)
        if snap["model"]:
            m = snap["model"]
            for name, key in (("model_mae", "mae"), ("model_baseline_mae", "baseline_mae"), ("model_interval_coverage_80", "interval_coverage_80")):
                Gauge(f"weatheriq_{name}", f"Latest model {key}", ["version"], registry=reg).labels(version=m["version"]).set(m[key])
    return generate_latest(reg)
