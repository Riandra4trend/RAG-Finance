"""Application error model.

Errors carry enough context (stage, reason, suggested action) for the UI to show an
actionable message instead of a bare "500 Internal Server Error".
"""

from typing import Any


class AppError(Exception):
    status_code: int = 400
    code: str = "app_error"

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
    code = "not_found"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"


class AuthenticationError(AppError):
    status_code = 401
    code = "not_authenticated"


class PermissionDeniedError(AppError):
    status_code = 403
    code = "forbidden"


class RateLimitError(AppError):
    status_code = 429
    code = "rate_limited"


class ServiceUnavailableError(AppError):
    status_code = 503
    code = "service_unavailable"


class ProcessingError(AppError):
    """A document failed a specific ingestion stage."""

    status_code = 422
    code = "processing_failed"


SUGGESTED_ACTIONS: dict[str, str] = {
    "discover": "Check that the official source website is reachable, then retry the sync.",
    "download": "The official server may be slow or blocking requests. Retry later.",
    "validate": "The downloaded file is not a supported document. Verify the official link.",
    "parse": "Retry processing. If the PDF is scanned, enable OCR (OCR_PROVIDER=tesseract).",
    "ocr": "Install Tesseract with the Indonesian language pack (tesseract-ocr-ind).",
    "chunk": "The document text could not be structured. Check the extracted text.",
    "embed": "Check EMBEDDING_* settings and the embedding provider's API key/quota.",
    "index": "Check database connectivity and disk space, then retry.",
}


def suggested_action_for(stage: str) -> str | None:
    return SUGGESTED_ACTIONS.get(stage)
