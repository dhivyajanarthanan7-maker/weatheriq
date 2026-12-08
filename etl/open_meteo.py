"""Open-Meteo weather + air-quality clients, parsers and idempotent PostgreSQL writes.

All timestamps are requested in UTC and stored as timestamptz. Missing values stay NULL.
Observations are upserted (repeat runs create no duplicates); each forecast fetch is
stored as a new forecast_runs snapshot.
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timezone

import requests

from etl import db

log = logging.getLogger("weatheriq.ingest")

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

SRC_ARCHIVE = "open-meteo-archive"
SRC_CURRENT = "open-meteo-current"
SRC_AQ = "open-meteo-cams"
PROVIDER = "open-meteo"

# API variable -> database column
WEATHER_COLS = {
    "temperature_2m": "temperature_c",
    "relative_humidity_2m": "humidity_pct",
    "precipitation": "precipitation_mm",
    "pressure_msl": "pressure_hpa",
    "wind_speed_10m": "wind_speed_kmh",
    "apparent_temperature": "apparent_temperature_c",
    "wind_direction_10m": "wind_direction_deg",
    "wind_gusts_10m": "wind_gusts_kmh",
    "cloud_cover": "cloud_cover_pct",
    "weather_code": "weather_code",
}
FORECAST_ONLY_COLS = {"precipitation_probability": "precipitation_probability_pct"}
DAILY_COLS = {
    "temperature_2m_max": "temperature_max_c",
    "temperature_2m_min": "temperature_min_c",
    "precipitation_sum": "precipitation_sum_mm",
    "precipitation_probability_max": "precipitation_probability_max_pct",
    "wind_speed_10m_max": "wind_speed_max_kmh",
    "wind_gusts_10m_max": "wind_gusts_max_kmh",
    "weather_code": "weather_code",
}
AQ_COLS = {
    "pm2_5": "pm2_5",
    "pm10": "pm10",
    "carbon_monoxide": "carbon_monoxide",
    "nitrogen_dioxide": "nitrogen_dioxide",
    "ozone": "ozone",
    "sulphur_dioxide": "sulphur_dioxide",
    "european_aqi": "european_aqi",
    "us_aqi": "us_aqi",
}

# Plausible physical ranges; values outside become NULL (quality rule: missing, not wrong).
RANGES = {
    "temperature_c": (-90, 60), "apparent_temperature_c": (-100, 70),
    "humidity_pct": (0, 100), "cloud_cover_pct": (0, 100),
    "precipitation_mm": (0, 1000), "pressure_hpa": (850, 1090),
    "wind_speed_kmh": (0, 500), "wind_gusts_kmh": (0, 600),
    "wind_direction_deg": (0, 360),
}


class IngestionError(RuntimeError):
    pass


def get_json(url: str, params: dict, retries: int = 3, timeout: int = 20, session=None) -> dict:
    """GET with timeout and exponential backoff on network errors, 429 and 5xx."""
    http = session or requests
    last: Exception | None = None
    for attempt in range(retries):
        try:
            resp = http.get(url, params=params, timeout=timeout)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, dict):
                raise IngestionError("Unexpected API response format.")
            if payload.get("error"):
                raise IngestionError(payload.get("reason", "API error."))
            return payload
        except IngestionError:
            raise
        except (requests.RequestException, ValueError) as exc:
            last = exc
            log.warning("Request failed (%s/%s): %s", attempt + 1, retries, exc)
            if attempt < retries - 1:
                time.sleep(min(2 ** attempt, 8))
    raise IngestionError(f"Request failed after {retries} attempts: {last}") from last


def _check_coords(latitude: float, longitude: float) -> None:
    if not -90 <= float(latitude) <= 90 or not -180 <= float(longitude) <= 180:
        raise ValueError("Invalid coordinates.")


def parse_hourly(payload: dict, colmap: dict) -> list[dict]:
    """Turn an Open-Meteo `hourly` block into row dicts keyed by DB column.

    Validates array lengths, parses UTC times and nulls out-of-range values.
    """
    block = payload.get("hourly")
    if not isinstance(block, dict) or not block.get("time"):
        return []
    times = block["time"]
    rows = [{"ts": _parse_ts(t)} for t in times]
    for api_name, col in colmap.items():
        values = block.get(api_name)
        if values is None:
            continue
        if len(values) != len(times):
            raise IngestionError(f"Length mismatch for {api_name}.")
        for row, v in zip(rows, values):
            row[col] = _clean(col, v)
    return rows


def parse_daily(payload: dict) -> list[dict]:
    block = payload.get("daily")
    if not isinstance(block, dict) or not block.get("time"):
        return []
    days = block["time"]
    rows = [{"day": date.fromisoformat(d)} for d in days]
    for api_name, col in DAILY_COLS.items():
        values = block.get(api_name)
        if values is None:
            continue
        if len(values) != len(days):
            raise IngestionError(f"Length mismatch for {api_name}.")
        for row, v in zip(rows, values):
            row[col] = v
    return rows


def parse_current(payload: dict) -> list[dict]:
    block = payload.get("current")
    if not isinstance(block, dict) or not block.get("time"):
        return []
    row = {"ts": _parse_ts(block["time"])}
    for api_name, col in WEATHER_COLS.items():
        if api_name in block:
            row[col] = _clean(col, block[api_name])
    return [row]


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def _clean(col: str, value):
    if value is None:
        return None
    if col == "weather_code":
        return int(value)
    value = float(value)
    lo, hi = RANGES.get(col, (float("-inf"), float("inf")))
    return value if lo <= value <= hi else None


# ---------------------------------------------------------------- fetchers

def fetch_weather_history(lat: float, lon: float, start: date, end: date, session=None) -> list[dict]:
    _check_coords(lat, lon)
    if start > end:
        raise ValueError("start must be on or before end.")
    params = {
        "latitude": lat, "longitude": lon, "timezone": "UTC",
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "hourly": ",".join(WEATHER_COLS),
    }
    return parse_hourly(get_json(ARCHIVE_URL, params, session=session), WEATHER_COLS)


def fetch_weather_forecast(lat: float, lon: float, days: int = 7, session=None) -> dict:
    """Return {'current': [...], 'hourly': [...], 'daily': [...]} from one API call."""
    _check_coords(lat, lon)
    if not 1 <= days <= 16:
        raise ValueError("days must be between 1 and 16.")
    params = {
        "latitude": lat, "longitude": lon, "timezone": "UTC", "forecast_days": days,
        "current": ",".join(WEATHER_COLS),
        "hourly": ",".join([*WEATHER_COLS, *FORECAST_ONLY_COLS]),
        "daily": ",".join(DAILY_COLS),
    }
    payload = get_json(FORECAST_URL, params, session=session)
    return {
        "current": parse_current(payload),
        "hourly": parse_hourly(payload, {**WEATHER_COLS, **FORECAST_ONLY_COLS}),
        "daily": parse_daily(payload),
    }


def fetch_air_quality(lat: float, lon: float, past_days: int = 7, forecast_days: int = 3, session=None) -> list[dict]:
    _check_coords(lat, lon)
    if not 0 <= past_days <= 92 or not 0 <= forecast_days <= 7:
        raise ValueError("past_days must be 0-92 and forecast_days 0-7.")
    params = {
        "latitude": lat, "longitude": lon, "timezone": "UTC",
        "past_days": past_days, "forecast_days": forecast_days,
        "hourly": ",".join(AQ_COLS),
    }
    return parse_hourly(get_json(AIR_QUALITY_URL, params, session=session), AQ_COLS)


# ----------------------------------------------------------------- writers
# Column names below come only from the constant maps above (never user input).

def _upsert_observations(cur, table: str, cols: list[str], location_id: int, source: str, rows: list[dict]) -> int:
    if not rows:
        return 0
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols)
    sql = (
        f"INSERT INTO {table} (location_id, observed_at, source, {', '.join(cols)}, retrieved_at) "
        f"VALUES (%s, %s, %s, {', '.join(['%s'] * len(cols))}, now()) "
        f"ON CONFLICT (location_id, observed_at, source) DO UPDATE SET {sets}, retrieved_at = now()"
    )
    cur.executemany(sql, [(location_id, r["ts"], source, *[r.get(c) for c in cols]) for r in rows])
    return len(rows)


def save_weather_observations(cur, location_id: int, rows: list[dict], source: str = SRC_ARCHIVE) -> int:
    return _upsert_observations(cur, "weather_observations", list(WEATHER_COLS.values()), location_id, source, rows)


def save_air_observations(cur, location_id: int, rows: list[dict], source: str = SRC_AQ) -> int:
    return _upsert_observations(cur, "air_quality_observations", list(AQ_COLS.values()), location_id, source, rows)


def _new_run(cur, location_id: int, forecast_type: str, issued_at=None) -> int:
    cur.execute(
        "INSERT INTO forecast_runs (location_id, provider, forecast_type, issued_at) "
        "VALUES (%s, %s, %s, %s) RETURNING run_id",
        (location_id, PROVIDER, forecast_type, issued_at),
    )
    return cur.fetchone()[0]


def _insert_children(cur, table: str, key: str, cols: list[str], run_id: int, rows: list[dict]) -> int:
    if not rows:
        return 0
    sql = (
        f"INSERT INTO {table} (run_id, {key}, {', '.join(cols)}) "
        f"VALUES (%s, %s, {', '.join(['%s'] * len(cols))})"
    )
    cur.executemany(sql, [(run_id, r["ts" if key == "valid_at" else "day"], *[r.get(c) for c in cols]) for r in rows])
    return len(rows)


def save_weather_forecast(cur, location_id: int, data: dict) -> int:
    """Store a new weather forecast snapshot (hourly + daily). Returns run_id."""
    run_id = _new_run(cur, location_id, "weather", issued_at=datetime.now(timezone.utc))
    hourly_cols = [*WEATHER_COLS.values(), *FORECAST_ONLY_COLS.values()]
    _insert_children(cur, "weather_forecasts", "valid_at", hourly_cols, run_id, data["hourly"])
    _insert_children(cur, "weather_daily_forecasts", "valid_date", list(DAILY_COLS.values()), run_id, data["daily"])
    return run_id


def save_air_forecast(cur, location_id: int, rows: list[dict]) -> int | None:
    """Store future AQ hours as a forecast snapshot. Returns run_id or None if no future rows."""
    now = datetime.now(timezone.utc)
    future = [r for r in rows if r["ts"] > now]
    if not future:
        return None
    run_id = _new_run(cur, location_id, "air_quality", issued_at=now)
    _insert_children(cur, "air_quality_forecasts", "valid_at", list(AQ_COLS.values()), run_id, future)
    return run_id


# ------------------------------------------------------------ orchestration

def ingest_location(location_id: int, history_days: int = 30, forecast_days: int = 7, session=None) -> dict:
    """Fetch and store weather + air quality for a saved location. Safe to repeat."""
    from etl.location_storage import get_location

    loc = get_location(location_id)
    if loc is None:
        raise ValueError(f"Unknown location_id {location_id}.")
    lat, lon = loc["latitude"], loc["longitude"]
    today = datetime.now(timezone.utc).date()
    counts = {"weather_observations": 0, "air_observations": 0, "weather_forecast_run": None, "air_forecast_run": None}

    with db.connect() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO ingestion_runs (pipeline, location_id, status) VALUES ('open-meteo', %s, 'running') RETURNING ingestion_id", (location_id,))
        ingestion_id = cur.fetchone()[0]

    errors: list[str] = []
    try:
        with db.connect() as conn, conn.cursor() as cur:
            hist = fetch_weather_history(lat, lon, today - _days(history_days), today - _days(1), session)
            counts["weather_observations"] += save_weather_observations(cur, location_id, hist)
            fc = fetch_weather_forecast(lat, lon, forecast_days, session)
            counts["weather_observations"] += save_weather_observations(cur, location_id, fc["current"], SRC_CURRENT)
            counts["weather_forecast_run"] = save_weather_forecast(cur, location_id, fc)
            try:
                aq = fetch_air_quality(lat, lon, min(history_days, 92), min(forecast_days, 7), session)
                now = datetime.now(timezone.utc)
                counts["air_observations"] = save_air_observations(cur, location_id, [r for r in aq if r["ts"] <= now])
                counts["air_forecast_run"] = save_air_forecast(cur, location_id, aq)
            except IngestionError as exc:  # air quality may be unavailable for a place
                errors.append(f"air quality: {exc}")
        status = "success"
    except Exception as exc:
        status, errors = "failed", [*errors, str(exc)]
        log.exception("Ingestion failed for location %s", location_id)

    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE ingestion_runs SET status=%s, finished_at=now(), records_written=%s, error_summary=%s WHERE ingestion_id=%s",
            (status, counts["weather_observations"] + counts["air_observations"], "; ".join(errors) or None, ingestion_id),
        )
    if status == "failed":
        raise IngestionError("; ".join(errors))
    return {**counts, "warnings": errors}


def _days(n: int):
    from datetime import timedelta
    return timedelta(days=n)
