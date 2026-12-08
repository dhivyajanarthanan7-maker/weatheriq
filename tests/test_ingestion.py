from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
import requests

from etl import open_meteo as om
from etl.location_storage import save_location


def hourly_payload(n=3, **extra):
    t0 = datetime(2026, 1, 1)
    h = {"time": [(t0 + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(n)],
         "temperature_2m": [20.0, None, 22.5][:n], "relative_humidity_2m": [60, 61, 150][:n],
         "weather_code": [1, 2, 3][:n]}
    h.update(extra)
    return {"hourly": h}


def test_parse_hourly_utc_missing_and_range():
    rows = om.parse_hourly(hourly_payload(), om.WEATHER_COLS)
    assert rows[0]["ts"] == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert rows[1]["temperature_c"] is None            # missing stays NULL, not 0
    assert rows[2]["humidity_pct"] is None             # 150% is impossible -> NULL
    assert rows[0]["weather_code"] == 1


def test_parse_hourly_length_mismatch():
    with pytest.raises(om.IngestionError):
        om.parse_hourly(hourly_payload(pressure_msl=[1000.0]), om.WEATHER_COLS)


def test_parse_hourly_empty():
    assert om.parse_hourly({}, om.WEATHER_COLS) == []


def test_get_json_retries_then_succeeds(monkeypatch):
    monkeypatch.setattr(om.time, "sleep", lambda s: None)
    bad = MagicMock(status_code=503)
    ok = MagicMock(status_code=200)
    ok.json.return_value = {"hourly": {}}
    ok.raise_for_status.return_value = None
    session = MagicMock()
    session.get.side_effect = [requests.ConnectionError("down"), bad, ok]
    assert om.get_json("u", {}, session=session) == {"hourly": {}}
    assert session.get.call_count == 3


def test_get_json_gives_up(monkeypatch):
    monkeypatch.setattr(om.time, "sleep", lambda s: None)
    session = MagicMock()
    session.get.side_effect = requests.Timeout("slow")
    with pytest.raises(om.IngestionError, match="3 attempts"):
        om.get_json("u", {}, session=session)


def test_api_error_payload():
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"error": True, "reason": "bad param"}
    session = MagicMock()
    session.get.return_value = resp
    with pytest.raises(om.IngestionError, match="bad param"):
        om.get_json("u", {}, session=session)


def test_invalid_coordinates():
    with pytest.raises(ValueError):
        om.fetch_weather_forecast(95, 0)


# ---- Integration (real PostgreSQL): idempotency, snapshots, constraints
def _session(responses):
    s = MagicMock()
    def get(url, params=None, timeout=None):
        r = MagicMock(status_code=200)
        r.raise_for_status.return_value = None
        r.json.return_value = responses[url.split("/")[2]](params)
        return r
    s.get.side_effect = get
    return s


def _fake_apis():
    def span(p, key, n=24):
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        return [(now + timedelta(hours=i - n // 2)).strftime("%Y-%m-%dT%H:%M") for i in range(n)]
    def arch(p):
        t = [(datetime.fromisoformat(p["start_date"]) + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(48)]
        return {"hourly": {"time": t, "temperature_2m": [25 + i % 5 for i in range(48)]}}
    def fc(p):
        t = span(p, "t")
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:00")
        return {"current": {"time": now, "temperature_2m": 30.1, "relative_humidity_2m": 70},
                "hourly": {"time": t, "temperature_2m": [28.0] * 24, "precipitation_probability": [10] * 24},
                "daily": {"time": [date.today().isoformat()], "temperature_2m_max": [33.0], "temperature_2m_min": [25.0]}}
    def aq(p):
        t = span(p, "t")
        return {"hourly": {"time": t, "pm2_5": [12.0] * 24, "us_aqi": [50] * 24}}
    return {"archive-api.open-meteo.com": arch, "api.open-meteo.com": fc, "air-quality-api.open-meteo.com": aq}


def test_ingest_is_idempotent_and_snapshots(pg, chennai):
    loc = save_location(chennai)
    s = _session(_fake_apis())
    om.ingest_location(loc, history_days=2, forecast_days=1, session=s)
    count = lambda t: pg.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    obs1, aq1 = count("weather_observations"), count("air_quality_observations")
    om.ingest_location(loc, history_days=2, forecast_days=1, session=s)
    assert count("weather_observations") == obs1       # observations: no duplicates
    assert count("air_quality_observations") == aq1
    assert count("forecast_runs") >= 3                 # forecasts: new snapshot each run
    assert count("weather_daily_forecasts") == 2
    assert pg.execute("SELECT status FROM ingestion_runs ORDER BY ingestion_id").fetchall() == [("success",), ("success",)]


def test_failed_ingestion_is_logged(pg, chennai):
    loc = save_location(chennai)
    s = MagicMock()
    s.get.side_effect = requests.ConnectionError("offline")
    om.time.sleep = lambda x: None
    with pytest.raises(om.IngestionError):
        om.ingest_location(loc, session=s)
    assert pg.execute("SELECT status FROM ingestion_runs").fetchone()[0] == "failed"
    assert pg.execute("SELECT count(*) FROM weather_observations").fetchone()[0] == 0


def test_location_dedup_and_roundtrip(pg, chennai):
    a, b = save_location(chennai), save_location(chennai)
    assert a == b
    from etl.location_storage import get_location
    assert get_location(a)["timezone"] == "Asia/Kolkata"
    assert get_location(9999) is None


def test_location_requires_timezone(chennai):
    chennai["timezone"] = None
    with pytest.raises(ValueError, match="Timezone"):
        save_location(chennai)
