"""Application configuration.

Every tunable of the platform lives here so that behaviour (models, ranking weights,
chunk sizes, crawl politeness, cost controls) can be changed through environment
variables without touching code. See ``.env.example`` for documentation of each value.
"""

import json
from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

CommaList = Annotated[list[str], NoDecode]


def _split_list(value: Any) -> Any:
    """Accept either a JSON array or a comma-separated string for list settings."""
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            return json.loads(stripped)
        return [item.strip() for item in stripped.split(",") if item.strip()]
    return value


class Settings(BaseSettings):
    # --- Application -----------------------------------------------------------------
    app_name: str = "RAG Finance API"
    app_env: Literal["development", "test", "production"] = "development"
    app_version: str = "1.0.0"
    debug: bool = False
    log_level: str = "INFO"
    api_prefix: str = "/api"
    cors_origins: CommaList = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # --- Security --------------------------------------------------------------------
    secret_key: SecretStr | None = None
    auth_enabled: bool = True
    session_cookie_name: str = "rf_session"
    session_ttl_hours: int = 12
    session_cookie_secure: bool | None = None
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: SecretStr | None = None
    rate_limit_chat_per_minute: int = 20
    rate_limit_login_per_minute: int = 10

    # --- Database --------------------------------------------------------------------
    database_url: str = "postgresql+psycopg://ragfinance:ragfinance@localhost:5432/ragfinance"
    database_pool_size: int = 10
    database_echo: bool = False
    fts_config: str = "indonesian"

    # --- File storage & uploads ------------------------------------------------------
    storage_dir: str = "backend/.data/files"
    max_upload_mb: int = 50
    max_download_mb: int = 80
    allowed_upload_extensions: CommaList = Field(
        default_factory=lambda: ["pdf", "docx", "txt", "md", "html", "htm"]
    )

    # --- LLM (OpenRouter) ------------------------------------------------------------
    openrouter_api_key: SecretStr | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "deepseek/deepseek-v4-flash"
    openrouter_site_url: str | None = None
    openrouter_app_name: str = "RAG Finance"
    llm_models: CommaList = Field(default_factory=list)
    llm_temperature: float = 0.1
    llm_max_output_tokens: int = 1800
    llm_pricing: dict[str, dict[str, float]] = Field(default_factory=dict)
    request_timeout_seconds: float = 60.0
    llm_stream_idle_timeout_seconds: float = 120.0

    # --- Embeddings ------------------------------------------------------------------
    embedding_provider: Literal["openrouter", "openai_compatible", "fastembed", "hashing"] = (
        "openrouter"
    )
    embedding_model: str = "qwen/qwen3-embedding-0.6b"
    embedding_dimension: int = 1024
    embedding_base_url: str | None = None
    embedding_api_key: SecretStr | None = None
    embedding_batch_size: int = 32
    embedding_query_prefix: str = (
        "Instruct: Given a question about Indonesian financial or tax regulation, "
        "retrieve regulatory passages that answer it\nQuery: "
    )
    embedding_document_prefix: str = ""
    embedding_send_dimensions: bool = False
    embedding_timeout_seconds: float = 60.0

    # --- Reranking -------------------------------------------------------------------
    reranker_provider: Literal["none", "llm", "http", "cross_encoder"] = "none"
    reranker_model: str | None = None
    reranker_base_url: str | None = None
    reranker_api_key: SecretStr | None = None
    reranker_top_n: int = 20
    reranker_weight: float = 0.65

    # --- Retrieval & ranking ---------------------------------------------------------
    retrieval_vector_candidates: int = 40
    retrieval_keyword_candidates: int = 40
    retrieval_rrf_k: int = 60
    ranking_weight_semantic: float = 1.0
    ranking_weight_keyword: float = 1.0
    ranking_weight_authority: float = 0.15
    ranking_weight_status: float = 0.25
    ranking_weight_metadata: float = 0.35
    ranking_weight_recency: float = 0.05
    ranking_weight_title: float = 0.3
    retrieval_min_similarity: float = 0.35
    context_max_tokens: int = 6000
    context_max_chunks: int = 10
    context_max_chunks_per_document: int = 4
    query_rewrite_mode: Literal["off", "followup", "always"] = "followup"

    # --- Conversation memory ---------------------------------------------------------
    memory_recent_messages: int = 6
    memory_summarize_after_messages: int = 10
    memory_summary_mode: Literal["llm", "extractive", "off"] = "llm"
    memory_max_message_tokens: int = 600

    # --- Chunking --------------------------------------------------------------------
    chunk_target_tokens: int = 380
    chunk_max_tokens: int = 700
    chunk_min_tokens: int = 60
    chunk_overlap_tokens: int = 40

    # --- Ingestion / crawling --------------------------------------------------------
    sources_enabled: CommaList = Field(
        default_factory=lambda: ["bi_jdih", "ojk_regulasi", "sikepo", "djp_peraturan"]
    )
    ingestion_concurrency: int = 3
    # Crawl sources concurrently (they live on different servers; politeness is per host).
    ingestion_parallel_sources: bool = True
    # Stop processing new documents when free disk space drops below this threshold.
    ingestion_min_free_disk_mb: int = 2000
    # Keep a copy of every downloaded official file (provenance / re-processing without
    # re-downloading). Uploaded files are always kept.
    storage_retain_downloads: bool = True
    crawler_user_agent: str = (
        "Mozilla/5.0 (compatible; RAGFinanceBot/1.0; regulatory research indexer)"
    )
    crawler_request_delay_seconds: float = 0.5
    crawler_timeout_seconds: float = 60.0
    crawler_max_retries: int = 3
    crawler_respect_robots: bool = True
    crawler_recheck_after_days: int = 30
    crawler_known_pages_before_stop: int = 3
    # Extra public intermediate CAs for official servers with incomplete TLS chains.
    crawler_extra_ca_file: str | None = "backend/certs/extra-intermediates.pem"
    # DJP document type ids: UU, Perpu, PP, Perpres, PMK, KMK, PER-DJP, KEP-DJP.
    djp_document_type_ids: CommaList = Field(
        default_factory=lambda: [
            "13926", "13904", "13902", "13903", "13899", "13881", "13894", "13877",
        ]
    )
    # Periodic notices that add noise (weekly exchange rates, interest-rate tables).
    djp_exclude_title_patterns: CommaList = Field(
        default_factory=lambda: [r"^nilai kurs", r"^tarif bunga sebagai dasar"]
    )
    ocr_provider: Literal["tesseract", "none"] = "tesseract"
    ocr_languages: str = "ind+eng"
    ocr_min_chars_per_page: int = 80
    ocr_max_pages: int = 300
    ocr_dpi: int = 200
    summarizer_provider: Literal["extractive", "llm", "none"] = "extractive"
    summarizer_model: str | None = None
    summarizer_max_input_tokens: int = 12000

    # --- Mrscraper MCP (optional fetch transport for hard-to-reach sources) ----------
    mrscraper_mcp_url: str = "https://mcp.mrscraper.com/mcp"
    mrscraper_api_token: SecretStr | None = None
    retrieval_timeout_seconds: float = 120.0

    # --- Observability ---------------------------------------------------------------
    log_retrieval_context: bool = True
    retrieval_log_retention_days: int = 90

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator(
        "cors_origins",
        "llm_models",
        "allowed_upload_extensions",
        "sources_enabled",
        "djp_document_type_ids",
        "djp_exclude_title_patterns",
        mode="before",
    )
    @classmethod
    def parse_lists(cls, value: Any) -> Any:
        return _split_list(value)

    @field_validator(
        "secret_key",
        "bootstrap_admin_email",
        "bootstrap_admin_password",
        "openrouter_api_key",
        "embedding_api_key",
        "embedding_base_url",
        "reranker_api_key",
        "reranker_base_url",
        "reranker_model",
        "mrscraper_api_token",
        "summarizer_model",
        mode="before",
    )
    @classmethod
    def empty_to_none(cls, value: Any) -> Any:
        """An empty assignment in .env (e.g. ``OPENROUTER_API_KEY=``) means "not set"."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("llm_pricing", mode="before")
    @classmethod
    def parse_pricing(cls, value: Any) -> Any:
        if isinstance(value, str):
            return json.loads(value) if value.strip() else {}
        return value

    @field_validator("allowed_upload_extensions")
    @classmethod
    def normalize_extensions(cls, value: list[str]) -> list[str]:
        return [item.lower().lstrip(".") for item in value]

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        if self.app_env == "production":
            if not self.auth_enabled:
                raise ValueError("AUTH_ENABLED must be true when APP_ENV=production.")
            if self.secret_key is None or len(self.secret_key.get_secret_value()) < 32:
                raise ValueError(
                    "SECRET_KEY must be set to at least 32 characters when APP_ENV=production."
                )
        if self.chunk_min_tokens >= self.chunk_target_tokens:
            raise ValueError("CHUNK_MIN_TOKENS must be smaller than CHUNK_TARGET_TOKENS.")
        if self.chunk_target_tokens > self.chunk_max_tokens:
            raise ValueError("CHUNK_TARGET_TOKENS must not exceed CHUNK_MAX_TOKENS.")
        return self

    # --- Derived values ----------------------------------------------------------------
    @property
    def available_models(self) -> list[str]:
        models = list(dict.fromkeys([self.openrouter_model, *self.llm_models]))
        return [model for model in models if model]

    @property
    def cookie_secure(self) -> bool:
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.app_env == "production"

    @property
    def is_test(self) -> bool:
        return self.app_env == "test"


@lru_cache
def get_settings() -> Settings:
    return Settings()
