"""Kementerian Keuangan - JDIH (https://jdih.kemenkeu.go.id), tax regulations only.

The Ministry of Finance's legal documentation network publishes every PMK and KMK plus
the laws, government/presidential regulations and Director-General rules of its field.
Most of the catalogue is budget, treasury, customs and state-asset law, so only the tax
part is crawled.

* Discovery: ``/search?bentuk=<form>&order=desc&size=100&page=N`` (newest first) is
  rendered by Next.js with every result's record - slug, number, status (Berlaku /
  Tidak Berlaku), dates, subject labels, full-text PDF - in the page's flight data. The
  site has no reliable subject filter (the label/bidang facets are sparse and noisy, the
  full-text ``q`` misses titles), so each configured form is walked and a row is kept
  when its title or themes name a tax (pajak, perpajakan, PPh, PPN, bea meterai,
  BPHTB...; "Penerimaan Negara Bukan Pajak", office names and revenue-sharing budget
  allocations do not count), when a label puts it in the tax field ("Bidang Pajak"), or
  when it is a DJP rule (issued by DJP, or numbered with DJP's unit code such as
  243/PMK.03/2014). Periodic notices (weekly exchange rates) are excluded by title, and a
  rule JDIH lists under several slugs is yielded once.
* Enrichment: ``/dok/<slug>`` shows the official status (Berlaku / Dicabut) and the
  files (full text, abstract); its flight data adds the enactment, promulgation and
  effective dates and the history (Mencabut, Mengubah, Dicabut dengan...).
* Files: ``/api/download/...`` on the same host.
"""

import json
import math
import re
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, unquote, urljoin

from backend.core import error_codes as codes
from backend.core import messages
from backend.core.errors import ProcessingError
from backend.ingestion.legal_metadata import (
    TYPE_ISSUERS,
    TYPE_LABELS,
    RegulationRef,
    is_erratum_number,
    parse_date,
    parse_identity,
    smart_title,
    tidy_number_text,
)
from backend.ingestion.text import collapse_whitespace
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

BASE = "https://jdih.kemenkeu.go.id"
SEARCH_URL = f"{BASE}/search"
PAGE_SIZE = 100
MAX_PAGES_PER_FORM = 200
STATUS_SOURCE = "JDIH Kementerian Keuangan"

# Search form ("bentuk") -> document type; other forms are typed from their numbers.
FORM_TYPES = {
    "Undang-Undang": "UU",
    "Peraturan Pemerintah Pengganti Undang-Undang": "PERPU",
    "Peraturan Pemerintah": "PP",
    "Peraturan Presiden": "PERPRES",
    "Peraturan Menteri": "PMK",
    "Keputusan Menteri": "KMK",
}
# Director-General rules of every unit (customs, treasury...): only DJP's are tax rules.
DIRECTOR_GENERAL_FORMS = {"Peraturan Unit Eselon I", "Keputusan Unit Eselon I"}
DJP_TYPES = {"PER-DJP", "KEP-DJP", "SE-DJP", "INS-DJP"}
DJP_UNIT = "direktorat jenderal pajak"

_NOT_A_SUBJECT = re.compile(
    r"(?:penerimaan\s+negara\s+)?bukan\s+pajak|direktorat\s+jenderal\s+pajak|kantor\s+pelayanan\s+pajak",
    re.IGNORECASE,
)
_TAX_TERMS = re.compile(
    r"\b(?:pajak|perpajakan|pph|ppn|ppnbm|bea\s+meterai|meterai|bphtb|bea\s+perolehan\s+hak|tax"
    r"|surat\s+pemberitahuan|harga\s+transfer|prosedur\s+persetujuan\s+bersama|penghasilan\s+(?:bruto|neto|netto)"
    r"|fiskal\s+luar\s+negeri)\b",
    re.IGNORECASE,
)
# Budget allocations of tax revenue (revenue-sharing funds, budget-holder appointments) are
# not tax rules even though their titles name a tax.
_BUDGET_TOPIC = re.compile(r"\bdana\s+bagi\s+hasil\b|\bkuasa\s+pengguna\s+anggaran\b", re.IGNORECASE)
# Numbers of the rules DJP drafted carry its unit code: PMK.03, KMK.04 until 2000 and KMK.03
# from 2001 (then KMK.04 became customs; KMK.03 of the 1980s and 1990s was another unit).
_UNIT_NUMBER = re.compile(r"/(?P<form>PMK|KMK)\.0*(?P<unit>\d+)/(?P<year>\d{4})$", re.IGNORECASE)
# Alias records of a rule that JDIH also lists under its canonical slug
# ("kepdjp-kep-440-pj-2019" next to "kep-440-pj-2019", "pp-7tahun~1977" next to "pp-7-tahun-1977").
_ALIAS_SLUG = re.compile(r"~|^(?:kep|per|se|ins)djp-")
# Subject labels are keyword lists with occasional copy errors, so only labels that name
# the tax field count (not e.g. "RUU PERPAJAKAN" on a state-asset decree).
_TAX_FIELD_LABELS = {"bidang pajak", "hukum pajak", "perpajakan", "pajak"}

# History entries ("Riwayat") -> relation types. "Dicabut sebagian dengan" has no
# counterpart: it stays in the metadata and the revoking rule records "Mencabut Sebagian".
RELATION_NAMES = {
    "mencabut": "revokes",
    "mencabut sebagian": "partially_revokes",
    "mengubah": "amends",
    "dicabut dengan": "revoked_by",
    "diubah dengan": "amended_by",
}
_FILE_ORDER = {"main": 0, "attachment": 1, "abstract": 2}
_JAKARTA = timezone(timedelta(hours=7))
_FLIGHT_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')


class JdihKemenkeuCrawler(SourceCrawler):
    async def discover(
        self, *, known: KnownDocuments, full: bool, limit: int | None
    ) -> AsyncIterator[DiscoveredDocument]:
        exclusions = [
            re.compile(pattern, re.IGNORECASE) for pattern in self.settings.jdih_kemenkeu_exclude_title_patterns
        ]
        forms = self.settings.jdih_kemenkeu_forms
        # A limited (trial) run samples every form instead of only the first one.
        per_form = math.ceil(limit / len(forms)) if limit is not None and forms else None
        # The source's first crawl walks every page: nothing it skipped would be found later.
        full = full or len(known) == 0
        seen: set[str] = set()
        seen_identities: set[tuple[str, str]] = set()
        count = 0
        for form in forms:
            known_streak = 0
            form_count = 0
            for page_number in range(1, MAX_PAGES_PER_FORM + 1):
                response = await self.http.get(
                    SEARCH_URL,
                    params={"bentuk": form, "order": "desc", "size": str(PAGE_SIZE), "page": str(page_number)},
                    stage="discover",
                )
                page = parse_listing(response.text)
                if not page.documents:
                    # An unreadable page must fail the crawl: stopping quietly would look
                    # like a complete crawl and flag the unseen documents as removed.
                    if page.total != 0:
                        raise ProcessingError(
                            messages.JDIH_LISTING_UNREADABLE.format(form=form, page=page_number),
                            stage="discover",
                            code=codes.UNEXPECTED_LISTING,
                            details={"url": response.url},
                        )
                    break
                kept = changed = 0
                # Canonical records first, so an alias record of the same rule is the one skipped.
                for document in sorted(page.documents, key=lambda d: bool(_ALIAS_SLUG.search(d.external_id))):
                    if document.external_id in seen or not is_tax_regulation(document):
                        continue
                    if any(pattern.search(document.title) for pattern in exclusions):
                        continue
                    seen.add(document.external_id)
                    identity = duplicate_identity(document)
                    if identity is not None:
                        if identity in seen_identities:
                            continue  # the same rule under another slug
                        seen_identities.add(identity)
                    kept += 1
                    if not known.is_unchanged(document):
                        changed += 1
                    yield document
                    count += 1
                    form_count += 1
                    if limit is not None and count >= limit:
                        return
                    if form_count == per_form:
                        break
                if form_count == per_form or (page.page_count is not None and page_number >= page.page_count):
                    break
                # Only pages with tax rules tell whether the walk reached known ground: most
                # rows are filtered out, and a page without any says nothing.
                if kept:
                    known_streak = 0 if changed else known_streak + 1
                if not full and known_streak >= self.settings.crawler_known_pages_before_stop:
                    break
            else:
                # Ending at the page cap would look like a complete crawl and flag the
                # documents beyond it as removed.
                raise ProcessingError(
                    messages.JDIH_LISTING_TRUNCATED.format(form=form, pages=MAX_PAGES_PER_FORM),
                    stage="discover",
                    code=codes.LISTING_TRUNCATED,
                    details={"page_count": page.page_count, "page_size": PAGE_SIZE},
                )

    async def enrich(self, document: DocumentSnapshot) -> EnrichedDocument:
        if not document.url:
            return EnrichedDocument()
        response = await self.http.get(document.url, stage="discover")
        return parse_detail(response.text, page_url=document.url, slug=document.external_id)


@dataclass
class ListingPage:
    documents: list[DiscoveredDocument]
    total: int | None  # "Ditemukan N hasil"; None when the page is not a result page
    page_count: int | None


def parse_listing(html: str) -> ListingPage:
    payload = flight_payload(html)
    documents = [
        document
        for record in _json_objects(payload, '{"produk_hukum_id":')
        if (document := listing_document(record)) is not None
    ]
    total = re.search(r"Ditemukan\s+([\d.]+)\s+hasil", html)
    page_count = re.search(r'"pageCount":(\d+)', payload)
    return ListingPage(
        documents=documents,
        total=int(total.group(1).replace(".", "")) if total else None,
        page_count=int(page_count.group(1)) if page_count else None,
    )


def listing_document(record: dict[str, Any]) -> DiscoveredDocument | None:
    slug = _text(record.get("slug"))
    if not slug:
        return None
    form = _text(record.get("bentuk"))
    number_text = tidy_number_text(_text(record.get("nomor")))
    identity, parsed_as_published = regulation_identity(number_text, form, record.get("no"), record.get("tahun"))
    doc_type = identity.doc_type if identity else FORM_TYPES.get(form)
    status_label = _text(record.get("status")) or None
    status = status_from_label(status_label)
    enacted = parse_date(_text(record.get("tanggal_penetapan")))
    promulgated = parse_date(_text(record.get("tanggal_pengundangan")))
    title = smart_title(_text(record.get("judul")).rstrip(" .")) or number_text
    tahun = record.get("tahun")
    year = identity.year if identity and identity.year else (tahun if isinstance(tahun, int) and tahun > 0 else None)
    tags = {
        key: values
        for key, values in {"label": _clean_list(record.get("label")), "tematik": _clean_list(record.get("tematik"))}.items()
        if values
    }
    pdf = _text(record.get("full_text_pdf"))
    return DiscoveredDocument(
        external_id=slug,
        title=title,
        url=f"{BASE}/dok/{quote(slug, safe='~')}",
        document_url=_absolute(pdf) if pdf else None,
        document_number=(number_text if parsed_as_published else identity.label if identity else number_text) or None,
        document_type=doc_type,
        regulation_type=TYPE_LABELS.get(doc_type or "", form or None),
        issuer=TYPE_ISSUERS.get(doc_type or "", "Kementerian Keuangan"),
        subject=title,
        year=year or (enacted.year if enacted else None),
        enactment_date=enacted,
        promulgation_date=promulgated,
        status=status,
        status_basis=f"{STATUS_SOURCE}: {status_label}" if status else None,
        tags=tags,
        source_metadata={
            "id": record.get("produk_hukum_id"),
            "bentuk": form,
            "teu": _text(record.get("teu")) or None,
            "status_label": status_label,
        },
    )


def regulation_identity(
    number_text: str, form: str, number: object, year: object
) -> tuple[RegulationRef | None, bool]:
    """Identity from the published number; else from the record's separate number and year
    (numbers like "PP 1TAHUN2007" do not parse).

    An erratum ("Ralat233/KMK.05/1980") gets none: it is not the regulation it corrects.
    Returns the identity and whether the published number itself parsed.
    """
    hint = TYPE_LABELS.get(FORM_TYPES.get(form, ""), form or None)
    identity = parse_identity(number_text, hint) if number_text else None
    if identity is not None:
        return identity, True
    if is_erratum_number(number_text):
        return None, False
    if hint and isinstance(number, int) and number > 0 and isinstance(year, int) and year > 0:
        return parse_identity(f"{hint} Nomor {number} Tahun {year}"), False
    return None, False


def is_tax_regulation(document: DiscoveredDocument) -> bool:
    metadata = document.source_metadata
    if document.document_type in DJP_TYPES or (metadata.get("teu") or "").lower() == DJP_UNIT:
        return True
    if metadata.get("bentuk") in DIRECTOR_GENERAL_FORMS:
        return False
    if djp_numbered(document.document_number):
        return True  # e.g. 243/PMK.03/2014 "Surat Pemberitahuan (SPT)", 600/KMK.04/1994 (biaya jabatan)
    if _BUDGET_TOPIC.search(document.title):
        return False
    subject = " | ".join([document.title, *document.tags.get("tematik", [])])
    if _TAX_TERMS.search(_NOT_A_SUBJECT.sub(" ", subject)):
        return True
    return any(label.lower() in _TAX_FIELD_LABELS for label in document.tags.get("label", []))


def djp_numbered(number: str | None) -> bool:
    """Does a PMK/KMK number carry DJP's unit code?"""
    match = _UNIT_NUMBER.search(number or "")
    if match is None:
        return False
    unit, year = int(match.group("unit")), int(match.group("year"))
    if match.group("form").upper() == "PMK":
        return unit == 3
    return unit == (4 if year <= 2000 else 3)


def duplicate_identity(document: DiscoveredDocument) -> tuple[str, str] | None:
    """Regulation key plus normalised title: equal for the records JDIH lists one rule under
    several slugs, different for distinct rules that share a key (e.g. 20/KM.4/2024 and
    20/KM.7/2024 are both KMK:20:2024)."""
    identity = parse_identity(document.document_number, document.regulation_type or document.document_type)
    if identity is None:
        return None
    return identity.key, re.sub(r"[^0-9a-z]+", "", document.title.lower())


def parse_detail(html: str, *, page_url: str, slug: str) -> EnrichedDocument:
    soup = make_soup(html)
    updates: dict[str, object] = {}
    relations: list[tuple[str, str]] = []
    history: list[dict[str, str]] = []
    revoked_by: list[str] = []
    metadata: dict[str, object] = {}

    record = detail_record(flight_payload(html), slug)
    if record is not None:
        puu = record.get("PUU") if isinstance(record.get("PUU"), dict) else {}
        dates = {
            field_name: parse_timestamp(puu.get(key))
            for field_name, key in (
                ("enactment_date", "TglPenetapan"),
                ("promulgation_date", "TglPengundangan"),
                ("effective_date", "TglMulaiBerlaku"),
            )
        }
        # TglMulaiBerlaku mostly just repeats the enactment date (PP 58/2023: 27 Dec 2023, while
        # its text says "mulai berlaku pada tanggal 1 Januari 2024"). Only a date of its own is
        # kept; otherwise the text's "mulai berlaku" clause fills the gap.
        if dates["effective_date"] in (dates["enactment_date"], dates["promulgation_date"]):
            dates["effective_date"] = None
        updates.update({field_name: value for field_name, value in dates.items() if value})
        for entry in record.get("Relasi") or []:
            if not isinstance(entry, dict):
                continue
            name = _text(entry.get("Nama"))
            number = _text(entry.get("Nomor"))
            if not name or not number:
                continue
            history.append({"relasi": name, "nomor": number})
            relation = RELATION_NAMES.get(name.lower())
            if relation:
                relations.append((relation, number))
            if relation == "revoked_by":
                revoked_by.append(number)
        if _text(puu.get("Sumber")):
            metadata["sumber"] = _text(puu.get("Sumber"))
        metadata["riwayat"] = history

    # The page's status badge (Berlaku / Tidak Berlaku / Dicabut) next to issuer and date.
    for item in soup.select("ul.dok-meta li"):
        label = item.get_text(" ", strip=True)
        status = status_from_label(label)
        if status:
            basis = f"{STATUS_SOURCE}: {label}"
            if status == "revoked" and revoked_by:
                basis += f" dengan {', '.join(revoked_by)}"
            updates["status"] = status
            updates["status_basis"] = basis
            break

    files: list[FileRef] = []
    seen: set[str] = set()
    for anchor in soup.select("div.download-area a[href*='/api/download/']"):
        role = _file_role(anchor.get_text(" ", strip=True))
        url = _absolute(anchor["href"]) if anchor["href"].startswith("/") else urljoin(page_url, anchor["href"])
        if role is None or url.lower() in seen:
            continue
        seen.add(url.lower())
        if role == "main" and any(ref.role == "main" for ref in files):
            role = "attachment"  # a second full-text file (e.g. a separate annex)
        name = unquote(url.rsplit("/", 1)[-1])
        kind_hint = "html" if name.lower().endswith((".htm", ".html")) else None
        files.append(FileRef(url, filename=name, role=role, kind_hint=kind_hint))
    files.sort(key=lambda ref: _FILE_ORDER[ref.role])
    if files:
        updates["document_url"] = files[0].url
    metadata["files"] = [ref.filename for ref in files]
    # No file on the page: the pipeline falls back to the listing's full-text PDF, if any.
    return EnrichedDocument(updates=updates, relations=relations, files=files, source_metadata=metadata)


def detail_record(payload: str, slug: str) -> dict[str, Any] | None:
    """The document record in the detail page's flight data (it is embedded several
    times; media records share the ``{"Id":"`` prefix but have no ``Relasi``)."""
    fallback: dict[str, Any] | None = None
    for record in _json_objects(payload, '{"Id":"'):
        if "Relasi" not in record or "PUU" not in record:
            continue
        if record.get("Slug") == slug:
            return record
        fallback = fallback or record
    return fallback


def flight_payload(html: str) -> str:
    """The React Server Components stream Next.js inlines as ``self.__next_f.push([1, "..."])``."""
    parts: list[str] = []
    for match in _FLIGHT_CHUNK.finditer(html):
        try:
            parts.append(json.loads(match.group(1)))
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def parse_timestamp(value: object) -> date | None:
    """Flight dates are UTC instants (``"$D2023-12-28T17:00:00.000Z"``) of Jakarta dates."""
    if not isinstance(value, str) or not value.startswith("$D"):
        return None
    try:
        moment = datetime.fromisoformat(value[2:].replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(_JAKARTA)
    return moment.date() if moment.year > 1900 else None  # 1900-01-01 marks "no date"


def _json_objects(payload: str, marker: str) -> Iterator[dict[str, Any]]:
    decoder = json.JSONDecoder()
    for match in re.finditer(re.escape(marker), payload):
        try:
            value, _ = decoder.raw_decode(payload, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            yield value


def _file_role(label: str) -> str | None:
    lowered = label.lower()
    if lowered.startswith(("fulltext", "full text")):
        return "main"
    if lowered.startswith("abstrak"):
        return "abstract"
    if "lampiran" in lowered:
        return "attachment"
    return None  # previews, translations and other renditions are not indexed


def _absolute(path: str) -> str:
    """Site paths carry raw file names ("KMK 427 Pengelolaan.pdf"); percent-encode them."""
    return urljoin(BASE, quote(path, safe="/~()%"))


def _text(value: object) -> str:
    return collapse_whitespace(value) if isinstance(value, str) else ""


def _clean_list(values: object) -> list[str]:
    cleaned: list[str] = []
    for value in values if isinstance(values, list) else []:
        text = _text(value)
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned


DEFINITION = SourceDefinition(
    key="jdih_kemenkeu",
    name="Kementerian Keuangan (JDIH)",
    issuer="Kementerian Keuangan",
    domain="tax",
    source_type="official_regulator",
    authority_score=1.0,
    base_url=BASE,
    description=(
        "Jaringan Dokumentasi dan Informasi Hukum Kementerian Keuangan (tax part): UU, Perpu, PP, "
        "Perpres, PMK, KMK and DJP rules on taxation, with official status (Berlaku/Dicabut), "
        "succession history and the official full-text files."
    ),
    allowed_hosts=frozenset({"jdih.kemenkeu.go.id"}),
    crawler_class=JdihKemenkeuCrawler,
)
