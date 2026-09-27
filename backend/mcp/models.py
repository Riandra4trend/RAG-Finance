"""Data models of the optional Mrscraper MCP transport."""

from datetime import datetime, timezone

from pydantic import AnyHttpUrl, BaseModel, Field


class SearchResult(BaseModel):
    title: str
    url: AnyHttpUrl
    snippet: str | None = None
    rank: int


class RetrievedPage(BaseModel):
    url: AnyHttpUrl
    title: str | None = None
    status_code: int | None = None
    raw_html: str | None = Field(default=None, exclude=True)
    text: str
    excerpt: str
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RetrievalDocument(BaseModel):
    title: str
    url: AnyHttpUrl
    content: str
    excerpt: str
    rank: int
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
