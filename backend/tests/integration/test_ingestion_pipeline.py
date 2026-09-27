from datetime import date

import pytest
from sqlalchemy import func, select, text

from backend.db.models import ChunkEmbedding, Document, DocumentChunk, DocumentRelation, DocumentVersion
from backend.ingestion import repository
from backend.tests import samples
from backend.tests.helpers import build_processor, create_document, ingest

pytestmark = pytest.mark.integration


async def counts(database, document_id) -> dict:  # noqa: ANN001
    async with database.session() as session:
        chunks = await session.scalar(select(func.count()).select_from(DocumentChunk)
                                      .where(DocumentChunk.document_id == document_id))
        embeddings = await session.scalar(
            select(func.count()).select_from(ChunkEmbedding)
            .join(DocumentChunk, DocumentChunk.id == ChunkEmbedding.chunk_id)
            .where(DocumentChunk.document_id == document_id)
        )
        versions = await session.scalar(select(func.count()).select_from(DocumentVersion)
                                        .where(DocumentVersion.document_id == document_id))
    return {"chunks": chunks, "embeddings": embeddings, "versions": versions}


async def test_html_regulation_end_to_end(settings, database, sources) -> None:  # noqa: ANN001
    document_id, outcome, crawler = await ingest(
        settings, database, sources, source_key="ojk_regulasi", external_id="POJK-30-2026",
        title="POJK 30 Tahun 2026", content=samples.pojk_html(), filename="regulation.html", kind_hint="html",
        relations=[("amended_by", "POJK 5 Tahun 2027")],
    )
    assert outcome.outcome == "new_version", outcome.error
    assert outcome.chunks_created > 3
    assert outcome.embeddings_generated == outcome.chunks_created  # all text is new
    assert outcome.embeddings_reused == 0
    assert crawler.enrich_calls == 1

    stored = await counts(database, document_id)
    assert stored == {"chunks": outcome.chunks_created, "embeddings": outcome.chunks_created, "versions": 1}

    async with database.session() as session:
        document = await session.get(Document, document_id)
        assert document.crawl_status == "completed" and document.processing_error is None
        # identity, dates and subject extracted from the regulation text fill gaps
        assert document.regulation_key == "POJK:30:2026"
        assert document.document_type == "POJK" and document.year == 2026
        assert document.enactment_date == date(2026, 3, 10)
        assert document.effective_date == date(2026, 3, 12)
        assert document.subject == "Penerapan Manajemen Risiko Teknologi Informasi bagi Bank Umum"
        assert document.issuer == "Otoritas Jasa Keuangan"
        assert document.tags.get("ketentuan_berlaku") == "mulai berlaku pada tanggal diundangkan"
        assert document.summary and document.summary.startswith("Pertimbangan:")
        assert document.chunk_count == outcome.chunks_created and document.version_count == 1

        version = await session.get(DocumentVersion, document.latest_version_id)
        assert version.is_latest and version.processing_status == "completed"
        assert version.extraction_method == "html" and version.files[0]["kind"] == "html"
        assert version.embedding_model == "hashing:feature-hashing-v1:256"

        chunks = (await session.execute(select(DocumentChunk).where(DocumentChunk.document_id == document_id)
                                        .order_by(DocumentChunk.chunk_index))).scalars().all()
        assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
        assert any(c.article == "Pasal 2" and c.chunk_type == "body" for c in chunks)
        assert all(c.page_start is None for c in chunks)  # HTML has no pages
        assert all(c.heading.startswith("POJK 30 Tahun 2026") for c in chunks)

        relations = {(r.relation_type, r.target_regulation_key, r.origin)
                     for r in (await session.execute(select(DocumentRelation))).scalars()}
        assert ("revokes", "POJK:38:2016", "text_extraction") in relations
        assert ("amended_by", "POJK:5:2027", "source_metadata") in relations

        # the FTS column is generated and populated
        hits = await session.scalar(text(
            "SELECT count(*) FROM document_chunks WHERE search_vector @@ to_tsquery('indonesian', 'teknologi')"
        ))
        assert hits > 0


async def test_reprocessing_same_file_is_unchanged_and_forced_rerun_reuses_embeddings(
    settings, database, sources  # noqa: ANN001
) -> None:
    processor = build_processor(settings, database)
    document_id, first, crawler = await ingest(
        settings, database, sources, source_key="ojk_regulasi", external_id="POJK-30-2026",
        title="Penerapan Manajemen Risiko Teknologi Informasi bagi Bank Umum", document_number="POJK 30 Tahun 2026",
        content=samples.pojk_html(), filename="regulation.html", kind_hint="html", processor=processor,
    )
    assert first.outcome == "new_version"
    before = await counts(database, document_id)

    again = await processor.process(document_id, crawler=crawler, http=None)
    assert again.outcome == "unchanged"
    assert again.embeddings_generated == 0 and again.chunks_created == 0
    assert await counts(database, document_id) == before  # nothing re-parsed or re-written

    forced = await processor.process(document_id, crawler=crawler, http=None, force=True)
    assert forced.outcome == "new_version"
    assert forced.embeddings_generated == 0  # every chunk text was embedded before
    assert forced.embeddings_reused == forced.chunks_created == first.chunks_created
    after = await counts(database, document_id)
    assert after["versions"] == 2
    assert after["chunks"] == before["chunks"] and after["embeddings"] == before["embeddings"]  # old version's chunks gone
    async with database.session() as session:
        latest = (await session.execute(select(DocumentVersion).where(DocumentVersion.is_latest.is_(True))
                                        .where(DocumentVersion.document_id == document_id))).scalars().all()
        assert len(latest) == 1 and latest[0].version_number == 2


async def test_embeddings_reused_across_documents_with_identical_chunks(settings, database, sources) -> None:  # noqa: ANN001
    processor = build_processor(settings, database)
    _, first, _ = await ingest(settings, database, sources, source_key="ojk_regulasi", external_id="a",
                               title="Sama", content=samples.PMK_TEXT.encode(), filename="a.txt", processor=processor,
                               document_number="PMK 77 Tahun 2026")
    _, second, _ = await ingest(settings, database, sources, source_key="sikepo", external_id="b",
                                title="Sama", content=samples.PMK_TEXT.encode(), filename="b.txt", processor=processor,
                                document_number="PMK 77 Tahun 2026")
    assert first.outcome == second.outcome == "new_version"
    assert second.embeddings_generated == 0
    assert second.embeddings_reused == second.chunks_created


async def test_failures_are_recorded_with_stage(settings, database, sources) -> None:  # noqa: ANN001
    document_id, outcome, _ = await ingest(
        settings, database, sources, source_key="ojk_regulasi", external_id="bad", title="Bad",
        content=b"MZ\x90\x00 not a document", filename="x.pdf",
    )
    assert outcome.outcome == "failed" and outcome.stage == "validate"
    assert outcome.error.code == "unsafe_file" and outcome.error.suggested_action
    async with database.session() as session:
        document = await session.get(Document, document_id)
        assert document.crawl_status == "failed"
        assert document.processing_error.startswith("[validate]")

    # a listed regulation without any published file is skipped at discovery (metadata kept), never crashes
    missing_id = await create_document(database, sources, source_key="bi_jdih", external_id="nofile", title="x")
    result = await build_processor(settings, database).process(missing_id, crawler=None, http=None)
    assert result.stage == "discover" and result.error.code == "no_official_file"
    assert result.outcome == "skipped"
    async with database.session() as session:
        assert (await session.get(Document, missing_id)).crawl_status == "skipped"


async def test_reconcile_links_relations_and_marks_revoked(settings, database, sources) -> None:  # noqa: ANN001
    # the revoked regulation exists with unknown status
    await create_document(database, sources, source_key="ojk_regulasi", external_id="old", title="Lama",
                          document_number="38/POJK.03/2016", document_type="POJK", regulation_key="POJK:38:2016",
                          status="unknown")
    _, outcome, _ = await ingest(
        settings, database, sources, source_key="ojk_regulasi", external_id="POJK-30-2026",
        title="POJK 30 Tahun 2026", content=samples.pojk_html(), filename="regulation.html", kind_hint="html",
    )
    assert outcome.outcome == "new_version"
    async with database.session() as session:
        result = await repository.reconcile(session)
    assert result["relations_linked"] >= 1 and result["status_revoked"] == 1
    async with database.session() as session:
        old = await session.scalar(select(Document).where(Document.external_id == "old"))
        assert old.status == "revoked"
        assert old.status_basis.startswith("Dicabut oleh")
