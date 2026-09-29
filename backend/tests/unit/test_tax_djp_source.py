"""DJP catalogue: tax categories are always recorded and trial runs sample every type."""

from typing import Any

from backend.ingestion.http import FetchedResponse
from backend.sources import djp_peraturan
from backend.sources.base import KnownDocuments
from backend.tests import samples
from backend.tests.conftest import make_settings


class ListingHttp:
    """Serves two listing rows per document type (``<type>-a``, ``<type>-b``) - no network."""

    def __init__(self) -> None:
        self.pages: list[tuple[str, str]] = []

    async def get(self, url: str, **kwargs: Any) -> FetchedResponse:
        params = kwargs["params"]
        type_id = params["field_jenis_dokumen_target_id"]
        self.pages.append((type_id, params["page"]))
        html = samples.DJP_LISTING_HTML.replace("per-11pj2025", f"{type_id}-a").replace(
            "pmk-168pmk0102023", f"{type_id}-b"
        )
        return FetchedResponse(url=url, status_code=200, content=html.encode(), headers={"content-type": "text/html"})


async def discover(limit: int | None) -> list[str]:
    crawler = djp_peraturan.DjpPeraturanCrawler(
        make_settings(djp_document_type_ids=["1", "2", "3"]), ListingHttp()  # type: ignore[arg-type]
    )
    return [row.external_id async for row in crawler.discover(known=KnownDocuments({}), full=True, limit=limit)]


async def test_limited_discovery_samples_every_document_type() -> None:
    assert await discover(3) == ["1-a", "2-a", "3-a"]
    assert await discover(5) == ["1-a", "1-b", "2-a", "2-b", "3-a"]
    assert await discover(None) == ["1-a", "1-b", "2-a", "2-b", "3-a", "3-b"]


def test_detail_without_categories_records_an_empty_category_list() -> None:
    html = samples.DJP_DETAIL_HTML_BODY_ONLY.replace(
        '<div class="field__item">PPh - Pasal 21</div><div class="field__item">KUP</div>', ""
    )
    enriched = djp_peraturan.parse_detail(html, page_url="https://pajak.go.id/id/peraturan/uu-3-2009")
    # [] = "DJP gives no tax category" (down-ranked), unlike a missing key = "not enriched yet"
    assert enriched.updates["tags"] == {"kategori_pajak": [], "jenis_pajak": []}


def test_default_type_order_puts_core_tax_regulations_first() -> None:
    order = make_settings().djp_document_type_ids
    # UU, Perpu, PP, PMK before the decree volume (PER/KEP-DJP, KMK) and Perpres
    assert order[:4] == ["13926", "13904", "13902", "13899"]
    assert order.index("13881") > order.index("13894") and order[-1] == "13903"
