"""Application configuration.

Every tunable of the platform lives here so that behaviour (models, ranking weights,
chunk sizes, crawl politeness, cost controls) can be changed through environment
variables without touching code. See ``.env.example`` for documentation of each value.
"""

import json
from functools import lru_cache
from pathlib import PurePath
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from backend.config.version import resolve_app_version

CommaList = Annotated[list[str], NoDecode]
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
LOG_LEVEL_ALIASES = {"WARN": "WARNING", "FATAL": "CRITICAL"}
PRODUCTION_LOG_LEVEL = "INFO"
DEVELOPMENT_LOG_LEVEL = "DEBUG"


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
    # The root package.json version wins; APP_VERSION is the fallback (the Docker image has no package.json).
    app_version: str = ""
    debug: bool = False
    # Empty: INFO in production, DEBUG elsewhere.
    log_level: str = ""
    # auto: JSON lines in production, readable lines elsewhere.
    log_format: Literal["auto", "json", "pretty"] = "auto"
    api_prefix: str = "/api"
    cors_origins: CommaList = Field(
        default_factory=lambda: [
            "http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:3010", "http://127.0.0.1:3010",
        ]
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
    # Tried in order when the selected model is overloaded (5xx) or out of quota (429).
    llm_fallback_models: CommaList = Field(default_factory=list)
    llm_temperature: float = 0.1
    llm_max_output_tokens: int = 1800
    llm_pricing: dict[str, dict[str, float]] = Field(default_factory=dict)
    request_timeout_seconds: float = 60.0
    llm_stream_idle_timeout_seconds: float = 120.0
    # A model that sends nothing for this long (0 = no limit) is replaced by the next of
    # LLM_FALLBACK_MODELS: overloaded free-tier models sometimes accept a request and stall.
    llm_first_token_timeout_seconds: float = Field(default=60.0, ge=0)

    # --- LLM (Google Gemini, OpenAI-compatible endpoint) ------------------------------
    # Used when OPENROUTER_API_KEY is not set.
    gemini_api_key: SecretStr | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    gemini_model: str = "gemini-3.8-flash"
    gemini_reasoning_effort: Literal["none", "minimal", "low", "medium", "high"] | None = "low"
    # Thinking tokens count toward the output limit, so this is added to every max_tokens.
    gemini_thinking_tokens: int = 4096

    # --- Embeddings ------------------------------------------------------------------
    embedding_provider: Literal["openrouter", "openai_compatible", "gemini", "fastembed", "hashing"] = (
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
    # Process-wide pacing (Gemini): each TEXT in a batch counts as one request; 0 = unlimited.
    embedding_requests_per_minute: int = Field(default=0, ge=0)
    # Estimated input tokens per minute (``estimate_tokens``, ~3.8 characters per token).
    embedding_tokens_per_minute: int = Field(default=0, ge=0)
    # Keep retrying HTTP 429 this long before stopping the job (documents stay pending).
    embedding_rate_limit_max_wait_seconds: float = Field(default=900.0, ge=0)
    # Daily quota exhausted: "stop" ends the job (documents stay pending), "wait" sleeps
    # until the reset at midnight Pacific.
    embedding_daily_quota_action: Literal["stop", "wait"] = "stop"
    # Chat never waits longer than this for the embedding quota, or for a local model that is
    # still loading (keyword search instead).
    embedding_query_max_wait_seconds: float = Field(default=10.0, ge=0)
    # Local models (fastembed): ONNX threads per inference (0 = onnxruntime default, one per
    # physical core) and the directory the model is downloaded to once (fastembed cache_dir).
    embedding_threads: int = Field(default=0, ge=0)
    embedding_cache_dir: str | None = "backend/.data/models"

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
    # Subtracted from tax documents whose only DJP category is "Lainnya" (an empty list means
    # "not categorised", like a missing one, and is not penalised).
    ranking_weight_off_topic: float = 0.2
    # Subtracted from a revoked chunk whose successor regulation is also retrieved (current mode).
    ranking_succession_demotion: float = Field(default=0.3, ge=0)
    # Embedding-model specific: 0.35 suits qwen3-embedding; gemini-embedding-2 scores even
    # unrelated chunks 0.54-0.62, so use about 0.60 there; e5 models score everything
    # 0.77-0.91: 0.834 for multilingual-e5-small, between the highest off-topic (0.832) and the
    # lowest relevant (0.835) top score measured (calibrate with backend/evaluation).
    retrieval_min_similarity: float = 0.35
    # Searches per part of a multi-part question (planner.PlanPart), on top of the whole question's.
    retrieval_part_vector_candidates: int = Field(default=24, ge=1)
    retrieval_part_keyword_candidates: int = Field(default=24, ge=1)
    # Relevance floor of chunks of a regulation the query planner proposed (Candidate.planned_match;
    # 0.6 with an article match), below the 0.55 / 0.7 of a regulation the user names.
    retrieval_planned_ref_floor: float = Field(default=0.45, ge=0, le=1)
    # Append the question's glossary topics to the embedded text ("... (wajib pajak badan)"). A
    # colloquial question embeds closer to the statutory text without them; plan parts embed
    # statutory wording of their own.
    retrieval_embed_topic_suffix: bool = False
    # pgvector HNSW candidate list per scan (recall vs. latency, max 1000) and the over-fetch of
    # the filtered k-NN scan (limit x overfetch rows, then the exact order).
    retrieval_hnsw_ef_search: int = Field(default=400, ge=1, le=1000)
    retrieval_vector_overfetch: int = Field(default=4, ge=1)
    # Time limit of one vector search statement (0 = none); a search that runs out finds nothing
    # and the question is answered from the other searches.
    retrieval_vector_statement_timeout_ms: int = Field(default=1500, ge=0)
    # Full-text concepts found in more than this share of a domain's chunks only rank, never filter.
    keyword_high_df_ratio: float = Field(default=0.12, ge=0, le=1)
    # The loosest full-text tier ("any") only combines concepts at most this common.
    keyword_any_tier_max_df: float = Field(default=0.03, ge=0, le=1)
    # Time limit of one full-text tier query (0 = none); a tier that runs out keeps the rows
    # the stricter tiers found.
    keyword_statement_timeout_ms: int = Field(default=800, ge=0)
    # Time all full-text searches of one question may take together in one domain (the question's,
    # each plan part's and those inside named or planned regulations; 0 = none): each tier gets
    # at most what is left, and no tier starts once it is spent.
    keyword_phase_budget_ms: int = Field(default=1200, ge=0)
    # Word document frequencies per domain (JSON built from ts_stat after ingestion by
    # backend/scripts/build_lexeme_stats.py; re-read within a minute of a rebuild). Empty = next
    # to STORAGE_DIR (backend/.data/lexeme_df.json natively, /app/data/lexeme_df.json in Docker,
    # inside the persistent volume). When the file is missing a built-in list of common words is used.
    lexeme_stats_path: str | None = None
    context_max_tokens: int = 6000
    context_max_chunks: int = 10
    context_max_chunks_per_document: int = 4
    # Questions with several parts: more evidence in all, and at least this many chunks per part.
    context_max_chunks_multipart: int = Field(default=12, ge=1)
    context_min_chunks_per_part: int = Field(default=2, ge=0)
    # Chunks per regulation, counting its copies from every source together.
    context_max_chunks_per_regulation: int = Field(default=4, ge=1)
    # Chunks with the latest amended wording of articles (e.g. UU PPh Pasal 17 as restated
    # by UU HPP) added next to the older wording in the evidence, on top of the
    # CONTEXT_MAX_CHUNKS retrieved ones; 0 disables. CONTEXT_MAX_TOKENS still holds: above it
    # they displace the lowest-ranked evidence.
    context_max_amendment_chunks: int = 4
    query_rewrite_mode: Literal["off", "followup", "always"] = "followup"

    # --- Domain routing & query planning ---------------------------------------------
    # A question asked without a domain goes to the domain whose words it uses
    # (glossary.DOMAIN_HINTS) when that domain leads by at least this many words.
    domain_routing_margin: int = Field(default=1, ge=1)
    # On a tie, search the tied domains concurrently and keep the better result (sufficient
    # evidence first). false: a tie goes to tax when both domains' words occur, else to finance.
    domain_dual_retrieval: bool = True
    # How a question is split into parts with their own searches (retrieval/planner.py):
    # off       : no plan, the whole question is searched as one query
    # heuristic : a deterministic plan from the glossary (no LLM call)
    # auto      : one LLM call, skipped when the question names its regulation and article or
    #             the glossary already maps every part to regulations (never for a follow-up:
    #             the planner's standalone rewrite replaces the separate rewrite call)
    # always    : one LLM call per question
    # A planner model that fails, times out or is replaced by a fallback model is paused for
    # rag.service.PLANNER_COOLDOWN_SECONDS (heuristic plans meanwhile).
    query_planner_mode: Literal["off", "heuristic", "auto", "always"] = "auto"
    # Empty = the cheapest configured chat model ("lite"/"nano", then "mini"/"haiku"/"small"/"flash").
    query_planner_model: str | None = None
    # A planner call that takes longer (or fails) falls back to the heuristic plan.
    query_planner_timeout_seconds: float = Field(default=3.5, gt=0)
    query_planner_max_parts: int = Field(default=3, ge=1)
    query_planner_max_queries_per_part: int = Field(default=2, ge=1)
    # Plans kept per process for repeated questions (0 = no cache).
    query_planner_cache_size: int = Field(default=512, ge=0)

    # --- Answer policy ---------------------------------------------------------------
    # false: explicit no-answer when the indexed sources do not answer (no LLM call).
    # true : one more LLM call with a separate prompt: a general-knowledge answer labelled
    #        "Jawaban umum: belum diverifikasi ...", without citations.
    general_knowledge_fallback: bool = False
    # Only with GENERAL_KNOWLEDGE_FALLBACK=true (no general knowledge at all otherwise): a cited
    # answer may cover the parts of the question no evidence answers in a labelled
    # general-knowledge section (answer mode "hybrid"); without it a gap is said to be missing.
    answer_hybrid_mode: bool = True
    # Only with ANSWER_HYBRID_MODE (and so GENERAL_KNOWLEDGE_FALLBACK): the model first states which
    # evidence answers the question and which parts it leaves open (a hidden <relevansi> line),
    # which decides grounded / hybrid / general on one stream.
    answer_relevance_tag: bool = True
    # Practical tax questions ("apakah ada pajaknya", an amount): short answer, taxes that apply,
    # worked example, conditions, obligations and clarifying questions.
    answer_practical_template: bool = True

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
        default_factory=lambda: ["bi_jdih", "ojk_regulasi", "sikepo", "djp_peraturan", "jdih_kemenkeu"]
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
    # DJP document type ids, most tax-relevant first (discovery order):
    # UU, Perpu, PP, PMK, PER-DJP, KEP-DJP, KMK, Perpres.
    djp_document_type_ids: CommaList = Field(
        default_factory=lambda: [
            "13926", "13904", "13902", "13899", "13894", "13877", "13881", "13903",
        ]
    )
    # Periodic notices that add noise (weekly exchange rates, interest-rate tables).
    djp_exclude_title_patterns: CommaList = Field(
        default_factory=lambda: [r"^nilai kurs", r"^tarif bunga sebagai dasar"]
    )
    # JDIH Kemenkeu search forms ("bentuk") walked for tax regulations, most tax-relevant
    # first: UU, Perpu, PP, PMK, PER/KEP Dirjen (DJP only), KMK, Perpres.
    jdih_kemenkeu_forms: CommaList = Field(
        default_factory=lambda: [
            "Undang-Undang", "Peraturan Pemerintah Pengganti Undang-Undang", "Peraturan Pemerintah",
            "Peraturan Menteri", "Peraturan Unit Eselon I", "Keputusan Unit Eselon I", "Keputusan Menteri",
            "Peraturan Presiden",
        ]
    )
    jdih_kemenkeu_exclude_title_patterns: CommaList = Field(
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
        "llm_fallback_models",
        "allowed_upload_extensions",
        "sources_enabled",
        "djp_document_type_ids",
        "djp_exclude_title_patterns",
        "jdih_kemenkeu_forms",
        "jdih_kemenkeu_exclude_title_patterns",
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
        "gemini_api_key",
        "gemini_reasoning_effort",
        "embedding_api_key",
        "embedding_base_url",
        "reranker_api_key",
        "reranker_base_url",
        "reranker_model",
        "mrscraper_api_token",
        "summarizer_model",
        "query_planner_model",
        "lexeme_stats_path",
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

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: Any) -> Any:
        if value is None:
            return ""
        if not isinstance(value, str):
            return value
        name = value.strip().upper()
        name = LOG_LEVEL_ALIASES.get(name, name)
        if name and name not in LOG_LEVELS:
            raise ValueError(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}.")
        return name

    @model_validator(mode="after")
    def resolve_defaults(self) -> "Settings":
        if not self.log_level:
            self.log_level = PRODUCTION_LOG_LEVEL if self.app_env == "production" else DEVELOPMENT_LOG_LEVEL
        self.app_version = resolve_app_version(self.app_version)
        return self

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        if self.app_env == "production":
            if not self.auth_enabled:
                raise ValueError("AUTH_ENABLED must be true when APP_ENV=production.")
            if self.debug:
                raise ValueError("DEBUG must be false when APP_ENV=production (it sends tracebacks to clients).")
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
    def llm_provider(self) -> Literal["openrouter", "gemini"]:
        """OpenRouter when its key is set, otherwise Gemini when its key is set."""
        if self.openrouter_api_key is None and self.gemini_api_key is not None:
            return "gemini"
        return "openrouter"

    @property
    def llm_api_key(self) -> SecretStr | None:
        return self.gemini_api_key if self.llm_provider == "gemini" else self.openrouter_api_key

    @property
    def llm_base_url(self) -> str:
        return self.gemini_base_url if self.llm_provider == "gemini" else self.openrouter_base_url

    @property
    def llm_default_model(self) -> str:
        return self.gemini_model if self.llm_provider == "gemini" else self.openrouter_model

    @property
    def available_models(self) -> list[str]:
        models = list(dict.fromkeys([self.llm_default_model, *self.llm_models]))
        return [model for model in models if model]

    @property
    def cookie_secure(self) -> bool:
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.app_env == "production"

    @property
    def is_test(self) -> bool:
        return self.app_env == "test"

    @property
    def lexeme_stats_file(self) -> str:
        """LEXEME_STATS_PATH, or lexeme_df.json next to STORAGE_DIR (inside Docker's persistent volume)."""
        if self.lexeme_stats_path:
            return self.lexeme_stats_path
        return str(PurePath(self.storage_dir).parent / "lexeme_df.json")


@lru_cache
def get_settings() -> Settings:
    return Settings()
