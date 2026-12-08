"""Append new page functions and updated PAGES dict to dashboard.py."""
import pathlib

APPEND = '''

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
        if not aqi.empty:
            st.plotly_chart(
                px.bar(
                    aqi.sort_values("us_aqi", ascending=False),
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
        st.plotly_chart(
            px.scatter_geo(
                map_df,
                lat="latitude", lon="longitude",
                hover_name="name",
                color="us_aqi",
                size="temperature_c",
                size_max=30,
                color_continuous_scale="YlOrRd",
                projection="natural earth",
                title="World Map — AQI severity (colour) · Temperature (size)",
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
        c = st.columns(len(preds))
        for col, r in zip(c, preds.itertuples()):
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
        badge = "✅ healthy" if status == "healthy" else f"⚠️ {status}"
        st.metric("Pipeline Status", badge)
        if problems:
            for p in problems:
                st.error(p)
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

'''

p = pathlib.Path("app/dashboard.py")
text = p.read_text(encoding="utf-8")

# Replace old PAGES dict + runner with new version that includes the two new pages
OLD = (
    'PAGES = {"Home / Overview": page_overview, "Global Location Search": page_search, "Current Weather": page_current, "24-Hour Forecast": page_forecast24,\n'
    '         "7-Day Forecast": page_forecast7, "Air Quality": page_air, "Trends & EDA": page_eda, "Anomaly Alerts": page_anomalies,\n'
    '         "Prediction Uncertainty": page_uncertainty, "AI Chatbot": page_chat, "Model Performance": page_performance}\n'
    '\n'
    'choice = st.sidebar.radio("WeatherIQ", list(PAGES))\n'
    'try:\n'
    '    PAGES[choice]()\n'
    'except Exception as exc:  # show a friendly error instead of a stack trace\n'
    '    st.error(f"Could not load this page: {exc}")\r'
)

NEW = (
    'PAGES = {\n'
    '    "Home / Overview": page_overview,\n'
    '    "🌍 City Comparison": page_city_comparison,\n'
    '    "Global Location Search": page_search,\n'
    '    "Current Weather": page_current,\n'
    '    "24-Hour Forecast": page_forecast24,\n'
    '    "7-Day Forecast": page_forecast7,\n'
    '    "Air Quality": page_air,\n'
    '    "Trends & EDA": page_eda,\n'
    '    "Anomaly Alerts": page_anomalies,\n'
    '    "Prediction Uncertainty": page_uncertainty,\n'
    '    "AI Chatbot": page_chat,\n'
    '    "Model Performance": page_performance,\n'
    '    "🔄 Pipeline Status": page_pipeline_status,\n'
    '}\n'
    '\n'
    'choice = st.sidebar.radio("WeatherIQ", list(PAGES))\n'
    'try:\n'
    '    PAGES[choice]()\n'
    'except Exception as exc:  # show a friendly error instead of a stack trace\n'
    '    st.error(f"Could not load this page: {exc}")\n'
)

if OLD in text:
    text = text.replace(OLD, APPEND + NEW)
    p.write_text(text, encoding="utf-8")
    print("SUCCESS: appended page functions and updated PAGES dict.")
else:
    # Try without \r at end
    OLD2 = OLD.rstrip('\r')
    if OLD2 in text:
        text = text.replace(OLD2, APPEND + NEW)
        p.write_text(text, encoding="utf-8")
        print("SUCCESS (no-cr variant): appended page functions and updated PAGES dict.")
    else:
        print("FAILED: target block not found. Printing last 20 chars repr:")
        idx = text.rfind("PAGES =")
        print(repr(text[idx:idx+500]))
