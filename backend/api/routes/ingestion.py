import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from backend.api.dependencies import get_container
from backend.auth.dependencies import CurrentUser, require_admin
from backend.core.container import Container
from backend.core.errors import ConflictError, NotFoundError
from backend.db.models import Document, IngestionError, IngestionJob
from backend.schemas.api import IngestionErrorOut, IngestionRequest, JobDetail, JobOut
from backend.services.admin import job_dict, vector_index_status

router = APIRouter(prefix="/ingestion", tags=["ingestion"])


def _params(body: IngestionRequest) -> dict:
    return {key: value for key, value in body.model_dump().items() if value not in (None, False, [], "")}


async def _start(container: Container, job_type: str, params: dict, user: CurrentUser) -> JobOut:
    job = await container.ingestion.create_job(job_type, params=params, requested_by=user.id)
    container.ingestion.start_in_background(job.id)
    return JobOut(**job_dict(job))


@router.post("/initialize", response_model=JobOut, status_code=202)
async def initialize(
    body: IngestionRequest, user: CurrentUser = Depends(require_admin), container: Container = Depends(get_container)
) -> JobOut:
    """Full crawl of every enabled source and first-time indexing."""
    async with container.database.session() as session:
        status = await vector_index_status(session, container)
    if status["initialized"] and not body.force:
        raise ConflictError(
            "The vector database is already initialized.",
            suggested_action="Use Update Vector DB for incremental synchronisation.",
        )
    return await _start(container, "initialize", _params(body), user)


@router.post("/update", response_model=JobOut, status_code=202)
async def update(
    body: IngestionRequest, user: CurrentUser = Depends(require_admin), container: Container = Depends(get_container)
) -> JobOut:
    """Incremental sync: new/changed documents only; re-embeds after a model change."""
    return await _start(container, "update", _params(body), user)


@router.post("/retry-failed", response_model=JobOut, status_code=202)
async def retry_failed(user: CurrentUser = Depends(require_admin), container: Container = Depends(get_container)) -> JobOut:
    return await _start(container, "retry_failed", {}, user)


@router.post("/reindex", response_model=JobOut, status_code=202)
async def reindex(user: CurrentUser = Depends(require_admin), container: Container = Depends(get_container)) -> JobOut:
    """Embed every chunk that lacks a vector for the active embedding model."""
    return await _start(container, "reindex", {}, user)


@router.get("/jobs", response_model=list[JobOut])
async def list_jobs(
    limit: int = Query(default=20, ge=1, le=100),
    _user: CurrentUser = Depends(require_admin),
    container: Container = Depends(get_container),
) -> list[JobOut]:
    async with container.database.session() as session:
        jobs = (await session.execute(select(IngestionJob).order_by(IngestionJob.created_at.desc()).limit(limit))).scalars()
        return [JobOut(**job_dict(job)) for job in jobs]


async def _errors(container: Container, *, job_id: uuid.UUID | None, limit: int) -> list[IngestionErrorOut]:
    async with container.database.session() as session:
        statement = (
            select(IngestionError, Document.title)
            .outerjoin(Document, Document.id == IngestionError.document_id)
            .order_by(IngestionError.created_at.desc())
            .limit(limit)
        )
        if job_id:
            statement = statement.where(IngestionError.job_id == job_id)
        rows = (await session.execute(statement)).all()
    return [
        IngestionErrorOut(
            id=error.id, job_id=error.job_id, document_id=error.document_id, document_title=title,
            source_key=error.source_key, stage=error.stage, error_type=error.error_type, message=error.message,
            suggested_action=error.suggested_action, url=error.url, created_at=error.created_at,
        )
        for error, title in rows
    ]


@router.get("/status/{job_id}", response_model=JobDetail)
async def job_status(
    job_id: uuid.UUID, _user: CurrentUser = Depends(require_admin), container: Container = Depends(get_container)
) -> JobDetail:
    async with container.database.session() as session:
        job = await session.get(IngestionJob, job_id)
    if job is None:
        raise NotFoundError("Ingestion job not found.")
    return JobDetail(**job_dict(job), errors=await _errors(container, job_id=job_id, limit=200))


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
async def cancel_job(
    job_id: uuid.UUID, _user: CurrentUser = Depends(require_admin), container: Container = Depends(get_container)
) -> JobOut:
    job = await container.ingestion.request_cancel(job_id)
    return JobOut(**job_dict(job))


@router.get("/errors", response_model=list[IngestionErrorOut])
async def list_errors(
    job_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _user: CurrentUser = Depends(require_admin),
    container: Container = Depends(get_container),
) -> list[IngestionErrorOut]:
    return await _errors(container, job_id=job_id, limit=limit)
