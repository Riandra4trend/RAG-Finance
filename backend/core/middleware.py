import logging
import re
import time
from collections.abc import Awaitable, Callable
from uuid import uuid4

from fastapi import Request, Response

from backend.core.exception_handlers import internal_error_response
from backend.logging.context import bind_request_id, reset_request_id

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"
RESPONSE_TIME_HEADER = "X-Response-Time-Ms"
CF_RAY_HEADER = "cf-ray"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    # A private, login-gated API: never indexed, even where the zone allows crawlers.
    "X-Robots-Tag": "noindex, nofollow",
}
# An incoming request id is reused only when it cannot inject anything into a log line.
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
# Probes and admin polling (every 2-30 s) are logged at DEBUG unless they fail.
QUIET_METHOD = "GET"
QUIET_PATH_SUFFIXES = ("/health", "/health/ready", "/ingestion/jobs", "/admin/stats")
QUIET_PATH_SEGMENTS = ("/ingestion/status/",)


def _request_id(request: Request) -> str:
    incoming = request.headers.get(REQUEST_ID_HEADER, "").strip()
    return incoming if _VALID_REQUEST_ID.fullmatch(incoming) else uuid4().hex


def _log_level(request: Request, status_code: int) -> int:
    path = request.url.path
    quiet = request.method == QUIET_METHOD and (
        path.endswith(QUIET_PATH_SUFFIXES) or any(segment in path for segment in QUIET_PATH_SEGMENTS)
    )
    return logging.DEBUG if quiet and status_code < 400 else logging.INFO


async def request_context_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    request_id = _request_id(request)
    request.state.request_id = request_id
    token = bind_request_id(request_id)
    start_time = time.perf_counter()
    try:
        try:
            response = await call_next(request)
        except Exception:
            # The only place an unexpected error is logged: the client gets the envelope, never the traceback.
            logger.exception("unhandled_exception", extra={"method": request.method, "path": request.url.path})
            response = internal_error_response(request_id)
        latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
        response.headers[REQUEST_ID_HEADER] = request_id
        response.headers[RESPONSE_TIME_HEADER] = str(latency_ms)
        for header, value in SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
        extra = {
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "latency_ms": latency_ms,
        }
        cf_ray = request.headers.get(CF_RAY_HEADER)
        if cf_ray:
            extra["cf_ray"] = cf_ray
        logger.log(_log_level(request, response.status_code), "request_completed", extra=extra)
        return response
    finally:
        reset_request_id(token)
