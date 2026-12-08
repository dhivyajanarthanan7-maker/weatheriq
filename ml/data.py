"""Load observations from PostgreSQL into hourly pandas frames."""

import pandas as pd

from etl import db

WEATHER_VARS = ["temperature_c", "humidity_pct", "precipitation_mm", "pressure_hpa",
                "wind_speed_kmh", "wind_direction_deg", "cloud_cover_pct"]


def load_hourly(location_ids: list[int] | None = None) -> pd.DataFrame:
    """Weather + AQ observations joined hourly. Archive (ERA5) preferred; 'recent' rows fill its lag."""
    sql = """
        SELECT w.location_id, w.observed_at, w.temperature_c, w.humidity_pct, w.precipitation_mm,
               w.pressure_hpa, w.wind_speed_kmh, w.wind_direction_deg, w.cloud_cover_pct,
               a.pm2_5, a.pm10, a.us_aqi
        FROM (SELECT DISTINCT ON (location_id, observed_at) *
                FROM weather_observations
               WHERE source IN ('open-meteo-archive', 'open-meteo-recent')
               ORDER BY location_id, observed_at, (source = 'open-meteo-archive') DESC) w
        LEFT JOIN air_quality_observations a
               ON a.location_id = w.location_id AND a.observed_at = w.observed_at
        WHERE (%(ids)s::bigint[] IS NULL OR w.location_id = ANY(%(ids)s))
        ORDER BY w.location_id, w.observed_at
    """
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(sql, {"ids": location_ids})
        cols = [d.name for d in cur.description]
        df = pd.DataFrame(cur.fetchall(), columns=cols)
    if df.empty:
        return df
    df["observed_at"] = pd.to_datetime(df["observed_at"], utc=True)
    for c in df.columns.difference(["location_id", "observed_at"]):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")   # NULL columns arrive as object
    return df
