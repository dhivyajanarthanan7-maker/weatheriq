"""Integration-test fixtures: real PostgreSQL, isolated per test via TRUNCATE.

Set TEST_DB_NAME to a disposable database (never your real `weatheriq` data: tests TRUNCATE
tables). If the disposable database is empty or missing migration 002, sql/001 and sql/002 are
applied automatically once per test session. Tests that need Postgres skip if unreachable.
"""
import os
from pathlib import Path

import psycopg
import pytest

TABLES = ("anomaly_events model_predictions model_runs ingestion_runs weather_daily_forecasts "
          "weather_forecasts air_quality_forecasts forecast_runs weather_observations "
          "air_quality_observations locations")

_SQL_DIR = Path(__file__).resolve().parents[1] / "sql"
_INITIALIZED_DBS: set[str] = set()


def _ensure_schema(cfg: dict, name: str) -> None:
    if name in _INITIALIZED_DBS:
        return
    with psycopg.connect(**cfg, autocommit=True) as setup_conn:
        locs, runs = setup_conn.execute(
            "SELECT to_regclass('public.locations'), to_regclass('public.model_runs')"
        ).fetchone()
        if locs is None:
            setup_conn.execute((_SQL_DIR / "001_schema_baseline.sql").read_text(encoding="utf-8"))
            setup_conn.execute("SET search_path TO public")
        if runs is None:
            setup_conn.execute((_SQL_DIR / "002_phase2_migration.sql").read_text(encoding="utf-8"))
    _INITIALIZED_DBS.add(name)


@pytest.fixture
def pg(monkeypatch):
    name = os.getenv("TEST_DB_NAME")
    if not name:
        pytest.skip("Set TEST_DB_NAME to a disposable database to run integration tests.")
    if name == "weatheriq":
        pytest.fail("Refusing to run destructive tests against 'weatheriq'.")
    monkeypatch.setenv("DB_NAME", name)
    monkeypatch.setenv("DB_PASSWORD", os.getenv("TEST_DB_PASSWORD", os.getenv("DB_PASSWORD", "")))
    from etl import db
    cfg = db.get_db_config()
    try:
        _ensure_schema(cfg, name)
        conn = psycopg.connect(**cfg, autocommit=True)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL unavailable: {exc}")
    conn.execute(f"TRUNCATE {TABLES.replace(' ', ', ')} RESTART IDENTITY CASCADE")
    yield conn
    conn.close()


@pytest.fixture
def chennai():
    return {"name": "Chennai", "admin_area": "Tamil Nadu", "country": "India", "country_code": "IN",
            "latitude": 13.08784, "longitude": 80.27847, "timezone": "Asia/Kolkata"}
