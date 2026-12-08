"""Smoke-test every dashboard page with Streamlit's AppTest against seeded SYNTHETIC data."""
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from etl.location_storage import save_location
from tests.test_forecast import synthetic

APP = str(Path(__file__).resolve().parents[1] / "app" / "dashboard.py")
PAGES = ["Home / Overview", "🌍 City Comparison", "Global Location Search", "Current Weather", "24-Hour Forecast", "7-Day Forecast", "Air Quality",
         "Trends & EDA", "Anomaly Alerts", "Prediction Uncertainty", "Model Performance", "🔄 Pipeline Status"]


@pytest.fixture
def seeded(pg, chennai):
    lid = save_location(chennai)
    df = synthetic(20, (lid,)).assign(wind_direction_deg=0.0)
    now = pd.Timestamp.now(tz="UTC").floor("h")
    df["observed_at"] = df["observed_at"] - df["observed_at"].max() + now - pd.Timedelta(hours=1)
    with pg.cursor() as cur:
        cur.executemany("INSERT INTO weather_observations (location_id, observed_at, source, temperature_c, humidity_pct, precipitation_mm, pressure_hpa, wind_speed_kmh) VALUES (%s,%s,'open-meteo-archive',%s,%s,%s,%s,%s)",
                        [(lid, r.observed_at.to_pydatetime(), r.temperature_c, r.humidity_pct, r.precipitation_mm, r.pressure_hpa, r.wind_speed_kmh) for r in df.itertuples()])
        cur.executemany("INSERT INTO air_quality_observations (location_id, observed_at, source, pm2_5, pm10, us_aqi) VALUES (%s,%s,'t',20,30,60)", [(lid, t.to_pydatetime()) for t in df.observed_at[-48:]])
    return lid


@pytest.mark.parametrize("page", PAGES)
def test_page_renders(seeded, page):
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    at.sidebar.radio[0].set_value(page).run()
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
