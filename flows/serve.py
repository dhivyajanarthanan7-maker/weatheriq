"""Serve WeatherIQ schedules (all times UTC). Run: python -m flows.serve
Requires PREFECT_API_URL (docker-compose sets it) or a local `prefect server start`."""

from prefect import serve
from prefect.schedules import Cron

from flows.pipelines import daily_ingestion_flow, weekly_retraining_flow

if __name__ == "__main__":
    serve(
        daily_ingestion_flow.to_deployment(name="daily-ingestion", schedule=Cron("0 2 * * *", timezone="UTC"),
                                           description="Ingest weather + air quality, detect anomalies, refresh predictions."),
        weekly_retraining_flow.to_deployment(name="weekly-retraining", schedule=Cron("0 3 * * 0", timezone="UTC"),
                                             description="Retrain the shared XGBoost model and gate on baseline."),
    )
