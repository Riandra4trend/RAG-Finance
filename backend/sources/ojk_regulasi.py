"""OJK - Regulasi (https://ojk.go.id/id/regulasi/).

* Discovery: the SharePoint listing (``Default.aspx``) shows 10 regulations per page,
  newest first, paginated through ASP.NET postbacks. The crawler replays the "next page"
  postback with the page's form state (``__VIEWSTATE``, ``__EVENTVALIDATION``...).
  Incremental runs stop after a few pages of already-known, unchanged regulations.
* Enrichment: the regulation page lists sector, sub-sector, type, number, effective
  date and every attachment (main regulation, lampiran, FAQ, ...).
"""

import re
from collections.abc import AsyncIterator
from urllib.parse import unquote, urljoin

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

BASE = "https://ojk.go.id"
LISTING_URL = f"{BASE}/id/regulasi/Default.aspx"
NEXT_PAGE_TARGET = "ctl00$PlaceHolderMain$ctl01$DataPagerArticles$ctl02$ctl00"
MAX_PAGES = 600


class OjkRegulasiCrawler(SourceCrawler):
    async def discover(
        self, *, known: KnownDocuments, full: bool, limit: int | None
    ) -> AsyncIterator[DiscoveredDocument]:
        response = await self.http.get(LISTING_URL, stage="discover")
        html = response.text
        seen: set[str] = set()
        known_streak = 0
        count = 0
        for _page in range(MAX_PAGES):
            rows = parse_listing(html)
            new_rows = [row for row in rows if row.external_id not in seen]
            if not new_rows:
                return  # past the last page (the pager repeats the final page)
            page_all_known = True
            for row in new_rows:
                seen.add(row.external_id)
                if not known.is_unchanged(row):
                    page_all_known = False
                yield row
                count += 1
                if limit is not None and count >= limit:
                    return
            known_streak = known_streak + 1 if page_all_known else 0
            if not full and known_streak >= self.settings.crawler_known_pages_before_stop:
                return
            form = extract_form_fields(html)
            if not form:
                return
            form["__EVENTTARGET"] = NEXT_PAGE_TARGET
            form["__EVENTARGUMENT"] = ""
            response = await self.http.post(LISTING_URL, data=form, stage="discover")
            html = response.text

    async def enrich(self, document: DocumentSnapshot) -> EnrichedDocument:
        if not document.url:
            return EnrichedDocument()
        response = await self.http.get(document.url, stage="discover")
        return parse_detail(response.text, page_url=document.url, fallback=document)


def parse_listing(html: str) -> list[DiscoveredDocument]:
    soup = make_soup(html)
    documents: list[DiscoveredDocument] = []
    for link in soup.select("a[id*='ListViewArticles'][href*='/regulasi/Pages/']"):
        row = link.find_parent("tr")
        if row is None:
            continue
        cells = row.find_all("td")
        number = cells[0].get_text(" ", strip=True) if cells else ""
        caption_el = row.select_one("div.caption")
        caption = caption_el.get_text(" ", strip=True) if caption_el else ""
        parts = [part.strip() for part in caption.split("•")]
        jenis = parts[0] if parts else None
        sector = parts[1] if len(parts) > 1 and parts[1] else None
        year = parts[2] if len(parts) > 2 else ""
        href = urljoin(BASE, link["href"])
        slug = unquote(href.rsplit("/", 1)[-1]).removesuffix(".aspx")
        identity = parse_identity(number, jenis)
        title = link.get_text(" ", strip=True)
        documents.append(
            DiscoveredDocument(
                external_id=slug,
                title=title,
                url=href,
                document_number=number or None,
                document_type=identity.doc_type if identity else None,
                regulation_type=jenis,
                issuer="Otoritas Jasa Keuangan",
                subject=title,
                year=int(year) if year.isdigit() else None,
                tags={"sektor": sector} if sector else {},
                source_metadata={"listing_caption": caption},
            )
        )
    return documents


def extract_form_fields(html: str) -> dict[str, str]:
    soup = make_soup(html)
    form = soup.find("form")
    if form is None:
        return {}
    fields: dict[str, str] = {}
    for element in form.find_all("input"):
        name = element.get("name")
        if not name or (element.get("type") or "").lower() in {"submit", "button", "image", "checkbox", "radio"}:
            continue
        fields[name] = element.get("value") or ""
    for select in form.find_all("select"):
        name = select.get("name")
        if not name:
            continue
        option = select.find("option", selected=True) or select.find("option")
        fields[name] = option.get("value", "") if option else ""
    return fields


_FIELD_LABELS = {
    "Sektor": "sektor",
    "SubSektor": "subsektor",
    "Jenis Regulasi": "jenis",
    "Nomor Regulasi": "nomor",
    "Tanggal Berlaku": "tanggal_berlaku",
}


def parse_detail(html: str, *, page_url: str, fallback: DocumentSnapshot) -> EnrichedDocument:
    soup = make_soup(html)
    for element in soup(["script", "style", "noscript"]):
        element.decompose()
    lines = [line.strip() for line in soup.get_text("\n").split("\n") if line.strip()]
    values: dict[str, str] = {}
    for index, line in enumerate(lines):
        label = line.rstrip(":").strip()
        if label in _FIELD_LABELS and index + 1 < len(lines):
            candidate = lines[index + 1]
            if candidate == ":" and index + 2 < len(lines):
                candidate = lines[index + 2]
            values.setdefault(_FIELD_LABELS[label], candidate.lstrip(":").strip())

    files: list[FileRef] = []
    seen: set[str] = set()
    for anchor in soup.select("a[href]"):
        href = anchor["href"]
        if not re.search(r"\.(pdf|docx?)($|\?)", href, re.IGNORECASE) or "/regulasi/" not in href.lower():
            continue
        absolute = urljoin(page_url, href)
        if absolute in seen:
            continue
        seen.add(absolute)
        name = unquote(absolute.rsplit("/", 1)[-1])
        lowered = name.lower()
        if "faq" in lowered:
            role = "faq"
        elif lowered.startswith(("abstrak", "ringkasan")):
            role = "abstract"
        elif "lampiran" in lowered:
            role = "attachment"
        else:
            role = "main"
        files.append(FileRef(absolute, filename=name, role=role))
    # Main regulation text first, then annexes, then OJK's official abstract and FAQ.
    order = {"main": 0, "attachment": 1, "abstract": 2, "faq": 3}
    files.sort(key=lambda ref: order.get(ref.role, 3))

    updates: dict[str, object] = {}
    tags: dict[str, str] = {}
    if values.get("sektor"):
        tags["sektor"] = values["sektor"]
    if values.get("subsektor"):
        tags["subsektor"] = values["subsektor"]
    if tags:
        updates["tags"] = tags
    if values.get("jenis"):
        updates["regulation_type"] = values["jenis"]
    if values.get("nomor"):
        updates["document_number"] = values["nomor"]
        identity = parse_identity(values["nomor"], values.get("jenis"))
        if identity:
            updates["document_type"] = identity.doc_type
    effective = parse_date(values.get("tanggal_berlaku"), day_first=False)  # OJK uses M/D/YYYY
    if effective:
        updates["effective_date"] = effective
    if files:
        updates["document_url"] = files[0].url
    return EnrichedDocument(updates=updates, files=files, source_metadata={"detail": values})


DEFINITION = SourceDefinition(
    key="ojk_regulasi",
    name="OJK — Regulasi",
    issuer="Otoritas Jasa Keuangan",
    domain="finance",
    source_type="official_regulator",
    authority_score=1.0,
    base_url=f"{BASE}/id/regulasi/",
    description=(
        "Official OJK regulation database: POJK, SEOJK, PADK, laws and legacy Bapepam/BI "
        "rules across banking, capital markets, IKNB, sharia and consumer protection."
    ),
    allowed_hosts=frozenset({"ojk.go.id", "www.ojk.go.id"}),
    crawler_class=OjkRegulasiCrawler,
)
