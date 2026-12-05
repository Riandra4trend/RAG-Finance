import json
import logging
from collections.abc import AsyncIterator
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from backend.api.routes import health
from backend.config.settings import get_settings
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.app import create_app
from backend.core.errors import ConflictError
from backend.logging.structured import JsonFormatter
from backend.logging.throttle import LogThrottle
from backend.tests.conftest import make_settings

pytestmark = pytest.mark.usefixtures("logging_state")

ORIGIN = "http://localhost:3010"
SECRET_TEXT = "password authentication failed for postgresql://rag:hunter2@db:5432/rag"


class Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.setFormatter(JsonFormatter())
        self.lines: list[dict] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(json.loads(self.format(record)))

    def named(self, event: str) -> list[dict]:
        return [line for line in self.lines if line["event"] == event]


class FailingDatabase:
    async def ping(self) -> bool:
        raise ConnectionRefusedError(SECRET_TEXT)


class Item(BaseModel):
    name: str


async def boom() -> None:
    raise RuntimeError(SECRET_TEXT)


async def conflict() -> None:
    raise ConflictError("Already there.")


async def echo(item: Item) -> Item:
    return item


@pytest.fixture
def lines() -> Lines:
    return Lines()


@pytest.fixture
async def client(lines: Lines, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    settings = make_settings(cors_origins=[ORIGIN], log_level="DEBUG")
    app: FastAPI = create_app(settings, container=SimpleNamespace())
    app.state.container = SimpleNamespace(settings=settings, database=FailingDatabase())
    app.dependency_overrides[get_settings] = lambda: settings
    app.add_api_route("/boom", boom)
    app.add_api_route("/conflict", conflict)
    app.add_api_route("/echo", echo, methods=["POST"])
    logging.getLogger().addHandler(lines)
    monkeypatch.setattr(health, "_readiness_failures", LogThrottle(60.0))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http:
        yield http


async def test_unexpected_error_is_an_envelope_with_cors_and_one_log_line(
    client: httpx.AsyncClient, lines: Lines
) -> None:
    response = await client.get("/boom", headers={"Origin": ORIGIN})
    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == codes.INTERNAL_ERROR and error["message"] == messages.INTERNAL_ERROR
    assert error["request_id"] == response.headers["x-request-id"]
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["x-robots-tag"] == "noindex, nofollow"
    assert "hunter2" not in response.text and "RuntimeError" not in response.text
    [logged] = lines.named("unhandled_exception")
    assert logged["request_id"] == error["request_id"] and logged["level"] == "ERROR"
    assert "RuntimeError" in logged["exception"] and "hunter2" not in json.dumps(logged)
    [request_line] = lines.named("request_completed")
    assert request_line["status_code"] == 500 and request_line["request_id"] == error["request_id"]


async def test_expected_errors_keep_their_status_and_code(client: httpx.AsyncClient) -> None:
    conflict_response = await client.get("/conflict")
    assert conflict_response.status_code == 409 and conflict_response.json()["error"]["code"] == codes.CONFLICT
    missing = await client.get("/nope")
    assert missing.status_code == 404
    assert missing.json()["error"] == {
        "code": codes.NOT_FOUND, "message": messages.NOT_FOUND, "request_id": missing.headers["x-request-id"],
    }
    invalid = await client.post("/echo", json={})
    error = invalid.json()["error"]
    assert invalid.status_code == 422 and error["code"] == codes.VALIDATION_ERROR
    assert error["details"]["errors"][0]["field"] == "name"


async def test_request_id_is_reused_only_when_safe(client: httpx.AsyncClient) -> None:
    reused = await client.get("/health", headers={"X-Request-ID": "web-1a2b.3c:4d_5e"})
    assert reused.headers["x-request-id"] == "web-1a2b.3c:4d_5e"
    replaced = await client.get("/health", headers={"X-Request-ID": "bad id with spaces"})
    assert replaced.headers["x-request-id"] != "bad id with spaces" and len(replaced.headers["x-request-id"]) == 32


async def test_readiness_hides_the_cause_and_logs_it_once(client: httpx.AsyncClient, lines: Lines) -> None:
    first = await client.get("/health/ready")
    second = await client.get("/api/health/ready")
    assert first.status_code == second.status_code == 503
    body = first.json()
    assert body["status"] == "unavailable" and body["database"] == "unavailable"
    assert body["error"]["code"] == codes.SERVICE_UNAVAILABLE
    assert body["error"]["message"] == messages.READINESS_UNAVAILABLE
    assert "hunter2" not in first.text and "5432" not in first.text
    [logged] = lines.named("readiness_check_failed")
    assert "ConnectionRefusedError" in logged["exception"] and "hunter2" not in logged["exception"]


async def test_probes_are_quiet_and_robots_disallow_everything(client: httpx.AsyncClient, lines: Lines) -> None:
    assert (await client.get("/health")).json()["status"] == "ok"
    robots = await client.get("/robots.txt")
    assert robots.status_code == 200 and "Disallow: /" in robots.text
    levels = {line["path"]: line["level"] for line in lines.named("request_completed")}
    assert levels == {"/health": "DEBUG", "/robots.txt": "INFO"}
