"""Amendment-aware evidence against the database: a law, a later omnibus restating one of
its articles (indexed from two sources) and the same article number of another law."""

import pytest
from sqlalchemy import text

from backend.embeddings import create_embedder
from backend.rag.prompts import format_evidence
from backend.retrieval import amendments as amend
from backend.retrieval import search
from backend.retrieval.query_understanding import analyze_query
from backend.retrieval.service import RetrievalService
from backend.retrieval.types import RetrievalFilters
from backend.tests import samples
from backend.tests.helpers import build_processor, ingest

pytestmark = pytest.mark.integration

QUESTION = "Berapa tarif pajak kontribusi usaha bagi wajib pajak badan dalam negeri?"


@pytest.fixture
async def laws(settings, database, sources) -> dict:  # noqa: ANN001
    processor = build_processor(settings, database)
    original_id, original, _ = await ingest(
        settings, database, sources, source_key="djp_peraturan", external_id="uu-90-2008",
        title="Pajak Kontribusi Usaha", document_number="UU 90 Tahun 2008", document_type="UU",
        content=samples.AMENDED_LAW_TEXT.encode(), filename="uu-90-2008.txt", processor=processor,
        status="active", relations=[("amended_by", "UU 5 Tahun 2021")],
    )
    copies = {}
    for source_key in ("djp_peraturan", "jdih_kemenkeu"):
        copies[source_key], outcome, _ = await ingest(
            settings, database, sources, source_key=source_key, external_id=f"uu-5-2021-{source_key}",
            title="Harmonisasi Pajak Contoh", document_number="UU 5 Tahun 2021", document_type="UU",
            content=samples.AMENDING_LAW_TEXT.encode(), filename="uu-5-2021.txt", processor=processor,
            status="active",
        )
        assert outcome.outcome == "new_version"
    assert original.outcome == "new_version"
    return {"original": original_id, **copies}


async def test_the_restating_article_of_a_later_law_joins_the_evidence(settings, database, laws) -> None:  # noqa: ANN001
    filters = RetrievalFilters(domain="tax")
    async with database.session() as session:
        [old] = [
            candidate
            for candidate in await search.article_chunks(
                session, document_ids=[laws["original"]], articles=["Pasal 3"], filters=filters
            )
            if candidate.chunk_type == "body"
        ]
    assert old.regulation_key == "UU:90:2008" and "28%" in old.text

    targets = amend.collect_targets([old])
    async with database.session() as session:
        lineage = await search.amendment_lineage_chunks(session, targets=amend.lookup_keys(targets), filters=filters)
    roles = {(row.role, row.candidate.regulation_key) for row in lineage}
    assert roles == {("original", "UU:90:2008"), ("amending", "UU:5:2021")}
    # both relation directions are seen: "amended_by" on the law, "amends" read from the omnibus text
    assert {row.relation for row in lineage if row.role == "amending"} == {"amends"}

    [plan] = amend.plan_amendments(targets, lineage, [old], max_chunks=settings.context_max_amendment_chunks)
    assert plan.amending_key == "UU:5:2021" and plan.superseded == [old.chunk_id]
    [added] = plan.added  # one copy of the restated article, although two sources index it
    assert "22%" in added.text and added.parent_context == "Pasal 2 (mengubah UU 90 Tahun 2008)"
    # the omnibus' "Pasal 3" of another law (Bea Dokumen) and its own host "Pasal 3" stay out
    considered_hosts = {entry["host"] for entry in plan.considered}
    assert all("Bea Dokumen" not in host for host in considered_hosts)


async def test_retrieval_links_the_older_and_the_current_wording(settings, database, laws) -> None:  # noqa: ANN001
    service = RetrievalService(settings=settings, database=database, embedder=create_embedder(settings))
    result = await service.retrieve(analyze_query(QUESTION, domain="tax"), filters=RetrievalFilters(domain="tax"))
    assert result.is_sufficient

    by_rate = {
        rate: [item for item in result.evidence if item.candidate.article == "Pasal 3" and rate in item.candidate.text]
        for rate in ("28%", "22%")
    }
    assert len(by_rate["28%"]) == 1 and len(by_rate["22%"]) == 1  # the current wording once, from one source
    old, new = by_rate["28%"][0], by_rate["22%"][0]
    assert old.amendments == [{"role": "superseded", "article": "Pasal 3", "regulation": "UU 90 Tahun 2008",
                               "amended_by": "UU 5 Tahun 2021", "numbers": [new.number]}]
    assert new.amendments[0]["role"] == "amending" and new.amendments[0]["numbers"] == [old.number]
    assert not any("Bea dokumen" in item.candidate.text for item in result.evidence if item.amendments)
    assert len(result.evidence) <= settings.context_max_chunks + settings.context_max_amendment_chunks
    assert sum(item.candidate.token_count for item in result.evidence) <= settings.context_max_tokens

    [entry] = result.trace["amendments"]
    assert (entry["regulation_key"], entry["article"], entry["amending_key"]) == ("UU:90:2008", "Pasal 3", "UU:5:2021")
    assert "amendments_ms" in result.trace["timings"]
    assert ("Catatan: teks lama — Pasal 3 ini telah diubah oleh UU 5 Tahun 2021; rumusan perubahan terakhir yang "
            f"ditemukan dalam sumber ada di [{new.number}].") in format_evidence(result.evidence)


async def test_amendments_can_be_switched_off_and_skip_historical_questions(settings, database, laws) -> None:  # noqa: ANN001
    off = RetrievalService(settings=settings.model_copy(update={"context_max_amendment_chunks": 0}),
                           database=database, embedder=create_embedder(settings))
    result = await off.retrieve(analyze_query(QUESTION, domain="tax"), filters=RetrievalFilters(domain="tax"))
    assert result.trace["amendments"] == [] and not any(item.amendments for item in result.evidence)

    service = RetrievalService(settings=settings, database=database, embedder=create_embedder(settings))
    historical = await service.retrieve(
        analyze_query("Berapa tarif pajak kontribusi usaha bagi wajib pajak badan pada tahun 2015?", domain="tax"),
        filters=RetrievalFilters(domain="tax"),
    )
    assert historical.trace["amendments"] == []


async def _old_article(database, laws) -> object:  # noqa: ANN001
    async with database.session() as session:
        [old] = [
            candidate
            for candidate in await search.article_chunks(
                session, document_ids=[laws["original"]], articles=["Pasal 3"], filters=RetrievalFilters(domain="tax")
            )
            if candidate.chunk_type == "body"
        ]
    return old


async def test_lineage_rows_come_once_per_target_the_older_wording_first(settings, database, laws) -> None:  # noqa: ANN001
    filters = RetrievalFilters(domain="tax")
    old = await _old_article(database, laws)
    async with database.session() as session:  # a noisy extraction also says the omnibus "revokes" the law
        await session.execute(
            text(
                "INSERT INTO document_relations (document_id, relation_type, target_reference, target_regulation_key,"
                " origin, created_at) VALUES (:doc, 'revokes', 'UU 90 Tahun 2008', 'UU:90:2008', 'text_extraction',"
                " now())"
            ),
            {"doc": laws["djp_peraturan"]},
        )
        await session.commit()
    # linked three ways ("amended_by" on the law, "amends" and "revokes" on the omnibus): one row per chunk,
    # with the strongest link
    keys = [*amend.lookup_keys(amend.collect_targets([old])), ("UU:5:2021", "Pasal 3", 2021, "")]
    async with database.session() as session:
        lineage = await search.amendment_lineage_chunks(session, targets=keys, filters=filters)
    chunk_rows = [(row.target_key, row.candidate.article, row.candidate.chunk_id) for row in lineage]
    assert len(chunk_rows) == len(set(chunk_rows))
    assert {row.relation for row in lineage if row.role == "amending"} == {"amends"}
    assert [row.target_key for row in lineage][:1] == ["UU:90:2008"]  # targets in rank order

    # the cap applies per target (not to the whole query): the older wording first, then the latest amendments
    async with database.session() as session:
        capped = await search.amendment_lineage_chunks(session, targets=keys, filters=filters, per_target=1)
    assert [(row.target_key, row.role) for row in capped] == [("UU:90:2008", "original"), ("UU:5:2021", "original")]
    async with database.session() as session:
        two = await search.amendment_lineage_chunks(session, targets=keys[:1], filters=filters, per_target=2)
    assert [row.role for row in two] == ["original", "amending"]


async def test_a_host_label_links_an_amending_law_without_relation_rows(settings, database, laws) -> None:  # noqa: ANN001
    async with database.session() as session:
        await session.execute(text("DELETE FROM document_relations"))
        await session.commit()
    old = await _old_article(database, laws)
    targets = amend.collect_targets([old])
    async with database.session() as session:
        lineage = await search.amendment_lineage_chunks(
            session, targets=amend.lookup_keys(targets), filters=RetrievalFilters(domain="tax")
        )
    # "Pasal 2 (mengubah UU 90 Tahun 2008) › Pasal 3" is found by its label, "Bea Dokumen" is not
    assert {(row.role, row.candidate.regulation_key) for row in lineage} == {
        ("original", "UU:90:2008"), ("amending", "UU:5:2021"),
    }
    [plan] = amend.plan_amendments(targets, lineage, [old], max_chunks=settings.context_max_amendment_chunks)
    assert plan.amending_key == "UU:5:2021" and "22%" in plan.added[0].text
