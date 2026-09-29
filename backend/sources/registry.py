"""Registry of knowledge sources.

To add a source: implement a ``SourceCrawler`` in ``backend/sources/<name>.py``, expose
its ``DEFINITION`` and add it to ``_CRAWLED`` below. Enable it with ``SOURCES_ENABLED``.
"""

from backend.sources import bi_jdih, djp_peraturan, jdih_kemenkeu, ojk_regulasi, sikepo
from backend.sources.base import SourceDefinition
from backend.sources.upload import UPLOAD_DEFINITIONS

_CRAWLED: tuple[SourceDefinition, ...] = (
    bi_jdih.DEFINITION,
    ojk_regulasi.DEFINITION,
    sikepo.DEFINITION,
    djp_peraturan.DEFINITION,
    jdih_kemenkeu.DEFINITION,
)

SOURCES: dict[str, SourceDefinition] = {
    definition.key: definition for definition in (*_CRAWLED, *UPLOAD_DEFINITIONS.values())
}


def get_source(key: str) -> SourceDefinition:
    try:
        return SOURCES[key]
    except KeyError as exc:
        raise KeyError(f"Unknown source '{key}'. Known sources: {', '.join(SOURCES)}") from exc


def crawlable_sources(enabled: list[str]) -> list[SourceDefinition]:
    return [SOURCES[key] for key in enabled if key in SOURCES and SOURCES[key].crawler_class is not None]
