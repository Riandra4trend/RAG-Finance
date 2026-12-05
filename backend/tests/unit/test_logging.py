import json
import logging
import sys

import pytest

from backend.logging import structured
from backend.logging.context import bind_request_id, reset_request_id
from backend.logging.redaction import REDACTED, mask_email, redact, redact_text
from backend.logging.structured import ConsoleFormatter, JsonFormatter, configure_logging
from backend.logging.throttle import LogThrottle
from backend.tests.conftest import make_settings

pytestmark = pytest.mark.usefixtures("logging_state")

API_KEY = "sk-or-v1-" + "a" * 32


def record(message: str = "event_name", **extra: object) -> logging.LogRecord:
    entry = logging.LogRecord("backend.test", logging.WARNING, __file__, 1, message, None, None)
    entry.__dict__.update(extra)
    return entry


@pytest.mark.parametrize(
    ("text", "kept", "hidden"),
    [
        ("postgresql+psycopg://rag:s3cret@db:5432/rag", "@db:5432/rag", "s3cret"),
        ("GET https://api.test/v1?api_key=abc123&page=2", "page=2", "abc123"),
        ("header Bearer abcdef123456 sent", "header Bearer", "abcdef123456"),
        (f"OpenAI said: Incorrect API key provided: {API_KEY}", "Incorrect API key", API_KEY),
        ("[SQL: SELECT 1]\n[parameters: {'email': 'x@y.co'}]", "[SQL: SELECT 1]", "x@y.co"),
        ("login by riandra@weaveward.com failed", "r***@weaveward.com", "riandra@"),
        ("call +62 812-3456-7890 or 081234567890", "call", "3456"),
    ],
)
def test_secrets_and_personal_data_are_redacted(text: str, kept: str, hidden: str) -> None:
    redacted = redact_text(text)
    assert kept in redacted and hidden not in redacted


def test_ordinary_values_are_left_alone() -> None:
    text = (
        "request 550e8400-e29b-41d4-a716-446655440000 took 0.0123456789 s "
        "at 2026-10-12T08:00:00+00:00 (PMK 168/2023)"
    )
    assert redact_text(text) == text


def test_sensitive_keys_are_redacted_at_any_depth() -> None:
    value = {
        "headers": {"Authorization": "Bearer x", "Cookie": "rf_session=abc", "accept": "json"},
        "openrouter_api_key": "k", "password": "p", "usage": {"prompt_tokens": 3}, "regulation_key": "UU:7:2021",
        "items": [{"access_token": "t"}], "secret": None,
    }
    assert redact(value) == {
        "headers": {"Authorization": REDACTED, "Cookie": REDACTED, "accept": "json"},
        "openrouter_api_key": REDACTED, "password": REDACTED, "usage": {"prompt_tokens": 3},
        "regulation_key": "UU:7:2021", "items": [{"access_token": REDACTED}], "secret": None,
    }


def test_mask_email() -> None:
    assert mask_email("Admin@Example.com") == "A***@Example.com"
    assert mask_email("not-an-email") == "***" and mask_email(None) is None


def test_json_line_carries_identity_request_id_and_redacted_extras() -> None:
    configure_logging(make_settings(app_version="9.9.9", log_format="json"))
    token = bind_request_id("req-123")
    try:
        line = JsonFormatter().format(record(detail=f"key {API_KEY}", email="a.user@example.com", taskName="t"))
    finally:
        reset_request_id(token)
    payload = json.loads(line)
    assert payload["event"] == "event_name" and payload["level"] == "WARNING"
    assert payload["service"] == structured.SERVICE_NAME and payload["env"] == "test"
    assert payload["version"] and payload["request_id"] == "req-123"
    assert API_KEY not in line and payload["email"] == "a***@example.com" and "taskName" not in payload


def test_exception_text_is_redacted() -> None:
    try:
        raise RuntimeError("could not connect to postgresql://rag:hunter2@db/rag")
    except RuntimeError:
        line = JsonFormatter().format(logging.LogRecord("x", logging.ERROR, __file__, 1, "boom", None, sys.exc_info()))
    assert "hunter2" not in line and "RuntimeError" in json.loads(line)["exception"]


def test_console_line_is_readable() -> None:
    line = ConsoleFormatter().format(record("request_completed", status_code=200, path="/api/x"))
    head = line.splitlines()[0]
    assert "WARNING" in head and "request_completed" in head
    assert "status_code=200" in head and "path=/api/x" in head and "logger=backend.test" in head


def test_configure_logging_levels_and_server_loggers() -> None:
    configure_logging(make_settings(log_level="", app_env="development"))
    root = logging.getLogger()
    assert root.level == logging.DEBUG and isinstance(root.handlers[0].formatter, ConsoleFormatter)
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("uvicorn").propagate and not logging.getLogger("uvicorn").handlers
    assert logging.getLogger("uvicorn.access").disabled

    configure_logging(make_settings(log_level="ERROR", app_env="test", log_format="json"))
    assert logging.getLogger().level == logging.ERROR and logging.getLogger("httpx").level == logging.ERROR
    assert isinstance(logging.getLogger().handlers[0].formatter, JsonFormatter)


def test_throttle_lets_one_line_through_per_interval() -> None:
    now = [0.0]
    throttle = LogThrottle(60.0, clock=lambda: now[0])
    assert throttle.check("a") == 0
    assert throttle.check("a") is None and throttle.check("a") is None
    assert throttle.check("b") == 0
    now[0] = 61.0
    assert throttle.check("a") == 2
