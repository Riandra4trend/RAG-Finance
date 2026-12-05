import asyncio
import re
from datetime import date

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy import select

from backend.api.dependencies import get_container
from backend.auth.dependencies import CurrentUser, require_admin
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.container import Container
from backend.core.errors import AppError
from backend.db.models import Document, Source
from backend.domains import DOMAINS
from backend.ingestion import repository
from backend.ingestion import status as st
from backend.ingestion.legal_metadata import parse_identity
from backend.ingestion.validation import validate_document
from backend.schemas.api import UploadResponse
from backend.sources.upload import OFFICIAL_UPLOAD_AUTHORITY

router = APIRouter(prefix="/documents", tags=["documents"])
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")
UPLOADER_STATUS_BASIS = "Ditetapkan oleh pengunggah (administrator)"


@router.post("/upload", response_model=UploadResponse, status_code=202)
async def upload_document(
    file: UploadFile = File(...),
    domain: str = Form(...),
    title: str | None = Form(default=None, max_length=500),
    document_number: str | None = Form(default=None, max_length=255),
    document_type: str | None = Form(default=None, max_length=64),
    issuer: str | None = Form(default=None, max_length=255),
    official_url: str | None = Form(default=None, max_length=2000),
    is_official_copy: bool = Form(default=False),
    status: str = Form(default=st.UNKNOWN),
    effective_date: date | None = Form(default=None),
    user: CurrentUser = Depends(require_admin),
    container: Container = Depends(get_container),
) -> UploadResponse:
    settings = container.settings
    if domain not in DOMAINS:
        raise AppError(messages.UNKNOWN_DOMAIN.format(domain=domain), code=codes.INVALID_DOMAIN, status_code=422)
    if status not in st.ALL_STATUSES:
        raise AppError(messages.INVALID_STATUS, code=codes.INVALID_STATUS, status_code=422)
    if official_url and not re.match(r"^https?://[^\s]+$", official_url):
        raise AppError(messages.INVALID_OFFICIAL_URL, code=codes.INVALID_URL, status_code=422)

    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    filename = _SAFE_NAME.sub("_", file.filename or "document")[:200]
    detected = validate_document(
        data, filename=filename, max_bytes=max_bytes, allowed_extensions=settings.allowed_upload_extensions
    )
    digest, path = await asyncio.to_thread(container.storage.save, data, detected.kind)

    async with container.database.session() as session:
        sources = await repository.sync_sources(session, settings)
        source: Source = sources[f"upload_{domain}"]
        existing = await session.scalar(
            select(Document).where(Document.source_id == source.id, Document.external_id == digest)
        )
        if existing is not None and existing.crawl_status in {"completed", "processing", "pending"}:
            return UploadResponse(
                document_id=existing.id, job_id=None, duplicate=True,
                message=messages.UPLOAD_DUPLICATE,
            )
        identity = parse_identity(document_number, document_type) if document_number else None
        document = existing or Document(source_id=source.id, external_id=digest, domain=domain, title=title or filename)
        document.title = title or document.title or filename
        document.document_number = document_number or (identity.label if identity else None)
        document.document_type = (identity.doc_type if identity else None) or document_type
        document.issuer = issuer
        document.url = official_url
        document.status = status
        # Shown to every user (and in citations): who uploaded stays in the admin-only tag below.
        document.status_basis = UPLOADER_STATUS_BASIS if status != st.UNKNOWN else None
        document.effective_date = effective_date
        document.regulation_key = identity.key if identity else None
        document.crawl_status = "pending"
        document.tags = {"official_copy": is_official_copy, "uploaded_by": user.email}
        document.source_metadata = {
            "upload": {"path": path, "filename": filename, "kind": detected.kind, "size": len(data)},
            "authority": OFFICIAL_UPLOAD_AUTHORITY if is_official_copy else source.authority_score,
        }
        session.add(document)
        await session.commit()
        document_id = document.id

    job = await container.ingestion.create_job("upload", params={"document_id": str(document_id)}, requested_by=user.id)
    container.ingestion.start_in_background(job.id)
    return UploadResponse(document_id=document_id, job_id=job.id, duplicate=False, message=messages.UPLOAD_ACCEPTED)
