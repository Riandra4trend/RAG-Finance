import json
import logging
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from logging import LogRecord
from typing import TYPE_CHECKING, Any, Final

from backend.config.version import resolve_app_version
from backend.logging.context import get_request_id
from backend.logging.redaction import redact

if TYPE_CHECKING:
    from backend.config.settings import Settings

SERVICE_NAME: Final = "rag-finance-api"
PRODUCTION_ENV: Final = "production"
DEFAULT_ENV: Final = "development"
APP_ENV_VAR: Final = "APP_ENV"
APP_VERSION_VAR: Final = "APP_VERSION"
FORMAT_JSON: Final = "json"
FORMAT_PRETTY: Final = "pretty"
REQUEST_ID_FIELD: Final = "request_id"
TIMESTAMP_FIELD: Final = "timestamp"
LEVEL_FIELD: Final = "level"
EVENT_FIELD: Final = "event"
EXCEPTION_FIELD: Final = "exception"
STACK_FIELD: Final = "stack"
TAIL_FIELDS: Final = (REQUEST_ID_FIELD, "logger", "service", "version", "env")

STANDARD_LOG_FIELDS: Final = frozenset({
    "args", "asctime", "created", "exc_info", "exc_text", "filename", "funcName", "levelname", "levelno",
    "lineno", "module", "msecs", "message", "msg", "name", "pathname", "process", "processName",
    "relativeCreated", "stack_info", "taskName", "thread", "threadName",
})
IGNORED_EXTRA_FIELDS: Final = frozenset({"color_message"})
SERVER_LOGGERS: Final = ("uvicorn", "uvicorn.error")
ACCESS_LOGGER: Final = "uvicorn.access"
SQL_ECHO_LOGGER: Final = "sqlalchemy.engine"
QUIET_LIBRARIES: Final = {
    "anthropic": logging.WARNING,
    "asyncio": logging.WARNING,
    "charset_normalizer": logging.WARNING,
    "filelock": logging.WARNING,
    "hpack": logging.WARNING,
    "httpcore": logging.WARNING,
    "httpx": logging.WARNING,
    "huggingface_hub": logging.WARNING,
    "mcp": logging.WARNING,
    "multipart": logging.WARNING,
    "PIL": logging.WARNING,
    "python_multipart": logging.WARNING,
    "sqlalchemy": logging.WARNING,
    "urllib3": logging.WARNING,
    "watchfiles": logging.WARNING,
}


@dataclass(frozen=True)
class LogIdentity:
    service: str
    version: str
    env: str


_identity: LogIdentity | None = None


def current_identity() -> LogIdentity:
    global _identity
    if _identity is None:
        version = resolve_app_version(os.environ.get(APP_VERSION_VAR))
        _identity = LogIdentity(SERVICE_NAME, version, os.environ.get(APP_ENV_VAR, DEFAULT_ENV))
    return _identity


def log_fields(record: LogRecord, formatter: logging.Formatter) -> dict[str, Any]:
    identity = current_identity()
    fields: dict[str, Any] = {
        TIMESTAMP_FIELD: datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
        LEVEL_FIELD: record.levelname,
        EVENT_FIELD: record.getMessage(),
        "logger": record.name,
        "service": identity.service,
        "version": identity.version,
        "env": identity.env,
    }
    request_id = record.__dict__.get(REQUEST_ID_FIELD) or get_request_id()
    if request_id:
        fields[REQUEST_ID_FIELD] = request_id
    for key, value in record.__dict__.items():
        if key in STANDARD_LOG_FIELDS or key in IGNORED_EXTRA_FIELDS or key.startswith("_") or key in fields:
            continue
        fields[key] = value
    if record.exc_info:
        fields[EXCEPTION_FIELD] = formatter.formatException(record.exc_info)
    if record.stack_info:
        fields[STACK_FIELD] = formatter.formatStack(record.stack_info)
    return redact(fields)


class JsonFormatter(logging.Formatter):
    def format(self, record: LogRecord) -> str:
        return json.dumps(log_fields(record, self), ensure_ascii=False, default=str)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: LogRecord) -> str:
        fields = log_fields(record, self)
        clock = f"{time.strftime('%H:%M:%S', time.localtime(record.created))}.{int(record.msecs):03d}"
        head = f"{clock} {fields.pop(LEVEL_FIELD):<8} {fields.pop(EVENT_FIELD)}"
        fields.pop(TIMESTAMP_FIELD, None)
        trailing = [text for text in (fields.pop(EXCEPTION_FIELD, None), fields.pop(STACK_FIELD, None)) if text]
        tail = {key: fields.pop(key) for key in TAIL_FIELDS if key in fields}
        pairs = " ".join(f"{key}={_compact(value)}" for key, value in {**fields, **tail}.items())
        return "\n".join([f"{head}  {pairs}" if pairs else head, *trailing])


def _compact(value: Any) -> str:
    if isinstance(value, str) and value and not any(char in value for char in ' ="\n'):
        return value
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


def use_json(settings: "Settings") -> bool:
    if settings.log_format == FORMAT_JSON:
        return True
    if settings.log_format == FORMAT_PRETTY:
        return False
    return settings.app_env == PRODUCTION_ENV


def configure_logging(settings: "Settings", *, service: str = SERVICE_NAME) -> None:
    global _identity
    _identity = LogIdentity(service, settings.app_version, settings.app_env)
    json_lines = use_json(settings)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if json_lines else ConsoleFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(settings.log_level)
    level = root_logger.level

    for name in SERVER_LOGGERS:
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True
    logging.getLogger(ACCESS_LOGGER).disabled = True
    for name, floor in QUIET_LIBRARIES.items():
        logging.getLogger(name).setLevel(max(floor, level))
    if settings.database_echo:
        logging.getLogger(SQL_ECHO_LOGGER).setLevel(logging.INFO)
    logging.getLogger(__name__).info(
        "logging_configured",
        extra={"log_level": settings.log_level, "log_format": FORMAT_JSON if json_lines else FORMAT_PRETTY},
    )
