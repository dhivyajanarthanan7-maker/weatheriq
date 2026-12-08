"""Read-only check that YOUR live PostgreSQL has everything the ML/Prefect/API code needs.

    python scripts/verify_db.py          (uses DB_* from .env; never prints the password; changes nothing)

Verifies tables, columns, and the unique indexes that make writes idempotent, then summarises which observation
sources and model versions exist and whether registered model files are present on disk.
Exit code 1 if anything required is missing (usually: sql/002_phase2_migration.sql was not applied).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from etl import db  # noqa: E402

REQUIRED_COLUMNS = {
    "locations": "location_id name admin_area country country_code latitude longitude timezone",
    "weather_observations": "location_id observed_at source temperature_c humidity_pct precipitation_mm pressure_hpa "
                            "wind_speed_kmh wind_direction_deg cloud_cover_pct apparent_temperature_c wind_gusts_kmh weather_code retrieved_at",
    "air_quality_observations": "location_id observed_at source pm2_5 pm10 nitrogen_dioxide ozone sulphur_dioxide carbon_monoxide us_aqi european_aqi",
    "forecast_runs": "run_id location_id provider forecast_type issued_at fetched_at",
    "weather_forecasts": "run_id valid_at temperature_c precipitation_mm precipitation_probability_pct",
    "weather_daily_forecasts": "run_id valid_date temperature_max_c temperature_min_c precipitation_sum_mm",
    "model_predictions": "location_id issued_at valid_at target model_name model_version prediction lower_bound upper_bound",
    "model_runs": "model_run_id model_name model_version target trained_at train_start train_end test_start feature_version parameters metrics artifact_path",
    "anomaly_events": "location_id event_at variable anomaly_score method description severity review_status",
    "ingestion_runs": "ingestion_id pipeline location_id status started_at finished_at records_written error_summary",
}
# index name -> why it matters
REQUIRED_INDEXES = {
    "uq_model_predictions": "idempotent prediction writes (without it, ON CONFLICT DO NOTHING inserts duplicates)",
    "uq_anomaly_events": "idempotent anomaly upserts",
    "model_runs_model_name_model_version_target_key": "model registration upsert",
    "weather_observations_pkey": "idempotent observation upserts",
    "air_quality_observations_pkey": "idempotent observation upserts",
}


def main() -> int:
    bad: list[str] = []
    with db.connect() as conn, conn.cursor() as cur:
        cfg = db.get_db_config()
        cur.execute("SELECT version()")
        print(f"Connected to database '{cfg['dbname']}' at {cfg['host']}:{cfg['port']} ({cur.fetchone()[0].split(',')[0]})")
        cur.execute("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema='public'")
        have: dict[str, set[str]] = {}
        for t, c in cur.fetchall():
            have.setdefault(t, set()).add(c)
        for table, cols in REQUIRED_COLUMNS.items():
            if table not in have:
                bad.append(f"missing table: {table}")
                continue
            missing = sorted(set(cols.split()) - have[table])
            if missing:
                bad.append(f"{table}: missing columns {missing}")
        cur.execute("SELECT indexname FROM pg_indexes WHERE schemaname='public'")
        idx = {r[0] for r in cur.fetchall()}
        for name, why in REQUIRED_INDEXES.items():
            if name not in idx:
                bad.append(f"missing index {name} ({why})")

        if "weather_observations" in have:
            cur.execute("SELECT source, count(*), max(observed_at) FROM weather_observations GROUP BY source ORDER BY source")
            print("\nweather_observations sources (ml/data.py reads 'open-meteo-archive' + 'open-meteo-recent'):")
            rows = cur.fetchall()
            for s, n, m in rows:
                print(f"  {s:28s} {n:>9,d} rows, newest {m:%Y-%m-%d %H:%M} UTC")
            if not any(s in ("open-meteo-archive", "open-meteo-recent") for s, *_ in rows):
                print("  WARNING: no archive/recent rows, so training and refresh will find no data. Run ingestion.")
        if "model_runs" in have:
            cur.execute("SELECT model_name, model_version, target, trained_at, artifact_path FROM model_runs ORDER BY trained_at DESC")
            runs = cur.fetchall()
            print(f"\nmodel_runs: {len(runs)} registered")
            for name, ver, target, at, art in runs:
                ok = bool(art) and (Path(art) / "meta.json").is_file()
                print(f"  {name} {ver} [{target}] {at:%Y-%m-%d %H:%M}  files {'FOUND' if ok else 'NOT FOUND from this folder'}: {art}")

    print()
    for b in bad:
        print("  FAIL:", b)
    print("OK: database is compatible." if not bad else f"FAILED: {len(bad)} problem(s). Apply sql/002_phase2_migration.sql (idempotent; back up first).")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
