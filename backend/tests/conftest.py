"""Shared fixtures.

Safety first: a long-running ingestion job writes to the ``ragfinance`` database, so the
suite *only* ever talks to ``ragfinance_test``. The process environment is pointed at the
test database before any backend module is imported, so even code paths that fall back
to ``get_settings()`` / ``get_database()`` cannot reach the production database.
"""

import os

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://ragfinance:ragfinance@localhost:5432/ragfinance_test",
)
if not TEST_DATABASE_URL.rsplit("/", 1)[-1].endswith("_test"):
    raise RuntimeError(f"Refusing to run tests against a non-test database: {TEST_DATABASE_URL}")

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["EMBEDDING_PROVIDER"] = "hashing"
os.environ["APP_ENV"] = "test"
os.environ.pop("OPENROUTER_API_KEY", None)
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("EMBEDDING_API_KEY", None)
os.environ.pop("GENERAL_KNOWLEDGE_FALLBACK", None)

import asyncio  # noqa: E402
import uuid  # noqa: E402
from collections.abc import AsyncIterator  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

import pytest  # noqa: E402

from backend.config.settings import Settings, get_settings  # noqa: E402
from backend.models.llm import ChatMessage, LlmResponse, LlmStreamChunk, LlmUsage  # noqa: E402

get_settings.cache_clear()

PSYCOPG_DSN = TEST_DATABASE_URL.replace("postgresql+psycopg://", "postgresql://")
TABLES = (
    "chunk_embeddings", "document_chunks", "document_relations", "document_versions", "documents",
    "ingestion_errors", "ingestion_jobs", "messages", "conversations", "retrieval_logs", "users",
    "embedding_models", "embedding_cache", "sources", "llm_connections", "app_settings",
)


def make_settings(tmp_path: Path | None = None, **overrides: Any) -> Settings:
    """Deterministic, offline settings (never read from the environment or .env)."""
    values: dict[str, Any] = {
        "_env_file": None,
        "app_env": "test",
        "database_url": TEST_DATABASE_URL,
        "database_pool_size": 2,
        "auth_enabled": False,
        "secret_key": "test-secret-key-" + "x" * 32,
        "openrouter_api_key": None,
        "gemini_api_key": None,
        "openrouter_model": "test/model-a",
        "llm_models": ["test/model-b"],
        "embedding_provider": "hashing",
        "embedding_dimension": 256,
        "embedding_api_key": None,
        "reranker_provider": "none",
        "summarizer_provider": "extractive",
        "ocr_provider": "none",
        "query_rewrite_mode": "followup",
        "memory_summary_mode": "extractive",
        "rate_limit_chat_per_minute": 0,
        "rate_limit_login_per_minute": 0,
        "storage_dir": str((tmp_path or Path("/nonexistent-test-storage")) / "files"),
        "crawler_extra_ca_file": None,
        "log_level": "WARNING",
        "ingestion_min_free_disk_mb": 0,
    }
    values.update(overrides)
    return Settings(**values)


def keyed_router(settings: Settings, transport: Any = None) -> Any:
    """The real LLM router with one key, as if added in Settings: the provider of the key set in
    ``settings`` (gemini_api_key / openrouter_api_key), its models, default and fallback models."""
    from backend.llm.connections import Catalog, Endpoint
    from backend.llm.openrouter import OpenRouterClient
    from backend.llm.providers import PROVIDERS, qualify

    client = OpenRouterClient(settings, transport=transport)
    catalog = Catalog()
    api_key = settings.llm_api_key
    if api_key is not None:
        provider = settings.llm_provider
        endpoint = Endpoint(
            provider, str(settings.llm_base_url).rstrip("/"), api_key.get_secret_value(), "test-key",
            PROVIDERS[provider].label,
        )
        catalog.add(endpoint, list(dict.fromkeys([*settings.available_models, *settings.llm_fallback_models])))
        catalog.default_model = qualify(provider, settings.llm_default_model)
        catalog.fallback_models = [qualify(provider, model) for model in dict.fromkeys(settings.llm_fallback_models)]
    client._catalog, client._loaded_at = catalog, float("inf")  # never reloaded from a database
    return client


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


# ---------------------------------------------------------------------------------------
# Fake LLM
# ---------------------------------------------------------------------------------------


@dataclass
class FakeLLM:
    """Stands in for ``OpenRouterClient`` - records calls, never touches the network."""

    answer_chunks: list[str] = field(default_factory=lambda: ["Jawaban [1]."])
    # One list of chunks per stream_chat call (consumed in order); answer_chunks once it is empty.
    answer_script: list[list[str]] = field(default_factory=list)
    completion: str = "pertanyaan mandiri"
    configured: bool = True
    models: list[str] = field(default_factory=lambda: ["test/model-a", "test/model-b"])
    stream_calls: list[list[ChatMessage]] = field(default_factory=list)
    complete_calls: list[list[ChatMessage]] = field(default_factory=list)

    @property
    def is_configured(self) -> bool:
        return self.configured

    # The router's model catalog: every model is an OpenRouter model of the .env key.
    async def model_options(self) -> list[Any]:
        from backend.llm.connections import ModelOption

        if not self.configured:
            return []
        return [ModelOption(f"openrouter:{model}", model, "openrouter", "OpenRouter") for model in self.models]

    async def default_model(self) -> str | None:
        options = await self.model_options()
        return options[0].id if options else None

    async def resolve_model(self, requested: str | None) -> str | None:
        from backend.llm.exceptions import UnknownModelError

        if not requested:
            return await self.default_model()
        for option in await self.model_options():
            if requested in (option.id, option.model):
                return option.id
        raise UnknownModelError(f"Model '{requested}' is not enabled.")

    def invalidate(self) -> None:
        return None

    async def stream_chat(self, messages, *, model=None, temperature=None, max_tokens=None):  # noqa: ANN001
        self.stream_calls.append(list(messages))
        chunks = self.answer_script.pop(0) if self.answer_script else self.answer_chunks
        for chunk in chunks:
            yield LlmStreamChunk(content=chunk, model=model)
        yield LlmStreamChunk(model=model, usage=LlmUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120, cost=0.0012))
        yield LlmStreamChunk(is_done=True)

    async def complete_chat(self, messages, **kwargs: Any) -> LlmResponse:  # noqa: ANN001
        self.complete_calls.append(list(messages))
        return LlmResponse(content=self.completion, model="test/model-a")


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


# ---------------------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------------------


def _db_problem() -> str | None:
    try:
        import psycopg
    except ImportError:  # pragma: no cover
        return "psycopg is not installed"
    try:
        with psycopg.connect(PSYCOPG_DSN, connect_timeout=3) as connection:
            name = connection.execute("SELECT current_database()").fetchone()[0]
            if not name.endswith("_test"):
                return f"connected to {name}, which is not a test database"
            present = connection.execute("SELECT to_regclass('public.alembic_version')").fetchone()[0]
            if present is None:
                return "ragfinance_test is not migrated (run alembic upgrade head against it)"
    except Exception as exc:  # noqa: BLE001
        return f"test database unavailable: {exc}"
    return None


@pytest.fixture(scope="session")
def db_ready() -> None:
    problem = _db_problem()
    if problem:
        pytest.skip(problem)


def truncate_all() -> None:
    import psycopg

    with psycopg.connect(PSYCOPG_DSN) as connection:
        name = connection.execute("SELECT current_database()").fetchone()[0]
        assert name.endswith("_test"), name  # never, ever truncate a real database
        connection.execute(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE")
        connection.commit()


@pytest.fixture
def clean_db(db_ready: None) -> None:
    truncate_all()


@pytest.fixture
async def database(clean_db: None, settings: Settings) -> AsyncIterator[Any]:
    from backend.db.session import Database, set_database

    db = Database(settings)
    set_database(db)
    try:
        yield db
    finally:
        await db.dispose()
        set_database(None)


@pytest.fixture
async def sources(database: Any, settings: Settings) -> dict[str, Any]:
    from backend.ingestion import repository

    async with database.session() as session:
        return await repository.sync_sources(session, settings)


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    from backend.security.rate_limit import rate_limiter

    rate_limiter._events.clear()


@pytest.fixture
def logging_state() -> Any:
    """Restore the logging configuration a test changes (create_app / configure_logging)."""
    import logging

    from backend.logging import structured

    root = logging.getLogger()
    names = [
        *structured.QUIET_LIBRARIES, *structured.SERVER_LOGGERS, structured.ACCESS_LOGGER, structured.SQL_ECHO_LOGGER,
    ]
    saved = {
        name: (logger.level, logger.propagate, list(logger.handlers), logger.disabled)
        for name, logger in ((name, logging.getLogger(name)) for name in names)
    }
    handlers, level = list(root.handlers), root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    for name, (logger_level, propagate, logger_handlers, disabled) in saved.items():
        logger = logging.getLogger(name)
        logger.setLevel(logger_level)
        logger.propagate, logger.handlers[:], logger.disabled = propagate, logger_handlers, disabled
    structured._identity = None


async def drain_background(*services: Any) -> None:
    """Wait for fire-and-forget tasks (conversation summaries) started by a service."""
    for service in services:
        tasks = list(getattr(service, "_background", ()))
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


def new_uuid() -> uuid.UUID:
    return uuid.uuid4()
