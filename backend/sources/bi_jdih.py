"""Bank Indonesia - JDIH (https://jdih.bi.go.id).

* Discovery: ``/Web/DaftarPeraturan`` renders every regulation (≈1,550) with its status
  badge, number, date and subject, so one request covers the whole catalogue.
* Enrichment: ``/api/WebJDIH/GetDataWebPeraturan`` returns issuance/promulgation/
  effective dates and the official succession links (Mengubah, Mencabut, Diubah,
  Dicabut, Peraturan Terkait).
* File: ``/api/WebJDIH/GetFilePeraturan/{id}`` serves the official PDF.
"""

import re
from collections.abc import AsyncIterator

from backend.ingestion.legal_metadata import parse_date, parse_identity
from backend.sources.base import (
    DiscoveredDocument,
    DocumentSnapshot,
    EnrichedDocument,
    FileRef,
    KnownDocuments,
    SourceCrawler,
    SourceDefinition,
    make_soup,
    status_from_label,
)

BASE = "https://jdih.bi.go.id"
LISTING_URL = f"{BASE}/Web/DaftarPeraturan"
DETAIL_API = f"{BASE}/api/WebJDIH/GetDataWebPeraturan"
FILE_URL = BASE + "/api/WebJDIH/GetFilePeraturan/{id}"
PAGE_URL = BASE + "/Web/DaftarPeraturan/Detail/{id}"

JENIS = {
    "1": ("PBI", "Peraturan Bank Indonesia"),
    "2": ("PADG", "Peraturan Anggota Dewan Gubernur"),
    "3": ("SEBI", "Surat Edaran Bank Indonesia"),
    "4": ("UU", "Undang-Undang"),
}
RELATION_FIELDS = {
    "Mengubah": "amends",
    "Mencabut": "revokes",
    "Diubah": "amended_by",
    "Dicabut": "revoked_by",
    "PeraturanTerkait": "related",
}


class BiJdihCrawler(SourceCrawler):
    async def discover(
        self, *, known: KnownDocuments, full: bool, limit: int | None
    ) -> AsyncIterator[DiscoveredDocument]:
        response = await self.http.get(LISTING_URL, stage="discover")
        count = 0
        for item in parse_listing(response.text):
            yield item
            count += 1
            if limit is not None and count >= limit:
                return

    async def enrich(self, document: DocumentSnapshot) -> EnrichedDocument:
        response = await self.http.get(
            DETAIL_API, params={"PeraturanID": document.external_id}, stage="discover"
        )
        payload = response.json()
        data = payload.get("Data") if isinstance(payload, dict) else None
        files = [FileRef(FILE_URL.format(id=document.external_id), role="main")]
        if not isinstance(data, dict):
            return EnrichedDocument(files=files)

        updates: dict[str, object] = {}
        if data.get("Judul"):
            updates["title"] = data["Judul"].strip()
        if data.get("NomorPeraturan"):
            updates["document_number"] = data["NomorPeraturan"].strip()
        if data.get("JenisPeraturanDesc"):
            updates["regulation_type"] = data["JenisPeraturanDesc"].strip()
        for field_name, key in (
            ("enactment_date", "TanggalPenetapan"),
            ("promulgation_date", "TanggalPengundangan"),
            ("effective_date", "TanggalBerlaku"),
        ):
            parsed = parse_date(data.get(key))
            if parsed:
                updates[field_name] = parsed
        status = status_from_label(data.get("Status"))
        if status:
            updates["status"] = status
            updates["status_basis"] = f"JDIH Bank Indonesia: {data['Status']}"
        tags = {
            key: value
            for key, value in {
                "taksonomi": data.get("TaksonomiDesc"),
                "subjek": data.get("Subjek"),
                "bidang_hukum": data.get("BidangHukum"),
            }.items()
            if value
        }
        if tags:
            updates["tags"] = tags

        relations: list[tuple[str, str]] = []
        for field_name, relation in RELATION_FIELDS.items():
            for reference in (data.get(field_name) or "").split(";"):
                reference = reference.strip()
                if reference:
                    relations.append((relation, reference))

        metadata = {
            key: data.get(key)
            for key in (
                "PeraturanID", "NomorPeraturan", "JenisPeraturanDesc", "SingkatanJenisPeraturan",
                "TaksonomiDesc", "Sumber", "Status", "Mengubah", "Mencabut", "Diubah", "Dicabut",
                "PeraturanTerkait", "TempatPenetapan",
            )
            if data.get(key) not in (None, "")
        }
        return EnrichedDocument(updates=updates, relations=relations, files=files, source_metadata=metadata)


def parse_listing(html: str) -> list[DiscoveredDocument]:
    soup = make_soup(html)
    documents: list[DiscoveredDocument] = []
    for card in soup.select("div.peraturan-item"):
        link = card.select_one("h5.card-title a[href]")
        if link is None:
            continue
        match = re.search(r"/Detail/(\d+)", link["href"])
        if not match:
            continue
        peraturan_id = match.group(1)
        number = link.get_text(" ", strip=True)
        badge = card.select_one("span.badge")
        status_label = badge.get_text(strip=True) if badge else None
        jenis_el = card.select_one("i.none")
        jenis_id = jenis_el.get_text(strip=True) if jenis_el else ""
        year_el = card.select_one("i.tahun")
        date_el = card.select_one("span.h6")
        subject_el = card.select_one("p.ringkasan")
        subject = subject_el.get_text(" ", strip=True) if subject_el else None
        doc_type, type_label = JENIS.get(jenis_id, (None, None))
        identity = parse_identity(number, type_label)
        status = status_from_label(status_label)
        documents.append(
            DiscoveredDocument(
                external_id=peraturan_id,
                title=subject or number,
                url=PAGE_URL.format(id=peraturan_id),
                document_url=FILE_URL.format(id=peraturan_id),
                document_number=number,
                document_type=identity.doc_type if identity else doc_type,
                regulation_type=type_label,
                issuer="Bank Indonesia",
                subject=subject,
                year=int(year_el.get_text(strip=True)) if year_el and year_el.get_text(strip=True).isdigit() else None,
                publication_date=parse_date(date_el.get_text(strip=True)) if date_el else None,
                status=status,
                status_basis=f"JDIH Bank Indonesia: {status_label}" if status else None,
                source_metadata={"jenis_id": jenis_id, "status_label": status_label},
            )
        )
    return documents


DEFINITION = SourceDefinition(
    key="bi_jdih",
    name="Bank Indonesia (JDIH)",
    issuer="Bank Indonesia",
    domain="finance",
    source_type="official_regulator",
    authority_score=1.0,
    base_url=BASE,
    description=(
        "Jaringan Dokumentasi dan Informasi Hukum Bank Indonesia: PBI, PADG, Surat Edaran BI "
        "and related laws, with official status and succession links."
    ),
    allowed_hosts=frozenset({"jdih.bi.go.id"}),
    crawler_class=BiJdihCrawler,
)
