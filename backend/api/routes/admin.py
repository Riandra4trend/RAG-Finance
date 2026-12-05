import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from backend.api.dependencies import get_container
from backend.auth.dependencies import CurrentUser, require_admin
from backend.core import error_codes as codes
from backend.core import messages as messages_text
from backend.core.container import Container
from backend.core.errors import AppError, NotFoundError
from backend.db.models import RetrievalLog
from backend.domains import DOMAINS
from backend.rag.citations import citation_payload
from backend.rag.service import quota_free_mode
from backend.retrieval.query_understanding import analyze_query
from backend.retrieval.types import RetrievalFilters
from backend.schemas.api import AdminStats, DebugRetrieveRequest, DebugRetrieveResponse, LogDetail, LogPage, LogSummary
from backend.services.admin import admin_stats

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/stats", response_model=AdminStats)
async def stats(_user: CurrentUser = Depends(require_admin), container: Container = Depends(get_container)) -> AdminStats:
    async with container.database.session() as session:
        return AdminStats(**await admin_stats(session, container))


def _summary(log: RetrievalLog) -> dict:
    return {
        "id": log.id, "created_at": log.created_at, "domain": log.domain, "query": log.query,
        "status": log.status, "is_sufficient": log.is_sufficient, "citation_count": log.citation_count,
        "latency_ms": log.latency_ms, "model": log.model, "estimated_cost": log.estimated_cost,
        "warnings": log.warnings or [],
    }


@router.get("/logs", response_model=LogPage)
async def list_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    domain: str | None = None,
    status: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    _user: CurrentUser = Depends(require_admin),
    container: Container = Depends(get_container),
) -> LogPage:
    statement = select(RetrievalLog)
    if domain:
        statement = statement.where(RetrievalLog.domain == domain)
    if status:
        statement = statement.where(RetrievalLog.status == status)
    if q:
        statement = statement.where(RetrievalLog.query.ilike(f"%{q}%"))
    async with container.database.session() as session:
        total = await session.scalar(select(func.count()).select_from(statement.subquery()))
        rows = await session.execute(
            statement.order_by(RetrievalLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
        )
        items = [LogSummary(**_summary(log)) for log in rows.scalars()]
    return LogPage(items=items, total=int(total or 0), page=page, page_size=page_size)


@router.get("/logs/{log_id}", response_model=LogDetail)
async def log_detail(
    log_id: uuid.UUID, _user: CurrentUser = Depends(require_admin), container: Container = Depends(get_container)
) -> LogDetail:
    async with container.database.session() as session:
        log = await session.get(RetrievalLog, log_id)
    if log is None:
        raise NotFoundError(messages_text.LOG_ENTRY_NOT_FOUND)
    return LogDetail(
        **_summary(log),
        user_id=log.user_id, conversation_id=log.conversation_id, message_id=log.message_id,
        retrieval_query=log.retrieval_query, query_analysis=log.query_analysis or {},
        candidates=log.candidates or [], final_context=log.final_context or [], context_tokens=log.context_tokens,
        embedding_model=log.embedding_model, reranker=log.reranker, stage_latency=log.stage_latency or {},
        input_tokens=log.input_tokens, output_tokens=log.output_tokens, cited_chunk_ids=log.cited_chunk_ids or [],
        answer=log.answer, error=log.error,
    )


@router.post("/debug/retrieve", response_model=DebugRetrieveResponse)
async def debug_retrieve(
    body: DebugRetrieveRequest, _user: CurrentUser = Depends(require_admin), container: Container = Depends(get_container)
) -> DebugRetrieveResponse:
    """Run the retrieval pipeline without the answer LLM and return the full trace.

    The LLM query planner runs only with ``use_planner`` (it spends quota); the prompt is the
    one the chat would send first for this retrieval."""
    from datetime import date

    if body.domain is not None and body.domain not in DOMAINS:  # None: routed as in the chat
        raise AppError(
            messages_text.UNKNOWN_DOMAIN.format(domain=body.domain), code=codes.INVALID_DOMAIN, status_code=422
        )
    configured_mode = container.settings.query_planner_mode
    planner_mode = configured_mode if body.use_planner else quota_free_mode(configured_mode)
    result = await container.retrieval.retrieve_question(
        body.query,
        requested_domain=body.domain,
        filters=RetrievalFilters(sources=body.sources),
        planner_complete=container.rag.planner_complete_for(planner_mode),
        planner_mode=planner_mode,
        use_reranker=body.use_reranker,
    )
    analysis = result.analysis or analyze_query(body.query, domain=result.domain_used)
    prompt = None
    if body.include_prompt:
        messages = container.rag.answer_messages(
            question=body.query, analysis=analysis, retrieval=result, history=[], summary=None, today=date.today()
        )
        if messages:
            prompt = "\n\n".join(f"[{message.role}]\n{message.content}" for message in messages)
    return DebugRetrieveResponse(
        trace=result.trace,
        evidence=[citation_payload(item, cited=False) for item in result.evidence],
        prompt=prompt,
        is_sufficient=result.is_sufficient,
    )
