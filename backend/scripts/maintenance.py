"""Maintenance tasks (safe to re-run; nothing is downloaded or re-embedded).

    python -m backend.scripts.maintenance recompute-identities
        Re-derive document type / regulation key from the number published by the
        official source (after parser improvements), re-derive relation targets, reset
        statuses that were only *inferred* (never official ones) and reconcile again.

    python -m backend.scripts.maintenance reconcile
        Re-link relations and re-derive inferred statuses.

    python -m backend.scripts.maintenance reclassify-failures
        Mark documents whose official source publishes no file (HTTP 401/403/404/410, or a
        metadata-only page) as "skipped" instead of "failed" so they are not retried.
"""

import argparse
import asyncio

from sqlalchemy import select, update

from backend.db.models import Document, DocumentRelation
from backend.db.session import get_database
from backend.ingestion import repository
from backend.ingestion import status as st
from backend.ingestion.legal_metadata import find_regulation_refs, parse_identity

INFERRED_MARKERS = ("(salinan dari sumber lain)", "(berdasarkan ketentuan penutup)")


async def recompute_identities() -> None:
    database = get_database()
    changed = relations_changed = statuses_reset = 0
    async with database.session() as session:
        documents = (await session.execute(select(Document))).scalars().all()
        for document in documents:
            identity = parse_identity(document.document_number, document.regulation_type or document.document_type)
            if identity is None:
                continue
            key = repository.regulation_key_for(
                document.document_number, document.document_type, document.regulation_type, document.year
            )
            if identity.doc_type != document.document_type or (key and key != document.regulation_key):
                document.document_type = identity.doc_type
                document.regulation_key = key or identity.key
                changed += 1
        relations = (await session.execute(select(DocumentRelation))).scalars().all()
        for relation in relations:
            refs = find_regulation_refs(relation.target_reference, include_aliases=False)
            key = refs[0].key if refs else None
            if key != relation.target_regulation_key:
                relation.target_regulation_key = key
                relations_changed += 1
            relation.target_document_id = None
        for document in documents:
            if document.status_basis and any(marker in document.status_basis for marker in INFERRED_MARKERS):
                document.status = st.UNKNOWN
                document.status_basis = None
                statuses_reset += 1
        await session.commit()
        summary = await repository.reconcile(session)
    print(
        f"identities updated: {changed}; relation targets updated: {relations_changed}; "
        f"inferred statuses reset: {statuses_reset}; reconcile: {summary}"
    )
    await database.dispose()


async def reconcile() -> None:
    database = get_database()
    async with database.session() as session:
        await session.execute(update(DocumentRelation).values(target_document_id=None))
        await session.commit()
        print(await repository.reconcile(session))
    await database.dispose()


UNAVAILABLE_PATTERNS = (
    "%did not link to a document file%",
    "%publishes no document text or file%",
    "%returned HTTP 404%",
    "%returned HTTP 410%",
    "%returned HTTP 401%",
    "%returned HTTP 403%",
)


async def reclassify_failures() -> None:
    from sqlalchemy import or_

    database = get_database()
    async with database.session() as session:
        result = await session.execute(
            update(Document)
            .where(
                Document.crawl_status == "failed",
                or_(*(Document.processing_error.ilike(pattern) for pattern in UNAVAILABLE_PATTERNS)),
            )
            .values(crawl_status="skipped")
        )
        await session.commit()
        print(f"reclassified as skipped: {result.rowcount}")
    await database.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("task", choices=["recompute-identities", "reconcile", "reclassify-failures"])
    args = parser.parse_args()
    tasks = {
        "recompute-identities": recompute_identities,
        "reconcile": reconcile,
        "reclassify-failures": reclassify_failures,
    }
    asyncio.run(tasks[args.task]())


if __name__ == "__main__":
    main()
