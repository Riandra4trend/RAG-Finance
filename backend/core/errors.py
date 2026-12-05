"""Application error model.

Errors carry enough context (stage, reason, suggested action) for the UI to show an
actionable message instead of a bare "500 Internal Server Error".
"""

from typing import Any

from backend.core import error_codes as codes
from backend.core import messages


class AppError(Exception):
    status_code: int = 400
    code: str = codes.APP_ERROR

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        stage: str | None = None,
        suggested_action: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.stage = stage
        self.suggested_action = suggested_action
        self.details = details or {}

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.stage:
            payload["stage"] = self.stage
        if self.suggested_action:
            payload["suggested_action"] = self.suggested_action
        if self.details:
            payload["details"] = self.details
        return payload


class NotFoundError(AppError):
    status_code = 404
    code = codes.NOT_FOUND


class ConflictError(AppError):
    status_code = 409
    code = codes.CONFLICT


class AuthenticationError(AppError):
    status_code = 401
    code = codes.NOT_AUTHENTICATED


class PermissionDeniedError(AppError):
    status_code = 403
    code = codes.FORBIDDEN


class RateLimitError(AppError):
    status_code = 429
    code = codes.RATE_LIMITED


class ServiceUnavailableError(AppError):
    status_code = 503
    code = codes.SERVICE_UNAVAILABLE


class ProcessingError(AppError):
    """A document failed a specific ingestion stage."""

    status_code = 422
    code = codes.PROCESSING_FAILED


SUGGESTED_ACTIONS: dict[str, str] = {
    "discover": messages.STAGE_ACTION_DISCOVER,
    "download": messages.STAGE_ACTION_DOWNLOAD,
    "validate": messages.STAGE_ACTION_VALIDATE,
    "parse": messages.STAGE_ACTION_PARSE,
    "ocr": messages.STAGE_ACTION_OCR,
    "chunk": messages.STAGE_ACTION_CHUNK,
    "embed": messages.STAGE_ACTION_EMBED,
    "index": messages.STAGE_ACTION_INDEX,
}


def suggested_action_for(stage: str) -> str | None:
    return SUGGESTED_ACTIONS.get(stage)
