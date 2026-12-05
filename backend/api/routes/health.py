import logging
from datetime import datetime, timezone
from http import HTTPStatus

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from backend.api.dependencies import get_container
from backend.config.settings import Settings, get_settings
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.container import Container
from backend.core.error_mapping import error_body
from backend.logging.context import get_request_id
from backend.logging.throttle import LogThrottle
from backend.schemas.health import HealthResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])

READY_STATUS = {"status": "ready", "database": "ok"}
UNAVAILABLE_STATUS = {"status": "unavailable", "database": "unavailable"}
# A probe polls every few seconds: while the database stays down, its error is logged once a minute.
_readiness_failures = LogThrottle(60.0)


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
    """Readiness: the database is reachable. The cause of a failure is logged, never returned."""
    try:
        await container.database.ping()
    except Exception as exc:
        suppressed = _readiness_failures.check(type(exc).__name__)
        if suppressed is not None:
            logger.warning("readiness_check_failed", exc_info=True, extra={"suppressed": suppressed})
        payload = {"code": codes.SERVICE_UNAVAILABLE, "message": messages.READINESS_UNAVAILABLE}
        content = {**UNAVAILABLE_STATUS, **error_body(payload, get_request_id())}
        return JSONResponse(status_code=HTTPStatus.SERVICE_UNAVAILABLE, content=content)
    return JSONResponse(content=READY_STATUS)
