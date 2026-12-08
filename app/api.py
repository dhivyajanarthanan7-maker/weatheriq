"""Small FastAPI service for health checks and Prometheus metrics. Run: uvicorn app.api:app --port 8000"""

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, field_validator

from app import monitoring
from etl.location_storage import save_location

app = FastAPI(title="WeatherIQ Ops API", version="1.1")


@app.get("/health/live")
def live() -> dict:
    """Liveness: the process is up (no dependencies checked)."""
    return {"status": "alive"}


@app.get("/health/ready")
def ready(response: Response) -> dict:
    """Readiness: PostgreSQL reachable."""
    try:
        monitoring.collect()
        return {"status": "ready"}
    except Exception as exc:  # noqa: BLE001
        response.status_code = 503
        return {"status": "database_unavailable", "detail": type(exc).__name__}


@app.get("/health/data")
def data_health(response: Response) -> dict:
    """Pipeline/model health: ingestion freshness and model quality gate."""
    try:
        snap = monitoring.collect()
    except Exception as exc:  # noqa: BLE001
        response.status_code = 503
        return {"status": "database_unavailable", "detail": type(exc).__name__}
    status, problems = monitoring.status_from(snap)
    return {"status": status, "problems": problems, **snap}


@app.get("/metrics")
def metrics() -> Response:
    return Response(monitoring.render_metrics(), media_type="text/plain; version=0.0.4")


# ---------------------------------------------------------------------------
# Location management
# ---------------------------------------------------------------------------

class LocationIn(BaseModel):
    name: str
    admin_area: str | None = None
    country: str
    country_code: str
    latitude: float
    longitude: float
    timezone: str

    @field_validator("country_code")
    @classmethod
    def two_letter(cls, v: str) -> str:
        v = v.strip().upper()
        if len(v) != 2 or not v.isalpha():
            raise ValueError("Must be a 2-letter ISO country code (e.g. IN, US, GB)")
        return v


@app.post("/locations", status_code=201)
def add_location(body: LocationIn) -> dict:
    """Save a new location and return its location_id.

    Example:
        curl -X POST http://localhost:8000/locations \\
          -H 'Content-Type: application/json' \\
          -d '{"name":"Cairo","country":"Egypt","country_code":"EG",
               "latitude":30.0444,"longitude":31.2357,"timezone":"Africa/Cairo"}'
    """
    try:
        lid = save_location(body.model_dump())
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"location_id": lid, "name": body.name, "country_code": body.country_code}
