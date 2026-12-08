"""Statistical anomaly / extreme-weather indicators stored in anomaly_events.

IMPORTANT: these are WeatherIQ statistical indicators computed from stored data. They are NOT
official weather warnings (heatwave/flood alerts come from national met services such as IMD, NWS, Met Office).
Thresholds are documented defaults; regional definitions differ, so tune per climate.

Methods (anomaly_events.method)
  heatwave_p95_3d   daily max > location's 95th percentile of daily maxima, for >= 3 consecutive days
  rain_rate         hourly precipitation >= 10 mm/h
  rain_24h          rolling 24h precipitation >= 50 mm
  temp_change_mad   24h temperature change with robust z-score (MAD) >= 3.5
  pm25_24h          24h mean PM2.5 >= 35.4 ug/m3 (US EPA 'unhealthy for sensitive groups' breakpoint)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from etl import db

COLS = ["location_id", "event_at", "variable", "anomaly_score", "method", "severity", "description"]


def _row(loc, ts, var, score, method, sev, desc):
    return dict(zip(COLS, (loc, ts, var, float(score), method, sev, desc)))


def detect_heatwaves(g: pd.DataFrame, tz: str, min_days: int = 3, pct: float = 0.95, min_history_days: int = 30) -> list[dict]:
    daily = g.set_index("observed_at")["temperature_c"].tz_convert(tz).resample("1D").max().dropna()
    if len(daily) < min_history_days:
        return []
    thr, sd = daily.quantile(pct), max(daily.std(), 1e-6)
    hot = daily > thr
    run_id = (hot != hot.shift()).cumsum()
    out = []
    for _, run in daily[hot].groupby(run_id[hot]):
        if len(run) >= min_days:
            for day, v in run.items():
                out.append(_row(int(g["location_id"].iloc[0]), day.tz_convert("UTC"), "temperature_c", (v - thr) / sd,
                                "heatwave_p95_3d", "moderate" if len(run) < 5 else "high",
                                f"Daily max {v:.1f}C > local p95 {thr:.1f}C; {len(run)}-day run (statistical indicator, not an official warning)"))
    return out


def detect_heavy_rain(g: pd.DataFrame) -> list[dict]:
    s = g.set_index("observed_at")["precipitation_mm"].fillna(0)
    roll = s.rolling(24, min_periods=24).sum()
    loc, out = int(g["location_id"].iloc[0]), []
    for ts, v in s[s >= 10].items():
        out.append(_row(loc, ts, "precipitation_mm", v / 10, "rain_rate", "high" if v >= 20 else "moderate",
                        f"{v:.1f} mm in one hour (indicator only; rainfall alone does not establish flood risk)"))
    for ts, v in roll[roll >= 50].items():
        out.append(_row(loc, ts, "precipitation_mm", v / 50, "rain_24h", "high" if v >= 100 else "moderate",
                        f"{v:.0f} mm in 24 h (indicator only)"))
    return out


def detect_temp_changes(g: pd.DataFrame, z_thr: float = 3.5) -> list[dict]:
    t = g.set_index("observed_at")["temperature_c"].asfreq("1h")
    d = t.diff(24).dropna()
    if len(d) < 24 * 14:
        return []
    med = d.median()
    mad = max(np.median(np.abs(d - med)) * 1.4826, 0.5)
    z = (d - med) / mad
    loc = int(g["location_id"].iloc[0])
    return [_row(loc, ts, "temperature_c", abs(v), "temp_change_mad", "moderate",
                 f"24h temperature change {d[ts]:+.1f}C (robust z={v:+.1f})") for ts, v in z[np.abs(z) >= z_thr].items()]


def detect_air_quality(g: pd.DataFrame, thr: float = 35.4) -> list[dict]:
    if "pm2_5" not in g or g["pm2_5"].notna().sum() < 24:
        return []
    m = g.set_index("observed_at")["pm2_5"].rolling(24, min_periods=18).mean()
    loc = int(g["location_id"].iloc[0])
    return [_row(loc, ts, "pm2_5", v / thr, "pm25_24h", "high" if v >= 55.5 else "moderate",
                 f"24h mean PM2.5 {v:.1f} ug/m3 >= {thr} (indicator, not an official AQ alert)") for ts, v in m[m >= thr].items()]


def detect_all(df: pd.DataFrame, timezones: dict[int, str]) -> pd.DataFrame:
    rows: list[dict] = []
    for loc, g in df.sort_values("observed_at").groupby("location_id"):
        rows += detect_heatwaves(g, timezones.get(int(loc), "UTC")) + detect_heavy_rain(g) \
              + detect_temp_changes(g) + detect_air_quality(g)
    return pd.DataFrame(rows, columns=COLS)


def save_anomalies(events: pd.DataFrame) -> int:
    if events.empty:
        return 0
    recs = [(int(r.location_id), r.event_at.to_pydatetime(), r.variable, r.anomaly_score, r.method, r.severity, r.description)
            for r in events.itertuples()]
    with db.connect() as conn, conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO anomaly_events (location_id, event_at, variable, anomaly_score, method, severity, description)
               VALUES (%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (location_id, event_at, variable, method)
               DO UPDATE SET anomaly_score = EXCLUDED.anomaly_score, severity = EXCLUDED.severity, description = EXCLUDED.description""",
            recs)
    return len(recs)


def run() -> int:
    from ml.data import load_hourly
    df = load_hourly()
    if df.empty:
        return 0
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT location_id, timezone FROM locations")
        tzs = dict(cur.fetchall())
    return save_anomalies(detect_all(df, tzs))


if __name__ == "__main__":
    print(f"Stored {run()} anomaly events.")
