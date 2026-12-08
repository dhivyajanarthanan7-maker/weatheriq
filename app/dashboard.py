"""WeatherIQ Streamlit dashboard. Run: streamlit run app/dashboard.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from etl import db
from app import monitoring

st.set_page_config(page_title="WeatherIQ", page_icon="🌦️", layout="wide")


@st.cache_data(ttl=120, show_spinner=False)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])


def locations() -> pd.DataFrame:
    return query("SELECT location_id, name, admin_area, country, timezone, latitude, longitude FROM locations ORDER BY name")


def pick_location(key: str = "loc") -> pd.Series | None:
    locs = locations()
    if locs.empty:
        st.info("No locations yet. Add one on the **Location Search** page.")
        return None
    labels = {r.location_id: f"{r.name}, {r.admin_area or ''} {r.country}".replace(" ,", ",") for r in locs.itertuples()}
    lid = st.sidebar.selectbox("Location", list(labels), format_func=labels.get, key=key)
    return locs[locs.location_id == lid].iloc[0]


def local(df: pd.DataFrame, col: str, tz: str) -> pd.DataFrame:
    df = df.copy()
    df[col] = pd.to_datetime(df[col], utc=True).dt.tz_convert(tz)
    return df


def page_overview():
    st.title("🌦️ WeatherIQ: Climate Intelligence & Risk Analytics")
    c = st.columns(4)
    c[0].metric("Locations", int(query("SELECT count(*) n FROM locations").n[0]))
    c[1].metric("Weather observations", f"{int(query('SELECT count(*) n FROM weather_observations').n[0]):,}")
    c[2].metric("Air-quality observations", f"{int(query('SELECT count(*) n FROM air_quality_observations').n[0]):,}")
    c[3].metric("Anomaly events", int(query("SELECT count(*) n FROM anomaly_events").n[0]))
    locs = locations()
    if not locs.empty:
        st.plotly_chart(px.scatter_geo(locs, lat="latitude", lon="longitude", hover_name="name", projection="natural earth"), width="stretch")
    runs = query("SELECT pipeline, status, started_at, records_written, error_summary FROM ingestion_runs ORDER BY started_at DESC LIMIT 5")
    st.subheader("Latest ingestion runs")
    st.dataframe(runs, width="stretch") if not runs.empty else st.caption("No ingestion runs yet.")


def page_search():
    from etl.location_storage import save_location
    from etl.locations_search import search_locations
    st.header("Global Location Search")
    c1, c2 = st.columns([3, 1])
    q = c1.text_input("City or place", placeholder="e.g. Chennai")
    cc = c2.text_input("Country code (optional)", max_chars=2, placeholder="IN")
    if q:
        try:
            st.session_state["matches"] = search_locations(q, count=10, country_code=cc or None)
        except (ValueError, RuntimeError) as exc:
            st.error(str(exc))
    matches = st.session_state.get("matches", [])
    if matches:
        df = pd.DataFrame(matches)[["name", "admin_area", "country", "country_code", "latitude", "longitude", "timezone"]]
        st.dataframe(df, width="stretch")
        idx = st.selectbox("Choose the correct place", range(len(matches)), format_func=lambda i: f"{matches[i]['name']}, {matches[i].get('admin_area') or ''}, {matches[i].get('country') or ''}")
        col_save, col_hint = st.columns(2)
        if col_save.button("💾 Save location"):
            try:
                lid = save_location(matches[idx])
                st.success(f"Saved with location_id = {lid}")
                st.cache_data.clear()
                st.info(
                    "New city saved! Trigger ingestion to fetch its weather data:\n\n"
                    "`docker compose run --rm worker python -m etl.run_ingestion --all --history-days 90`\n\n"
                    "Or fire the **daily-ingestion** deployment from the "
                    "[Prefect UI](http://localhost:4200/deployments)."
                )
            except (ValueError, RuntimeError) as exc:
                st.error(str(exc))
        col_hint.caption(
            "After saving, run ingestion or trigger the **daily-ingestion** Prefect flow "
            "to fetch weather + AQ data for this city."
        )


def page_current():
    st.header("Current Weather")
    loc = pick_location()
    if loc is None:
        return
    df = query("""SELECT * FROM weather_observations WHERE location_id=%s AND observed_at <= now() ORDER BY observed_at DESC LIMIT 1""", (int(loc.location_id),))
    if df.empty:
        return st.warning("No observations yet. Run ingestion.")
    r = df.iloc[0]
    st.caption(f"Latest stored observation: {pd.Timestamp(r.observed_at).tz_convert(loc.timezone):%Y-%m-%d %H:%M %Z} · source: {r.source}")
    c = st.columns(5)
    for col, (label, key, unit) in zip(c, [("Temperature", "temperature_c", "°C"), ("Humidity", "humidity_pct", "%"), ("Wind", "wind_speed_kmh", "km/h"),
                                           ("Pressure", "pressure_hpa", "hPa"), ("Rain (1h)", "precipitation_mm", "mm")]):
        col.metric(label, "n/a" if pd.isna(r[key]) else f"{r[key]:.1f} {unit}")



def page_forecast24():
    st.header("24-Hour Forecast")

    loc = pick_location()
    if loc is None:
        return

    lid = int(loc.location_id)

    # Open-Meteo provider forecast
    prov = query(
        """
        SELECT
            f.valid_at,
            f.temperature_c,
            f.precipitation_mm,
            f.precipitation_probability_pct
        FROM weather_forecasts f
        WHERE f.run_id = (
            SELECT max(run_id)
            FROM forecast_runs
            WHERE location_id = %s
              AND forecast_type = 'weather'
        )
          AND f.valid_at > now()
        ORDER BY f.valid_at
        LIMIT 24
        """,
        (lid,),
    )

    # Latest WeatherIQ model predictions
    mod = query(
        """
        SELECT
            valid_at,
            prediction,
            lower_bound,
            upper_bound,
            model_version
        FROM model_predictions
        WHERE location_id = %s
          AND target = 'temperature_c'
          AND issued_at = (
              SELECT max(issued_at)
              FROM model_predictions
              WHERE location_id = %s
                AND target = 'temperature_c'
          )
        ORDER BY valid_at
        """,
        (lid, lid),
    )

    fig = go.Figure()

    if not prov.empty:
        p = local(prov, "valid_at", loc.timezone)

        fig.add_trace(
            go.Scatter(
                x=p["valid_at"],
                y=p["temperature_c"],
                name="Open-Meteo Forecast",
                mode="lines",
                line=dict(width=2, dash="dash"),
            )
        )

    if not mod.empty:
        m = local(mod, "valid_at", loc.timezone)

        # Upper interval boundary
        fig.add_trace(
            go.Scatter(
                x=m["valid_at"],
                y=m["upper_bound"],
                mode="lines",
                line=dict(width=0),
                showlegend=False,
                hoverinfo="skip",
            )
        )

        # Lower interval boundary and shaded region
        fig.add_trace(
            go.Scatter(
                x=m["valid_at"],
                y=m["lower_bound"],
                mode="lines",
                line=dict(width=0),
                fill="tonexty",
                fillcolor="rgba(99, 110, 250, 0.18)",
                name="WeatherIQ 80% Prediction Interval",
            )
        )

        # WeatherIQ model prediction
        fig.add_trace(
            go.Scatter(
                x=m["valid_at"],
                y=m["prediction"],
                name=f"WeatherIQ Model ({m['model_version'].iloc[0]})",
                mode="lines+markers",
                line=dict(width=3),
            )
        )

    if not fig.data:
        return st.warning(
            "No forecasts available. Run ingestion and model training."
        )

    fig.update_layout(
        title=f"Temperature Forecast — {loc.name}",
        yaxis_title="Temperature (°C)",
        xaxis_title=f"Local Time ({loc.timezone})",
        hovermode="x unified",
        legend=dict(orientation="h", y=-0.25),
    )

    st.plotly_chart(fig, width="stretch")

    st.subheader("WeatherIQ Prediction Details")

    if not mod.empty:
        display = m[
            ["valid_at", "prediction", "lower_bound", "upper_bound"]
        ].copy()

        display.columns = [
            "Forecast Time",
            "Predicted Temperature (°C)",
            "Lower Bound (°C)",
            "Upper Bound (°C)",
        ]

        for col in display.columns[1:]:
            display[col] = display[col].round(2)

        st.dataframe(display, width="stretch")

    else:
        st.info(
            "WeatherIQ predictions are not available for this location yet. "
            "Run model training after ingesting its historical weather data."
        )

    st.caption(
        "Open-Meteo forecasts and WeatherIQ model predictions are shown "
        "separately. The shaded area represents the calibrated prediction interval."
    )


def page_forecast7():
    st.header("7-Day Forecast")
    loc = pick_location()
    if loc is None:
        return
    lid = int(loc.location_id)
    d = query("""SELECT valid_date, temperature_max_c, temperature_min_c, precipitation_sum_mm, precipitation_probability_max_pct FROM weather_daily_forecasts
                 WHERE run_id=(SELECT max(run_id) FROM forecast_runs WHERE location_id=%s AND forecast_type='weather') ORDER BY valid_date""", (lid,))
    mod7 = query(
        """
        SELECT valid_at::date AS valid_date, prediction, lower_bound, upper_bound, model_version
        FROM model_predictions
        WHERE location_id = %s
          AND model_name = 'xgboost_daily_7d'
          AND target = 'temperature_max_c'
          AND issued_at = (
              SELECT max(issued_at)
              FROM model_predictions
              WHERE location_id = %s AND model_name = 'xgboost_daily_7d' AND target = 'temperature_max_c'
          )
        ORDER BY valid_at
        """,
        (lid, lid),
    )
    if d.empty and mod7.empty:
        return st.warning("No daily forecast yet.")
    fig = go.Figure()
    if not d.empty:
        fig.add_trace(go.Scatter(x=d.valid_date, y=d.temperature_max_c, name="Open-Meteo Max °C", line=dict(dash="dash")))
        fig.add_trace(go.Scatter(x=d.valid_date, y=d.temperature_min_c, name="Open-Meteo Min °C", line=dict(dash="dot")))
        fig.add_trace(go.Bar(x=d.valid_date, y=d.precipitation_sum_mm, name="Rain mm", yaxis="y2", opacity=0.35))
    if not mod7.empty:
        fig.add_trace(go.Scatter(x=mod7.valid_date, y=mod7.upper_bound, mode="lines", line=dict(width=0), showlegend=False, hoverinfo="skip"))
        fig.add_trace(go.Scatter(x=mod7.valid_date, y=mod7.lower_bound, mode="lines", line=dict(width=0),
                                 fill="tonexty", fillcolor="rgba(99, 110, 250, 0.18)", name="WeatherIQ 80% Interval"))
        fig.add_trace(go.Scatter(x=mod7.valid_date, y=mod7.prediction,
                                 name=f"WeatherIQ 7d Max °C ({mod7['model_version'].iloc[0]})",
                                 mode="lines+markers", line=dict(width=3)))
    fig.update_layout(title=f"7-Day Temperature & Rain Forecast — {loc.name}", yaxis_title="Temperature (°C)",
                      yaxis2=dict(overlaying="y", side="right", title="Rain (mm)"), hovermode="x unified",
                      legend=dict(orientation="h", y=-0.25))
    st.plotly_chart(fig, width="stretch")
    if not mod7.empty:
        st.subheader("WeatherIQ 7-Day Daily Max Predictions")
        disp = mod7[["valid_date", "prediction", "lower_bound", "upper_bound"]].copy()
        disp.columns = ["Date", "Predicted Max (°C)", "Lower Bound (°C)", "Upper Bound (°C)"]
        for col in disp.columns[1:]:
            disp[col] = disp[col].round(2)
        st.dataframe(disp, width="stretch")
    st.caption("Compares Open-Meteo's daily forecast with WeatherIQ's 7-day daily-max XGBoost model (when >=45 days of history are trained).")


def page_air():
    st.header("Air Quality")
    loc = pick_location()
    if loc is None:
        return
    d = query("""SELECT observed_at, pm2_5, pm10, nitrogen_dioxide, ozone, sulphur_dioxide, carbon_monoxide, us_aqi, european_aqi
                 FROM air_quality_observations WHERE location_id=%s AND observed_at > now() - interval '30 days' ORDER BY observed_at""", (int(loc.location_id),))
    if d.empty:
        return st.warning("No air-quality data yet.")
    d = local(d, "observed_at", loc.timezone)
    last = d.iloc[-1]
    c = st.columns(4)
    c[0].metric("PM2.5", f"{last.pm2_5:.1f} µg/m³" if pd.notna(last.pm2_5) else "n/a")
    c[1].metric("PM10", f"{last.pm10:.1f} µg/m³" if pd.notna(last.pm10) else "n/a")
    c[2].metric("US AQI", f"{last.us_aqi:.0f}" if pd.notna(last.us_aqi) else "n/a")
    c[3].metric("European AQI", f"{last.european_aqi:.0f}" if pd.notna(last.european_aqi) else "n/a")
    pol = st.multiselect("Pollutants", ["pm2_5", "pm10", "nitrogen_dioxide", "ozone", "sulphur_dioxide", "carbon_monoxide"], default=["pm2_5", "pm10"])
    if pol:
        st.plotly_chart(px.line(d, x="observed_at", y=pol), width="stretch")
    st.caption("Air-quality values are CAMS model estimates via Open-Meteo, not ground-sensor readings.")


def page_eda():
    st.header("Weather Trends & EDA")
    loc = pick_location()
    if loc is None:
        return
    d = query("""SELECT observed_at, temperature_c, humidity_pct, precipitation_mm, wind_speed_kmh FROM weather_observations
                 WHERE location_id=%s AND source='open-meteo-archive' ORDER BY observed_at""", (int(loc.location_id),))
    if len(d) < 48:
        return st.warning("Need more history (run ingestion with --history-days 90 or more).")
    d = local(d, "observed_at", loc.timezone).set_index("observed_at")
    daily = d.resample("1D").agg({"temperature_c": ["min", "mean", "max"], "precipitation_mm": "sum", "humidity_pct": "mean", "wind_speed_kmh": "mean"})
    daily.columns = ["tmin", "tmean", "tmax", "rain_mm", "humidity", "wind"]
    t1, t2, t3, t4 = st.tabs(["Temperature", "Rain & humidity", "Wind", "Seasonality"])
    t1.plotly_chart(px.line(daily, y=["tmin", "tmean", "tmax"]), width="stretch")
    t2.plotly_chart(px.bar(daily, y="rain_mm"), width="stretch")
    t2.plotly_chart(px.line(daily, y="humidity"), width="stretch")
    t3.plotly_chart(px.line(daily, y="wind"), width="stretch")
    hourly = d.assign(hour=d.index.hour).groupby("hour")["temperature_c"].mean().reset_index()
    t4.plotly_chart(px.line(hourly, x="hour", y="temperature_c", title="Average diurnal cycle"), width="stretch")
    monthly = d.assign(month=d.index.month).groupby("month")["temperature_c"].mean().reset_index()
    if monthly.month.nunique() > 1:
        t4.plotly_chart(px.bar(monthly, x="month", y="temperature_c", title="Monthly mean temperature"), width="stretch")
    else:
        t4.caption("Monthly/seasonal patterns need history covering several months (use the archive for 1+ years).")
    st.dataframe(daily.describe().T, width="stretch")


def page_anomalies():
    st.header("Extreme Weather & Anomaly Alerts")
    st.warning("These are **statistical indicators computed by WeatherIQ**, not official weather warnings. "
               "Follow your national meteorological service for official alerts.")
    d = query("""SELECT l.name, a.event_at, a.variable, a.method, a.severity, a.anomaly_score, a.description
                 FROM anomaly_events a JOIN locations l USING (location_id) ORDER BY a.event_at DESC LIMIT 500""")
    if d.empty:
        return st.info("No anomaly events stored. Run `python -m ml.anomalies`.")
    methods = st.multiselect("Method", sorted(d.method.unique()), default=sorted(d.method.unique()))
    st.dataframe(d[d.method.isin(methods)], width="stretch")


def page_uncertainty():
    st.header("Prediction Uncertainty")
    loc = pick_location()
    if loc is None:
        return
    lid = int(loc.location_id)
    m = query("""SELECT valid_at, prediction, lower_bound, upper_bound FROM model_predictions WHERE location_id=%s AND target='temperature_c'
                 AND issued_at=(SELECT max(issued_at) FROM model_predictions WHERE location_id=%s AND target='temperature_c') ORDER BY valid_at""", (lid, lid))
    if m.empty:
        return st.warning("No model predictions yet. Run `python -m ml.train`.")
    m = local(m, "valid_at", loc.timezone)
    fig = go.Figure([go.Scatter(x=m.valid_at, y=m.upper_bound, line=dict(width=0), showlegend=False),
                     go.Scatter(x=m.valid_at, y=m.lower_bound, fill="tonexty", line=dict(width=0), name="80% interval"),
                     go.Scatter(x=m.valid_at, y=m.prediction, name="Prediction")])
    fig.update_layout(yaxis_title="°C", hovermode="x unified")
    st.plotly_chart(fig, width="stretch")
    st.caption("Intervals come from q10/q90 quantile models. Check empirical coverage on the Model Performance page.")


def page_chat():
    from app.chatbot import ask
    st.header("AI Chatbot (Ollama)")
    st.caption("Answers come from database tools only. Requires a local Ollama server.")
    hist = st.session_state.setdefault("chat", [])
    for h in hist:
        st.chat_message(h["role"]).write(h["content"])
    if q := st.chat_input("e.g. Will it rain in Chennai in the next 24 hours?"):
        st.chat_message("user").write(q)
        try:
            ans, trace = ask(q, history=hist[-6:])
        except RuntimeError as exc:
            ans, trace = f"⚠️ {exc}", []
        st.chat_message("assistant").write(ans)
        if trace:
            with st.expander("Data tools used"):
                st.json(trace)
        hist += [{"role": "user", "content": q}, {"role": "assistant", "content": ans}]


def page_performance():
    import json as _json
    st.header("Model Performance & SHAP Explainability")
    runs = query("SELECT model_name, model_version, target, trained_at, feature_version, metrics, artifact_path FROM model_runs ORDER BY trained_at DESC")
    if runs.empty:
        return st.info("No trained models yet. Run `python -m ml.train`.")
    for r in runs.itertuples():
        m = r.metrics
        st.subheader(f"{r.model_name} {r.model_version} · {r.target}")
        c = st.columns(4)
        c[0].metric("Model MAE", f"{m['model']['mae']:.2f}")
        c[1].metric("Persistence MAE", f"{m['persistence_baseline']['mae']:.2f}")
        c[2].metric("Model RMSE", f"{m['model']['rmse']:.2f}")
        c[3].metric("80% interval coverage", f"{m['interval_coverage_80']:.0%}")
        if r.artifact_path:
            meta_file = Path(r.artifact_path) / "meta.json"
            if meta_file.is_file():
                meta = _json.loads(meta_file.read_text())
                drivers = meta.get("drivers") or []
                if drivers:
                    with st.expander(f"Top SHAP Drivers — {r.model_name} {r.model_version}"):
                        ddf = pd.DataFrame(drivers)
                        st.plotly_chart(
                            px.bar(ddf.sort_values("mean_abs_shap"), x="mean_abs_shap", y="feature",
                                   orientation="h", title="Global Feature Importance (mean |SHAP|)"),
                            width="stretch",
                        )
    st.caption("Evaluated on a chronological hold-out with a purge gap; see ml/forecast.py for leakage controls.")




def page_city_comparison():
    """Compare live metrics across all saved locations."""
    st.header("🌍 Multi-City Comparison")
    locs = locations()
    if locs.empty:
        return st.info("No locations yet. Add cities on the **Global Location Search** page.")

    # Latest temperature + humidity per location via LATERAL join
    temp = query("""
        SELECT l.name, l.latitude, l.longitude, l.country,
               w.temperature_c, w.humidity_pct
        FROM locations l
        JOIN LATERAL (
            SELECT temperature_c, humidity_pct
            FROM weather_observations
            WHERE location_id = l.location_id AND observed_at <= now()
            ORDER BY observed_at DESC LIMIT 1
        ) w ON TRUE
        ORDER BY l.name
    """)

    # Latest AQI per location
    aqi = query("""
        SELECT l.name, a.us_aqi, a.european_aqi
        FROM locations l
        JOIN LATERAL (
            SELECT us_aqi, european_aqi
            FROM air_quality_observations
            WHERE location_id = l.location_id
            ORDER BY observed_at DESC LIMIT 1
        ) a ON TRUE
        ORDER BY l.name
    """)

    if temp.empty:
        return st.warning("No weather data yet. Run ingestion for the saved locations.")

    t1, t2, t3 = st.tabs(["🌡️ Temperature", "💨 Air Quality", "🗺️ World Map"])

    with t1:
        st.plotly_chart(
            px.bar(
                temp.sort_values("temperature_c", ascending=False),
                x="name", y="temperature_c",
                color="temperature_c", color_continuous_scale="RdYlBu_r",
                labels={"name": "City", "temperature_c": "Temperature (°C)"},
                title="Current Temperature by City",
            ),
            width="stretch",
        )
        st.dataframe(
            temp[["name", "country", "temperature_c", "humidity_pct"]].rename(columns={
                "name": "City", "country": "Country",
                "temperature_c": "Temp (°C)", "humidity_pct": "Humidity (%)",
            }),
            width="stretch",
        )

    with t2:
        aqi_valid = aqi.dropna(subset=["us_aqi"]) if not aqi.empty else aqi
        if not aqi_valid.empty:
            st.plotly_chart(
                px.bar(
                    aqi_valid.sort_values("us_aqi", ascending=False),
                    x="name", y="us_aqi",
                    color="us_aqi", color_continuous_scale="YlOrRd",
                    labels={"name": "City", "us_aqi": "US AQI"},
                    title="Current US AQI by City",
                ),
                width="stretch",
            )
            st.dataframe(
                aqi.rename(columns={"name": "City", "us_aqi": "US AQI", "european_aqi": "EU AQI"}),
                width="stretch",
            )
        else:
            st.info("No AQI data yet. Run ingestion first.")

    with t3:
        map_df = temp.merge(aqi, on="name", how="left") if not aqi.empty else temp.assign(us_aqi=None)
        # Ensure scatter_geo marker size is strictly positive even for sub-zero winter temps
        map_df["marker_size"] = (map_df["temperature_c"].fillna(10.0) + 40.0).clip(lower=8.0)
        st.plotly_chart(
            px.scatter_geo(
                map_df,
                lat="latitude", lon="longitude",
                hover_name="name",
                hover_data={"temperature_c": ":.1f", "us_aqi": ":.0f", "marker_size": False},
                color="us_aqi",
                size="marker_size",
                size_max=28,
                color_continuous_scale="YlOrRd",
                projection="natural earth",
                title="World Map — AQI severity (colour) · Relative warmth (size)",
            ),
            width="stretch",
        )

    # 30-day anomaly counts per city
    anoms = query("""
        SELECT l.name, count(a.anomaly_id) AS anomaly_count
        FROM locations l
        LEFT JOIN anomaly_events a
               ON a.location_id = l.location_id
              AND a.event_at > now() - interval '30 days'
        GROUP BY l.name
        ORDER BY anomaly_count DESC
    """)
    if not anoms.empty:
        st.subheader("Anomaly events (last 30 days)")
        st.plotly_chart(
            px.bar(
                anoms, x="name", y="anomaly_count",
                color="anomaly_count", color_continuous_scale="Reds",
                labels={"name": "City", "anomaly_count": "Events"},
                title="Recent Anomaly Counts by City",
            ),
            width="stretch",
        )

    # Latest model predictions comparison
    preds = query("""
        SELECT l.name,
               mp.prediction,
               mp.lower_bound,
               mp.upper_bound,
               mp.valid_at
        FROM locations l
        JOIN LATERAL (
            SELECT prediction, lower_bound, upper_bound, valid_at
            FROM model_predictions
            WHERE location_id = l.location_id
              AND target = 'temperature_c'
              AND issued_at = (
                  SELECT max(issued_at)
                  FROM model_predictions
                  WHERE location_id = l.location_id AND target = 'temperature_c'
              )
            ORDER BY valid_at
            LIMIT 1
        ) mp ON TRUE
        ORDER BY l.name
    """)
    if not preds.empty:
        st.subheader("Latest model forecast — next hour")
        rows = list(preds.itertuples())
        for i in range(0, len(rows), 5):
            chunk = rows[i:i + 5]
            c = st.columns(len(chunk))
            for col, r in zip(c, chunk):
                col.metric(
                    r.name,
                    f"{r.prediction:.1f} °C",
                    f"[{r.lower_bound:.1f}, {r.upper_bound:.1f}]",
                )


def page_pipeline_status():
    """Model registry metadata and recent ingestion/retraining run history."""
    st.header("🔄 Pipeline & Model Observability")

    # --- Active Model Registry ---
    st.subheader("Registered Models")
    runs = query(
        "SELECT model_name, model_version, target, trained_at, "
        "feature_version, metrics, artifact_path "
        "FROM model_runs ORDER BY trained_at DESC LIMIT 10"
    )
    if runs.empty:
        st.warning("No models registered yet. Trigger the **weekly-retraining** flow from the "
                   "[Prefect UI](http://localhost:4200) or run `python -m ml.train`.")
    else:
        for r in runs.itertuples():
            m = r.metrics
            trained = pd.Timestamp(r.trained_at)
            with st.expander(
                f"**{r.model_version}** · target: `{r.target}` · "
                f"trained {trained:%Y-%m-%d %H:%M} UTC"
            ):
                c = st.columns(4)
                c[0].metric("Model MAE", f"{m['model']['mae']:.3f}")
                c[1].metric("Persistence MAE", f"{m['persistence_baseline']['mae']:.3f}")
                c[2].metric("Model RMSE", f"{m['model']['rmse']:.3f}")
                c[3].metric("80% Coverage", f"{m['interval_coverage_80']:.0%}")
                st.caption(
                    f"Feature version: `{r.feature_version}` · "
                    f"artifact: `{r.artifact_path}`"
                )

    st.divider()

    # --- Ingestion Run History ---
    st.subheader("Recent Ingestion Runs")
    ir = query(
        "SELECT ir.pipeline, COALESCE(l.name, 'all') AS location, "
        "ir.status, ir.started_at, ir.finished_at, "
        "ir.records_written, ir.error_summary "
        "FROM ingestion_runs ir "
        "LEFT JOIN locations l ON l.location_id = ir.location_id "
        "ORDER BY ir.started_at DESC LIMIT 50"
    )
    if ir.empty:
        st.info("No ingestion runs recorded yet.")
    else:
        icons = {"success": "🟢", "failed": "🔴", "running": "🟡"}
        ir["status"] = ir["status"].map(lambda s: f"{icons.get(s, '⚪')} {s}")
        st.dataframe(ir, width="stretch")

    st.divider()

    # --- Live health snapshot (query DB directly — avoids cross-container HTTP) ---
    st.subheader("Live Health Snapshot")
    try:
        snap = monitoring.collect()
        status, problems = monitoring.status_from(snap)
        badge = "✅ ok" if status == "ok" else f"⚠️ {status}"
        st.metric("Pipeline Status", badge)
        if problems:
            for p in problems:
                st.warning(p)
        c = st.columns(3)
        c[0].metric("Locations", snap["locations"])
        c[1].metric("Anomaly events", snap["anomalies"])
        age = snap.get("last_success_ingestion_age_s")
        c[2].metric("Last ingestion",
                    f"{float(age) / 3600:.1f}h ago" if age else "never")
        if snap.get("model"):
            m = snap["model"]
            st.info(
                f"🤖 Model `{m['version']}` · MAE {m['mae']:.3f} "
                f"(baseline {m['baseline_mae']:.3f}) · "
                f"80% coverage {m['interval_coverage_80']:.0%}"
            )
        with st.expander("Full snapshot JSON"):
            st.json(snap)
    except Exception as exc:
        st.error(f"Health check failed: {exc}")

PAGES = {
    "Home / Overview": page_overview,
    "🌍 City Comparison": page_city_comparison,
    "Global Location Search": page_search,
    "Current Weather": page_current,
    "24-Hour Forecast": page_forecast24,
    "7-Day Forecast": page_forecast7,
    "Air Quality": page_air,
    "Trends & EDA": page_eda,
    "Anomaly Alerts": page_anomalies,
    "Prediction Uncertainty": page_uncertainty,
    "AI Chatbot": page_chat,
    "Model Performance": page_performance,
    "🔄 Pipeline Status": page_pipeline_status,
}

choice = st.sidebar.radio("WeatherIQ", list(PAGES))
try:
    PAGES[choice]()
except Exception as exc:  # show a friendly error instead of a stack trace
    st.error(f"Could not load this page: {exc}")

