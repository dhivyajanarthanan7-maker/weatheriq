--
-- PostgreSQL database dump
--

-- Dumped from database version 18.6
-- Dumped by pg_dump version 18.6

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: air_quality_forecasts; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.air_quality_forecasts (
    run_id bigint NOT NULL,
    valid_at timestamp with time zone NOT NULL,
    pm2_5 double precision,
    pm10 double precision,
    nitrogen_dioxide double precision
);


ALTER TABLE public.air_quality_forecasts OWNER TO postgres;

--
-- Name: air_quality_observations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.air_quality_observations (
    location_id bigint NOT NULL,
    observed_at timestamp with time zone NOT NULL,
    source character varying(100) NOT NULL,
    pm2_5 double precision,
    pm10 double precision,
    nitrogen_dioxide double precision
);


ALTER TABLE public.air_quality_observations OWNER TO postgres;

--
-- Name: anomaly_events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.anomaly_events (
    anomaly_id bigint NOT NULL,
    location_id bigint NOT NULL,
    event_at timestamp with time zone NOT NULL,
    variable character varying(100) NOT NULL,
    anomaly_score double precision,
    method character varying(100) NOT NULL,
    description text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.anomaly_events OWNER TO postgres;

--
-- Name: anomaly_events_anomaly_id_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

ALTER TABLE public.anomaly_events ALTER COLUMN anomaly_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.anomaly_events_anomaly_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: forecast_runs; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.forecast_runs (
    run_id bigint NOT NULL,
    location_id bigint NOT NULL,
    provider character varying(100) NOT NULL,
    forecast_type character varying(30) NOT NULL,
    issued_at timestamp with time zone,
    fetched_at timestamp with time zone DEFAULT now() NOT NULL,
    model_version character varying(100),
    CONSTRAINT forecast_runs_forecast_type_check CHECK (((forecast_type)::text = ANY ((ARRAY['weather'::character varying, 'air_quality'::character varying])::text[])))
);


ALTER TABLE public.forecast_runs OWNER TO postgres;

--
-- Name: forecast_runs_run_id_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

ALTER TABLE public.forecast_runs ALTER COLUMN run_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.forecast_runs_run_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: locations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.locations (
    location_id bigint NOT NULL,
    name character varying(150) NOT NULL,
    admin_area character varying(150),
    country character varying(100) NOT NULL,
    country_code character(2),
    latitude double precision NOT NULL,
    longitude double precision NOT NULL,
    timezone character varying(100) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT locations_latitude_check CHECK (((latitude >= ('-90'::integer)::double precision) AND (latitude <= (90)::double precision))),
    CONSTRAINT locations_longitude_check CHECK (((longitude >= ('-180'::integer)::double precision) AND (longitude <= (180)::double precision)))
);


ALTER TABLE public.locations OWNER TO postgres;

--
-- Name: locations_location_id_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

ALTER TABLE public.locations ALTER COLUMN location_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.locations_location_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: model_predictions; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.model_predictions (
    prediction_id bigint NOT NULL,
    location_id bigint NOT NULL,
    issued_at timestamp with time zone DEFAULT now() NOT NULL,
    valid_at timestamp with time zone NOT NULL,
    target character varying(100) NOT NULL,
    model_name character varying(100) NOT NULL,
    model_version character varying(100),
    prediction double precision NOT NULL,
    lower_bound double precision,
    upper_bound double precision,
    CONSTRAINT model_predictions_check CHECK (((lower_bound IS NULL) OR (upper_bound IS NULL) OR (lower_bound <= upper_bound)))
);


ALTER TABLE public.model_predictions OWNER TO postgres;

--
-- Name: model_predictions_prediction_id_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

ALTER TABLE public.model_predictions ALTER COLUMN prediction_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.model_predictions_prediction_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: weather_forecasts; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.weather_forecasts (
    run_id bigint NOT NULL,
    valid_at timestamp with time zone NOT NULL,
    temperature_c double precision,
    humidity_pct double precision,
    precipitation_mm double precision,
    pressure_hpa double precision,
    wind_speed_kmh double precision
);


ALTER TABLE public.weather_forecasts OWNER TO postgres;

--
-- Name: weather_observations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.weather_observations (
    location_id bigint NOT NULL,
    observed_at timestamp with time zone NOT NULL,
    source character varying(100) NOT NULL,
    temperature_c double precision,
    humidity_pct double precision,
    precipitation_mm double precision,
    pressure_hpa double precision,
    wind_speed_kmh double precision
);


ALTER TABLE public.weather_observations OWNER TO postgres;

--
-- Name: air_quality_forecasts air_quality_forecasts_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.air_quality_forecasts
    ADD CONSTRAINT air_quality_forecasts_pkey PRIMARY KEY (run_id, valid_at);


--
-- Name: air_quality_observations air_quality_observations_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.air_quality_observations
    ADD CONSTRAINT air_quality_observations_pkey PRIMARY KEY (location_id, observed_at, source);


--
-- Name: anomaly_events anomaly_events_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.anomaly_events
    ADD CONSTRAINT anomaly_events_pkey PRIMARY KEY (anomaly_id);


--
-- Name: forecast_runs forecast_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.forecast_runs
    ADD CONSTRAINT forecast_runs_pkey PRIMARY KEY (run_id);


--
-- Name: locations locations_name_country_code_latitude_longitude_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.locations
    ADD CONSTRAINT locations_name_country_code_latitude_longitude_key UNIQUE (name, country_code, latitude, longitude);


--
-- Name: locations locations_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.locations
    ADD CONSTRAINT locations_pkey PRIMARY KEY (location_id);


--
-- Name: model_predictions model_predictions_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.model_predictions
    ADD CONSTRAINT model_predictions_pkey PRIMARY KEY (prediction_id);


--
-- Name: weather_forecasts weather_forecasts_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.weather_forecasts
    ADD CONSTRAINT weather_forecasts_pkey PRIMARY KEY (run_id, valid_at);


--
-- Name: weather_observations weather_observations_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.weather_observations
    ADD CONSTRAINT weather_observations_pkey PRIMARY KEY (location_id, observed_at, source);


--
-- Name: idx_anomaly_events_location_time; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_anomaly_events_location_time ON public.anomaly_events USING btree (location_id, event_at DESC);


--
-- Name: idx_forecast_runs_location_fetched; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_forecast_runs_location_fetched ON public.forecast_runs USING btree (location_id, fetched_at DESC);


--
-- Name: idx_model_predictions_location_valid; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_model_predictions_location_valid ON public.model_predictions USING btree (location_id, valid_at);


--
-- Name: air_quality_forecasts air_quality_forecasts_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.air_quality_forecasts
    ADD CONSTRAINT air_quality_forecasts_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.forecast_runs(run_id) ON DELETE CASCADE;


--
-- Name: air_quality_observations air_quality_observations_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.air_quality_observations
    ADD CONSTRAINT air_quality_observations_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(location_id);


--
-- Name: anomaly_events anomaly_events_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.anomaly_events
    ADD CONSTRAINT anomaly_events_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(location_id);


--
-- Name: forecast_runs forecast_runs_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.forecast_runs
    ADD CONSTRAINT forecast_runs_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(location_id);


--
-- Name: model_predictions model_predictions_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.model_predictions
    ADD CONSTRAINT model_predictions_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(location_id);


--
-- Name: weather_forecasts weather_forecasts_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.weather_forecasts
    ADD CONSTRAINT weather_forecasts_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.forecast_runs(run_id) ON DELETE CASCADE;


--
-- Name: weather_observations weather_observations_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.weather_observations
    ADD CONSTRAINT weather_observations_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(location_id);


--
-- PostgreSQL database dump complete
--

