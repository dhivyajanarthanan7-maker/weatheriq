import json

import pytest
from fastapi.testclient import TestClient

from app.api import app
from etl.location_storage import save_location

client = TestClient(app)


def test_liveness_needs_no_database(monkeypatch):
    monkeypatch.setenv("DB_PASSWORD", "x"); monkeypatch.setenv("DB_PORT", "1")
    assert client.get("/health/live").json() == {"status": "alive"}
    assert client.get("/health/ready").status_code == 503
    assert b"weatheriq_database_up 0.0" in client.get("/metrics").content     # scrape succeeds even if DB is down


def test_empty_database_is_degraded(pg):
    r = client.get("/health/data")
    assert r.status_code == 200 and r.json()["status"] == "degraded"
    assert "no successful ingestion yet" in r.json()["problems"]


def test_healthy_and_metrics(pg, chennai):
    lid = save_location(chennai)
    pg.execute("INSERT INTO ingestion_runs (pipeline, location_id, status, finished_at) VALUES ('p', %s, 'success', now())", (lid,))
    pg.execute("INSERT INTO weather_observations (location_id, observed_at, source, temperature_c) VALUES (%s, now() - interval '1 hour', 't', 30)", (lid,))
    m = {"model": {"mae": 0.8}, "persistence_baseline": {"mae": 1.5}, "interval_coverage_80": 0.79}
    pg.execute("INSERT INTO model_runs (model_name, model_version, target, metrics) VALUES ('xgb','v1','temperature_c', %s)", (json.dumps(m),))
    body = client.get("/health/data").json()
    assert body["status"] == "ok" and body["model"]["version"] == "v1"
    text = client.get("/metrics").text
    assert "weatheriq_database_up 1.0" in text
    assert 'weatheriq_model_mae{version="v1"} 0.8' in text
    assert 'weatheriq_observation_age_seconds{location="Chennai"}' in text


def test_model_worse_than_baseline_degrades(pg):
    pg.execute("INSERT INTO ingestion_runs (pipeline, status, finished_at) VALUES ('p','success', now())")
    m = {"model": {"mae": 2.0}, "persistence_baseline": {"mae": 1.0}, "interval_coverage_80": 0.8}
    pg.execute("INSERT INTO model_runs (model_name, model_version, target, metrics) VALUES ('xgb','v2','temperature_c', %s)", (json.dumps(m),))
    assert "latest model does not beat persistence baseline" in client.get("/health/data").json()["problems"]


def test_add_location_endpoint(pg):
    r = client.post("/locations", json={
        "name": "Cairo", "country": "Egypt", "country_code": "eg",
        "latitude": 30.0444, "longitude": 31.2357, "timezone": "Africa/Cairo",
    })
    assert r.status_code == 201 and r.json()["country_code"] == "EG" and r.json()["location_id"] >= 1
    bad = client.post("/locations", json={
        "name": "Cairo", "country": "Egypt", "country_code": "INVALID",
        "latitude": 30.0444, "longitude": 31.2357, "timezone": "Africa/Cairo",
    })
    assert bad.status_code == 422
