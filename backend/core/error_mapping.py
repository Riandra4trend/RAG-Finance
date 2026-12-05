from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Final

from backend.core import error_codes as codes
from backend.core import messages
from backend.core.errors import AppError
from backend.llm.exceptions import LlmError, LlmNotConfiguredError, UnknownModelError

GENERATION_STAGE: Final = "generation"
CODE_KEY: Final = "code"
MESSAGE_KEY: Final = "message"
STAGE_KEY: Final = "stage"
SUGGESTED_ACTION_KEY: Final = "suggested_action"
REQUEST_ID_KEY: Final = "request_id"
ERROR_KEY: Final = "error"


@dataclass(frozen=True)
class MappedError:
    status_code: int
    payload: dict[str, Any]
    expected: bool

    @property
    def code(self) -> str:
        return str(self.payload[CODE_KEY])

    @property
    def message(self) -> str:
        return str(self.payload[MESSAGE_KEY])


def _payload(code: str, message: str, action: str, stage: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {CODE_KEY: code, MESSAGE_KEY: message}
    if stage:
        payload[STAGE_KEY] = stage
    payload[SUGGESTED_ACTION_KEY] = action
    return payload


def internal_error(*, is_admin: bool = False) -> MappedError:
    action = messages.INTERNAL_ERROR_ADMIN_ACTION if is_admin else messages.INTERNAL_ERROR_ACTION
    payload = _payload(codes.INTERNAL_ERROR, messages.INTERNAL_ERROR, action)
    return MappedError(HTTPStatus.INTERNAL_SERVER_ERROR, payload, expected=False)


def map_exception(exc: BaseException, *, is_admin: bool = False) -> MappedError:
    if isinstance(exc, AppError):
        return MappedError(exc.status_code, exc.to_payload(), expected=True)
    if isinstance(exc, LlmNotConfiguredError):
        action = messages.LLM_NOT_CONFIGURED_ADMIN_ACTION if is_admin else messages.LLM_NOT_CONFIGURED_USER_ACTION
        payload = _payload(codes.LLM_NOT_CONFIGURED, messages.LLM_NOT_CONFIGURED, action, GENERATION_STAGE)
        return MappedError(HTTPStatus.SERVICE_UNAVAILABLE, payload, expected=True)
    if isinstance(exc, UnknownModelError):
        payload = _payload(codes.MODEL_NOT_ALLOWED, messages.MODEL_UNAVAILABLE, messages.MODEL_NOT_ENABLED_ACTION)
        return MappedError(HTTPStatus.BAD_REQUEST, payload, expected=True)
    if isinstance(exc, LlmError):
        action = messages.LLM_UNAVAILABLE_ADMIN_ACTION if is_admin else messages.LLM_UNAVAILABLE_USER_ACTION
        payload = _payload(codes.LLM_UNAVAILABLE, messages.LLM_UNAVAILABLE, action, GENERATION_STAGE)
        return MappedError(HTTPStatus.BAD_GATEWAY, payload, expected=False)
    return internal_error(is_admin=is_admin)


def with_request_id(payload: dict[str, Any], request_id: str | None) -> dict[str, Any]:
    return {**payload, REQUEST_ID_KEY: request_id}


def error_body(payload: dict[str, Any], request_id: str | None) -> dict[str, Any]:
    return {ERROR_KEY: with_request_id(payload, request_id)}
