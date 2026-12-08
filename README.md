# WeatherIQ – Climate Intelligence & Risk Analytics

WeatherIQ is a weather forecasting and climate analytics application that collects weather and air-quality data, stores historical observations in PostgreSQL, and uses machine learning to generate short-term forecasts and identify unusual weather patterns.

The application combines data ingestion, forecasting, anomaly analysis, and interactive visualisation in one platform.

## Project Overview

WeatherIQ uses the following workflow:
1. Collect weather and air-quality data from Open-Meteo.
2. Store the collected observations in PostgreSQL.
3. Prepare historical data for machine learning.
4. Generate 24-hour and 7-day forecasts using XGBoost.
5. Estimate prediction intervals and identify unusual observations.
6. Display results through a Streamlit dashboard.
7. Provide backend endpoints and a tool-calling chatbot.
8. Schedule recurring workflows using Prefect.

## Architecture

```mermaid
flowchart TD
    A[Open-Meteo Weather API]
    B[Open-Meteo Air Quality API]
    C[ETL and Data Ingestion]
    D[(PostgreSQL)]
    E[Feature Preparation]
    F[XGBoost Forecasting]
    G[Anomaly Detection]
    H[SHAP Explanations]
    I[Streamlit Dashboard]
    J[FastAPI]
    K[Ollama Chatbot]
    L[Prefect Server and Worker]
    M[Prometheus]

    A --> C
    B --> C
    C --> D
    D --> E
    E --> F
    F --> D
    D --> G
    G --> D
    F --> H
    D --> I
    D --> K
    D --> J
    J --> M
    L -. Schedules .-> C
    L -. Schedules .-> F
    L -. Schedules .-> G
```

## Main Features

### 1. Weather and Air Quality Data
- Retrieves weather observations from Open-Meteo.
- Collects air-quality information.
- Supports location-based data retrieval.
- Stores historical observations in PostgreSQL.
- Includes location search and multi-city analysis.

### 2. Weather Forecasting
XGBoost models are used to generate:
- 24-hour weather forecasts.
- 7-day daily maximum temperature forecasts.
- Prediction intervals to communicate forecast uncertainty.

The project includes model evaluation against a persistence baseline.

### 3. Anomaly Analysis
Statistical anomaly indicators are used to identify unusual patterns in weather observations. The results are stored and made available for dashboard analysis.

### 4. Model Explainability
SHAP feature attribution is used to examine the contribution of input features to model predictions.

### 5. Streamlit Dashboard
The dashboard provides interactive views for exploring weather data, forecasts, air quality, and model results. It includes 13 pages, including City Comparison and Pipeline Status.

### 6. FastAPI Backend
The FastAPI service exposes operational endpoints:

| Endpoint | Purpose |
| --- | --- |
| `/health/live` | Application liveness |
| `/health/ready` | Readiness check |
| `/health/data` | Data health information |
| `/metrics` | Prometheus metrics |
| `/locations` | Location-related API operations |

API documentation: `http://localhost:8000/docs`

### 7. Weather Chatbot
The project includes an Ollama-based chatbot with tool-calling functionality. The chatbot can use application tools to retrieve relevant information from the PostgreSQL-backed data layer. Ollama can run locally on the host machine or through the optional Docker Compose profile.

### 8. Workflow Orchestration
Prefect manages recurring workflows. Current deployments:
- `weatheriq-daily-ingestion/daily-ingestion`
- `weatheriq-weekly-retraining/weekly-retraining`

Configured schedules:
- Daily ingestion: `02:00 UTC`
- Weekly retraining: Sunday, `03:00 UTC`

### 9. Monitoring
FastAPI exposes metrics for Prometheus. Prometheus is available through an optional Docker Compose profile and uses the configuration in the `docker/` directory.

## Technology Stack

| Component | Technology |
| --- | --- |
| Programming language | Python 3.11 |
| Data source | Open-Meteo |
| Database | PostgreSQL 18 |
| Machine learning | XGBoost |
| Model explainability | SHAP |
| Data analysis | Pandas, NumPy |
| Dashboard | Streamlit |
| Backend API | FastAPI |
| Workflow orchestration | Prefect |
| Local LLM | Ollama |
| Monitoring | Prometheus |
| Containerisation | Docker |
| Multi-container management | Docker Compose |
| Testing | Pytest |

## Project Structure

```text
weatheriq/
├── app/
│   ├── dashboard.py
│   ├── api.py
│   └── ...
├── docker/
│   ├── prometheus.yml
│   ├── alerts.yml
│   └── ...
├── etl/
│   └── ...
├── flows/
│   └── ...
├── ml/
│   └── ...
├── scripts/
│   └── ...
├── sql/
│   └── ...
├── tests/
│   └── ...
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── pytest.ini
├── .env.example
├── .dockerignore
└── README.md
```

## Getting Started

### Prerequisites
For the Docker-based setup:
- Windows 11 or another supported operating system.
- Docker Desktop.
- Docker Compose.
- Git.

### 1. Clone the repository
```powershell
git clone [https://github.com/dhivyajanarthanan7-maker/weatheriq.git](https://github.com/dhivyajanarthanan7-maker/weatheriq.git)
cd weatheriq
```

### 2. Configure environment variables
```powershell
Copy-Item .env.example .env
```
Open `.env` and configure the required database credentials, including `DB_PASSWORD`. Do not commit `.env` or publish database passwords and other secrets.

### 3. Build and start the application
```powershell
docker compose up -d --build
```
This starts the default services:
- PostgreSQL
- Prefect Server
- Prefect Worker
- FastAPI
- Streamlit

### 4. Check container status
```powershell
docker compose ps
```

### 5. Access the application

| Service | URL |
| --- | --- |
| Streamlit Dashboard | `http://localhost:8501` |
| FastAPI Documentation | `http://localhost:8000/docs` |
| Prefect Dashboard | `http://localhost:4200` |
| PostgreSQL (host) | `localhost:5433` |

### Optional Services

#### Prometheus Monitoring
Start the application with the monitoring profile:
```powershell
docker compose --profile monitoring up -d
```
Prometheus: `http://localhost:9090`

#### Ollama Container
If you prefer running Ollama inside Docker:
```powershell
docker compose --profile llm up -d
```
For the LLM container profile, configure `DOCKER_OLLAMA_URL` as described in `.env.example`. If Ollama is already running on Windows, the application can use the host Ollama service instead.

## Running Data Pipelines

The following commands are available for running the project's data and ML workflows manually.

### Weather and Air Quality Ingestion
```powershell
docker compose run --rm worker python -m etl.run_ingestion --all --history-days 90
```

### Anomaly Detection
```powershell
docker compose run --rm worker python -m ml.anomalies
```

### Model Training
```powershell
docker compose run --rm worker python -m ml.train --version v2 --horizon-mode all
```

Alternatively, the configured daily ingestion and weekly retraining deployments can be triggered through the Prefect UI.

## Running Tests

Run the test suite using the application container:
```powershell
docker compose exec -T -e TEST_DB_NAME=weatheriq_test app pytest -q
```
The test database must be configured separately from the production/development database.

## Model Evaluation

The following metrics were recorded in the project's 90-day historical evaluation dated December 6, 2026.

### 24-hour Temperature Forecast
- Model: `xgboost_shared`
- Version: `v2`
- Target: `temperature_c`

| Metric | XGBoost | Persistence baseline |
| --- | --- | --- |
| MAE | `1.901 °C` | `2.966 °C` |
| RMSE | `2.679` | `3.914` |

- 80% prediction interval coverage: `85.0%`
- Test observations: `105,000`

### 7-day Daily Maximum Temperature Forecast
- Model: `xgboost_daily_7d`
- Version: `v2`
- Target: `temperature_max_c`

| Metric | XGBoost | Persistence baseline |
| --- | --- | --- |
| MAE | `2.842 °C` | `2.861 °C` |
| RMSE | `3.601` | `3.977` |

- 80% prediction interval coverage: `81.7%`
- Test observations: `1,260`

These results are evaluation outputs from the current project version. Model performance may vary with the selected location, data availability, and evaluation period.

## Configuration and Data Storage
- Application configuration is supplied through environment variables.
- PostgreSQL data is stored in a Docker named volume.
- Model artifacts are stored separately in a Docker named volume.
- Database initialization scripts are mounted from the `sql/` directory.
- Do not remove persistent volumes when restarting or updating the application.

## Current Scope and Limitations
WeatherIQ is an actively developed portfolio project. The availability of forecasts and analytics depends on the underlying data, successful ingestion, model artifacts, and service configuration. Optional services such as Prometheus and the Ollama container are not started by the default Compose command. Features should be considered operational only after their corresponding workflows and integrations have been tested.

## Future Improvements
- Expand automated data-quality validation.
- Improve model evaluation across additional locations.
- Add more climate-risk indicators.
- Improve chatbot responses and tool coverage.
- Expand monitoring and alerting.
- Improve automated integration testing.

## Author
Dhivya Janarthanan  
GitHub: https://github.com/dhivyajanarthanan7-maker  
Project: https://github.com/dhivyajanarthanan7-maker/weatheriq
