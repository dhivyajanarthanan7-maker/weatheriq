# WeatherIQ: Climate Intelligence & Risk Analytics

Open-Meteo weather + air quality -> PostgreSQL -> XGBoost 24-hour & 7-day forecasts with calibrated 80% intervals, SHAP feature attribution, and statistical anomaly indicators
-> 13-page Streamlit dashboard + FastAPI `/health` & `/metrics` + Ollama tool-calling chatbot. Orchestrated by Prefect, shipped with Docker Compose, observable via Prometheus alerts.

```mermaid
flowchart LR
  OM[Open-Meteo APIs] --> ETL[etl/ ingestion]
  ETL --> PG[(PostgreSQL)]
  PG --> ML[ml/ train 24h+7d, predict, anomalies]
  ML --> PG
  PG --> UI[Streamlit dashboard]
  PG --> BOT[Ollama chatbot tools]
  PF[Prefect server + worker] -. schedules .-> ETL
  PF -. schedules .-> ML
  PG --> API[FastAPI /health /metrics /locations] --> PROM[Prometheus]
```

## Run with Docker Compose (Windows PowerShell)

```powershell
Copy-Item .env.example .env       # set DB_PASSWORD (rotate before publishing)
docker compose up -d --build      # db, prefect, api, app, worker
# Optional: seed 10 diverse global cities (or use POST /locations / Dashboard search)
docker compose exec -T db psql -U postgres -d weatheriq -f /docker-entrypoint-initdb.d/003_global_cities_seed.sql
docker compose run --rm worker python -m etl.run_ingestion --all --history-days 90
docker compose run --rm worker python -m ml.anomalies
docker compose run --rm worker python -m ml.train --version v2 --horizon-mode all
# Or trigger "daily-ingestion" and "weekly-retraining" in the Prefect UI (http://localhost:4200)
```

| Service | Host Port / URL | Notes |
|---|---|---|
| Streamlit Dashboard (`app`) | http://localhost:8501 | 13 pages incl. City Comparison & Pipeline Status |
| FastAPI Ops API (`api`) | http://localhost:8000/health/data , `/metrics` , `POST /locations` | Liveness `/health/live`, readiness `/health/ready` |
| Prefect UI (`prefect`) | http://localhost:4200 | Schedules (UTC): daily 02:00, weekly Sunday 03:00 |
| PostgreSQL 18 (`db`) | `127.0.0.1:5433` (host) / `db:5432` (containers) | `DB_HOST_PORT` defaults to `5433` to avoid local PG on `5432` |
| Prometheus (`--profile monitoring`) | http://localhost:9090 | Scrapes `api:8000/metrics` every 30s (`docker/alerts.yml`) |
| Ollama (`--profile llm`) | http://localhost:11434 | Containers default to `http://host.docker.internal:11434`; set `DOCKER_OLLAMA_URL=http://ollama:11434` for `--profile llm` |

## Run Locally Without Docker (Windows PowerShell)

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
psql -U postgres -d weatheriq -f sql/001_schema_baseline.sql
psql -U postgres -d weatheriq -f sql/002_phase2_migration.sql
psql -U postgres -d weatheriq -f sql/003_global_cities_seed.sql
python -m etl.run_ingestion --all --history-days 90
python -m ml.anomalies
python -m ml.train --version v2 --horizon-mode all
uvicorn app.api:app --host 127.0.0.1 --port 8000
streamlit run app/dashboard.py
```

## Real Verified Metrics (10 Global Cities, 90-Day History, 2026-12-06)

- **24-hour model (`xgboost_shared`, `v2`, `temperature_c`)**: MAE **1.901 °C** vs persistence **2.966 °C** (RMSE 2.679 vs 3.914), 80% interval coverage **85.0%** (`n_test = 105,000`).
- **7-day daily max model (`xgboost_daily_7d`, `v2`, `temperature_max_c`)**: MAE **2.842 °C** vs persistence **2.861 °C** (RMSE 3.601 vs 3.977), 80% interval coverage **81.7%** (`n_test = 1,260`).

See [HANDOVER.md](HANDOVER.md) for test execution (`TEST_DB_NAME`), schema details, and known limitations.
