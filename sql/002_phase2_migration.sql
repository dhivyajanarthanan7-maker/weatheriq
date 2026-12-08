-- WeatherIQ migration 002 (idempotent). Apply after 001_schema_baseline.sql.
BEGIN;

-- Extra weather variables (observations + hourly forecasts)
ALTER TABLE weather_observations
    ADD COLUMN IF NOT EXISTS apparent_temperature_c double precision,
    ADD COLUMN IF NOT EXISTS wind_direction_deg double precision,
    ADD COLUMN IF NOT EXISTS wind_gusts_kmh double precision,
    ADD COLUMN IF NOT EXISTS cloud_cover_pct double precision,
    ADD COLUMN IF NOT EXISTS weather_code integer,
    ADD COLUMN IF NOT EXISTS retrieved_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE weather_forecasts
    ADD COLUMN IF NOT EXISTS apparent_temperature_c double precision,
    ADD COLUMN IF NOT EXISTS wind_direction_deg double precision,
    ADD COLUMN IF NOT EXISTS wind_gusts_kmh double precision,
    ADD COLUMN IF NOT EXISTS cloud_cover_pct double precision,
    ADD COLUMN IF NOT EXISTS precipitation_probability_pct double precision,
    ADD COLUMN IF NOT EXISTS weather_code integer;

-- Remaining pollutants + AQI indicators
ALTER TABLE air_quality_observations
    ADD COLUMN IF NOT EXISTS carbon_monoxide double precision,
    ADD COLUMN IF NOT EXISTS ozone double precision,
    ADD COLUMN IF NOT EXISTS sulphur_dioxide double precision,
    ADD COLUMN IF NOT EXISTS european_aqi double precision,
    ADD COLUMN IF NOT EXISTS us_aqi double precision,
    ADD COLUMN IF NOT EXISTS retrieved_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE air_quality_forecasts
    ADD COLUMN IF NOT EXISTS carbon_monoxide double precision,
    ADD COLUMN IF NOT EXISTS ozone double precision,
    ADD COLUMN IF NOT EXISTS sulphur_dioxide double precision,
    ADD COLUMN IF NOT EXISTS european_aqi double precision,
    ADD COLUMN IF NOT EXISTS us_aqi double precision;

-- Daily forecasts (separate snapshot table tied to a forecast run)
CREATE TABLE IF NOT EXISTS weather_daily_forecasts (
    run_id bigint NOT NULL REFERENCES forecast_runs(run_id) ON DELETE CASCADE,
    valid_date date NOT NULL,
    temperature_max_c double precision,
    temperature_min_c double precision,
    precipitation_sum_mm double precision,
    precipitation_probability_max_pct double precision,
    wind_speed_max_kmh double precision,
    wind_gusts_max_kmh double precision,
    weather_code integer,
    PRIMARY KEY (run_id, valid_date)
);

-- Blueprint section 7: pipeline and model tracking
CREATE TABLE IF NOT EXISTS ingestion_runs (
    ingestion_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    pipeline varchar(100) NOT NULL,
    location_id bigint REFERENCES locations(location_id),
    status varchar(20) NOT NULL CHECK (status IN ('running','success','failed')),
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    records_written integer NOT NULL DEFAULT 0,
    error_summary text
);
CREATE TABLE IF NOT EXISTS model_runs (
    model_run_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model_name varchar(100) NOT NULL,
    model_version varchar(100) NOT NULL,
    target varchar(100) NOT NULL,
    trained_at timestamptz NOT NULL DEFAULT now(),
    train_start timestamptz, train_end timestamptz,
    test_start timestamptz, test_end timestamptz,
    feature_version varchar(50),
    parameters jsonb, metrics jsonb, artifact_path text,
    UNIQUE (model_name, model_version, target)
);

-- Anomaly review status + idempotency
ALTER TABLE anomaly_events
    ADD COLUMN IF NOT EXISTS severity varchar(20),
    ADD COLUMN IF NOT EXISTS review_status varchar(20) NOT NULL DEFAULT 'unreviewed';
CREATE UNIQUE INDEX IF NOT EXISTS uq_anomaly_events
    ON anomaly_events (location_id, event_at, variable, method);

-- Prevent duplicate predictions for the same issue time / target / model
CREATE UNIQUE INDEX IF NOT EXISTS uq_model_predictions
    ON model_predictions (location_id, issued_at, valid_at, target, model_name, COALESCE(model_version, ''));

-- Lookup indexes
CREATE INDEX IF NOT EXISTS idx_weather_obs_time ON weather_observations (observed_at);
CREATE INDEX IF NOT EXISTS idx_aq_obs_time ON air_quality_observations (observed_at);

COMMIT;
