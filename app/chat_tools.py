"""Allow-listed, read-only tools for the chatbot. The LLM can only call these; every value it
reports must come from their return values. All SQL is parameterised; inputs are validated."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from etl import db

_NAME = re.compile(r"^[\w .,'\-]{2,100}$", re.UNICODE)


def _resolve(cur, city: str) -> dict:
    if not isinstance(city, str) or not _NAME.match(city.strip()):
        raise ValueError("Invalid city name.")
    cur.execute(
        """SELECT location_id, name, admin_area, country, timezone FROM locations
           WHERE lower(name) = lower(%s) ORDER BY location_id LIMIT 5""", (city.strip(),))
    rows = cur.fetchall()
    if not rows:
        raise LookupError(f"'{city}' is not in the database. Add it via Location Search first.")
    r = rows[0]
    out = dict(zip(("location_id", "name", "admin_area", "country", "timezone"), r))
    if len(rows) > 1:
        out["note"] = f"{len(rows)} saved places match; using {r[1]}, {r[2]}, {r[3]}."
    return out


def _q(sql, params=()):
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return [dict(zip([d.name for d in cur.description], r)) for r in cur.fetchall()]


def _loc(city):
    with db.connect() as conn, conn.cursor() as cur:
        return _resolve(cur, city)


def _iso(v):
    return v.isoformat() if isinstance(v, datetime) else v


def get_current_weather(city: str) -> dict:
    loc = _loc(city)
    rows = _q("""SELECT observed_at, source, temperature_c, humidity_pct, precipitation_mm, pressure_hpa, wind_speed_kmh
                 FROM weather_observations WHERE location_id=%s AND observed_at <= now()
                 ORDER BY observed_at DESC LIMIT 1""", (loc["location_id"],))
    if not rows:
        return {"location": loc, "error": "No observations stored for this location."}
    return {"location": loc, "observation": {k: _iso(v) for k, v in rows[0].items()}}


def get_temperature_forecast(city: str, hours_ahead: int = 24) -> dict:
    loc = _loc(city)
    if not isinstance(hours_ahead, int) or not 1 <= hours_ahead <= 24:
        raise ValueError("hours_ahead must be 1-24.")
    pred = _q("""SELECT valid_at, prediction, lower_bound, upper_bound, model_name, model_version, issued_at
                 FROM model_predictions WHERE location_id=%s AND target='temperature_c' AND valid_at > now()
                   AND issued_at = (SELECT max(issued_at) FROM model_predictions WHERE location_id=%s AND target='temperature_c')
                 ORDER BY valid_at LIMIT %s""", (loc["location_id"], loc["location_id"], hours_ahead))
    if pred:
        return {"location": loc, "source": "WeatherIQ model (80% interval)", "forecast": [{k: _iso(v) for k, v in r.items()} for r in pred]}
    prov = _q("""SELECT f.valid_at, f.temperature_c FROM weather_forecasts f
                 JOIN forecast_runs r USING (run_id)
                 WHERE r.location_id=%s AND r.forecast_type='weather' AND f.valid_at > now()
                   AND r.run_id = (SELECT max(run_id) FROM forecast_runs WHERE location_id=%s AND forecast_type='weather')
                 ORDER BY f.valid_at LIMIT %s""", (loc["location_id"], loc["location_id"], hours_ahead))
    return {"location": loc, "source": "Open-Meteo provider forecast", "forecast": [{k: _iso(v) for k, v in r.items()} for r in prov]}


def will_it_rain(city: str) -> dict:
    loc = _loc(city)
    rows = _q("""SELECT f.valid_at, f.precipitation_mm, f.precipitation_probability_pct FROM weather_forecasts f
                 JOIN forecast_runs r USING (run_id)
                 WHERE r.location_id=%s AND r.forecast_type='weather' AND f.valid_at > now() AND f.valid_at <= now() + interval '24 hours'
                   AND r.run_id = (SELECT max(run_id) FROM forecast_runs WHERE location_id=%s AND forecast_type='weather')
                 ORDER BY f.valid_at""", (loc["location_id"], loc["location_id"]))
    if not rows:
        return {"location": loc, "error": "No stored provider forecast for the next 24h."}
    probs = [r["precipitation_probability_pct"] for r in rows if r["precipitation_probability_pct"] is not None]
    return {"location": loc, "source": "Open-Meteo provider forecast", "hours": len(rows),
            "total_precipitation_mm": round(sum(r["precipitation_mm"] or 0 for r in rows), 2),
            "max_precipitation_probability_pct": max(probs) if probs else None}


def hottest_city() -> dict:
    rows = _q("""SELECT DISTINCT ON (l.location_id) l.name, l.country, o.temperature_c, o.observed_at
                 FROM locations l JOIN weather_observations o USING (location_id)
                 WHERE o.temperature_c IS NOT NULL AND o.observed_at <= now()
                 ORDER BY l.location_id, o.observed_at DESC""")
    if not rows:
        return {"error": "No observations stored."}
    top = max(rows, key=lambda r: r["temperature_c"])
    return {"hottest": {k: _iso(v) for k, v in top.items()}, "cities_compared": len(rows),
            "note": "Compares latest stored observation per saved city."}


def get_air_quality(city: str) -> dict:
    loc = _loc(city)
    rows = _q("""SELECT observed_at, pm2_5, pm10, nitrogen_dioxide, ozone, us_aqi, european_aqi FROM air_quality_observations
                 WHERE location_id=%s AND observed_at <= now() ORDER BY observed_at DESC LIMIT 1""", (loc["location_id"],))
    if not rows:
        return {"location": loc, "error": "No air-quality data stored."}
    r = {k: _iso(v) for k, v in rows[0].items()}
    aqi = r.get("us_aqi")
    r["us_aqi_category"] = None if aqi is None else next(
        label for cap, label in [(50, "Good"), (100, "Moderate"), (150, "Unhealthy for sensitive groups"),
                                 (200, "Unhealthy"), (300, "Very unhealthy"), (10**9, "Hazardous")] if aqi <= cap)
    return {"location": loc, "air_quality": r}


def recent_anomalies(limit: int = 10) -> dict:
    if not isinstance(limit, int) or not 1 <= limit <= 50:
        raise ValueError("limit must be 1-50.")
    rows = _q("""SELECT l.name, a.event_at, a.variable, a.method, a.severity, a.description FROM anomaly_events a
                 JOIN locations l USING (location_id) ORDER BY a.event_at DESC LIMIT %s""", (limit,))
    return {"events": [{k: _iso(v) for k, v in r.items()} for r in rows],
            "disclaimer": "Statistical indicators from WeatherIQ, not official weather warnings."}


def compare_cities(city_a: str, city_b: str) -> dict:
    return {"a": get_current_weather(city_a), "b": get_current_weather(city_b), "air_a": get_air_quality(city_a), "air_b": get_air_quality(city_b)}


def get_7day_forecast(city: str) -> dict:
    loc = _loc(city)
    mod = _q(
        """SELECT valid_at::date AS valid_date, prediction, lower_bound, upper_bound, model_version, issued_at
           FROM model_predictions
           WHERE location_id=%s AND model_name='xgboost_daily_7d' AND target='temperature_max_c'
             AND issued_at = (SELECT max(issued_at) FROM model_predictions WHERE location_id=%s AND model_name='xgboost_daily_7d')
           ORDER BY valid_at LIMIT 7""",
        (loc["location_id"], loc["location_id"]),
    )
    prov = _q(
        """SELECT d.valid_date, d.temperature_max_c, d.temperature_min_c, d.precipitation_sum_mm, d.precipitation_probability_max_pct
           FROM weather_daily_forecasts d
           JOIN forecast_runs r USING (run_id)
           WHERE r.location_id=%s AND r.forecast_type='weather'
             AND r.run_id = (SELECT max(run_id) FROM forecast_runs WHERE location_id=%s AND forecast_type='weather')
           ORDER BY d.valid_date LIMIT 7""",
        (loc["location_id"], loc["location_id"]),
    )
    if not mod and not prov:
        return {"location": loc, "error": "No 7-day forecast stored for this location."}
    return {
        "location": loc,
        "weatheriq_7d_max_temp": [{k: str(v) if not isinstance(v, (int, float, type(None))) else v for k, v in r.items()} for r in mod],
        "open_meteo_daily": [{k: str(v) if not isinstance(v, (int, float, type(None))) else v for k, v in r.items()} for r in prov],
    }


TOOLS = {f.__name__: f for f in (get_current_weather, get_temperature_forecast, get_7day_forecast, will_it_rain,
                                 hottest_city, get_air_quality, recent_anomalies, compare_cities)}

_S = lambda desc: {"type": "string", "description": desc}
TOOL_SCHEMAS = [
    {"type": "function", "function": {"name": n, "description": d, "parameters": {"type": "object", "properties": p, "required": list(p) if req else []}}}
    for n, d, p, req in [
        ("get_current_weather", "Latest stored weather observation for a city.", {"city": _S("City name")}, True),
        ("get_temperature_forecast", "Next-24h temperature forecast for a city.", {"city": _S("City name")}, True),
        ("get_7day_forecast", "Next-7-day daily max/min temperature and rain forecast for a city.", {"city": _S("City name")}, True),
        ("will_it_rain", "Rain outlook for the next 24 hours for a city.", {"city": _S("City name")}, True),
        ("hottest_city", "City with the highest latest temperature among saved cities.", {}, False),
        ("get_air_quality", "Latest air quality for a city.", {"city": _S("City name")}, True),
        ("recent_anomalies", "Most recent statistical weather/air anomalies.", {}, False),
        ("compare_cities", "Compare current weather and air quality of two cities.", {"city_a": _S("First city"), "city_b": _S("Second city")}, True),
    ]
]


def call_tool(name: str, args: dict) -> dict:
    """Safely execute an allow-listed tool; errors are returned as data, never raised to the LLM loop."""
    fn = TOOLS.get(name)
    if fn is None:
        return {"error": f"Unknown tool '{name}'."}
    try:
        return fn(**(args or {}))
    except (ValueError, LookupError, TypeError) as exc:
        return {"error": str(exc)}
