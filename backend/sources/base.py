"""Source crawler framework.

Adding a new authoritative source means writing one ``SourceCrawler`` subclass with two
methods and registering a ``SourceDefinition`` - the ETL pipeline, versioning, chunking,
embedding and retrieval work unchanged:

* ``discover()`` walks the official listing (pagination included) and yields cheap
  listing-level records;
* ``enrich()`` fetches the per-document detail (full metadata, succession relations
  and the official file URLs) and is only called for new or changed documents.
"""

import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from bs4 import BeautifulSoup

from backend.config.settings import Settings
from backend.ingestion.text import sha256_text

if TYPE_CHECKING:
    from backend.ingestion.http import PoliteHttpClient


@dataclass(frozen=True)
class SourceDefinition:
    key: str
    name: str
    issuer: str
    domain: str
    source_type: str
    authority_score: float
    base_url: str
    description: str
    allowed_hosts: frozenset[str]
    crawler_class: type["SourceCrawler"] | None = None


@dataclass
class DiscoveredDocument:
    external_id: str
    title: str
    url: str | None = None
    document_url: str | None = None
    document_number: str | None = None
    document_type: str | None = None
    regulation_type: str | None = None
    issuer: str | None = None
    subject: str | None = None
    year: int | None = None
    publication_date: date | None = None
    enactment_date: date | None = None
    promulgation_date: date | None = None
    effective_date: date | None = None
    status: str | None = None
    status_basis: str | None = None
    tags: dict[str, Any] = field(default_factory=dict)
    source_metadata: dict[str, Any] = field(default_factory=dict)

    def listing_hash(self) -> str:
        """Hash of listing-level fields; a change triggers re-enrichment of the document."""
        payload = asdict(self)
        return sha256_text(json.dumps(payload, sort_keys=True, default=str))


@dataclass
class FileRef:
    url: str
    filename: str | None = None
    role: str = "main"
    inline_content: bytes | None = None
    kind_hint: str | None = None


@dataclass
class DocumentSnapshot:
    """The subset of a stored document a crawler needs for enrichment."""

    id: str
    external_id: str
    url: str | None
    document_url: str | None
    document_number: str | None
    document_type: str | None
    source_metadata: dict[str, Any]


@dataclass
class EnrichedDocument:
    updates: dict[str, Any] = field(default_factory=dict)
    relations: list[tuple[str, str]] = field(default_factory=list)
    files: list[FileRef] = field(default_factory=list)
    source_metadata: dict[str, Any] = field(default_factory=dict)


class KnownDocuments:
    """Listing hashes of documents already stored for a source (for incremental crawls)."""

    def __init__(self, hashes: dict[str, str | None]) -> None:
        self._hashes = hashes

    def is_unchanged(self, document: DiscoveredDocument) -> bool:
        stored = self._hashes.get(document.external_id)
        return stored is not None and stored == document.listing_hash()

    def __contains__(self, external_id: str) -> bool:
        return external_id in self._hashes

    def __len__(self) -> int:
        return len(self._hashes)


class SourceCrawler(ABC):
    definition: SourceDefinition

    def __init__(self, settings: Settings, http: "PoliteHttpClient") -> None:
        self.settings = settings
        self.http = http

    @abstractmethod
    def discover(
        self, *, known: KnownDocuments, full: bool, limit: int | None
    ) -> AsyncIterator[DiscoveredDocument]:
        """Yield documents from the official listing.

        ``full=False`` allows paginated crawlers to stop early once they only see
        documents that are known and unchanged (listings are newest-first).
        """

    async def enrich(self, document: DocumentSnapshot) -> EnrichedDocument:
        files = [FileRef(document.document_url)] if document.document_url else []
        return EnrichedDocument(files=files)


def make_soup(html: str | bytes) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:  # lxml not installed
        return BeautifulSoup(html, "html.parser")


def status_from_label(label: str | None) -> str | None:
    if not label:
        return None
    normalized = label.strip().lower()
    if normalized in {"berlaku", "aktif", "active", "masih berlaku"}:
        return "active"
    if normalized in {"tidak berlaku", "tidak aktif", "inactive", "tidak berlaku lagi"}:
        return "inactive"
    if "dicabut" in normalized:
        return "revoked"
    return None
