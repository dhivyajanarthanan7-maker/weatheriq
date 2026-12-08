# One image for every WeatherIQ service (dashboard, ops API, Prefect worker); the command differs per service.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY etl ./etl
COPY ml ./ml
COPY app ./app
COPY flows ./flows
COPY sql ./sql
COPY scripts ./scripts
COPY pytest.ini .
COPY tests ./tests

# Fail the BUILD (not the container at runtime) on any missing name, circular import, missing dependency or
# unimportable entry point (static cross-module audit, then a real import of every service entry point)
RUN python scripts/check_compat.py /app \
 && python -c "import flows.serve, flows.pipelines, app.api, app.monitoring, ml.train, ml.anomalies, etl.run_ingestion"

# Non-root; /app/models is where trained models are written (mounted as a volume by compose)
RUN useradd --create-home --uid 1000 weatheriq && mkdir -p /app/models && chown -R weatheriq /app
USER weatheriq

EXPOSE 8501 8000
CMD ["streamlit", "run", "app/dashboard.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
