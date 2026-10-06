import uuid

from backend.ingestion.repository import TAX_TYPES_INHERITED_TAG, reconciled_tax_types
from backend.scripts.reconcile_metadata import (
    DocRow,
    RelationRow,
    domain_issues,
    duplicate_deletions,
    identity_issues,
    status_changes,
    tag_changes,
)


def doc(key: str | None, source: str = "djp_peraturan", **fields) -> DocRow:  # type: ignore[no-untyped-def]
    values = {
        "id": uuid.uuid4(), "regulation_key": key, "domain": "tax", "status": "active",
        "status_basis": "Direktorat Jenderal Pajak: Aktif", "chunk_count": 10, "crawl_status": "completed",
        "title": key or "Tanpa nomor", "source_key": source, "authority": 1.0, "tags": {},
    }
    values.update(fields)
    return DocRow(**values)


def apply(documents: list[DocRow], changes) -> list[DocRow]:  # type: ignore[no-untyped-def]
    """The documents as --apply leaves them."""
    by_id = {change.document.id: change for change in changes}
    result = []
    for document in documents:
        change = by_id.get(document.id)
        if change is None:
            result.append(document)
        elif change.field == "tags":
            result.append(DocRow(**{**vars(document), "tags": change.new}))
        elif change.field == "status":
            result.append(DocRow(**{**vars(document), "status": change.new, "status_basis": change.status_basis}))
    return result


def test_copies_without_tax_categories_inherit_them() -> None:
    djp, jdih, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rows = [
        (djp, "PMK:131:2018", {"kategori_pajak": ["PPN"], "jenis_pajak": ["PPN"]}),
        (jdih, "PMK:131:2018", {}),
        (other, "PMK:1:2020", {"jenis_pajak": []}),  # no copy has categories: unknown stays unknown
    ]
    changes = reconciled_tax_types(rows)
    assert changes == {jdih: {"jenis_pajak": ["PPN"], TAX_TYPES_INHERITED_TAG: True}}
    applied = [(document_id, key, changes.get(document_id, tags)) for document_id, key, tags in rows]
    assert reconciled_tax_types(applied) == {}  # idempotent


def test_inherited_categories_follow_the_published_ones() -> None:
    djp, jdih = uuid.uuid4(), uuid.uuid4()
    inherited = {"jenis_pajak": ["PPN"], TAX_TYPES_INHERITED_TAG: True}
    published = (djp, "K:1:2020", {"jenis_pajak": ["PPN", "PPh"]})
    assert reconciled_tax_types([published, (jdih, "K:1:2020", inherited)]) == {
        jdih: {"jenis_pajak": ["PPN", "PPh"], TAX_TYPES_INHERITED_TAG: True}
    }
    # The published copy lost its categories: the inherited ones go too.
    assert reconciled_tax_types([(djp, "K:1:2020", {"jenis_pajak": []}), (jdih, "K:1:2020", inherited)]) == {
        jdih: {"jenis_pajak": []}
    }


def test_curated_correction_adds_pph_to_pmk_141_2015() -> None:
    djp, jdih = uuid.uuid4(), uuid.uuid4()
    changes = reconciled_tax_types(
        [(djp, "PMK:141:2015", {"jenis_pajak": ["KUP", "PPN"]}), (jdih, "PMK:141:2015", None)]
    )
    assert changes[djp] == {"jenis_pajak": ["KUP", "PPN", "PPh"]}
    assert changes[jdih] == {"jenis_pajak": ["KUP", "PPN", "PPh"], TAX_TYPES_INHERITED_TAG: True}

    documents = [doc("PMK:141:2015", tags={"jenis_pajak": ["KUP", "PPN"]}), doc("PMK:141:2015", "jdih_kemenkeu")]
    found = tag_changes(documents)
    assert [(change.old, change.reason) for change in found] == [
        (["KUP", "PPN"], "correction"), (None, "from the other copies")
    ]
    assert tag_changes(apply(documents, found)) == []


def test_active_copy_of_a_revoked_regulation_is_revoked() -> None:
    djp = doc("PMK:60:2022", status="revoked", status_basis="Direktorat Jenderal Pajak: Dicabut", authority=1.0)
    jdih = doc("PMK:60:2022", "jdih_kemenkeu", status_basis="JDIH Kemenkeu: Berlaku", authority=0.9)
    changes = status_changes([djp, jdih], [])
    assert [(change.document.id, change.new) for change in changes] == [(jdih.id, "revoked")]
    assert changes[0].status_basis == "Direktorat Jenderal Pajak: Dicabut (salinan dari sumber lain)"
    assert status_changes(apply([djp, jdih], changes), []) == []


def test_revocation_evidence_from_relations() -> None:
    active = doc("PMK:32:2019", year=2019)
    history = RelationRow(active.id, "revoked_by", "PMK 81 Tahun 2024", "PMK:81:2024")
    [change] = status_changes([active], [history])
    assert change.new == "revoked" and "(berdasarkan riwayat peraturan)" in (change.status_basis or "")

    successor = doc("PMK:81:2024", year=2024, document_number="81 TAHUN 2024")
    closing = RelationRow(successor.id, "revokes", "PMK 32/PMK.010/2019", "PMK:32:2019", "text_extraction")
    [change] = status_changes([active, successor], [closing])
    assert change.document.id == active.id
    assert change.status_basis == "Dicabut oleh 81 TAHUN 2024 (berdasarkan ketentuan penutup)"

    # A revoked or older "revoker" is no evidence, nor is a sibling revoked only by inference.
    revoked_successor = doc("PMK:81:2024", year=2024, status="revoked")
    older = doc("PMK:1:2010", year=2010)
    inferred = doc(
        "PMK:32:2019", "jdih_kemenkeu", status="revoked", status_basis="Dicabut oleh X (salinan dari sumber lain)"
    )
    relations = [
        RelationRow(revoked_successor.id, "revokes", "x", "PMK:32:2019"),
        RelationRow(older.id, "revokes", "x", "PMK:32:2019"),
    ]
    assert status_changes([active, revoked_successor, older, inferred], relations) == []


def test_zero_chunk_duplicates_are_deleted_only_when_safe() -> None:
    indexed = doc("PER-DJP:2:2024", "jdih_kemenkeu", chunk_count=34)
    failed = doc("PER-DJP:2:2024", chunk_count=0, crawl_status="failed", processing_error="HTTP 404")
    pending = doc("PER-DJP:2:2024", chunk_count=0, crawl_status="pending")
    upload = doc("PER-DJP:2:2024", "upload", chunk_count=0, source_type="upload")
    other_domain = doc("PER-DJP:2:2024", chunk_count=0, domain="finance")
    alone = doc("PMK:1:2001", chunk_count=0)
    changes = duplicate_deletions([indexed, failed, pending, upload, other_domain, alone])
    assert [change.document.id for change in changes] == [failed.id]
    assert "jdih_kemenkeu (34 chunks)" in changes[0].reason and "HTTP 404" in changes[0].reason


def test_identity_report_finds_a_pp_stored_as_perpres() -> None:
    title = "Peraturan Pemerintah Nomor 20 Tahun 2026 tentang Perubahan atas Peraturan Pemerintah Nomor 55 Tahun 2022"
    wrong = doc("PERPRES:20:2026", "jdih_kemenkeu", title=title)
    right = doc("PP:20:2026", title=title, regulation_type="Peraturan Pemerintah")
    labelled = doc("PERPRES:7:2021", title="Perpres 7/2021", regulation_type="Peraturan Pemerintah")
    fine = doc("PMK:81:2024", title="Peraturan Menteri Keuangan Nomor 81 Tahun 2024 tentang Ketentuan Perpajakan")
    issues = identity_issues([wrong, right, labelled, fine])
    messages = {(issue.document.regulation_key, issue.message.split(" (")[0]) for issue in issues}
    assert ("PERPRES:20:2026", "title names PP:20:2026") in messages
    assert ("PERPRES:20:2026", "same subject as PP:20:2026") in messages
    assert ("PERPRES:7:2021", "type label 'Peraturan Pemerintah' means PP") in messages
    assert not any(key in {"PP:20:2026", "PMK:81:2024"} for key, _ in messages)


def test_domain_report_finds_tax_rules_in_finance() -> None:
    documents = [
        doc("PMK:16:2010", domain="finance", document_number="16/PMK.03/2010"),
        doc("POJK:1:2024", domain="finance", title="Kualitas Aset Bank Perekonomian Rakyat"),
        doc("PMK:5:2020", domain="finance", title="Tata Cara Pengembalian Bea Masuk"),
        doc("PMK:6:2020", title="PPN"),
    ]
    assert [issue.document.regulation_key for issue in domain_issues(documents)] == ["PMK:16:2010", "PMK:5:2020"]
