"""Forecast pipeline tests on SYNTHETIC data (diurnal + seasonal + noise). Not real weather."""
import numpy as np
import pandas as pd
import pytest

from ml import forecast as fc


def synthetic(days=60, locs=(1, 2), seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-01-01", periods=days * 24, freq="1h", tz="UTC")
    frames = []
    for loc in locs:
        t = 25 + 3 * loc + 5 * np.sin(2 * np.pi * (idx.hour - 9) / 24) + 0.02 * np.arange(len(idx)) + rng.normal(0, .6, len(idx))
        frames.append(pd.DataFrame({"location_id": loc, "observed_at": idx, "temperature_c": t,
                                    "humidity_pct": 70 + rng.normal(0, 3, len(idx)),
                                    "pressure_hpa": 1010 + rng.normal(0, 1, len(idx)),
                                    "wind_speed_kmh": 10 + rng.normal(0, 2, len(idx)),
                                    "precipitation_mm": 0.0, "cloud_cover_pct": 50.0}))
    return pd.concat(frames, ignore_index=True)


def test_features_use_only_past():
    df = synthetic(10, (1,))
    feat = fc.make_features(df)
    row = feat.iloc[100]
    assert row["temperature_c_lag0"] == pytest.approx(df["temperature_c"].iloc[100])
    assert row["temperature_c_lag3"] == pytest.approx(df["temperature_c"].iloc[97])
    assert row["temperature_c_rmean6"] == pytest.approx(df["temperature_c"].iloc[95:101].mean())


def test_target_is_future_value():
    df = synthetic(10, (1,))
    long = fc.stack_horizons(fc.make_features(df))
    r = long[(long["horizon"] == 5)].iloc[50]
    i = df.index[df["observed_at"] == r["origin"]][0]
    assert r["y"] == pytest.approx(df["temperature_c"].iloc[i + 5])


def test_split_has_no_overlap():
    long = fc.stack_horizons(fc.make_features(synthetic(30))).dropna(subset=["y"])
    train, test, cut = fc.chronological_split(long)
    assert train["valid_at"].max() < test["origin"].min()
    assert train["origin"].max() < test["origin"].min()


def test_model_beats_persistence_and_intervals_sane():
    out = fc.train_and_evaluate(synthetic(45))
    r = out["report"]
    assert r["model"]["mae"] < r["persistence_baseline"]["mae"]
    assert 0.5 < r["interval_coverage_80"] <= 1.0
    imp = fc.explain(out)
    assert {"feature", "mean_abs_shap"} <= set(imp.columns) and len(imp) > 5


def test_too_little_data():
    with pytest.raises(ValueError):
        fc.train_and_evaluate(synthetic(3, (1,)))


def test_train_register_predict_roundtrip(pg, chennai, tmp_path):
    """Full DB round trip on synthetic data: load -> train -> register -> predict -> idempotent."""
    from etl.location_storage import save_location
    from ml import data
    lid = save_location(chennai)
    df = synthetic(45, (lid,))
    with pg.cursor() as cur:
        cur.executemany("INSERT INTO weather_observations (location_id, observed_at, source, temperature_c, humidity_pct, precipitation_mm, pressure_hpa, wind_speed_kmh) VALUES (%s,%s,'open-meteo-archive',%s,%s,%s,%s,%s)",
                        [(lid, r.observed_at.to_pydatetime(), r.temperature_c, r.humidity_pct, r.precipitation_mm, r.pressure_hpa, r.wind_speed_kmh) for r in df.itertuples()])
    loaded = data.load_hourly()
    assert len(loaded) == len(df)
    bundle = fc.train_and_evaluate(loaded)
    path = fc.save_model(bundle, "t1", str(tmp_path))
    fc.register_model_run(bundle, "t1", path)
    fc.register_model_run(bundle, "t1", path)                       # re-register: no duplicate
    assert pg.execute("SELECT count(*) FROM model_runs").fetchone()[0] == 1
    assert fc.predict_next_24h(bundle, loaded, lid, "t1") == 24
    fc.predict_next_24h(bundle, loaded, lid, "t1")                  # same issue time: no duplicate rows
    assert pg.execute("SELECT count(*) FROM model_predictions").fetchone()[0] == 24
    assert pg.execute("SELECT count(*) FROM model_predictions WHERE lower_bound > prediction OR upper_bound < prediction").fetchone()[0] == 0


def test_7day_train_and_predict_roundtrip(pg, chennai, tmp_path):
    """7-day daily max model: leakage-safe split, calibration, registration, and 7d predictions."""
    from etl.location_storage import save_location
    from ml import data
    lid = save_location(chennai)
    df = synthetic(60, (lid,))
    with pg.cursor() as cur:
        cur.executemany("INSERT INTO weather_observations (location_id, observed_at, source, temperature_c, humidity_pct, precipitation_mm, pressure_hpa, wind_speed_kmh) VALUES (%s,%s,'open-meteo-archive',%s,%s,%s,%s,%s)",
                        [(lid, r.observed_at.to_pydatetime(), r.temperature_c, r.humidity_pct, r.precipitation_mm, r.pressure_hpa, r.wind_speed_kmh) for r in df.itertuples()])
    loaded = data.load_hourly()
    bundle = fc.train_and_evaluate_7d(loaded)
    r = bundle["report"]
    assert r["target"] == fc.DAILY_TARGET and r["model_name"] == fc.DAILY_MODEL_NAME
    assert 0.4 <= r["interval_coverage_80"] <= 1.0
    path = fc.save_model(bundle, "d1", str(tmp_path))
    fc.register_model_run(bundle, "d1", path, model_name=fc.DAILY_MODEL_NAME)
    assert fc.latest_model_version(fc.DAILY_TARGET, model_name=fc.DAILY_MODEL_NAME) == "d1"
    assert fc.predict_next_7d(bundle, loaded, lid, "d1") == 7
    assert pg.execute("SELECT count(*) FROM model_predictions WHERE model_name = %s", (fc.DAILY_MODEL_NAME,)).fetchone()[0] == 7
    assert pg.execute("SELECT count(*) FROM model_predictions WHERE lower_bound > prediction OR upper_bound < prediction").fetchone()[0] == 0
