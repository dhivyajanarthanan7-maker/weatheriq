# WeatherIQ: Handover & Verification Guide

## Local Environment (Windows 11, Python 3.11.9, PostgreSQL 18.6)

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 1. Initialize / migrate database (idempotent):
psql -U postgres -d weatheriq -f sql/001_schema_baseline.sql
psql -U postgres -d weatheriq -f sql/002_phase2_migration.sql
psql -U postgres -d weatheriq -f sql/003_global_cities_seed.sql

# 2. Verify schema & compatibility:
python scripts/check_compat.py .
python scripts/verify_db.py

# 3. Ingest 90 days across all saved cities, detect anomalies, train 24h + 7d models:
python -m etl.run_ingestion --all --history-days 90
python -m ml.anomalies
python -m ml.train --version v2 --horizon-mode all

# 4. Run API & Dashboard locally:
uvicorn app.api:app --host 127.0.0.1 --port 8000
streamlit run app/dashboard.py
```

## Automated Tests (Never point at `weatheriq` — tests TRUNCATE tables)

```powershell
createdb -U postgres weatheriq_test
psql -U postgres -d weatheriq_test -f sql/001_schema_baseline.sql -f sql/002_phase2_migration.sql
$env:TEST_DB_NAME = "weatheriq_test"
pytest -q
```

Inside Docker (once Docker Desktop is running):

```powershell
docker compose up -d --build
docker compose run --rm -e TEST_DB_NAME=weatheriq_test -e DB_HOST=db -e DB_PORT=5432 api pytest -q
```

## Verified Status (2026-12-06)

| Component | Verified State | Evidence |
|---|---|---|
| Static compatibility & imports | Passed | `python scripts/check_compat.py .` (44 modules, 15 third-party imports, 0 problems) |
| Database schema (`001`..`003`) | Compatible | `python scripts/verify_db.py` on PG 18.6 (`localhost:5432`, DB `weatheriq`) |
| Seeded & ingested locations | 10 global cities | Mumbai, Chennai, London, New York, Tokyo, Sydney, Sao Paulo, Nairobi, Reykjavik, Dubai (`21,995` weather obs, `22,094` AQ obs, `4,867` anomaly events) |
| 24h Forecast (`xgboost_shared` `v2`) | Trained & predicting | MAE `1.901` vs persistence `2.966`, RMSE `2.679`, 80% coverage `85.0%` (`240` active predictions) |
| 7d Forecast (`xgboost_daily_7d` `v2`) | Trained & predicting | MAE `2.842` vs persistence `2.861`, RMSE `3.601`, 80% coverage `81.7%` (`70` active predictions) |
| FastAPI Ops API | Verified via `TestClient` | `/health/live` 200, `/health/ready` 200, `/health/data` 200 (`status: ok`, `problems: []`), `/metrics` 200 (39 lines), `POST /locations` tested |
| Chatbot allowlisted DB tools | Verified on live DB | `hottest_city`, `get_temperature_forecast`, `get_7day_forecast`, `get_air_quality`, `recent_anomalies` return parameterized DB results |
| Streamlit Dashboard (13 pages) | Verified via `AppTest` + static check | 0 `use_container_width` occurrences; all 12 non-LLM pages rendered without exceptions/errors in `test_dashboard.py` |
| Docker Compose stack | Up & healthy (5/5 services) | `docker compose ps`: `db`, `prefect`, `api`, `app`, `worker` all `Up (healthy)`; `curl.exe -s http://localhost:8000/health/data` returns `status: ok`, `locations: 10`, `model.version: auto-20261206` |
| Automated test suite (`weatheriq_test`) | Passed in container | `sql/002_phase2_migration.sql` applied cleanly (and `tests/conftest.py` auto-applies `001`+`002` on empty test DBs); `docker compose exec -T -e TEST_DB_NAME=weatheriq_test app pytest -q` → `70 passed` |

## Known Limitations & Operational Notes

- **Ollama tool calling**: Inside containers, `OLLAMA_URL` resolves to `http://host.docker.internal:11434` (`200` reachable). `.env` and `.env.example` are configured for `OLLAMA_MODEL=qwen2.5:3b` (with `OLLAMA_TIMEOUT=180` in `app/chatbot.py`), because host `deepseek-r1:7b` timed out on CPU with full tool schemas. Pulling `qwen2.5:3b` on the Windows host (`ollama pull qwen2.5:3b`) hit a host IPv6 `connectex` timeout to Cloudflare R2 (`[2606:4700:2ff9::1]:443`); pull `qwen2.5:3b` or `llama3.1` once IPv4/registry pull succeeds, or use `--profile llm` (`DOCKER_OLLAMA_URL=http://ollama:11434`).
- **Data sources**: Weather history comes from Open-Meteo ERA5 reanalysis (`open-meteo-archive`) plus `open-meteo-current`; air quality comes from CAMS model estimates (`open-meteo-cams`), not ground sensors.
- **Anomaly framing**: All anomaly alerts are WeatherIQ statistical indicators (p95 heatwave runs, MAD temperature jumps, rain thresholds, EPA PM2.5 breakpoint), explicitly labeled as *not official weather warnings*.
- **Secrets**: Rotate `DB_PASSWORD` in `.env` before sharing or deploying beyond localhost.
