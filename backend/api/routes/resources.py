import mimetypes
import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from backend.api.dependencies import get_container
from backend.auth.dependencies import CurrentUser, get_current_user
from backend.core.container import Container
from backend.core.errors import NotFoundError
from backend.db.models import Document, DocumentVersion
from backend.schemas.api import ChunkOut, ChunkPage, ResourceDetail, ResourceFacets, ResourcePage, SourceOut
from backend.services import resources as service

router = APIRouter(tags=["resources"])
# Stored copies a browser may open inline (see resource_file).
_INLINE_MEDIA_TYPES = frozenset({"application/pdf", "text/plain"})


def _filters(
    q: str | None = Query(default=None, max_length=200),
    domain: str | None = None,
    source: list[str] | None = Query(default=None),
    document_type: list[str] | None = Query(default=None),
    status: list[str] | None = Query(default=None),
    crawl_status: list[str] | None = Query(default=None),
    year_from: int | None = Query(default=None, ge=1945, le=2100),
    year_to: int | None = Query(default=None, ge=1945, le=2100),
) -> service.ResourceFilters:
    return service.ResourceFilters(
        q=q, domain=domain, sources=source, document_types=document_type, statuses=status,
        crawl_statuses=crawl_status, year_from=year_from, year_to=year_to,
    )


@router.get("/resources", response_model=ResourcePage)
async def list_resources(
    filters: service.ResourceFilters = Depends(_filters),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    sort: str = Query(default="newest"),
    user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> ResourcePage:
    async with container.database.session() as session:
        items, total = await service.list_resources(
            session, filters, page=page, page_size=page_size, sort=sort, admin=user.is_admin
        )
    return ResourcePage(items=items, total=total, page=page, page_size=page_size)


@router.get("/resources/facets", response_model=ResourceFacets)
async def resource_facets(
    domain: str | None = None,
    _user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> ResourceFacets:
    async with container.database.session() as session:
        return ResourceFacets(**await service.facets(session, service.ResourceFilters(domain=domain)))


@router.get("/resources/{document_id}", response_model=ResourceDetail)
async def resource_detail(
    document_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> ResourceDetail:
    async with container.database.session() as session:
        return ResourceDetail(**await service.resource_detail(session, document_id, admin=user.is_admin))


@router.get("/resources/{document_id}/chunks", response_model=ChunkPage)
async def resource_chunks(
    document_id: uuid.UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    q: str | None = Query(default=None, max_length=200),
    _user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> ChunkPage:
    async with container.database.session() as session:
        chunks, total = await service.resource_chunks(session, document_id, page=page, page_size=page_size, q=q)
    return ChunkPage(items=[ChunkOut.model_validate(chunk) for chunk in chunks], total=total, page=page, page_size=page_size)


@router.get("/resources/{document_id}/file")
async def resource_file(
    document_id: uuid.UUID,
    index: int = Query(default=0, ge=0),
    _user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> FileResponse:
    """Serve a stored copy (uploads, or downloads when STORAGE_RETAIN_DOWNLOADS=true)."""
    async with container.database.session() as session:
        document = await session.get(Document, document_id)
        version = await session.get(DocumentVersion, document.latest_version_id) if document and document.latest_version_id else None
    files = version.files if version else []
    entry = next((item for item in files if item.get("index") == index), None)
    if not entry or not entry.get("path") or not container.storage.exists(entry["path"]):
        raise NotFoundError("No stored copy of this file. Open the official source link instead.")
    path = container.storage.resolve(entry["path"])
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    filename = entry.get("filename") or path.name
    # Stored HTML is third-party markup (official pages, uploads): opened inline it would run its
    # scripts on this origin with the session cookie. Only PDF and plain text open in the browser.
    inline = media_type in _INLINE_MEDIA_TYPES
    response = FileResponse(
        path, media_type=media_type, filename=filename, content_disposition_type="inline" if inline else "attachment"
    )
    if media_type != "application/pdf":  # a sandboxed document cannot use the browser's PDF viewer
        response.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return response


@router.get("/sources", response_model=list[SourceOut])
async def list_sources(
    _user: CurrentUser = Depends(get_current_user), container: Container = Depends(get_container)
) -> list[SourceOut]:
    async with container.database.session() as session:
        return [SourceOut(**item) for item in await service.sources_with_stats(session)]
