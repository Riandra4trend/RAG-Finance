from contextvars import ContextVar, Token

REQUEST_ID_VAR_NAME = "request_id"

_request_id: ContextVar[str | None] = ContextVar(REQUEST_ID_VAR_NAME, default=None)


def get_request_id() -> str | None:
    return _request_id.get()


def bind_request_id(request_id: str | None) -> Token[str | None]:
    return _request_id.set(request_id)


def reset_request_id(token: Token[str | None]) -> None:
    _request_id.reset(token)
