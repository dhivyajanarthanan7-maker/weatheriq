"""refresh_predictions: real PostgreSQL + a real trained model on SYNTHETIC observations (not real weather)."""
import pandas as pd
import pytest

from etl.location_storage import save_location
from ml import forecast as fc
from ml import train
from tests.test_forecast import synthetic

SQL = ("INSERT INTO weather_observations (location_id, observed_at, source, temperature_c, humidity_pct, "
       "precipitation_mm, pressure_hpa, wind_speed_kmh) VALUES (%s,%s,'open-meteo-archive',%s,%s,%s,%s,%s)")


@pytest.fixture(scope="module")
def trained():
    return fc.train_and_evaluate(synthetic(45, (1,)))


def seed(pg, lid, end_age_hours=1, days=45):
    """Synthetic history whose newest observation is `end_age_hours` old."""
    df = synthetic(days, (lid,))
    end = pd.Timestamp.now(tz="UTC").floor("h") - pd.Timedelta(hours=end_age_hours)
    df["observed_at"] = df["observed_at"] - df["observed_at"].max() + end
    with pg.cursor() as cur:
        cur.executemany(SQL, [(lid, r.observed_at.to_pydatetime(), r.temperature_c, r.humidity_pct, r.precipitation_mm,
                               r.pressure_hpa, r.wind_speed_kmh) for r in df.itertuples()])


def register(trained, tmp_path, version="t1"):
    path = fc.save_model(trained, version, str(tmp_path))
    fc.register_model_run(trained, version, path)


def count(pg, table="model_predictions"):
    return pg.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_no_model_is_skipped_not_faked(pg, chennai):
    seed(pg, save_location(chennai))
    out = train.refresh_predictions(model_dir="nowhere")
    assert out["skipped"] and out["predictions_written"] == 0 and count(pg) == 0


def test_writes_24_hours_and_is_idempotent(pg, chennai, trained, tmp_path):
    lid = save_location(chennai)
    seed(pg, lid)
    register(trained, tmp_path)
    out = train.refresh_predictions(model_dir=str(tmp_path))
    assert out["predictions_written"] == 24 and out["failed_locations"] == {} and out["model_version"] == "t1"
    train.refresh_predictions(model_dir=str(tmp_path))                 # same origin -> no duplicates
    assert count(pg) == 24
    rows = pg.execute("SELECT valid_at, lower_bound, prediction, upper_bound, model_name FROM model_predictions ORDER BY valid_at").fetchall()
    assert all(lo <= p <= hi for _, lo, p, hi, _ in rows) and {r[4] for r in rows} == {"xgboost_shared"}
    assert all(b > a for (a, *_), (b, *_) in zip(rows, rows[1:]))      # strictly increasing hourly horizons


def test_stale_observations_are_refused(pg, chennai, trained, tmp_path):
    lid = save_location(chennai)
    seed(pg, lid, end_age_hours=72)
    register(trained, tmp_path)
    out = train.refresh_predictions(model_dir=str(tmp_path))
    assert out["predictions_written"] == 0 and "old" in out["failed_locations"][lid] and count(pg) == 0


def test_insufficient_history_for_one_location_does_not_block_other(pg, chennai, trained, tmp_path):
    good = save_location(chennai)
    thin = save_location(dict(chennai, name="Thinville", latitude=1.0, longitude=1.0))
    seed(pg, good)
    seed(pg, thin, days=1)                                              # only 24h of history: lag features incomplete
    register(trained, tmp_path)
    out = train.refresh_predictions(model_dir=str(tmp_path))
    assert out["predictions_written"] == 24 and thin in out["failed_locations"] and good not in out["failed_locations"]


def test_missing_model_files_fail_clearly(pg, chennai, trained, tmp_path):
    seed(pg, save_location(chennai))
    register(trained, tmp_path)
    with pytest.raises(RuntimeError, match="files are missing"):
        train.refresh_predictions(model_dir=str(tmp_path / "gone"))


def test_empty_database_with_model(pg, trained, tmp_path):
    register(trained, tmp_path)
    assert train.refresh_predictions(model_dir=str(tmp_path))["skipped"] == "no observations stored"
