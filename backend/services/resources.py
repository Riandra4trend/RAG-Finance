"""Resource (document) browsing: filters, facets, detail, chunks, sources."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.core import messages
from backend.core.errors import NotFoundError
from backend.db.models import Document, DocumentChunk, DocumentRelation, IngestionError, Source
from backend.ingestion import status as st

SORTS = {
    "updated": Document.updated_at.desc(),
    "newest": Document.enactment_date.desc().nulls_last(),
    "oldest": Document.enactment_date.asc().nulls_last(),
    "title": Document.title.asc(),
    "effective": Document.effective_date.desc().nulls_last(),
}
CRAWL_STATUS_LABELS = {
    "pending": "Pending",
    "processing": "Processing",
    "completed": "Indexed",
    "failed": "Failed",
    "skipped": "Skipped",
    "removed": "Removed from source",
}


@dataclass
class ResourceFilters:
    q: str | None = None
    domain: str | None = None
    sources: list[str] | None = None
    document_types: list[str] | None = None
    statuses: list[str] | None = None
    crawl_statuses: list[str] | None = None
    year_from: int | None = None
    year_to: int | None = None


def _apply_filters(statement: Select, filters: ResourceFilters) -> Select:
    if filters.q:
        pattern = f"%{filters.q.strip()}%"
        statement = statement.where(
            or_(
                Document.title.ilike(pattern),
                Document.document_number.ilike(pattern),
                Document.subject.ilike(pattern),
                Document.regulation_key.ilike(pattern.replace(" ", "")),
            )
        )
    if filters.domain:
        statement = statement.where(Document.domain == filters.domain)
    if filters.sources:
        statement = statement.where(Source.key.in_(filters.sources))
    if filters.document_types:
        statement = statement.where(Document.document_type.in_(filters.document_types))
    if filters.statuses:
        statement = statement.where(Document.status.in_(filters.statuses))
    if filters.crawl_statuses:
        statement = statement.where(Document.crawl_status.in_(filters.crawl_statuses))
    if filters.year_from is not None:
        statement = statement.where(Document.year >= filters.year_from)
    if filters.year_to is not None:
        statement = statement.where(Document.year <= filters.year_to)
    return statement


# Admin-only tags: the uploading administrator's email.
ADMIN_ONLY_TAGS = frozenset({"uploaded_by"})


def resource_dict(document: Document, source: Source, *, admin: bool = True) -> dict[str, Any]:
    tags = document.tags or {}
    return {
        "id": document.id,
        "source": source.key,
        "source_name": source.name,
        "source_type": source.source_type,
        "domain": document.domain,
        "title": document.title,
        "subject": document.subject,
        "document_number": document.document_number,
        "document_type": document.document_type,
        "regulation_type": document.regulation_type,
        "regulation_key": document.regulation_key,
        "issuer": document.issuer,
        "year": document.year,
        "publication_date": document.publication_date,
        "enactment_date": document.enactment_date,
        "promulgation_date": document.promulgation_date,
        "effective_date": document.effective_date,
        "status": document.status,
        "status_label": st.label(document.status),
        "status_basis": document.status_basis,
        "url": document.url,
        "document_url": document.document_url,
        "language": document.language,
        "crawl_status": document.crawl_status,
        # Operator detail (a provider's reply, a configuration name): administrators only.
        "processing_error": document.processing_error if admin else None,
        "chunk_count": document.chunk_count,
        "version_count": document.version_count,
        "tags": tags if admin else {key: value for key, value in tags.items() if key not in ADMIN_ONLY_TAGS},
        "last_crawled_at": document.last_crawled_at,
        "last_processed_at": document.last_processed_at,
        "updated_at": document.updated_at,
    }


async def list_resources(
    session: AsyncSession, filters: ResourceFilters, *, page: int, page_size: int, sort: str, admin: bool = True
) -> tuple[list[dict[str, Any]], int]:
    base = select(Document, Source).join(Source, Source.id == Document.source_id)
    base = _apply_filters(base, filters)
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    rows = await session.execute(
        base.order_by(SORTS.get(sort, SORTS["updated"]), Document.id).offset((page - 1) * page_size).limit(page_size)
    )
    return [resource_dict(document, source, admin=admin) for document, source in rows.all()], int(total or 0)


async def facets(session: AsyncSession, filters: ResourceFilters) -> dict[str, list[dict[str, Any]]]:
    async def group(column, label_fn=None) -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
        statement = select(column, func.count(Document.id)).select_from(Document).join(Source, Source.id == Document.source_id)
        statement = _apply_filters(statement, ResourceFilters(domain=filters.domain))
        rows = await session.execute(statement.where(column.is_not(None)).group_by(column).order_by(func.count(Document.id).desc()))
        return [
            {"value": str(value), "label": label_fn(value) if label_fn else str(value), "count": int(count)}
            for value, count in rows.all()
        ]

    source_names = {row.key: row.name for row in (await session.execute(select(Source))).scalars()}
    years = await group(Document.year)
    years.sort(key=lambda item: item["value"], reverse=True)
    return {
        "sources": await group(Source.key, lambda key: source_names.get(key, key)),
        "domains": await group(Document.domain, lambda key: {"finance": "Finance / Keuangan", "tax": "Tax / Perpajakan"}.get(key, key)),
        "document_types": await group(Document.document_type),
        "statuses": await group(Document.status, st.label),
        "crawl_statuses": await group(Document.crawl_status, lambda key: CRAWL_STATUS_LABELS.get(key, key)),
        "years": years[:60],
    }


async def resource_detail(session: AsyncSession, document_id: uuid.UUID, *, admin: bool = True) -> dict[str, Any]:
    document = await session.get(
        Document, document_id, options=[selectinload(Document.source), selectinload(Document.versions)]
    )
    if document is None:
        raise NotFoundError(messages.RESOURCE_NOT_FOUND)
    data = resource_dict(document, document.source, admin=admin)
    outgoing = (
        await session.execute(select(DocumentRelation).where(DocumentRelation.document_id == document_id))
    ).scalars().all()
    incoming = (
        await session.execute(
            select(DocumentRelation, Document.document_number, Document.title)
            .join(Document, Document.id == DocumentRelation.document_id)
            .where(DocumentRelation.target_document_id == document_id)
        )
    ).all()
    outgoing_labels = {
        "amends": "Mengubah", "revokes": "Mencabut", "partially_revokes": "Mencabut sebagian",
        "amended_by": "Diubah oleh", "revoked_by": "Dicabut oleh", "related": "Peraturan terkait",
        "legal_basis": "Dasar hukum",
    }
    incoming_labels = {"amends": "Diubah oleh", "revokes": "Dicabut oleh", "partially_revokes": "Dicabut sebagian oleh", "related": "Terkait dengan"}
    relations = [
        {
            "relation": outgoing_labels.get(relation.relation_type, relation.relation_type),
            "relation_type": relation.relation_type,
            "reference": relation.target_reference,
            "target_regulation_key": relation.target_regulation_key,
            "target_document_id": relation.target_document_id,
            "direction": "outgoing",
            "origin": relation.origin,
        }
        for relation in outgoing
    ]
    for relation, number, title in incoming:
        relations.append(
            {
                "relation": incoming_labels.get(relation.relation_type, relation.relation_type),
                "relation_type": relation.relation_type,
                "reference": number or title,
                "target_regulation_key": None,
                "target_document_id": relation.document_id,
                "direction": "incoming",
                "origin": relation.origin,
            }
        )
    errors = (
        await session.execute(
            select(IngestionError)
            .where(IngestionError.document_id == document_id)
            .order_by(IngestionError.created_at.desc())
            .limit(10)
        )
    ).scalars().all()
    data.update(
        {
            "summary": document.summary,
            "key_topics": document.key_topics or [],
            "important_articles": document.important_articles or [],
            # Raw crawler/upload metadata (storage paths and hashes) is for administrators only.
            "source_metadata": (document.source_metadata or {}) if admin else {},
            "versions": sorted(document.versions, key=lambda version: version.version_number, reverse=True),
            "relations": relations,
            "recent_errors": [
                {
                    "stage": error.stage,
                    "error_type": error.error_type,
                    "message": error.message,
                    "suggested_action": error.suggested_action,
                    "created_at": error.created_at.isoformat(),
                }
                for error in errors
            ],
        }
    )
    return data


async def resource_chunks(
    session: AsyncSession, document_id: uuid.UUID, *, page: int, page_size: int, q: str | None = None
) -> tuple[list[DocumentChunk], int]:
    statement = select(DocumentChunk).where(DocumentChunk.document_id == document_id)
    if q:
        statement = statement.where(DocumentChunk.text.ilike(f"%{q}%"))
    total = await session.scalar(select(func.count()).select_from(statement.subquery()))
    rows = await session.execute(
        statement.order_by(DocumentChunk.chunk_index).offset((page - 1) * page_size).limit(page_size)
    )
    return list(rows.scalars()), int(total or 0)


async def sources_with_stats(session: AsyncSession) -> list[dict[str, Any]]:
    stats = (
        select(
            Document.source_id,
            func.count(Document.id).label("documents"),
            func.count(Document.id).filter(Document.crawl_status == "completed").label("indexed"),
            func.count(Document.id).filter(Document.crawl_status == "failed").label("failed"),
            func.coalesce(func.sum(Document.chunk_count), 0).label("chunks"),
        )
        .group_by(Document.source_id)
        .subquery()
    )
    rows = await session.execute(
        select(Source, stats.c.documents, stats.c.indexed, stats.c.failed, stats.c.chunks)
        .outerjoin(stats, stats.c.source_id == Source.id)
        .order_by(Source.domain, Source.key)
    )
    result = []
    for source, documents, indexed, failed, chunks in rows.all():
        result.append(
            {
                "key": source.key,
                "name": source.name,
                "issuer": source.issuer,
                "domain": source.domain,
                "source_type": source.source_type,
                "authority_score": source.authority_score,
                "base_url": source.base_url,
                "description": source.description,
                "enabled": source.enabled,
                "crawl_status": source.crawl_status,
                "last_crawled_at": source.last_crawled_at,
                "last_success_at": source.last_success_at,
                "last_error": source.last_error,
                "last_discovered_count": source.last_discovered_count,
                "document_count": int(documents or 0),
                "indexed_count": int(indexed or 0),
                "failed_count": int(failed or 0),
                "chunk_count": int(chunks or 0),
            }
        )
    return result
