import json
from datetime import date

from backend.ingestion.http import FetchedResponse
from backend.ingestion.repository import regulation_key_for
from backend.sources import bi_jdih, djp_peraturan, ojk_regulasi, sikepo
from backend.sources.base import DocumentSnapshot, KnownDocuments, status_from_label
from backend.sources.registry import crawlable_sources, get_source
from backend.tests import samples
from backend.tests.conftest import make_settings


def key_of(document) -> str | None:  # noqa: ANN001
    return regulation_key_for(document.document_number, document.document_type, document.regulation_type,
                              document.year)


# -- BI JDIH ------------------------------------------------------------------------------


def test_bi_listing_cards() -> None:
    documents = bi_jdih.parse_listing(samples.BI_LISTING_HTML)
    assert [d.external_id for d in documents] == ["1834", "977"]  # card without link skipped
    padg, pbi = documents
    assert padg.document_type == "PADG" and padg.regulation_type == "Peraturan Anggota Dewan Gubernur"
    assert padg.document_number == "PADG Nomor 28 Tahun 2026"
    assert padg.title == padg.subject == "Peraturan Anggota Dewan Gubernur tentang Transaksi Swap Lindung Nilai"
    assert padg.year == 2026 and padg.publication_date == date(2026, 8, 17)
    assert padg.status == "active" and padg.status_basis == "JDIH Bank Indonesia: Berlaku"
    assert padg.url == "https://jdih.bi.go.id/Web/DaftarPeraturan/Detail/1834"
    assert padg.document_url == "https://jdih.bi.go.id/api/WebJDIH/GetFilePeraturan/1834"
    assert key_of(padg) == "PADG:28:2026"
    assert pbi.status == "inactive" and pbi.publication_date == date(2020, 12, 29)
    assert key_of(pbi) == "PBI:22/23:2020"


def test_listing_hash_changes_with_listing_fields() -> None:
    first, _ = bi_jdih.parse_listing(samples.BI_LISTING_HTML)
    again, _ = bi_jdih.parse_listing(samples.BI_LISTING_HTML)
    assert first.listing_hash() == again.listing_hash()
    changed = bi_jdih.parse_listing(samples.BI_LISTING_HTML.replace(">Berlaku<", ">Tidak Berlaku<"))[0]
    assert changed.listing_hash() != first.listing_hash()
    known = KnownDocuments({first.external_id: first.listing_hash()})
    assert known.is_unchanged(again) and not known.is_unchanged(changed)
    assert first.external_id in known and len(known) == 1


class FakeHttp:
    """Serves canned responses keyed by (method, url[, sorted params]) - no network."""

    def __init__(self, routes: dict) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str, dict]] = []

    async def _respond(self, method: str, url: str, **kwargs) -> FetchedResponse:  # noqa: ANN003
        self.calls.append((method, url, kwargs))
        params = kwargs.get("params")
        key = (method, url, tuple(sorted(params.items()))) if params else (method, url)
        body = self.routes[key]
        if callable(body):
            body = body(kwargs)
        return FetchedResponse(url=url, status_code=200, content=body.encode(), headers={"content-type": "text/html"})

    async def get(self, url: str, **kwargs) -> FetchedResponse:  # noqa: ANN003
        return await self._respond("GET", url, **kwargs)

    async def post(self, url: str, **kwargs) -> FetchedResponse:  # noqa: ANN003
        return await self._respond("POST", url, **kwargs)


async def test_bi_enrich_uses_detail_api() -> None:
    detail = {"Data": {
        "Judul": " Transaksi Swap Lindung Nilai ", "NomorPeraturan": "28/PADG/2026", "Status": "Berlaku",
        "TanggalPenetapan": "2026-08-17T00:00:00", "TanggalBerlaku": "01/09/2026",
        "Mencabut": "PADG 21 Tahun 2025; PADG 3 Tahun 2024", "Diubah": "", "TaksonomiDesc": "Moneter",
    }}
    http = FakeHttp({("GET", bi_jdih.DETAIL_API, (("PeraturanID", "1834"),)): json.dumps(detail)})
    crawler = bi_jdih.BiJdihCrawler(make_settings(), http)  # type: ignore[arg-type]
    enriched = await crawler.enrich(DocumentSnapshot("id", "1834", None, None, None, None, {}))
    assert enriched.updates["title"] == "Transaksi Swap Lindung Nilai"
    assert enriched.updates["enactment_date"] == date(2026, 8, 17)
    assert enriched.updates["effective_date"] == date(2026, 9, 1)
    assert enriched.updates["status"] == "active"
    assert enriched.relations == [("revokes", "PADG 21 Tahun 2025"), ("revokes", "PADG 3 Tahun 2024")]
    assert enriched.files[0].url == "https://jdih.bi.go.id/api/WebJDIH/GetFilePeraturan/1834"
    assert enriched.updates["tags"] == {"taksonomi": "Moneter"}


# -- OJK ------------------------------------------------------------------------------------


def test_ojk_listing_rows_and_caption() -> None:
    documents = ojk_regulasi.parse_listing(samples.OJK_LISTING_HTML)
    assert len(documents) == 2
    pojk, seojk = documents
    assert pojk.external_id == "POJK-11-Tahun-2027-tentang-Pelindungan-Data-Pribadi"
    assert pojk.document_number == "11 Tahun 2027" and pojk.regulation_type == "Peraturan OJK"
    assert pojk.document_type == "POJK" and pojk.year == 2027 and pojk.tags == {"sektor": "PPDP"}
    assert pojk.url.startswith("https://ojk.go.id/id/regulasi/Pages/")
    assert key_of(pojk) == "POJK:11:2027"
    assert seojk.document_type == "SEOJK" and seojk.tags == {}  # empty sector segment
    assert key_of(seojk) == "SEOJK:23:2025"


def test_ojk_form_fields_skip_buttons() -> None:
    fields = ojk_regulasi.extract_form_fields(samples.OJK_LISTING_HTML)
    assert fields == {"__VIEWSTATE": "abc123", "__EVENTVALIDATION": "ev456", "ctl00$Sektor": "2"}


def test_ojk_detail_page_files_and_fields() -> None:
    snapshot = DocumentSnapshot("1", "x", "https://ojk.go.id/id/regulasi/Pages/x.aspx", None, None, None, {})
    enriched = ojk_regulasi.parse_detail(samples.OJK_DETAIL_HTML, page_url=snapshot.url, fallback=snapshot)
    assert [f.role for f in enriched.files] == ["main", "attachment", "faq"]  # main first, deduplicated
    assert enriched.files[0].filename == "POJK 11 Tahun 2027.pdf"
    assert all("/regulasi/" in f.url for f in enriched.files)
    assert enriched.updates["effective_date"] == date(2027, 3, 4)  # OJK uses M/D/YYYY
    assert enriched.updates["document_type"] == "POJK"
    assert enriched.updates["tags"] == {"sektor": "Perbankan", "subsektor": "Bank Umum"}
    assert enriched.updates["document_url"] == enriched.files[0].url


async def test_ojk_discover_paginates_until_page_repeats() -> None:
    page2 = samples.OJK_LISTING_HTML.replace("ctrl0", "ctrlA").replace("POJK-11-Tahun-2027-tentang-Pelindungan-Data-Pribadi",
                                                                      "POJK-12-2027").replace("SEOJK-23-2025", "SEOJK-24-2025")
    responses = iter([page2, page2])
    http = FakeHttp({
        ("GET", ojk_regulasi.LISTING_URL): samples.OJK_LISTING_HTML,
        ("POST", ojk_regulasi.LISTING_URL): lambda kwargs: next(responses),
    })
    crawler = ojk_regulasi.OjkRegulasiCrawler(make_settings(), http)  # type: ignore[arg-type]
    found = [d.external_id async for d in crawler.discover(known=KnownDocuments({}), full=True, limit=None)]
    assert found == ["POJK-11-Tahun-2027-tentang-Pelindungan-Data-Pribadi", "SEOJK-23-2025", "POJK-12-2027",
                     "SEOJK-24-2025"]
    post_data = http.calls[1][2]["data"]
    assert post_data["__EVENTTARGET"] == ojk_regulasi.NEXT_PAGE_TARGET and post_data["__VIEWSTATE"] == "abc123"


# -- DJP ------------------------------------------------------------------------------------


def test_djp_listing_rows() -> None:
    documents = djp_peraturan.parse_listing(samples.DJP_LISTING_HTML)
    per, pmk = documents
    assert per.external_id == "per-11pj2025"
    assert per.url == "https://pajak.go.id/id/peraturan/per-11pj2025"  # /index.php/ removed
    assert per.document_type == "PER-DJP" and per.issuer == "Direktorat Jenderal Pajak"
    assert per.title == "Ketentuan Pelaporan dalam Rangka Pelaksanaan Coretax"
    assert per.enactment_date == date(2025, 5, 22) and per.year == 2025 and per.status == "active"
    assert key_of(per) == "PER-DJP:11:2025"
    assert pmk.document_type == "PMK" and pmk.issuer == "Kementerian Keuangan" and pmk.status == "revoked"
    assert key_of(pmk) == "PMK:168:2023"


def test_djp_detail_prefers_html_body_when_pdf_is_only_an_annex() -> None:
    enriched = djp_peraturan.parse_detail(samples.DJP_DETAIL_HTML_BODY_ONLY,
                                          page_url="https://pajak.go.id/id/peraturan/per-11pj2025")
    main, annex = enriched.files
    assert main.role == "main" and main.inline_content and main.kind_hint == "html"
    assert annex.role == "attachment" and annex.filename == "Lampiran PER-11.pdf"
    assert "document_url" not in enriched.updates
    assert enriched.updates["tags"] == {"kategori_pajak": ["PPh - Pasal 21", "KUP"], "jenis_pajak": ["KUP", "PPh"]}
    assert enriched.updates["status"] == "active"


def test_djp_detail_with_main_pdf() -> None:
    html = samples.DJP_DETAIL_HTML_BODY_ONLY.replace("Lampiran%20PER-11.pdf", "PER-11-2025.pdf")
    enriched = djp_peraturan.parse_detail(html, page_url="https://pajak.go.id/id/peraturan/per-11pj2025")
    assert [f.role for f in enriched.files] == ["main"]
    assert enriched.files[0].inline_content is None
    assert enriched.updates["document_url"] == "https://pajak.go.id/sites/default/files/PER-11-2025.pdf"


async def test_djp_discover_excludes_noise_and_walks_types() -> None:
    listing = samples.DJP_LISTING_HTML.replace("KETENTUAN PELAPORAN", "NILAI KURS SEBAGAI DASAR")
    routes = {
        ("GET", djp_peraturan.LISTING_URL, (("field_jenis_dokumen_target_id", "1"), ("page", "0"))): listing,
        ("GET", djp_peraturan.LISTING_URL, (("field_jenis_dokumen_target_id", "1"), ("page", "1"))): listing,
    }
    crawler = djp_peraturan.DjpPeraturanCrawler(make_settings(djp_document_type_ids=["1"]), FakeHttp(routes))  # type: ignore[arg-type]
    found = [d.external_id async for d in crawler.discover(known=KnownDocuments({}), full=True, limit=None)]
    assert found == ["pmk-168pmk0102023"]  # exchange-rate notice excluded, repeated page stops the walk


# -- SIKePO ---------------------------------------------------------------------------------


def test_sikepo_grid_rows() -> None:
    documents = sikepo.parse_grid_rows(samples.SIKEPO_GRID_HTML)
    assert [d.external_id for d in documents] == [
        "5b1c2d3e-aaaa-bbbb-cccc-000000000001", "5b1c2d3e-aaaa-bbbb-cccc-000000000002"
    ]
    pojk, seojk = documents
    assert pojk.document_number == "POJK 11/POJK.03/2016" and pojk.document_type == "POJK"
    assert pojk.year == 2016 and pojk.publication_date == date(2016, 1, 29)
    assert pojk.status == "active" and "SIKePO" in pojk.status_basis
    assert pojk.url.endswith("/PeraturanUtuh/5b1c2d3e-aaaa-bbbb-cccc-000000000001")
    assert key_of(pojk) == "POJK:11:2016"
    assert key_of(seojk) == "SEOJK:23:2025"  # same key as the OJK listing -> cross-source dedup


def test_sikepo_helpers() -> None:
    assert sikepo.extract_grid_state(samples.SIKEPO_DATABASE_PAGE) == {"keys": [], "pageIndex": 0, "selection": ""}
    assert sikepo.extract_grid_state("<html></html>") is None
    assert sikepo.grid_callback_argument("PAGERONCLICK", "PSP-1") == "c0:KV|2;[];GB|22;12|PAGERONCLICK5|PSP-1;"
    assert sikepo._decode_double_json(json.dumps(json.dumps([{"a": 1}]))) == [{"a": 1}]


async def test_sikepo_discover_merges_categories() -> None:
    menu = json.dumps(json.dumps([
        {"CodificationSchemaID": "1", "CodificationSchemaName": "Bank Umum"},
        {"CodificationSchemaID": "2", "CodificationSchemaName": "BPR"},
        {"CodificationSchemaID": None, "CodificationSchemaName": "ignored"},
    ]))
    second_category = samples.SIKEPO_GRID_HTML.replace("000000000001", "000000000099")  # same POJK, other id
    grids = iter([samples.SIKEPO_GRID_HTML, second_category])
    routes = {
        ("GET", sikepo.MENU_API): menu,
        ("GET", sikepo.DATABASE_URL, (("objek", "1"),)): samples.SIKEPO_DATABASE_PAGE,
        ("GET", sikepo.DATABASE_URL, (("objek", "2"),)): samples.SIKEPO_DATABASE_PAGE,
        ("POST", sikepo.PAGING_URL): lambda kwargs: next(grids),
    }
    http = FakeHttp(routes)
    crawler = sikepo.SikepoCrawler(make_settings(), http)  # type: ignore[arg-type]
    documents = [d async for d in crawler.discover(known=KnownDocuments({}), full=True, limit=None)]
    assert len(documents) == 2
    assert documents[0].tags["objek"] == ["BPR", "Bank Umum"]
    post = [call for call in http.calls if call[0] == "POST"][0][2]
    assert post["data"]["DXCallbackArgument"].endswith("PSP-1;")
    enriched = await crawler.enrich(DocumentSnapshot("i", "abc", None, None, None, None, {}))
    assert enriched.files[0].url == "https://sikepo.ojk.go.id/SIKEPO/DatabasePeraturan/PeraturanUtuh/abc"


# -- registry & shared helpers ---------------------------------------------------------------


def test_status_labels() -> None:
    assert status_from_label("Berlaku") == "active"
    assert status_from_label(" Aktif ") == "active"
    assert status_from_label("Tidak Berlaku") == "inactive"
    assert status_from_label("Dicabut sebagian") == "revoked"
    assert status_from_label("Draft") is None and status_from_label(None) is None


def test_registry_domains() -> None:
    assert get_source("djp_peraturan").domain == "tax"
    assert {get_source(key).domain for key in ("bi_jdih", "ojk_regulasi", "sikepo")} == {"finance"}
    assert get_source("upload_tax").crawler_class is None
    enabled = crawlable_sources(["sikepo", "upload_finance", "nope"])
    assert [d.key for d in enabled] == ["sikepo"]
