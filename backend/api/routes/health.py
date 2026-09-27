from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from backend.api.dependencies import get_container
from backend.config.settings import Settings, get_settings
from backend.core.container import Container
from backend.schemas.health import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Liveness: the process is up."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        environment=settings.app_env,
        version=settings.app_version,
        timestamp=datetime.now(timezone.utc),
    )


@router.get("/health/ready")
async def ready(container: Container = Depends(get_container)) -> JSONResponse:
    """Readiness: the database is reachable."""
    try:
        await container.database.ping()
    except Exception as exc:  # report, never raise
        return JSONResponse(status_code=503, content={"status": "unavailable", "database": str(exc)[:200]})
    return JSONResponse(content={"status": "ready", "database": "ok"})
