"""Database operations for the ingestion pipeline (idempotent by design)."""

import re
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config.settings import Settings
from backend.db.models import (
    Document,
    DocumentRelation,
    IngestionError,
    Source,
    utcnow,
)
from backend.ingestion import status as st
from backend.ingestion.legal_metadata import (
    TYPE_ISSUERS,
    find_regulation_refs,
    is_erratum_number,
    parse_identity,
)
from backend.sources.base import DiscoveredDocument, SourceDefinition
from backend.sources.registry import SOURCES

# Tax categories DJP gives its rules (tags["jenis_pajak"]: PPh, PPN, KUP, ...), and the flag
# on a copy whose categories were taken from another copy of the same regulation.
TAX_TYPES_TAG = "jenis_pajak"
TAX_TYPES_INHERITED_TAG = "jenis_pajak_inherited"
# Categories a regulation's official copy lacks (DJP tags PMK 141/PMK.03/2015, the list of
# "jasa lain" subject to PPh Pasal 23, only KUP and PPN).
TAX_TYPE_CORRECTIONS: dict[str, frozenset[str]] = {
    "PMK:141:2015": frozenset({"PPh"}),
}

# Fields a crawler may set on a document (listing or detail level).
SOURCE_FIELDS = (
    "title",
    "subject",
    "document_number",
    "document_type",
    "regulation_type",
    "issuer",
    "year",
    "publication_date",
    "enactment_date",
    "promulgation_date",
    "effective_date",
    "status",
    "status_basis",
    "url",
    "document_url",
    "summary",
)


async def sync_sources(session: AsyncSession, settings: Settings) -> dict[str, Source]:
    """Upsert every registered source definition; returns rows keyed by source key."""
    for definition in SOURCES.values():
        enabled = definition.crawler_class is None or definition.key in settings.sources_enabled
        statement = insert(Source).values(
            key=definition.key,
            name=definition.name,
            issuer=definition.issuer,
            domain=definition.domain,
            source_type=definition.source_type,
            authority_score=definition.authority_score,
            base_url=definition.base_url or None,
            description=definition.description,
            enabled=enabled,
            config={"allowed_hosts": sorted(definition.allowed_hosts)},
        )
        statement = statement.on_conflict_do_update(
            index_elements=[Source.key],
            set_={
                "name": statement.excluded.name,
                "issuer": statement.excluded.issuer,
                "domain": statement.excluded.domain,
                "source_type": statement.excluded.source_type,
                "authority_score": statement.excluded.authority_score,
                "base_url": statement.excluded.base_url,
                "description": statement.excluded.description,
                "enabled": statement.excluded.enabled,
                "config": statement.excluded.config,
                "updated_at": utcnow(),
            },
        )
        await session.execute(statement)
    await session.commit()
    rows = (await session.execute(select(Source))).scalars().all()
    return {row.key: row for row in rows}


async def known_listing_hashes(session: AsyncSession, source_id: int) -> dict[str, str | None]:
    rows = await session.execute(
        select(Document.external_id, Document.listing_hash).where(
            Document.source_id == source_id,
            Document.crawl_status.in_(("completed", "skipped")),
        )
    )
    return {external_id: listing_hash for external_id, listing_hash in rows.all()}


def regulation_key_for(document_number: str | None, document_type: str | None, regulation_type: str | None,
                       year: int | None) -> str | None:
    identity = parse_identity(document_number, regulation_type or document_type)
    if identity is None and document_number and document_type:
        identity = parse_identity(f"{document_type} Nomor {document_number}")
    if identity is None:
        return None
    if identity.year is None and year:
        from backend.ingestion.legal_metadata import make_regulation_key

        return make_regulation_key(identity.doc_type, identity.number, year)
    return identity.key


async def upsert_discovered(
    session: AsyncSession,
    *,
    source: Source,
    definition: SourceDefinition,
    discovered: DiscoveredDocument,
) -> str:
    """Insert or update a discovered document. Returns ``new``, ``changed`` or ``unchanged``."""
    listing_hash = discovered.listing_hash()
    now = utcnow()
    existing = (
        await session.execute(
            select(Document).where(
                Document.source_id == source.id, Document.external_id == discovered.external_id
            )
        )
    ).scalar_one_or_none()

    values = {field: getattr(discovered, field) for field in SOURCE_FIELDS if hasattr(discovered, field)}
    values = {key: value for key, value in values.items() if value not in (None, "")}
    if existing is None:
        document = Document(
            source_id=source.id,
            external_id=discovered.external_id,
            domain=definition.domain,
            title=discovered.title or discovered.document_number or discovered.external_id,
            tags=discovered.tags or {},
            source_metadata={"listing": discovered.source_metadata},
            listing_hash=listing_hash,
            crawl_status="pending",
            first_seen_at=now,
            last_seen_at=now,
            status=discovered.status or st.UNKNOWN,
            issuer=discovered.issuer or definition.issuer,
        )
        for key, value in values.items():
            setattr(document, key, value)
        document.regulation_key = regulation_key_for(
            document.document_number, document.document_type, document.regulation_type, document.year
        )
        session.add(document)
        return "new"

    existing.last_seen_at = now
    existing.removed_at = None
    if existing.crawl_status == "removed":
        existing.crawl_status = "pending"
    if existing.listing_hash == listing_hash:
        return "unchanged"
    for key, value in values.items():
        setattr(existing, key, value)
    if discovered.tags:
        existing.tags = {**(existing.tags or {}), **discovered.tags}
    existing.source_metadata = {**(existing.source_metadata or {}), "listing": discovered.source_metadata}
    existing.listing_hash = listing_hash
    existing.regulation_key = regulation_key_for(
        existing.document_number, existing.document_type, existing.regulation_type, existing.year
    ) or existing.regulation_key
    if existing.crawl_status in {"completed", "skipped"}:
        existing.crawl_status = "pending"
    return "changed"


async def mark_removed(session: AsyncSession, *, source_id: int, seen_external_ids: set[str]) -> int:
    """Flag documents no longer listed by the source (only after a complete crawl).

    An empty result set is treated as a crawl failure, never as "everything was removed".
    """
    if not seen_external_ids:
        return 0
    result = await session.execute(
        update(Document)
        .where(
            Document.source_id == source_id,
            Document.external_id.not_in(seen_external_ids),
            Document.crawl_status != "removed",
        )
        .values(crawl_status="removed", removed_at=utcnow())
    )
    return result.rowcount or 0


def apply_updates(document: Document, updates: dict[str, Any]) -> None:
    """Apply crawler enrichment (official metadata wins over listing values)."""
    for key, value in updates.items():
        if value in (None, ""):
            continue
        if key == "tags" and isinstance(value, dict):
            document.tags = {**(document.tags or {}), **value}
        elif hasattr(document, key):
            setattr(document, key, value)


def fill_gaps(document: Document, values: dict[str, Any]) -> None:
    """Apply values extracted from the text only where the source left a gap."""
    for key, value in values.items():
        if value in (None, "") or not hasattr(document, key):
            continue
        current = getattr(document, key)
        if current in (None, "", st.UNKNOWN):
            setattr(document, key, value)


def identity_consistent(source_number: str | None, ref) -> bool:  # type: ignore[no-untyped-def]
    """Accept an identity found in the document text only if it agrees with the number the
    official source published (or the source published none)."""
    if ref is None or is_erratum_number(source_number):
        return False  # an erratum's text names the regulation it corrects
    if not source_number:
        return True
    digits_source = re.findall(r"\d+", source_number)
    digits_ref = re.findall(r"\d+", ref.number)
    return bool(digits_ref) and all(str(int(d)) in {str(int(x)) for x in digits_source} for d in digits_ref)


def ensure_identity(document: Document) -> None:
    if not document.regulation_key:
        document.regulation_key = regulation_key_for(
            document.document_number, document.document_type, document.regulation_type, document.year
        )
    if not document.issuer and document.document_type in TYPE_ISSUERS:
        document.issuer = TYPE_ISSUERS[document.document_type]
    if document.year is None:
        for candidate in (document.enactment_date, document.promulgation_date, document.publication_date):
            if isinstance(candidate, date):
                document.year = candidate.year
                break


async def replace_relations(
    session: AsyncSession,
    *,
    document_id: uuid.UUID,
    origin: str,
    relations: list[tuple[str, str]],
) -> None:
    await session.execute(
        DocumentRelation.__table__.delete().where(
            and_(DocumentRelation.document_id == document_id, DocumentRelation.origin == origin)
        )
    )
    seen: set[tuple[str, str]] = set()
    rows = []
    for relation_type, reference in relations:
        reference = reference.strip()[:1000]
        if not reference or (relation_type, reference) in seen:
            continue
        seen.add((relation_type, reference))
        refs = find_regulation_refs(reference, include_aliases=False)
        rows.append(
            {
                "document_id": document_id,
                "relation_type": relation_type,
                "target_reference": reference,
                "target_regulation_key": refs[0].key if refs else None,
                "origin": origin,
                "created_at": utcnow(),
            }
        )
    if rows:
        statement = insert(DocumentRelation).values(rows)
        statement = statement.on_conflict_do_nothing(constraint="uq_document_relations_unique")
        await session.execute(statement)


async def record_error(
    session: AsyncSession,
    *,
    job_id: uuid.UUID | None,
    document_id: uuid.UUID | None,
    source_key: str | None,
    stage: str,
    error_type: str,
    message: str,
    suggested_action: str | None = None,
    url: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        IngestionError(
            job_id=job_id,
            document_id=document_id,
            source_key=source_key,
            stage=stage,
            error_type=error_type[:128],
            message=message[:4000],
            suggested_action=suggested_action,
            url=url,
            details=details or {},
        )
    )


async def reconcile(session: AsyncSession) -> dict[str, int]:
    """Resolve relation targets and derive statuses from explicit evidence.

    1. Link ``document_relations.target_document_id`` by regulation key.
    2. A document whose own status is unknown takes the explicit status of another
       source's copy of the same regulation (highest authority wins).
    3. A document with unknown status that another regulation revokes *in full*
       becomes ``revoked`` - partial revocations never change a status.
    4. A copy without tax categories takes those of the regulation's other copies
       (``reconciled_tax_types``).
    """
    linked = await session.execute(
        update(DocumentRelation)
        .where(
            DocumentRelation.target_document_id.is_(None),
            DocumentRelation.target_regulation_key.is_not(None),
            select(Document.id)
            .where(Document.regulation_key == DocumentRelation.target_regulation_key)
            .exists(),
        )
        .values(
            target_document_id=select(Document.id)
            .where(Document.regulation_key == DocumentRelation.target_regulation_key)
            .order_by(Document.created_at)
            .limit(1)
            .scalar_subquery()
        )
    )

    propagated = 0
    rows = await session.execute(
        select(Document.regulation_key, Document.status, Document.status_basis, Source.authority_score)
        .join(Source, Source.id == Document.source_id)
        .where(Document.regulation_key.is_not(None), Document.status != st.UNKNOWN)
        .order_by(Source.authority_score.desc())
    )
    best: dict[str, tuple[str, str | None]] = {}
    for key, status, basis, _authority in rows.all():
        best.setdefault(key, (status, basis))
    if best:
        unknown_docs = (
            await session.execute(
                select(Document).where(
                    Document.status == st.UNKNOWN, Document.regulation_key.in_(list(best))
                )
            )
        ).scalars().all()
        for document in unknown_docs:
            status, basis = best[document.regulation_key]
            document.status = status
            document.status_basis = f"{basis} (salinan dari sumber lain)" if basis else None
            propagated += 1

    revoked = 0
    revocations = await session.execute(
        select(DocumentRelation.target_document_id, Document.document_number, Document.title)
        .join(Document, Document.id == DocumentRelation.document_id)
        .where(
            DocumentRelation.relation_type == "revokes",
            DocumentRelation.target_document_id.is_not(None),
            Document.status.in_((st.ACTIVE, st.UNKNOWN)),
        )
    )
    for target_id, number, title in revocations.all():
        target = await session.get(Document, target_id)
        if target is not None and target.status == st.UNKNOWN:
            target.status = st.REVOKED
            target.status_basis = f"Dicabut oleh {number or title} (berdasarkan ketentuan penutup)"
            revoked += 1

    copies = (
        select(Document.regulation_key)
        .where(Document.regulation_key.is_not(None))
        .group_by(Document.regulation_key)
        .having(func.count(Document.id) > 1)
    )
    tagged = await session.execute(
        select(Document.id, Document.regulation_key, Document.tags).where(
            or_(Document.regulation_key.in_(copies), Document.regulation_key.in_(list(TAX_TYPE_CORRECTIONS)))
        )
    )
    tag_changes = reconciled_tax_types([(row.id, row.regulation_key, row.tags) for row in tagged.all()])
    for document_id, tags in tag_changes.items():
        await session.execute(update(Document).where(Document.id == document_id).values(tags=tags))
    await session.commit()
    return {
        "relations_linked": linked.rowcount or 0,
        "status_propagated": propagated,
        "status_revoked": revoked,
        "tax_types_reconciled": len(tag_changes),
    }


def reconciled_tax_types(
    rows: list[tuple[uuid.UUID, str, dict[str, Any] | None]],
) -> dict[uuid.UUID, dict[str, Any]]:
    """New ``tags`` for the documents whose tax categories need reconciling.

    ``rows`` are (document id, regulation key, tags) of every copy of some regulations. DJP
    categorises its rules; another source's copy of the same regulation (JDIH Kemenkeu) has
    no categories, and a DJP page without a category gives []. Such a copy takes the union of
    the categories the regulation's other copies publish (plus ``TAX_TYPE_CORRECTIONS``),
    flagged ``jenis_pajak_inherited``; an inherited value follows those categories and is
    emptied when none is left. Idempotent: reconciled rows produce no change.
    """
    published: dict[str, set[str]] = {}
    for _document_id, key, tags in rows:
        tags = tags or {}
        if tags.get(TAX_TYPES_TAG) and not tags.get(TAX_TYPES_INHERITED_TAG):
            published.setdefault(key, set()).update(tags[TAX_TYPES_TAG])
    for key, extra in TAX_TYPE_CORRECTIONS.items():
        if any(row_key == key for _document_id, row_key, _tags in rows):
            published.setdefault(key, set()).update(extra)

    changes: dict[uuid.UUID, dict[str, Any]] = {}
    for document_id, key, tags in rows:
        tags = tags or {}
        inherited = bool(tags.get(TAX_TYPES_INHERITED_TAG))
        if tags.get(TAX_TYPES_TAG) and not inherited:  # the copy's own categories (+ corrections)
            new = {**tags, TAX_TYPES_TAG: sorted(set(tags[TAX_TYPES_TAG]) | TAX_TYPE_CORRECTIONS.get(key, set()))}
        elif published.get(key):
            new = {**tags, TAX_TYPES_TAG: sorted(published[key]), TAX_TYPES_INHERITED_TAG: True}
        elif inherited:
            new = {name: value for name, value in tags.items() if name != TAX_TYPES_INHERITED_TAG}
            new[TAX_TYPES_TAG] = []
        else:
            continue
        if new != tags:
            changes[document_id] = new
    return changes


async def count_documents(session: AsyncSession, **filters: Any) -> int:
    statement = select(func.count(Document.id))
    for key, value in filters.items():
        statement = statement.where(getattr(Document, key) == value)
    return int((await session.execute(statement)).scalar_one())


def serialize_dates(values: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value.isoformat() if isinstance(value, (date, datetime)) else value
        for key, value in values.items()
    }
