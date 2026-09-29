"""Public API contract (request and response models)."""

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Config & auth -----------------------------------------------------------------------


class DomainInfo(ApiModel):
    key: str
    label: str
    short_label: str
    description: str
    suggested_questions: list[str]


class AppConfig(ApiModel):
    app_name: str
    version: str
    environment: str
    auth_enabled: bool
    domains: list[DomainInfo]
    models: list[str]
    default_model: str
    llm_configured: bool
    general_knowledge_fallback: bool
    embedding_model: str
    reranker: str
    ocr_available: bool
    max_upload_mb: int
    allowed_upload_extensions: list[str]


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class UserInfo(ApiModel):
    id: uuid.UUID | None
    email: str
    name: str | None = None
    role: str


# --- Chat -------------------------------------------------------------------------------


class ChatRequest(BaseModel):
    message: str = Field(default="", max_length=8000)
    domain: str = "finance"
    conversation_id: uuid.UUID | None = None
    model: str | None = None
    regenerate: bool = False
    sources: list[str] = Field(default_factory=list, max_length=20)
    document_types: list[str] = Field(default_factory=list, max_length=20)
    statuses: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("message")
    @classmethod
    def strip_message(cls, value: str) -> str:
        return value.strip()


class ChatResponse(ApiModel):
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    answer: str
    answer_mode: Literal["grounded", "general", "no_answer"]
    citations: list[dict[str, Any]]
    warnings: list[str]
    unverified_references: list[str]
    is_sufficient: bool
    near_misses: list[dict[str, Any]]
    model: str | None
    usage: dict[str, Any] | None
    cost: float | None
    latency_ms: float
    retrieval_log_id: uuid.UUID


class MessageOut(ApiModel):
    id: uuid.UUID
    role: str
    content: str
    citations: list[dict[str, Any]]
    meta: dict[str, Any]
    status: str
    model: str | None
    feedback_rating: int | None
    feedback_comment: str | None
    created_at: datetime


class ConversationSummaryOut(ApiModel):
    id: uuid.UUID
    title: str
    domain: str
    message_count: int
    created_at: datetime
    updated_at: datetime


class ConversationOut(ApiModel):
    id: uuid.UUID
    title: str
    domain: str
    created_at: datetime
    updated_at: datetime
    messages: list[MessageOut]


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    domain: str = "finance"


class ConversationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    domain: str | None = None


class FeedbackRequest(BaseModel):
    rating: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=2000)


# --- Resources & sources ----------------------------------------------------------------


class SourceOut(ApiModel):
    key: str
    name: str
    issuer: str | None
    domain: str
    source_type: str
    authority_score: float
    base_url: str | None
    description: str | None
    enabled: bool
    crawl_status: str
    last_crawled_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    last_discovered_count: int | None
    document_count: int = 0
    indexed_count: int = 0
    failed_count: int = 0
    chunk_count: int = 0


class ResourceOut(ApiModel):
    id: uuid.UUID
    source: str
    source_name: str
    source_type: str
    domain: str
    title: str
    subject: str | None
    document_number: str | None
    document_type: str | None
    regulation_type: str | None
    regulation_key: str | None
    issuer: str | None
    year: int | None
    publication_date: date | None
    enactment_date: date | None
    promulgation_date: date | None
    effective_date: date | None
    status: str
    status_label: str
    status_basis: str | None
    url: str | None
    document_url: str | None
    language: str
    crawl_status: str
    processing_error: str | None
    chunk_count: int
    version_count: int
    tags: dict[str, Any]
    last_crawled_at: datetime | None
    last_processed_at: datetime | None
    updated_at: datetime


class VersionOut(ApiModel):
    id: uuid.UUID
    version_number: int
    file_hash: str
    content_hash: str | None
    files: list[dict[str, Any]]
    page_count: int | None
    extraction_method: str | None
    ocr_page_count: int
    text_char_count: int
    processing_status: str
    is_latest: bool
    embedding_model: str | None
    chunk_count: int
    created_at: datetime
    processed_at: datetime | None


class RelationOut(ApiModel):
    relation: str
    relation_type: str
    reference: str
    target_regulation_key: str | None
    target_document_id: uuid.UUID | None
    direction: Literal["outgoing", "incoming"]
    origin: str


class ResourceDetail(ResourceOut):
    summary: str | None
    key_topics: list[Any]
    important_articles: list[Any]
    source_metadata: dict[str, Any]
    versions: list[VersionOut]
    relations: list[RelationOut]
    recent_errors: list[dict[str, Any]]


class ResourcePage(ApiModel):
    items: list[ResourceOut]
    total: int
    page: int
    page_size: int


class FacetValue(ApiModel):
    value: str
    label: str
    count: int


class ResourceFacets(ApiModel):
    sources: list[FacetValue]
    domains: list[FacetValue]
    document_types: list[FacetValue]
    statuses: list[FacetValue]
    crawl_statuses: list[FacetValue]
    years: list[FacetValue]


class ChunkOut(ApiModel):
    id: uuid.UUID
    chunk_index: int
    chunk_type: str
    heading: str
    text: str
    token_count: int
    page_start: int | None
    page_end: int | None
    article: str | None
    paragraph: str | None
    hierarchy: str | None
    file_url: str | None


class ChunkPage(ApiModel):
    items: list[ChunkOut]
    total: int
    page: int
    page_size: int


# --- Search -----------------------------------------------------------------------------


class SearchHit(ApiModel):
    chunk_id: uuid.UUID
    location: str
    page_start: int | None
    page_end: int | None
    snippet: str
    score: float
    open_url: str | None


class SearchResultDocument(ApiModel):
    document_id: uuid.UUID
    title: str
    document_number: str | None
    document_type: str | None
    source: str
    source_name: str
    issuer: str | None
    status: str
    status_label: str
    effective_date: date | None
    enactment_date: date | None
    url: str | None
    document_url: str | None
    score: float
    hits: list[SearchHit]


class SearchResponse(ApiModel):
    query: str
    domain: str
    analysis: dict[str, Any]
    results: list[SearchResultDocument]
    total_candidates: int
    took_ms: float


# --- Ingestion & upload -----------------------------------------------------------------


class IngestionRequest(BaseModel):
    sources: list[str] = Field(default_factory=list)
    max_documents_per_source: int | None = Field(default=None, ge=1, le=100000)
    full_scan: bool = False
    force: bool = False
    reprocess: bool = False


class JobOut(ApiModel):
    id: uuid.UUID
    job_type: str
    status: str
    stage: str
    params: dict[str, Any]
    progress: dict[str, Any]
    error_message: str | None
    cancel_requested: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    heartbeat_at: datetime | None


class IngestionErrorOut(ApiModel):
    id: int
    job_id: uuid.UUID | None
    document_id: uuid.UUID | None
    document_title: str | None = None
    source_key: str | None
    stage: str
    error_type: str
    message: str
    suggested_action: str | None
    url: str | None
    created_at: datetime


class JobDetail(JobOut):
    errors: list[IngestionErrorOut]


class UploadResponse(ApiModel):
    document_id: uuid.UUID
    job_id: uuid.UUID | None
    duplicate: bool
    message: str


# --- Admin ------------------------------------------------------------------------------


class VectorIndexStatus(ApiModel):
    initialized: bool
    embedding_model: str
    embedding_dimension: int
    embedded_chunks: int
    total_chunks: int
    missing_embeddings: int
    reindex_required: bool
    index_type: str | None
    other_models: list[dict[str, Any]]


class AdminStats(ApiModel):
    documents: int
    documents_by_status: dict[str, int]
    documents_by_crawl_status: dict[str, int]
    documents_by_domain: dict[str, int]
    chunks: int
    sources: list[SourceOut]
    vector_index: VectorIndexStatus
    last_sync_at: datetime | None
    failed_documents: int
    active_job: JobOut | None
    recent_jobs: list[JobOut]
    llm_model: str
    llm_configured: bool
    reranker: str
    storage_bytes: int
    database_bytes: int
    queries_total: int
    queries_last_7_days: int
    no_evidence_rate: float | None
    avg_latency_ms: float | None
    tokens_input: int
    tokens_output: int
    estimated_cost: float
    feedback_positive: int
    feedback_negative: int


class LogSummary(ApiModel):
    id: uuid.UUID
    created_at: datetime
    domain: str
    query: str
    status: str
    is_sufficient: bool | None
    citation_count: int
    latency_ms: float | None
    model: str | None
    estimated_cost: float | None
    warnings: list[Any]


class LogPage(ApiModel):
    items: list[LogSummary]
    total: int
    page: int
    page_size: int


class LogDetail(LogSummary):
    user_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    message_id: uuid.UUID | None
    retrieval_query: str | None
    query_analysis: dict[str, Any]
    candidates: list[Any]
    final_context: list[Any]
    context_tokens: int
    embedding_model: str | None
    reranker: str | None
    stage_latency: dict[str, Any]
    input_tokens: int | None
    output_tokens: int | None
    cited_chunk_ids: list[Any]
    answer: str | None
    error: str | None


class DebugRetrieveRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    domain: str = "finance"
    sources: list[str] = Field(default_factory=list)
    use_reranker: bool = True
    include_prompt: bool = False


class DebugRetrieveResponse(ApiModel):
    trace: dict[str, Any]
    evidence: list[dict[str, Any]]
    prompt: str | None
    is_sufficient: bool
