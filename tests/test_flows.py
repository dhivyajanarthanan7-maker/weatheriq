"""Prefect flow tests: real flow engine (ephemeral test server), real PostgreSQL, mocked ingestion."""
from datetime import datetime, timedelta, timezone

import pytest
from prefect.testing.utilities import prefect_test_harness

from etl.location_storage import save_location
from flows import pipelines
from ml import data


@pytest.fixture(scope="module", autouse=True)
def prefect_harness():
    with prefect_test_harness():
        yield


def _two_locations(chennai):
    other = dict(chennai, name="Bengaluru", latitude=12.97, longitude=77.59, admin_area="Karnataka")
    return save_location(chennai), save_location(other)


def test_one_failure_does_not_block_others_but_fails_flow(pg, chennai, monkeypatch):
    a, b = _two_locations(chennai)
    calls = []
    def fake_ingest(loc, history_days, forecast_days):
        calls.append(loc)
        if loc == a:
            raise RuntimeError("provider down")
        return {"ok": True}
    monkeypatch.setattr(pipelines, "ingest_location", fake_ingest)
    monkeypatch.setattr(pipelines, "run_anomalies", lambda: 0)
    monkeypatch.setattr(pipelines, "refresh_predictions", lambda t: {"predictions_written": 0})
    monkeypatch.setattr(pipelines, "refresh_predictions_7d", lambda: {"skipped": "test", "predictions_written": 0})
    monkeypatch.setattr(pipelines.ingest_task, "retries", 0)       # no waiting in tests
    with pytest.raises(RuntimeError, match="1/2 locations"):
        pipelines.daily_ingestion_flow()
    assert b in calls                                               # healthy location still ingested


def test_success_runs_downstream_steps(pg, chennai, monkeypatch):
    _two_locations(chennai)
    steps = []
    monkeypatch.setattr(pipelines, "ingest_location", lambda loc, history_days, forecast_days: {"ok": True})
    monkeypatch.setattr(pipelines, "run_anomalies", lambda: steps.append("anomalies") or 3)
    monkeypatch.setattr(pipelines, "refresh_predictions", lambda t: steps.append("predict") or {"predictions_written": 24})
    monkeypatch.setattr(pipelines, "refresh_predictions_7d", lambda: {"predictions_written": 7})
    out = pipelines.daily_ingestion_flow()
    assert out["succeeded"] == 2 and out["anomalies_written"] == 3 and steps == ["anomalies", "predict"]


def test_no_locations_is_a_noop(pg):
    assert pipelines.daily_ingestion_flow() == {"locations": 0}


def test_retraining_quality_gate(monkeypatch):
    def fake(target, version, model_dir):
        return {"report": {"model": {"mae": 2.0}, "persistence_baseline": {"mae": 1.0}, "interval_coverage_80": 0.8}, "predictions_written": 0}
    monkeypatch.setattr(pipelines, "run_training", fake)
    monkeypatch.setattr(pipelines, "run_training_7d", lambda version, model_dir: fake("temperature_max_c", version, model_dir))
    monkeypatch.setattr(pipelines.train_task, "retries", 0)
    with pytest.raises(RuntimeError, match="persistence baseline"):
        pipelines.weekly_retraining_flow(version="t")


def test_retraining_passes_when_better(monkeypatch):
    def fake(target, version, model_dir):
        return {"report": {"model": {"mae": 0.5}, "persistence_baseline": {"mae": 1.0}, "interval_coverage_80": 0.8}, "predictions_written": 24}
    monkeypatch.setattr(pipelines, "run_training", fake)
    monkeypatch.setattr(pipelines, "run_training_7d", lambda version, model_dir: fake("temperature_max_c", version, model_dir))
    assert pipelines.weekly_retraining_flow(version="t")["mae"] == 0.5


def test_loader_prefers_archive_and_fills_gap_with_recent(pg, chennai):
    lid = save_location(chennai)
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [(lid, t0, "open-meteo-archive", 20.0), (lid, t0, "open-meteo-recent", 99.0),   # overlap: archive wins
            (lid, t0 + timedelta(hours=1), "open-meteo-recent", 21.0),                      # gap: recent fills
            (lid, t0 + timedelta(hours=2), "open-meteo-current", 55.0)]                     # ignored source
    with pg.cursor() as cur:
        cur.executemany("INSERT INTO weather_observations (location_id, observed_at, source, temperature_c) VALUES (%s,%s,%s,%s)", rows)
    df = data.load_hourly()
    assert df["temperature_c"].tolist() == [20.0, 21.0]


def test_daily_flow_fails_when_every_location_lacks_fresh_data(pg, chennai, monkeypatch):
    _two_locations(chennai)
    monkeypatch.setattr(pipelines, "ingest_location", lambda loc, history_days, forecast_days: {"ok": True})
    monkeypatch.setattr(pipelines, "run_anomalies", lambda: 0)
    monkeypatch.setattr(pipelines, "refresh_predictions",
                        lambda t: {"model_version": "v", "predictions_written": 0, "failed_locations": {1: "latest observation is 80h old"}})
    monkeypatch.setattr(pipelines, "refresh_predictions_7d", lambda: {"skipped": "test", "predictions_written": 0})
    monkeypatch.setattr(pipelines.refresh_predictions_task, "retries", 0)
    with pytest.raises(ValueError, match="insufficient fresh data"):
        pipelines.daily_ingestion_flow()


def test_daily_flow_completes_when_model_not_trained_yet(pg, chennai, monkeypatch):
    _two_locations(chennai)
    monkeypatch.setattr(pipelines, "ingest_location", lambda loc, history_days, forecast_days: {"ok": True})
    monkeypatch.setattr(pipelines, "run_anomalies", lambda: 0)
    monkeypatch.setattr(pipelines, "refresh_predictions", lambda t: {"skipped": "no trained model registered yet", "predictions_written": 0, "failed_locations": {}})
    monkeypatch.setattr(pipelines, "refresh_predictions_7d", lambda: {"skipped": "no trained model registered yet", "predictions_written": 0, "failed_locations": {}})
    assert pipelines.daily_ingestion_flow()["predictions"]["predictions_written"] == 0
