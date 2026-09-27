"""OJK - SIKePO (https://sikepo.ojk.go.id/SIKEPO/).

SIKePO (Sistem Informasi Kebijakan dan Pengaturan OJK) is OJK's codified database of
banking provisions (POJK, SEOJK, PADK and the BI rules - PBI, SEBI, SK Direksi - still
applicable to banks), organised per bank category.

* Discovery: ``/API/Service/GetMenuDatabasePeraturan`` lists the bank categories; for
  each, the DevExpress grid at ``/DatabasePeraturan`` is asked for *all* rows in one
  callback (page size ``-1``) instead of paging 10 rows at a time.
* File: ``/DatabasePeraturan/PeraturanUtuh/{id}`` serves the full regulation PDF.

The database is presented by OJK as the set of applicable provisions ("ketentuan yang
berlaku"); documents are marked active with that basis recorded explicitly.
"""

import json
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
)

BASE = "https://sikepo.ojk.go.id/SIKEPO"
MENU_API = f"{BASE}/API/Service/GetMenuDatabasePeraturan"
DATABASE_URL = f"{BASE}/DatabasePeraturan"
PAGING_URL = f"{BASE}/DatabasePeraturan/PagingAction"
FILE_URL = BASE + "/DatabasePeraturan/PeraturanUtuh/{id}"
STATUS_BASIS = "Tercantum dalam Database Peraturan SIKePO OJK (ketentuan yang berlaku)"

_ISSUER_BY_TYPE = {
    "POJK": "Otoritas Jasa Keuangan",
    "SEOJK": "Otoritas Jasa Keuangan",
    "PADK": "Otoritas Jasa Keuangan",
    "PBI": "Bank Indonesia",
    "SEBI": "Bank Indonesia",
    "SK DIR": "Bank Indonesia",
}
_TYPE_HINT = {"SK DIR": "SK Dir", "PADK": "Peraturan ADK", "SEOJK": "Surat Edaran OJK"}


def grid_callback_argument(command: str, argument: str) -> str:
    inner = f"{len(command)}|{command}{len(argument)}|{argument}"
    return f"c0:KV|2;[];GB|{len(inner)};{inner};"


class SikepoCrawler(SourceCrawler):
    async def discover(
        self, *, known: KnownDocuments, full: bool, limit: int | None
    ) -> AsyncIterator[DiscoveredDocument]:
        menu = await self.http.get(MENU_API, stage="discover")
        categories = _decode_double_json(menu.text)
        documents: dict[str, DiscoveredDocument] = {}
        order: list[str] = []
        for category in categories:
            objek_id = category.get("CodificationSchemaID")
            objek_name = category.get("CodificationSchemaName")
            if not objek_id:
                continue
            page = await self.http.get(DATABASE_URL, params={"objek": objek_id}, stage="discover")
            state = extract_grid_state(page.text)
            if state is None:
                continue
            response = await self.http.post(
                PAGING_URL,
                data={
                    "DXCallbackName": "gridView",
                    "DXCallbackArgument": grid_callback_argument("PAGERONCLICK", "PSP-1"),
                    "gridView": json.dumps(state),
                    "DXMVCEditorsValues": "{}",
                },
                headers={"X-Requested-With": "XMLHttpRequest"},
                stage="discover",
            )
            for document in parse_grid_rows(response.text):
                # The same regulation is listed once per bank category, under different
                # record ids; keep one document per regulation and merge the categories.
                identity = _identity_key(document)
                existing = documents.get(identity)
                if existing is None:
                    document.tags["objek"] = [objek_name]
                    documents[identity] = document
                    order.append(identity)
                elif objek_name not in existing.tags["objek"]:
                    existing.tags["objek"].append(objek_name)
        for count, external_id in enumerate(order, start=1):
            documents[external_id].tags["objek"].sort()
            yield documents[external_id]
            if limit is not None and count >= limit:
                return

    async def enrich(self, document: DocumentSnapshot) -> EnrichedDocument:
        return EnrichedDocument(files=[FileRef(FILE_URL.format(id=document.external_id), role="main")])


def _identity_key(document: DiscoveredDocument) -> str:
    number = re.sub(r"\s+", " ", (document.document_number or "").strip().upper())
    return number or document.external_id


def _decode_double_json(text: str) -> list[dict]:
    """SIKePO returns JSON encoded as a JSON string."""
    value: object = json.loads(text)
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, list) else []


def extract_grid_state(html: str) -> dict | None:
    match = re.search(
        r"new MVCxClientGridView\('gridView'\);.*?dxo\.stateObject = \((\{.*?\})\);", html, re.DOTALL
    )
    if not match:
        return None
    try:
        return json.loads(match.group(1).replace("'", '"'))
    except json.JSONDecodeError:
        return None


def parse_grid_rows(html: str) -> list[DiscoveredDocument]:
    soup = make_soup(html)
    documents: list[DiscoveredDocument] = []
    for row in soup.select("tr[id^='gridView_DXDataRow']"):
        cells = row.find_all("td", recursive=False)
        if len(cells) < 5:
            continue
        link = row.select_one("a[href*='PeraturanUtuh/']")
        if link is None:
            continue
        doc_id = link["href"].rstrip("/").rsplit("/", 1)[-1]
        jenis = cells[0].get_text(" ", strip=True)
        number = cells[1].get_text(" ", strip=True)
        issued = parse_date(cells[2].get_text(" ", strip=True))
        title = cells[3].get_text(" ", strip=True)
        identity = parse_identity(number, _TYPE_HINT.get(jenis.upper(), jenis))
        doc_type = identity.doc_type if identity else jenis.upper().replace(" ", "-")
        year = identity.year if identity and identity.year else (issued.year if issued else None)
        documents.append(
            DiscoveredDocument(
                external_id=doc_id,
                title=title,
                url=FILE_URL.format(id=doc_id),
                document_url=FILE_URL.format(id=doc_id),
                document_number=f"{jenis} {number}".strip(),
                document_type=doc_type,
                regulation_type=jenis,
                issuer=_ISSUER_BY_TYPE.get(jenis.upper(), "Otoritas Jasa Keuangan"),
                subject=title,
                year=year,
                publication_date=issued,
                status="active",
                status_basis=STATUS_BASIS,
                source_metadata={"jenis": jenis, "nomor": number},
            )
        )
    return documents


DEFINITION = SourceDefinition(
    key="sikepo",
    name="OJK — SIKePO",
    issuer="Otoritas Jasa Keuangan",
    domain="finance",
    source_type="official_codification",
    authority_score=0.95,
    base_url=f"{BASE}/",
    description=(
        "OJK's codified database of applicable banking provisions per bank category "
        "(commercial, sharia, BPR/BPRS), including BI rules still applicable to banks."
    ),
    allowed_hosts=frozenset({"sikepo.ojk.go.id"}),
    crawler_class=SikepoCrawler,
)
