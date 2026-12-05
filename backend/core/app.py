import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.router import api_router, root_router
from backend.auth.service import bootstrap_admin
from backend.config.settings import Settings, get_settings
from backend.core.container import Container, build_container
from backend.core.exception_handlers import register_exception_handlers
from backend.core.middleware import REQUEST_ID_HEADER, RESPONSE_TIME_HEADER, request_context_middleware
from backend.ingestion import repository
from backend.logging.structured import configure_logging
from backend.retrieval.vector_index import VectorIndexSpec, ensure_vector_index

logger = logging.getLogger(__name__)


async def _startup(container: Container) -> None:
    settings = container.settings
    try:
        await container.database.ping()
    except Exception:
        logger.exception(
            "database_unavailable",
            extra={"detail": "Start PostgreSQL (docker compose up -d db) and run the migrations."},
        )
        return
    try:
        async with container.database.session() as session:
            await repository.sync_sources(session, settings)
            await bootstrap_admin(session, settings)
            await ensure_vector_index(
                session,
                spec=VectorIndexSpec(container.embedder.model_key, container.embedder.dimension),
                provider=container.embedder.provider,
                model=container.embedder.model,
            )
            await session.commit()
        interrupted = await container.ingestion.mark_interrupted_jobs()
        if interrupted:
            logger.warning("ingestion_jobs_interrupted", extra={"count": interrupted})
        container.ingestion.schedule_stale_check()
        load_models = getattr(container.llm, "catalog", None)
        if load_models is not None:  # the chat models (keys from .env and Settings)
            await load_models()
    except Exception:
        logger.exception("startup_tasks_failed", extra={"detail": "Have the migrations been applied?"})
    if not settings.auth_enabled:
        logger.warning("auth_disabled", extra={"detail": "AUTH_ENABLED=false: every request is a local admin."})


def _warm_up_embeddings(container: Container) -> threading.Thread | None:
    """Load a local embedding model in the background (the first start downloads it), so the
    first question does not wait for it. Never blocks or fails the start-up."""
    warm_up = getattr(container.embedder, "warm_up", None)
    if container.settings.embedding_provider != "fastembed" or warm_up is None:
        return None
    try:
        return warm_up()
    except Exception:
        logger.exception("embedding_warm_up_failed")
        return None


def create_app(settings: Settings | None = None, *, container: Container | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.container = container or build_container(settings)
        _warm_up_embeddings(app.state.container)
        await _startup(app.state.container)
        yield
        await app.state.container.database.dispose()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url=None,
    )
    # The last middleware added is the outermost: CORS wraps the request middleware, so the error
    # envelope it returns for an unexpected exception still carries the CORS headers the browser needs.
    app.middleware("http")(request_context_middleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", REQUEST_ID_HEADER],
        expose_headers=[REQUEST_ID_HEADER, RESPONSE_TIME_HEADER],
    )
    register_exception_handlers(app)
    app.include_router(root_router)
    app.include_router(api_router, prefix=settings.api_prefix)
    return app
