import time

from fastapi import APIRouter, Depends, Query

from backend.api.dependencies import get_container
from backend.auth.dependencies import CurrentUser, get_current_user
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.container import Container
from backend.core.errors import AppError
from backend.domains import DOMAINS
from backend.ingestion import status as st
from backend.rag.citations import open_url
from backend.rag.service import quota_free_mode
from backend.retrieval.query_understanding import analyze_query
from backend.retrieval.types import RetrievalFilters
from backend.schemas.api import SearchHit, SearchResponse, SearchResultDocument

router = APIRouter(tags=["search"])


@router.get("/search", response_model=SearchResponse)
async def search(
    q: str = Query(min_length=1, max_length=500),
    domain: str | None = None,
    source: list[str] | None = Query(default=None),
    document_type: list[str] | None = Query(default=None),
    status: list[str] | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    _user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> SearchResponse:
    """Hybrid resource search (no LLM): documents ranked by their best matching passages.

    Without ``domain`` the query's words choose it, as in the chat (the response names it)."""
    if domain is not None and domain not in DOMAINS:
        raise AppError(messages.UNKNOWN_DOMAIN.format(domain=domain), code=codes.INVALID_DOMAIN, status_code=422)
    started = time.perf_counter()
    result = await container.retrieval.retrieve_question(
        q,
        requested_domain=domain,
        filters=RetrievalFilters(sources=source or [], document_types=document_type or [], statuses=status or []),
        planner_mode=quota_free_mode(container.settings.query_planner_mode),  # search never calls an LLM
        use_reranker=False,
    )
    analysis = result.analysis or analyze_query(q, domain=result.domain_used)
    grouped: dict = {}
    for candidate in result.candidates:
        # The same regulation can come from several official sources; show it once.
        group_key = candidate.regulation_key or candidate.document_id
        entry = grouped.get(group_key)
        if entry is not None and entry.document_id != candidate.document_id:
            continue
        if entry is None:
            if len(grouped) >= limit:
                continue
            entry = grouped[group_key] = SearchResultDocument(
                document_id=candidate.document_id,
                title=candidate.title,
                document_number=candidate.document_number,
                document_type=candidate.document_type,
                source=candidate.source_key,
                source_name=candidate.source_name,
                issuer=candidate.issuer,
                status=candidate.status,
                status_label=st.label(candidate.status),
                effective_date=candidate.effective_date,
                enactment_date=candidate.enactment_date,
                url=candidate.url,
                document_url=candidate.document_url,
                score=round(candidate.score, 4),
                hits=[],
            )
        if len(entry.hits) < 3:
            entry.hits.append(
                SearchHit(
                    chunk_id=candidate.chunk_id,
                    location=candidate.location,
                    page_start=candidate.page_start,
                    page_end=candidate.page_end,
                    snippet=" ".join(candidate.text.split())[:360],
                    score=round(candidate.score, 4),
                    open_url=open_url(candidate),
                )
            )
    return SearchResponse(
        query=q,
        domain=result.domain_used,
        analysis=analysis.to_dict(),
        results=list(grouped.values()),
        total_candidates=len(result.candidates),
        took_ms=round((time.perf_counter() - started) * 1000, 1),
    )
