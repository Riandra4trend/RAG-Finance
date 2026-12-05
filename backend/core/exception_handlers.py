"""The API boundary: every error leaves as ``{"error": {code, message, ..., request_id}}``.

The mapping itself lives in ``backend.core.error_mapping`` so the chat stream (SSE ``error``
events) and these handlers describe an exception the same way.
"""

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.core import error_codes as codes
from backend.core import messages
from backend.core.error_mapping import error_body, internal_error
from backend.core.errors import AppError

logger = logging.getLogger(__name__)

RETRY_AFTER_HEADER = "Retry-After"
RETRY_AFTER_DETAIL = "retry_after_seconds"
HTTP_ERRORS: dict[int, tuple[str, str]] = {
    HTTPStatus.UNAUTHORIZED: (codes.NOT_AUTHENTICATED, messages.SIGN_IN_REQUIRED),
    HTTPStatus.FORBIDDEN: (codes.FORBIDDEN, messages.FORBIDDEN),
    HTTPStatus.NOT_FOUND: (codes.NOT_FOUND, messages.NOT_FOUND),
    HTTPStatus.METHOD_NOT_ALLOWED: (codes.METHOD_NOT_ALLOWED, messages.METHOD_NOT_ALLOWED),
    HTTPStatus.REQUEST_ENTITY_TOO_LARGE: (codes.PAYLOAD_TOO_LARGE, messages.PAYLOAD_TOO_LARGE),
    HTTPStatus.TOO_MANY_REQUESTS: (codes.RATE_LIMITED, messages.RATE_LIMITED),
    HTTPStatus.SERVICE_UNAVAILABLE: (codes.SERVICE_UNAVAILABLE, messages.SERVICE_UNAVAILABLE),
}


def request_id_of(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def error_response(
    status_code: int, payload: dict[str, Any], request_id: str | None, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=error_body(payload, request_id), headers=headers)


def internal_error_response(request_id: str | None) -> JSONResponse:
    mapped = internal_error()
    return error_response(mapped.status_code, mapped.payload, request_id)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        if exc.status_code >= HTTPStatus.INTERNAL_SERVER_ERROR:
            logger.error("app_error", extra={"path": request.url.path, "code": exc.code, "error": exc.message})
        retry_after = exc.details.get(RETRY_AFTER_DETAIL) if exc.details else None
        headers = {RETRY_AFTER_HEADER: str(retry_after)} if retry_after else None
        return error_response(exc.status_code, exc.to_payload(), request_id_of(request), headers)

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        fallback = (f"{codes.HTTP_STATUS_PREFIX}{exc.status_code}", messages.REQUEST_FAILED)
        code, message = HTTP_ERRORS.get(exc.status_code, fallback)
        payload = {"code": code, "message": message}
        return error_response(exc.status_code, payload, request_id_of(request), getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"field": ".".join(str(part) for part in error.get("loc", [])[1:]), "message": error.get("msg")}
            for error in exc.errors()
        ]
        payload = {"code": codes.VALIDATION_ERROR, "message": messages.VALIDATION_ERROR, "details": {"errors": errors}}
        return error_response(HTTPStatus.UNPROCESSABLE_ENTITY, payload, request_id_of(request))

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        # Reached only when an error escapes request_context_middleware (which logs and answers itself).
        logger.error(
            "unhandled_exception", exc_info=exc, extra={"method": request.method, "path": request.url.path}
        )
        return internal_error_response(request_id_of(request))
