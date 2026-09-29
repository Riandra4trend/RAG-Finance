"""Direktorat Jenderal Pajak - Peraturan (https://pajak.go.id/id/peraturan).

The DJP regulation catalogue covers the tax-relevant UU, PP, PMK, KMK and DJP
regulations/decrees, each with an official status ("Aktif" / "Dicabut") and tax
categories (KUP, PPh, PPN, PBB, BPHTB, Bea Meterai).

* Discovery: the Drupal view is paginated with ``?page=N`` (5 rows per page, newest
  first) and filtered per document type, so each type is walked separately. Periodic
  notices that would only add noise (weekly exchange-rate KMKs) are excluded by title.
* Enrichment: the detail page carries the categories, the full regulation text as HTML
  and the attachment PDF(s). A PDF named "Lampiran ..." is an annex, so the HTML body
  is used as the main text; otherwise the PDF is the full regulation (with pages).
"""

import math
import re
from collections.abc import AsyncIterator
from urllib.parse import unquote, urljoin

from backend.ingestion.legal_metadata import parse_date, parse_identity, smart_title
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

BASE = "https://pajak.go.id"
LISTING_URL = f"{BASE}/id/peraturan"
MAX_PAGES_PER_TYPE = 1500

_ISSUER_BY_TYPE = {
    "UU": "DPR RI & Presiden",
    "PERPU": "Presiden RI",
    "PP": "Presiden RI",
    "PERPRES": "Presiden RI",
    "PMK": "Kementerian Keuangan",
    "KMK": "Kementerian Keuangan",
    "PER-DJP": "Direktorat Jenderal Pajak",
    "KEP-DJP": "Direktorat Jenderal Pajak",
    "SE-DJP": "Direktorat Jenderal Pajak",
    "INS-DJP": "Direktorat Jenderal Pajak",
}


class DjpPeraturanCrawler(SourceCrawler):
    async def discover(
        self, *, known: KnownDocuments, full: bool, limit: int | None
    ) -> AsyncIterator[DiscoveredDocument]:
        exclusions = [re.compile(pattern, re.IGNORECASE) for pattern in self.settings.djp_exclude_title_patterns]
        type_ids = self.settings.djp_document_type_ids
        # A limited (trial) run samples every document type instead of only the first one.
        per_type = math.ceil(limit / len(type_ids)) if limit is not None and type_ids else None
        count = 0
        for type_id in type_ids:
            seen: set[str] = set()
            known_streak = 0
            type_count = 0
            for page in range(MAX_PAGES_PER_TYPE):
                response = await self.http.get(
                    LISTING_URL,
                    params={"field_jenis_dokumen_target_id": type_id, "page": str(page)},
                    stage="discover",
                )
                rows = parse_listing(response.text)
                fresh = [row for row in rows if row.external_id not in seen]
                if not fresh:
                    break
                page_all_known = True
                for row in fresh:
                    seen.add(row.external_id)
                    if any(pattern.search(row.title) for pattern in exclusions):
                        continue
                    if not known.is_unchanged(row):
                        page_all_known = False
                    yield row
                    count += 1
                    type_count += 1
                    if limit is not None and count >= limit:
                        return
                    if type_count == per_type:
                        break
                if type_count == per_type:
                    break
                known_streak = known_streak + 1 if page_all_known else 0
                if not full and known_streak >= self.settings.crawler_known_pages_before_stop:
                    break

    async def enrich(self, document: DocumentSnapshot) -> EnrichedDocument:
        if not document.url:
            return EnrichedDocument()
        response = await self.http.get(document.url, stage="discover")
        return parse_detail(response.text, page_url=document.url)


def parse_listing(html: str) -> list[DiscoveredDocument]:
    soup = make_soup(html)
    documents: list[DiscoveredDocument] = []
    for row in soup.select("div.peraturan-content.views-row"):
        link = row.select_one(".views-field-field-nomor-dokumen a[href]")
        if link is None:
            continue
        href = urljoin(BASE, link["href"]).replace("/index.php/", "/")
        slug = unquote(href.rstrip("/").rsplit("/", 1)[-1])
        number = link.get_text(" ", strip=True)
        title_el = row.select_one(".views-field-title")
        raw_title = title_el.get_text(" ", strip=True) if title_el else number
        jenis_el = row.select_one(".views-field-field-jenis-dokumen")
        jenis = jenis_el.get_text(" ", strip=True) if jenis_el else None
        time_el = row.select_one(".views-field-field-tanggal-peraturan time[datetime]")
        issued = parse_date(time_el["datetime"]) if time_el else None
        status_el = row.select_one(".views-field-field-status-peraturan")
        status_label = status_el.get_text(" ", strip=True) if status_el else None
        status = status_from_label(status_label)
        identity = parse_identity(number, jenis)
        doc_type = identity.doc_type if identity else None
        title = smart_title(raw_title)
        documents.append(
            DiscoveredDocument(
                external_id=slug,
                title=title,
                url=href,
                document_number=number,
                document_type=doc_type,
                regulation_type=jenis,
                issuer=_ISSUER_BY_TYPE.get(doc_type or "", "Kementerian Keuangan"),
                subject=title,
                year=identity.year if identity and identity.year else (issued.year if issued else None),
                enactment_date=issued,
                status=status,
                status_basis=f"Direktorat Jenderal Pajak: {status_label}" if status else None,
                source_metadata={"jenis": jenis, "status_label": status_label},
            )
        )
    return documents


def parse_detail(html: str, *, page_url: str) -> EnrichedDocument:
    soup = make_soup(html)
    main = soup.select_one("#block-porto-content") or soup
    updates: dict[str, object] = {}

    categories = [
        item.get_text(" ", strip=True)
        for item in main.select(".field--name-field-kategori-peraturan .field__item")
    ]
    # Always written, so "no tax category" ([]) differs from "not enriched yet" (no key);
    # ranking down-ranks the uncategorised laws the catalogue also lists.
    updates["tags"] = {
        "kategori_pajak": categories,
        "jenis_pajak": sorted({category.split(" - ")[0].strip() for category in categories}),
    }
    status_el = main.select_one(".field--name-field-status-peraturan .field__item")
    if status_el is not None:
        label = status_el.get_text(" ", strip=True)
        status = status_from_label(label)
        if status:
            updates["status"] = status
            updates["status_basis"] = f"Direktorat Jenderal Pajak: {label}"

    pdfs: list[FileRef] = []
    for anchor in main.select(".field--name-field-lampiran-peraturan a[href]"):
        absolute = urljoin(page_url, anchor["href"])
        name = unquote(absolute.rsplit("/", 1)[-1])
        role = "attachment" if name.lower().startswith("lampiran") else "main"
        pdfs.append(FileRef(absolute, filename=name, role=role))

    body = main.select_one(".field--name-field-body-dalam-html") or main.select_one(".field--name-body")
    body_html = str(body) if body is not None and len(body.get_text(strip=True)) > 200 else None

    files: list[FileRef] = []
    main_pdfs = [ref for ref in pdfs if ref.role == "main"]
    if main_pdfs:
        files.extend(main_pdfs)
    elif body_html:
        files.append(
            FileRef(page_url, filename="regulation.html", role="main",
                    inline_content=body_html.encode("utf-8"), kind_hint="html")
        )
    files.extend(ref for ref in pdfs if ref.role != "main")
    if files and files[0].inline_content is None:
        updates["document_url"] = files[0].url
    return EnrichedDocument(
        updates=updates,
        files=files,
        source_metadata={"categories": categories, "attachments": [ref.filename for ref in pdfs]},
    )


DEFINITION = SourceDefinition(
    key="djp_peraturan",
    name="Direktorat Jenderal Pajak — Peraturan",
    issuer="Direktorat Jenderal Pajak",
    domain="tax",
    source_type="official_regulator",
    authority_score=1.0,
    base_url=LISTING_URL,
    description=(
        "Official DJP tax regulation catalogue: UU, PP, PMK, KMK, PER/KEP Dirjen Pajak with "
        "official status (Aktif/Dicabut) and tax categories (KUP, PPh, PPN, PBB, BPHTB, Bea Meterai)."
    ),
    allowed_hosts=frozenset({"pajak.go.id", "www.pajak.go.id"}),
    crawler_class=DjpPeraturanCrawler,
)
