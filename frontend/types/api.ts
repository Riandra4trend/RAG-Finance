/**
 * Types for the RAG Finance API, matching `contracts/openapi.json`.
 * Where the OpenAPI schema is loosely typed (`Record<string, unknown>`), the documented
 * shape from FRONTEND_SPEC.md section 2 is used (e.g. `Citation`, SSE events).
 * The JSON blobs of traces, logs, job progress and resource details follow what the backend
 * writes: backend/retrieval/service.py:164-230 (trace, candidates), backend/rag/service.py:346-387
 * (retrieval log), backend/services/resources.py:143-218 (resource detail),
 * backend/ingestion/service.py:55-67/111-160 (job progress, stages) and
 * backend/ingestion/summarize.py:68-83 (key topics, important articles). Older rows may lack keys.
 */

export type DomainKey = "finance" | "tax";
export type RegulationStatus = "active" | "inactive" | "revoked" | "unknown";
export type SourceType = "official_regulator" | "official_codification" | "upload";

export interface DomainInfo {
  key: string;
  label: string;
  short_label: string;
  description: string;
  suggested_questions: string[];
}

export interface AppConfig {
  app_name: string;
  version: string;
  environment: string;
  auth_enabled: boolean;
  domains: DomainInfo[];
  /** Qualified ids of `model_options` ("<provider>:<model>"). */
  models: string[];
  /** Only models of providers that have an API key (entered in Settings). */
  model_options: ModelOption[];
  /** Qualified id; null when no provider is configured. */
  default_model: string | null;
  /** False when `model_options` is empty. */
  llm_configured: boolean;
  /**
   * The GENERAL_KNOWLEDGE_FALLBACK setting. When true and `llm_configured`, questions the indexed
   * sources cannot answer get a labelled, uncited general answer (without an LLM: the no-answer).
   */
  general_knowledge_fallback: boolean;
  embedding_model: string;
  reranker: string;
  ocr_available: boolean;
  max_upload_mb: number;
  allowed_upload_extensions: string[];
}

export interface HealthResponse {
  status: "ok";
  service: string;
  environment: string;
  version: string;
  timestamp: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface UserInfo {
  id: string | null;
  email: string;
  name?: string | null;
  role: string;
}

/* ------------------------------------------------------------------ chat */

export interface CitationRelation {
  relation: string;
  reference: string;
}

/**
 * Link between older and amended wording of an article (backend/retrieval/amendments.py):
 * `superseded` = this chunk holds wording a later regulation replaced, `amending` = this chunk is the
 * latest amended wording found in the sources, `cited` = this chunk refers to an amended article. `numbers` are the evidence
 * numbers of the other side.
 */
export interface AmendmentNote {
  role: "superseded" | "amending" | "cited" | string;
  article: string;
  regulation: string;
  amended_by: string;
  /** Empty for a `superseded` chunk whose own ayat the amended chunks in the evidence do not restate. */
  numbers: number[];
  /** The older regulation the question names by number (answer from it first). */
  asked?: string;
  /** A historical question's year: the latest amendment up to it. */
  as_of?: number;
}

export interface Citation {
  number: number;
  chunk_id: string;
  document_id: string;
  title: string;
  document_number: string | null;
  document_type: string | null;
  regulation_key: string | null;
  issuer: string | null;
  source: string;
  source_name: string;
  source_type: SourceType | string;
  status: RegulationStatus | string;
  status_label: string;
  status_basis: string | null;
  is_historical: boolean;
  effective_date: string | null;
  enactment_date: string | null;
  location: string | null;
  parent_context: string | null;
  hierarchy: string | null;
  article: string | null;
  paragraph: string | null;
  chunk_type: string | null;
  page_start: number | null;
  page_end: number | null;
  url: string | null;
  document_url: string | null;
  file_url: string | null;
  open_url: string | null;
  excerpt: string;
  text: string;
  relations: CitationRelation[];
  amendments?: AmendmentNote[];
  score: number;
  cited: boolean;
}

export interface ChatRequest {
  message?: string;
  /**
   * Omit (or null) for automatic routing: the server picks the domain from the question's words
   * (a follow-up keeps its conversation's domain) and names it in the `domain` stream event.
   */
  domain?: string | null;
  conversation_id?: string | null;
  model?: string | null;
  regenerate?: boolean;
  sources?: string[];
  document_types?: string[];
  statuses?: string[];
}

export interface LlmUsage {
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  total_tokens?: number | null;
  [key: string]: unknown;
}

/**
 * grounded: answered from cited official evidence · hybrid: cited for the parts the evidence
 * answers, plus a final "Pengetahuan umum (belum diverifikasi)" section for the rest ·
 * general: general knowledge, labelled and uncited · no_answer: explicit "no sufficient legal
 * basis" answer.
 */
export type AnswerMode = "grounded" | "hybrid" | "general" | "no_answer";

export interface ChatResponse {
  conversation_id: string;
  message_id: string;
  /** The domain the answer was searched in (absent from older servers). */
  domain?: string | null;
  answer: string;
  answer_mode: AnswerMode;
  citations: Citation[];
  warnings: string[];
  unverified_references: string[];
  is_sufficient: boolean;
  near_misses: Citation[];
  model: string | null;
  usage: LlmUsage | null;
  cost: number | null;
  latency_ms: number;
  retrieval_log_id: string;
}

export type PipelineStage = "understanding" | "retrieving" | "generating" | "validating";

export interface ConversationEvent {
  conversation_id: string;
  title: string;
  user_message_id: string | null;
  assistant_message_id: string;
  domain: string;
  model: string | null;
}

export interface StatusEvent {
  stage: PipelineStage;
  message: string;
}

export interface AnalysisEvent {
  intent: string;
  temporal_mode: "current" | "historical";
  retrieval_query: string;
  rewritten: boolean;
  regulations: string[];
  articles: string[];
  suggested_domain: string | null;
}

export interface SourcesEvent {
  sources: Citation[];
  is_sufficient: boolean;
  near_misses: Citation[];
}

export interface TokenEvent {
  text: string;
}

export type DoneEvent = ChatResponse;

/**
 * Sent before the text of a non-grounded answer: discard any text streamed so far, then append
 * tokens again. A hybrid answer may be announced only by `done` (whose `answer_mode` is final).
 */
export interface AnswerModeEvent {
  mode: Exclude<AnswerMode, "grounded">;
  reason: "insufficient_evidence" | "evidence_not_relevant" | "partial_evidence";
}

/**
 * Why a domain was searched: requested (the request named it) · conversation (a follow-up kept
 * its conversation's domain) · hints (the question's words) · compared (a tie: both searched,
 * the better kept) · default (a tie without dual search) · rerouted (the first domain had no
 * evidence, the question points to this one).
 */
export type DomainReason = "requested" | "conversation" | "hints" | "compared" | "default" | "rerouted";

/** The domain the answer is searched in, sent after retrieval. */
export interface DomainEvent {
  requested: string | null;
  used: string;
  reason: DomainReason;
}

export interface StreamErrorEvent {
  code: string;
  message: string;
  stage?: string | null;
  suggested_action?: string | null;
  request_id?: string | null;
}

export type ChatStreamEvent =
  | { event: "conversation"; data: ConversationEvent }
  | { event: "status"; data: StatusEvent }
  | { event: "domain"; data: DomainEvent }
  | { event: "analysis"; data: AnalysisEvent }
  | { event: "sources"; data: SourcesEvent }
  | { event: "answer_mode"; data: AnswerModeEvent }
  | { event: "token"; data: TokenEvent }
  | { event: "done"; data: DoneEvent }
  | { event: "error"; data: StreamErrorEvent };

/* ---------------------------------------------------------- conversations */

export interface ConversationCreate {
  title?: string | null;
  domain?: string;
}

export interface ConversationUpdate {
  title?: string | null;
  domain?: string | null;
}

export interface ConversationSummary {
  id: string;
  title: string;
  domain: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

/** Keys the backend stores in `MessageOut.meta` for assistant messages. */
export interface MessageMeta {
  /** The domain the answer was searched in, and why (see `DomainReason`). */
  domain?: string;
  domain_reason?: DomainReason;
  is_sufficient?: boolean;
  /** Missing on messages saved before answer modes existed: derive it from `is_sufficient`. */
  answer_mode?: AnswerMode;
  answer_mode_reason?: string | null;
  /** The server's notice at the start of a general answer (null for other modes). */
  notice?: string | null;
  /** Per part of the question (plan part id): did the evidence support it? */
  part_coverage?: Record<string, boolean>;
  /** The parts (their questions) no evidence supported. */
  gaps?: string[];
  warnings?: string[];
  unverified_references?: string[];
  near_misses?: Citation[];
  latency_ms?: number;
  error?: string;
  [key: string]: unknown;
}

export type MessageStatus = "complete" | "error" | "stopped" | string;

export interface Message {
  id: string;
  role: "user" | "assistant" | string;
  content: string;
  citations: Citation[];
  meta: MessageMeta;
  status: MessageStatus;
  model: string | null;
  feedback_rating: number | null;
  feedback_comment: string | null;
  created_at: string;
}

export interface Conversation {
  id: string;
  title: string;
  domain: string;
  created_at: string;
  updated_at: string;
  messages: Message[];
}

export interface FeedbackRequest {
  rating: 1 | -1;
  comment?: string | null;
}

/* -------------------------------------------------------------- resources */

export interface ResourceSummary {
  id: string;
  source: string;
  source_name: string;
  source_type: string;
  domain: string;
  title: string;
  subject: string | null;
  document_number: string | null;
  document_type: string | null;
  regulation_type: string | null;
  regulation_key: string | null;
  issuer: string | null;
  year: number | null;
  publication_date: string | null;
  enactment_date: string | null;
  promulgation_date: string | null;
  effective_date: string | null;
  status: string;
  status_label: string;
  status_basis: string | null;
  url: string | null;
  document_url: string | null;
  language: string;
  crawl_status: string;
  processing_error: string | null;
  chunk_count: number;
  version_count: number;
  tags: Record<string, unknown>;
  last_crawled_at: string | null;
  last_processed_at: string | null;
  updated_at: string;
}

export interface ResourcePage {
  items: ResourceSummary[];
  total: number;
  page: number;
  page_size: number;
}

export interface VersionFile {
  url?: string | null;
  /** Storage-relative path; present when a stored copy exists. */
  path?: string | null;
  kind?: string | null;
  role?: string | null;
  size?: number | null;
  index?: number | null;
  filename?: string | null;
  sha256?: string | null;
  [key: string]: unknown;
}

export interface ResourceVersion {
  id: string;
  version_number: number;
  file_hash: string;
  content_hash: string | null;
  files: VersionFile[];
  page_count: number | null;
  extraction_method: string | null;
  ocr_page_count: number;
  text_char_count: number;
  processing_status: string;
  is_latest: boolean;
  embedding_model: string | null;
  chunk_count: number;
  created_at: string;
  processed_at: string | null;
}

export interface ResourceRelation {
  relation: string;
  relation_type: string;
  reference: string;
  target_regulation_key: string | null;
  target_document_id: string | null;
  direction: "outgoing" | "incoming";
  origin: string;
}

export interface ImportantArticle {
  article: string;
  reason: string;
}

export interface ResourceError {
  stage: string;
  error_type: string;
  message: string;
  suggested_action: string | null;
  created_at: string;
}

export interface ResourceDetail extends ResourceSummary {
  summary: string | null;
  key_topics: string[];
  important_articles: ImportantArticle[];
  source_metadata: Record<string, unknown>;
  versions: ResourceVersion[];
  relations: ResourceRelation[];
  recent_errors: ResourceError[];
}

export interface FacetValue {
  value: string;
  label: string;
  count: number;
}

export interface ResourceFacets {
  sources: FacetValue[];
  domains: FacetValue[];
  document_types: FacetValue[];
  statuses: FacetValue[];
  crawl_statuses: FacetValue[];
  years: FacetValue[];
}

export interface Chunk {
  id: string;
  chunk_index: number;
  chunk_type: string;
  heading: string;
  text: string;
  token_count: number;
  page_start: number | null;
  page_end: number | null;
  article: string | null;
  paragraph: string | null;
  hierarchy: string | null;
  file_url: string | null;
}

export interface ChunkPage {
  items: Chunk[];
  total: number;
  page: number;
  page_size: number;
}

export interface SourceInfo {
  key: string;
  name: string;
  issuer: string | null;
  domain: string;
  source_type: string;
  authority_score: number;
  base_url: string | null;
  description: string | null;
  enabled: boolean;
  crawl_status: string;
  last_crawled_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  last_discovered_count: number | null;
  document_count?: number;
  indexed_count?: number;
  failed_count?: number;
  chunk_count?: number;
}

/* ----------------------------------------------------------------- search */

export interface SearchHit {
  chunk_id: string;
  location: string;
  page_start: number | null;
  page_end: number | null;
  snippet: string;
  score: number;
  open_url: string | null;
}

export interface SearchResultDocument {
  document_id: string;
  title: string;
  document_number: string | null;
  document_type: string | null;
  source: string;
  source_name: string;
  issuer: string | null;
  status: string;
  status_label: string;
  effective_date: string | null;
  enactment_date: string | null;
  url: string | null;
  document_url: string | null;
  score: number;
  hits: SearchHit[];
}

export interface SearchResponse {
  query: string;
  /** The domain searched: the one asked for, or without one the domain the query's words point to. */
  domain: string;
  analysis: QueryAnalysisTrace;
  results: SearchResultDocument[];
  total_candidates: number;
  took_ms: number;
}

/* -------------------------------------------------------------- ingestion */

export type JobType = "initialize" | "update" | "retry_failed" | "upload" | "reindex";
export type JobStatus =
  | "pending"
  | "running"
  | "completed"
  | "completed_with_errors"
  | "failed"
  | "cancelled"
  | "interrupted";
/** Job-level stage; failed/cancelled jobs have their stage overwritten with the final status. */
export type JobStage =
  | "queued"
  | "starting"
  | "discovering"
  | "checking_changes"
  | "processing"
  | "embedding"
  | "reconciling"
  | "completed"
  | "failed"
  | "cancelled";
export type SourceStage = "discovering" | "checking_changes" | "processing" | "done" | "failed";

export interface ReconcileSummary {
  relations_linked: number;
  status_propagated: number;
  status_revoked: number;
}

/** `JobOut.params`: the request body of the job, plus `document_id` for uploads. */
export interface IngestionJobParams {
  sources?: string[];
  max_documents_per_source?: number;
  full_scan?: boolean;
  force?: boolean;
  reprocess?: boolean;
  document_id?: string;
  [key: string]: unknown;
}

export interface IngestionRequest {
  sources?: string[];
  max_documents_per_source?: number | null;
  full_scan?: boolean;
  force?: boolean;
  reprocess?: boolean;
}

export interface IngestionError {
  id: number;
  job_id: string | null;
  document_id: string | null;
  document_title?: string | null;
  source_key: string | null;
  stage: string;
  error_type: string;
  message: string;
  suggested_action: string | null;
  url: string | null;
  created_at: string;
}

/** Documented keys of `JobOut.progress`; every key may be missing on older jobs. */
export interface JobProgress {
  sources_total?: number;
  sources_done?: number;
  source_errors?: number;
  discovered?: number;
  new?: number;
  changed?: number;
  unchanged_listing?: number;
  removed?: number;
  to_process?: number;
  processed?: number;
  new_versions?: number;
  unchanged?: number;
  skipped?: number;
  failed?: number;
  downloaded?: number;
  parsed?: number;
  chunked?: number;
  embedded?: number;
  indexed?: number;
  chunks_created?: number;
  embeddings_generated?: number;
  embeddings_reused?: number;
  current_source?: string | null;
  source_stages?: Record<string, SourceStage | string>;
  reconcile?: ReconcileSummary | null;
  low_disk?: boolean;
  warnings?: string[];
  [key: string]: unknown;
}

export interface Job {
  id: string;
  job_type: JobType | string;
  status: JobStatus | string;
  stage: JobStage | string;
  params: IngestionJobParams;
  progress: JobProgress;
  error_message: string | null;
  cancel_requested: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  heartbeat_at: string | null;
}

export interface JobDetail extends Job {
  errors: IngestionError[];
}

export interface UploadResponse {
  document_id: string;
  job_id: string | null;
  duplicate: boolean;
  message: string;
}

/* ---------------------------------------------------- LLM providers & API keys */

/**
 * A chat model the server can call. `id` is the qualified id `"<provider>:<model>"` (split on the
 * first colon only: OpenRouter model names may contain ":"); send it as `ChatRequest.model`.
 */
export interface ModelOption {
  id: string;
  model: string;
  provider: string;
  provider_label: string;
}

export type LlmProtocol = "openai" | "anthropic";

export interface ProviderInfo {
  /** "openai" | "anthropic" | "gemini" | "deepseek" | "qwen" | "openrouter" | "mistral" | "xai" | "groq" | "custom" … */
  key: string;
  label: string;
  protocol: LlmProtocol | string;
  /** Null for "custom". */
  default_base_url: string | null;
  base_url_required: boolean;
  base_url_editable: boolean;
  /** Suggestions, preselected after discovery. */
  recommended_models: string[];
  /** Where to create a key. */
  key_url: string | null;
}

export type ConnectionStatus = "unverified" | "ok" | "invalid_key" | "quota" | "error" | "undecryptable";

/** One API key. The server never returns the key itself, only `key_hint` (e.g. "…a1B2"). */
export interface LlmConnection {
  /** A uuid. */
  id: string;
  /** Keys are only entered in Settings and stored in the database. */
  source: "db";
  /** Always false: every key is editable in Settings. */
  read_only?: boolean;
  provider: string;
  label: string | null;
  /** Null = the provider's default base URL. */
  base_url: string | null;
  key_hint: string | null;
  /** Enabled model names (unqualified) for this key. */
  models: string[];
  enabled: boolean;
  /** Lower first: keys of the same provider are tried in this order. */
  priority: number;
  status: ConnectionStatus | string;
  status_message: string | null;
  last_checked_at: string | null;
}

export interface LlmSettings {
  providers: ProviderInfo[];
  /** Stored keys by provider and priority. */
  connections: LlmConnection[];
  default_model: string | null;
  /** Qualified ids, tried in order when the selected model fails. */
  fallback_models: string[];
  model_options: ModelOption[];
  /** False when SECRET_KEY is not set on the server: keys cannot be stored. */
  can_store_keys: boolean;
}

export interface LlmConnectionCreate {
  provider: string;
  api_key: string;
  label?: string | null;
  base_url?: string | null;
  models: string[];
  enabled?: boolean;
  priority?: number;
}

/** Omit `api_key` to keep the stored key. */
export interface LlmConnectionUpdate {
  label?: string | null;
  api_key?: string | null;
  base_url?: string | null;
  models?: string[];
  enabled?: boolean;
  priority?: number;
}

/** With `connection_id` and no `api_key`, the stored key is tested (and that connection's status updated). */
export interface DiscoverRequest {
  provider: string;
  api_key?: string | null;
  base_url?: string | null;
  connection_id?: string | null;
}

export interface DiscoveredModel {
  id: string;
  recommended: boolean;
}

export interface DiscoverResult {
  ok: boolean;
  status: ConnectionStatus | string;
  error: string | null;
  /** Empty when `ok` is false; recommended models first. */
  models: DiscoveredModel[];
}

export interface LlmPreferences {
  default_model: string | null;
  fallback_models: string[];
}

/* ------------------------------------------------------------------ admin */

/** Vectors stored for an embedding model other than the configured one. */
export interface OtherEmbeddingModel {
  model_key: string;
  vectors: number;
}

export interface VectorIndexStatus {
  initialized: boolean;
  embedding_model: string;
  embedding_dimension: number;
  embedded_chunks: number;
  total_chunks: number;
  missing_embeddings: number;
  reindex_required: boolean;
  index_type: string | null;
  other_models: OtherEmbeddingModel[];
}

export interface AdminStats {
  documents: number;
  documents_by_status: Record<string, number>;
  documents_by_crawl_status: Record<string, number>;
  documents_by_domain: Record<string, number>;
  chunks: number;
  sources: SourceInfo[];
  vector_index: VectorIndexStatus;
  last_sync_at: string | null;
  failed_documents: number;
  active_job: Job | null;
  recent_jobs: Job[];
  llm_model: string;
  llm_configured: boolean;
  reranker: string;
  storage_bytes: number;
  database_bytes: number;
  queries_total: number;
  queries_last_7_days: number;
  no_evidence_rate: number | null;
  avg_latency_ms: number | null;
  tokens_input: number;
  tokens_output: number;
  estimated_cost: number;
  feedback_positive: number;
  feedback_negative: number;
}

/* ------------------------------------------------------ logs and traces */

/**
 * `general`: answered from general knowledge because the indexed evidence was insufficient;
 * `hybrid`: cited, with a labelled general-knowledge section for the parts the evidence left open.
 */
export type LogStatus = "success" | "hybrid" | "no_evidence" | "general" | "error" | "stopped";

export interface RegulationRefTrace {
  key: string;
  label: string;
}

/** `QueryAnalysis.to_dict()` from backend/retrieval/query_understanding.py. */
export interface QueryAnalysisTrace {
  original: string;
  domain: string;
  intent: string;
  intents: string[];
  temporal_mode: "current" | "historical" | string;
  reference_year: number | null;
  wants_latest: boolean;
  regulation_refs: RegulationRefTrace[];
  article_refs: string[];
  institutions: string[];
  document_types: string[];
  tax_types: string[];
  topics: string[];
  keywords: string[];
  expansions: string[];
  is_followup: boolean;
  suggested_domain: string | null;
  retrieval_query: string;
  rewritten: boolean;
  extra: Record<string, unknown>;
}

/** Ranking features of a candidate; the set of keys depends on the ranker version. */
export interface CandidateFeatures {
  relevance?: number;
  authority?: number;
  status?: number;
  metadata?: number;
  recency?: number;
  title_match?: number;
  chunk_prior?: number;
  keyword_coverage?: number;
  rerank?: number;
  [key: string]: number | undefined;
}

export interface TraceCandidateBrief {
  chunk_id: string;
  document_id: string;
  /** Document number, or the title when it has none. */
  document: string;
  location: string;
  source: string;
  status: string;
  vector_similarity: number | null;
  keyword_score: number | null;
  /** The strictest full-text tier that matched ("all", "all_but_one", "any", ...); absent in older logs. */
  keyword_tier?: string | null;
}

export interface TraceCandidate extends TraceCandidateBrief {
  vector_rank: number | null;
  keyword_rank: number | null;
  identifier_match: boolean;
  features: CandidateFeatures;
  score: number | null;
  rerank_score: number | null;
  tokens: number;
  /** First 240 characters of the chunk text. */
  preview: string;
}

/** One numbered evidence item sent to the LLM; `text` is null unless context logging is enabled. */
export interface ContextItem {
  number: number;
  chunk_id: string;
  document: string;
  location: string;
  tokens: number;
  text: string | null;
  /** Older / amended wording links (absent in logs written before amendment-aware evidence). */
  amendments?: AmendmentNote[];
}

export interface RemovedCandidate {
  chunk_id: string;
  reason:
    | "duplicate_text"
    | "same_article_other_source"
    | "document_cap"
    | "token_budget"
    | "amendment_displaced"
    | string;
}

/** A later regulation's wording of an article in (or cited by) the evidence, pulled into the context. */
export interface AmendmentTrace {
  regulation_key: string;
  article: string;
  trigger: "evidence" | "cited" | string;
  amending_key: string;
  relation: string;
  overlap: number;
  asked?: boolean;
  as_of?: number | null;
  chunks: { chunk_id: string; document: string; source: string; location: string; tokens: number; added: boolean }[];
  superseded: string[];
  citing: string[];
  considered: {
    regulation_key: string;
    document: string;
    source: string;
    host: string;
    overlap: number;
    /** The host label "(mengubah X)" names the target's law, so a rewritten article passes a lower bar. */
    labelled?: boolean;
    accepted: boolean;
  }[];
}

/** An amended article left without a note: a later regulation may have rewritten it after the accepted one. */
export interface AmendmentSkip {
  regulation_key: string;
  article: string;
  trigger: string;
  accepted_key: string;
  later_key: string;
  later_overlap: number;
}

export interface RetrievalTrace {
  analysis: QueryAnalysisTrace;
  filters: { domain: string; sources: string[]; document_types: string[]; statuses: string[] };
  keyword_queries: { tier: string; tsquery: string }[];
  embedding_model: string;
  /** Stage timings in milliseconds, e.g. `embed_query_ms`, `total_ms`. */
  timings: Record<string, number>;
  vector_candidates: TraceCandidateBrief[];
  keyword_candidates: TraceCandidateBrief[];
  ranked: TraceCandidate[];
  rerank: { provider: string; applied: boolean };
  removed: RemovedCandidate[];
  selected: TraceCandidate[];
  amendments?: AmendmentTrace[];
  amendments_displaced?: TraceCandidateBrief[];
  amendments_skipped?: AmendmentSkip[];
  other_domain_matches: { regulation_key: string; domain: string }[];
  missing_regulations: string[];
  is_sufficient: boolean;
  /** Domain routing (absent in traces written before it). */
  domain?: DomainTrace;
  /** The query plan (absent with QUERY_PLANNER_MODE=off and in older traces). */
  plan?: QueryPlanTrace;
  /** Per plan part id: did the evidence support it? */
  part_coverage?: Record<string, boolean>;
}

export interface DomainTrace {
  requested: string | null;
  used: string;
  reason: DomainReason;
  /** Domain words found in the question, per domain. */
  scores: Record<string, number>;
  /** Domains searched but not used. */
  also_searched: { domain: string; is_sufficient: boolean; evidence: number }[];
}

/** `QueryPlan.to_dict()` from backend/retrieval/planner.py. */
export interface QueryPlanTrace {
  domain: string | null;
  standalone_question: string;
  parts: {
    id: string;
    question: string;
    search: string[];
    topics: string[];
    concepts: { alternatives: string[]; kind: string; df: number | null; optional: boolean }[];
    /** [regulation key, article or null] */
    regulations: [string, string | null][];
  }[];
  clarify: string[];
  source: "heuristic" | "llm";
  /** Why an LLM plan was not used (timeout, invalid JSON, ...); null = as planned. */
  fallback_reason: string | null;
}

export interface LogSummary {
  id: string;
  created_at: string;
  domain: string;
  query: string;
  status: LogStatus | string;
  is_sufficient: boolean | null;
  citation_count: number;
  latency_ms: number | null;
  model: string | null;
  estimated_cost: number | null;
  warnings: string[];
}

export interface LogPage {
  items: LogSummary[];
  total: number;
  page: number;
  page_size: number;
}

export interface LogDetail extends LogSummary {
  user_id: string | null;
  conversation_id: string | null;
  message_id: string | null;
  retrieval_query: string | null;
  /** Empty (`{}`) for turns that failed before the query was analysed. */
  query_analysis: Partial<QueryAnalysisTrace>;
  /** The ranked candidates of the retrieval trace. */
  candidates: TraceCandidate[];
  final_context: ContextItem[];
  context_tokens: number;
  embedding_model: string | null;
  reranker: string | null;
  /** Pipeline stage and retrieval timings in milliseconds. */
  stage_latency: Record<string, number>;
  input_tokens: number | null;
  output_tokens: number | null;
  cited_chunk_ids: string[];
  answer: string | null;
  error: string | null;
}

export interface DebugRetrieveRequest {
  query: string;
  /** Omit (or null) to route as the chat does. */
  domain?: string | null;
  sources?: string[];
  use_reranker?: boolean;
  include_prompt?: boolean;
  /** Also run the LLM query planner as the chat would (spends quota); default false. */
  use_planner?: boolean;
}

export interface DebugRetrieveResponse {
  trace: RetrievalTrace;
  evidence: Citation[];
  prompt: string | null;
  is_sufficient: boolean;
}

/** Error envelope returned for every non-2xx response. */
export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    stage?: string | null;
    suggested_action?: string | null;
    details?: Record<string, unknown> | null;
    request_id?: string | null;
  };
}
