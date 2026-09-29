"""JDIH Kemenkeu crawler: parsers run on trimmed real pages saved from jdih.kemenkeu.go.id."""

from datetime import date
from pathlib import Path
import json
from typing import Any

import httpx
import pytest

from backend.core.errors import ProcessingError
from backend.ingestion import http as http_module
from backend.ingestion.http import FetchedResponse, PoliteHttpClient
from backend.ingestion.legal_metadata import find_regulation_refs, parse_identity
from backend.ingestion.repository import identity_consistent, regulation_key_for
from backend.sources import jdih_kemenkeu
from backend.sources.base import DocumentSnapshot, KnownDocuments
from backend.sources.registry import crawlable_sources, get_source
from backend.tests.conftest import make_settings

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "jdih_kemenkeu"
PAGE1 = (FIXTURES / "search_page1.html").read_text(encoding="utf-8")
PAGE2 = (FIXTURES / "search_page2.html").read_text(encoding="utf-8")
EDGE_CASES = (FIXTURES / "search_edge_cases.html").read_text(encoding="utf-8")
EMPTY_PAGE = '<h6 class="showing-text">Ditemukan 0 hasil</h6><script>self.__next_f.push([1,"b:[]\\n"])</script>'


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def key_of(document) -> str | None:  # noqa: ANN001
    return regulation_key_for(document.document_number, document.document_type, document.regulation_type,
                              document.year)


def by_slug(html: str) -> dict:
    return {document.external_id: document for document in jdih_kemenkeu.parse_listing(html).documents}


def synthetic_listing(rows: list[tuple[str, int, str]], page_count: int | None) -> str:
    """A listing page in the site's flight format with (slug, number, title) rows of Perpres."""
    records = [
        {"produk_hukum_id": slug, "slug": slug, "bentuk": "Peraturan Presiden", "no": number, "tahun": 2020,
         "nomor": f"Perpres {number} Tahun 2020", "status": "Berlaku", "judul": title, "full_text_pdf": "",
         "tematik": [], "label": []}
        for slug, number, title in rows
    ]
    paging = {"pageCount": page_count} if page_count else {}
    payload = json.dumps({"rows": records, **paging}, separators=(",", ":"))
    return (f'<h6 class="showing-text">Ditemukan {len(rows) * (page_count or 1)} hasil</h6>'
            f"<script>self.__next_f.push([1,{json.dumps(payload)}])</script>")


class ListingHttp:
    """Serves listing pages per (form, page) and detail pages per URL - no network."""

    def __init__(self, pages: dict[tuple[str, str], str], details: dict[str, str] | None = None) -> None:
        self.pages = pages
        self.details = details or {}
        self.calls: list[tuple[str, dict[str, str] | None]] = []

    async def get(self, url: str, **kwargs: Any) -> FetchedResponse:
        params = kwargs.get("params")
        self.calls.append((url, params))
        body = self.pages[(params["bentuk"], params["page"])] if params else self.details[url]
        return FetchedResponse(url=url, status_code=200, content=body.encode(), headers={"content-type": "text/html"})


async def discover(pages: dict, *, known: KnownDocuments | None = None, full: bool = True,
                   limit: int | None = None, **settings: Any) -> tuple[list[str], ListingHttp]:
    http = ListingHttp(pages)
    crawler = jdih_kemenkeu.JdihKemenkeuCrawler(make_settings(**settings), http)  # type: ignore[arg-type]
    found = [d.external_id async for d in crawler.discover(known=known or KnownDocuments({}), full=full, limit=limit)]
    return found, http


# -- listing ----------------------------------------------------------------------------------


def test_listing_reads_flight_records_split_across_scripts() -> None:
    page = jdih_kemenkeu.parse_listing(PAGE1)
    assert page.total == 4688 and page.page_count == 2
    assert len(page.documents) == 13  # both copies of a duplicated record are read
    pmk = page.documents[0]
    assert pmk.external_id == "pmk-59-tahun-2026"
    assert pmk.url == "https://jdih.kemenkeu.go.id/dok/pmk-59-tahun-2026"
    assert pmk.document_url == (
        "https://jdih.kemenkeu.go.id/api/download/698C7386-5E3D-46F4-9B44-137485B4CAF4/2026pmkeuangan059.pdf"
    )
    assert pmk.document_number == "PMK 59 TAHUN 2026" and pmk.document_type == "PMK"
    assert pmk.regulation_type == "Peraturan Menteri Keuangan" and pmk.issuer == "Kementerian Keuangan"
    assert pmk.title.startswith("Pajak Penghasilan Ditanggung Pemerintah atas Bunga")
    assert pmk.year == 2026 and pmk.enactment_date == date(2026, 8, 30) and pmk.promulgation_date == date(2026, 8, 24)
    assert pmk.status == "active" and pmk.status_basis == "JDIH Kementerian Keuangan: Berlaku"
    assert pmk.tags == {"label": ["KEUANGAN NEGARA", "PAJAK PENGHASILAN"]}
    assert pmk.source_metadata["bentuk"] == "Peraturan Menteri" and pmk.source_metadata["id"]
    assert key_of(pmk) == "PMK:59:2026"


def test_listing_numbers_types_and_file_urls() -> None:
    documents = by_slug(PAGE1)
    pp = documents["pp-1tahun2007"]  # published as "PP 1TAHUN2007": rebuilt from its number and year
    assert pp.document_number == "PP 1 Tahun 2007" and pp.document_type == "PP" and pp.issuer == "Presiden RI"
    assert key_of(pp) == "PP:1:2007"
    old = documents["229-pmk-03-2014"]
    assert old.document_number == "229/PMK.03/2014" and key_of(old) == "PMK:229:2014"
    assert old.status == "inactive" and old.title == "Persyaratan Serta Pelaksanaan Hak dan Kewajiban Seorang Kuasa"
    per = documents["per-6pj2026"]
    assert per.document_type == "PER-DJP" and per.issuer == "Direktorat Jenderal Pajak"
    assert per.regulation_type == "Peraturan Direktur Jenderal Pajak" and key_of(per) == "PER-DJP:6:2026"
    assert per.document_url is None  # no full text in the listing
    customs = documents["per-10bc2026"]
    assert customs.document_type is None and customs.regulation_type == "Peraturan Unit Eselon I"
    kmk = documents["kmk-427-tahun-2024"]  # raw file names with spaces are percent-encoded
    assert kmk.document_url.endswith("/KMK%20427%20Pengelolaan%20Arsip%20Dinamis.pdf")
    assert key_of(kmk) == "KMK:427:2024"


def test_tax_scope_uses_title_themes_field_labels_and_djp_rules() -> None:
    tax = [d.external_id for d in jdih_kemenkeu.parse_listing(PAGE1).documents if jdih_kemenkeu.is_tax_regulation(d)]
    assert tax == [
        "pmk-59-tahun-2026",  # Pajak Penghasilan ... Ditanggung Pemerintah
        "pmk-55-tahun-2026",  # Konsultan Pajak
        "229-pmk-03-2014",  # title names no tax, label "Bidang Pajak"
        "128-kmk-014-1997",  # weekly exchange-rate notice: tax, excluded by title in discover()
        "pp-1tahun2007",
        "pp-47-tahun-1994",
        "pp-47-tahun-1994",
        "per-6pj2026",  # DJP rule
    ]
    # not tax: PNBP tariffs (pmk-64), DJP's own organisation (pmk-18), a state-asset decree with a
    # stray "RUU PERPAJAKAN" label (64-kmk-05-1997), a customs rule (per-10bc2026), archives (kmk-427)


def test_tax_scope_uses_djp_unit_codes_and_skips_budget_allocations() -> None:
    documents = jdih_kemenkeu.parse_listing(EDGE_CASES).documents
    tax = {d.external_id for d in documents if jdih_kemenkeu.is_tax_regulation(d)}
    assert {"243-pmk-03-2014", "600-kmk-04-1994"} <= tax  # DJP unit code, no tax word in the title
    assert "pp-60-tahun-2010" in tax  # zakat "dikurangkan dari penghasilan bruto"
    assert "622-kmk-04-2004" not in tax  # KMK.04 of 2004 is customs
    assert "215-pmk-07-2014" not in tax  # "Dana Bagi Hasil Pajak": a budget allocation


@pytest.mark.parametrize(
    ("number", "djp"),
    [
        ("243/PMK.03/2014", True), ("7/PMK.03/2015", True), ("600/KMK.04/1994", True), ("112/KMK.03/2001", True),
        ("564/KMK.03/2004", True), ("622/KMK.04/2004", False), ("258/KMK.03/1981", False),
        ("12/PMK.010/2015", False), ("PMK 59 TAHUN 2026", False), (None, False),
    ],
)
def test_djp_unit_codes(number: str | None, djp: bool) -> None:
    assert jdih_kemenkeu.djp_numbered(number) is djp


def test_suffixed_numbers_and_errata_keep_an_identity_of_their_own() -> None:
    documents = by_slug(EDGE_CASES)
    decimal, lettered = documents["206-1-pmk-01-2014"], documents["10a-kmk-06-1978"]
    assert decimal.document_number == "206.1/PMK.01/2014" and key_of(decimal) == "PMK:206.1:2014"  # not PMK 1/2014
    assert lettered.document_number == "10A/KMK.06/1978" and key_of(lettered) == "KMK:10A:1978"  # not KMK 10/1978
    # an erratum keeps its published number and gets no key (not KMK 233/1980, which it corrects)
    erratum = documents["ralat233-kmk-05-1980"]
    assert erratum.document_number == "Ralat233/KMK.05/1980" and erratum.document_type == "KMK"
    assert key_of(erratum) is None
    corrected = find_regulation_refs("KEPUTUSAN MENTERI KEUANGAN NOMOR 233/KMK.05/1980")[0]
    assert not identity_consistent(erratum.document_number, corrected)  # nor from its text
    assert parse_identity("Ralat 233/KMK.05/1980") is None
    djp = documents["kep-26-pj-pj-06-2023"]  # a DJP directorate number
    assert djp.document_type == "KEP-DJP" and djp.issuer == "Direktorat Jenderal Pajak"
    assert key_of(djp) == "KEP-DJP:26:2023"


# -- discovery ----------------------------------------------------------------------------------


async def test_discover_walks_pages_filters_and_deduplicates() -> None:
    found, http = await discover(
        {("Peraturan Menteri", "1"): PAGE1, ("Peraturan Menteri", "2"): PAGE2},
        jdih_kemenkeu_forms=["Peraturan Menteri"],
    )
    assert found == [
        "pmk-59-tahun-2026", "pmk-55-tahun-2026", "229-pmk-03-2014", "pp-1tahun2007", "pp-47-tahun-1994",
        "per-6pj2026", "256-pmk-03-2014", "267-pmk-011-2014",
    ]  # exchange-rate notice excluded, duplicated slug yielded once, stops at the last page (2 of 2)
    assert [params for _, params in http.calls] == [
        {"bentuk": "Peraturan Menteri", "order": "desc", "size": "100", "page": "1"},
        {"bentuk": "Peraturan Menteri", "order": "desc", "size": "100", "page": "2"},
    ]
    assert http.calls[0][0] == "https://jdih.kemenkeu.go.id/search"


async def test_incremental_discovery_stops_after_known_pages() -> None:
    documents = jdih_kemenkeu.parse_listing(PAGE1).documents
    stored = {d.external_id: d.listing_hash() for d in reversed(documents)}  # first copy of a duplicate
    known = KnownDocuments(stored)
    pages = {("Peraturan Menteri", "1"): PAGE1, ("Peraturan Menteri", "2"): PAGE2}
    found, http = await discover(pages, known=known, full=False, jdih_kemenkeu_forms=["Peraturan Menteri"],
                                 crawler_known_pages_before_stop=1)
    assert len(http.calls) == 1 and "256-pmk-03-2014" not in found
    # a changed row keeps the walk going
    changed = KnownDocuments({**stored, "pmk-55-tahun-2026": "old"})
    _, http = await discover(pages, known=changed, full=False, jdih_kemenkeu_forms=["Peraturan Menteri"],
                             crawler_known_pages_before_stop=1)
    assert len(http.calls) == 2


async def test_discover_skips_alias_records_of_the_same_rule() -> None:
    found, _ = await discover({("Keputusan Unit Eselon I", "1"): EDGE_CASES},
                              jdih_kemenkeu_forms=["Keputusan Unit Eselon I"])
    # "kepdjp-kep-440-pj-2019" is listed first, but the canonical record is the one kept
    assert "kep-440-pj-2019" in found and "kepdjp-kep-440-pj-2019" not in found
    # distinct rules that share a key (different titles) are all kept
    listing = synthetic_listing([("perpres-7-tahun-2020", 7, "Fasilitas Pajak Penghasilan"),
                                 ("perpres-7~2020", 7, "Fasilitas Pajak Penghasilan."),
                                 ("perpres-7-tahun-2020-b", 7, "Pajak Pertambahan Nilai")], 1)
    found, _ = await discover({("Peraturan Presiden", "1"): listing}, jdih_kemenkeu_forms=["Peraturan Presiden"])
    assert found == ["perpres-7-tahun-2020", "perpres-7-tahun-2020-b"]


async def test_pages_without_tax_rules_do_not_end_an_incremental_crawl() -> None:
    pages = {
        ("Peraturan Presiden", str(page)): synthetic_listing(
            [(f"perpres-{page}-{i}", page * 10 + i, "Organisasi Kementerian") for i in range(3)], 5)
        for page in (1, 2, 3)
    }
    pages[("Peraturan Presiden", "4")] = synthetic_listing([("perpres-100", 100, "Fasilitas Pajak Penghasilan")], 5)
    pages[("Peraturan Presiden", "5")] = synthetic_listing([("perpres-101", 101, "Pajak Pertambahan Nilai")], 5)
    settings = {"jdih_kemenkeu_forms": ["Peraturan Presiden"], "crawler_known_pages_before_stop": 3}
    # the source's first crawl (nothing stored yet) walks every page even when not full
    found, http = await discover(pages, full=False, **settings)
    assert found == ["perpres-100", "perpres-101"] and len(http.calls) == 5
    # later updates: pages without tax rules neither count as known nor reset the count
    found, http = await discover(pages, known=KnownDocuments({"other": "hash"}), full=False, **settings)
    assert found == ["perpres-100", "perpres-101"] and len(http.calls) == 5


async def test_a_listing_longer_than_the_page_cap_fails_instead_of_ending_the_crawl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jdih_kemenkeu, "MAX_PAGES_PER_FORM", 2)
    for page_count in (5, None):  # more pages than the cap, or no page count at all
        pages = {("Peraturan Presiden", str(page)): synthetic_listing([(f"perpres-{page}", page, "Pajak")], page_count)
                 for page in (1, 2)}
        with pytest.raises(ProcessingError) as error:
            await discover(pages, jdih_kemenkeu_forms=["Peraturan Presiden"])
        assert error.value.code == "listing_truncated"
    pages = {("Peraturan Presiden", str(page)): synthetic_listing([(f"perpres-{page}", page, "Pajak")], 2)
             for page in (1, 2)}
    found, _ = await discover(pages, jdih_kemenkeu_forms=["Peraturan Presiden"])  # exactly at the cap
    assert found == ["perpres-1", "perpres-2"]


async def test_limited_discovery_samples_every_form() -> None:
    forms = ["Peraturan Menteri", "Peraturan Unit Eselon I", "Keputusan Menteri"]
    pages = {(forms[0], "1"): PAGE1, (forms[1], "1"): PAGE1, (forms[2], "1"): PAGE2}
    found, _ = await discover(pages, limit=3, jdih_kemenkeu_forms=forms)
    assert found == ["pmk-59-tahun-2026", "pmk-55-tahun-2026", "256-pmk-03-2014"]  # one per form


async def test_unreadable_listing_fails_instead_of_ending_the_crawl() -> None:
    found, _ = await discover({("Peraturan Menteri", "1"): EMPTY_PAGE}, jdih_kemenkeu_forms=["Peraturan Menteri"])
    assert found == []  # an empty result list ends the form quietly
    with pytest.raises(ProcessingError) as error:
        await discover({("Peraturan Menteri", "1"): "<html><body>Sedang pemeliharaan</body></html>"},
                       jdih_kemenkeu_forms=["Peraturan Menteri"])
    assert error.value.code == "unexpected_listing"


# -- detail --------------------------------------------------------------------------------------


def test_detail_of_a_revoked_regulation() -> None:
    enriched = jdih_kemenkeu.parse_detail(
        fixture("dok_122-pmk-010-2015.html"), page_url="https://jdih.kemenkeu.go.id/dok/122-pmk-010-2015",
        slug="122-pmk-010-2015",
    )
    assert enriched.updates["status"] == "revoked"
    assert enriched.updates["status_basis"] == "JDIH Kementerian Keuangan: Dicabut dengan 101/PMK.010/2016"
    assert enriched.updates["enactment_date"] == date(2015, 6, 29)
    assert enriched.updates["promulgation_date"] == date(2015, 6, 29)
    # TglMulaiBerlaku only repeats the enactment date: the text's "mulai berlaku" clause decides
    assert "effective_date" not in enriched.updates
    assert enriched.relations == [("revokes", "162/PMK.011/2012"), ("revoked_by", "101/PMK.010/2016")]
    assert find_regulation_refs(enriched.relations[1][1])[0].key == "PMK:101:2016"
    main, abstract = enriched.files
    assert main.role == "main" and main.url == (
        "https://jdih.kemenkeu.go.id/api/download/fulltext/2015/122~PMK.010~2015Per.pdf"
    )
    assert abstract.role == "abstract" and "/abtrak/2015/" in abstract.url
    assert enriched.updates["document_url"] == main.url
    assert enriched.source_metadata["sumber"] == "BN 2015 (966), LL 2015"
    assert enriched.source_metadata["riwayat"][1] == {"relasi": "Dicabut dengan", "nomor": "101/PMK.010/2016"}


def test_detail_of_an_active_regulation_with_partial_revocations() -> None:
    enriched = jdih_kemenkeu.parse_detail(
        fixture("dok_pmk-168-tahun-2023.html"), page_url="https://jdih.kemenkeu.go.id/dok/pmk-168-tahun-2023",
        slug="pmk-168-tahun-2023",
    )
    assert enriched.updates["status"] == "active"
    assert enriched.updates["effective_date"] == date(2024, 1, 1)  # later than enactment (29 Dec 2023)
    assert enriched.relations == [
        ("revokes", "250/PMK.03/2008"), ("revokes", "252/PMK.03/2008"), ("revokes", "102/PMK.010/2016"),
        ("partially_revokes", "262/PMK.03/2010"),
    ]
    assert [(ref.role, ref.filename) for ref in enriched.files] == [("main", "2023pmkeuangan168.pdf")]


def test_missing_detail_leaves_the_listing_file_to_the_pipeline() -> None:
    html = "<html><body><h3>Mohon maaf halaman tidak ditemukan.</h3></body></html>"  # served with HTTP 200
    enriched = jdih_kemenkeu.parse_detail(html, page_url="https://jdih.kemenkeu.go.id/dok/x", slug="x")
    assert enriched.updates == {} and enriched.relations == [] and enriched.files == []


async def test_enrich_fetches_the_detail_page() -> None:
    url = "https://jdih.kemenkeu.go.id/dok/122-pmk-010-2015"
    http = ListingHttp({}, {url: fixture("dok_122-pmk-010-2015.html")})
    crawler = jdih_kemenkeu.JdihKemenkeuCrawler(make_settings(), http)  # type: ignore[arg-type]
    snapshot = DocumentSnapshot("id", "122-pmk-010-2015", url, None, "122/PMK.010/2015", "PMK", {})
    enriched = await crawler.enrich(snapshot)
    assert http.calls == [(url, None)] and enriched.updates["status"] == "revoked"


def test_flight_timestamps_are_jakarta_dates() -> None:
    assert jdih_kemenkeu.parse_timestamp("$D2023-12-28T17:00:00.000Z") == date(2023, 12, 29)  # 00:00 WIB
    assert jdih_kemenkeu.parse_timestamp("$D2016-06-22T00:22:00.000Z") == date(2016, 6, 22)
    assert jdih_kemenkeu.parse_timestamp("$D1900-01-01T00:00:00.000Z") is None
    assert jdih_kemenkeu.parse_timestamp("$undefined") is None and jdih_kemenkeu.parse_timestamp(None) is None


# -- registry & host allow-list ------------------------------------------------------------------


def test_registry_entry() -> None:
    definition = get_source("jdih_kemenkeu")
    assert definition.domain == "tax" and definition.authority_score == 1.0
    assert definition.allowed_hosts == frozenset({"jdih.kemenkeu.go.id"})
    assert [d.key for d in crawlable_sources(["djp_peraturan", "jdih_kemenkeu"])] == ["djp_peraturan", "jdih_kemenkeu"]
    assert "jdih_kemenkeu" in make_settings().sources_enabled


async def test_http_client_refuses_redirects_off_the_official_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_module, "ensure_public_host", lambda host: None)  # no DNS in unit tests

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "jdih.kemenkeu.go.id":
            return httpx.Response(302, headers={"location": "https://peraturan.bpk.go.id/Download/1.pdf"})
        return httpx.Response(200, content=b"%PDF-1.7")

    settings = make_settings(crawler_respect_robots=False, crawler_request_delay_seconds=0, crawler_max_retries=1)
    allowed = set(jdih_kemenkeu.DEFINITION.allowed_hosts)
    async with PoliteHttpClient(settings, allowed_hosts=allowed, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ProcessingError) as error:
            await client.get("https://jdih.kemenkeu.go.id/api/download/fulltext/2016/101~PMK.010~2016Per.pdf")
    assert error.value.code == "host_not_allowed"
