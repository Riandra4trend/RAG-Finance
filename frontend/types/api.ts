/**
 * Types for the RAG Finance API, matching `contracts/openapi.json`.
 * Where the OpenAPI schema is loosely typed (`Record<string, unknown>`), the documented
 * shape from FRONTEND_SPEC.md section 2 is used (e.g. `Citation`, SSE events).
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
  models: string[];
  default_model: string;
  llm_configured: boolean;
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
  score: number;
  cited: boolean;
}

export interface ChatRequest {
  message?: string;
  domain?: string;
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

export interface ChatResponse {
  conversation_id: string;
  message_id: string;
  answer: string;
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

export interface StreamErrorEvent {
  code: string;
  message: string;
  stage?: string | null;
  suggested_action?: string | null;
}

export type ChatStreamEvent =
  | { event: "conversation"; data: ConversationEvent }
  | { event: "status"; data: StatusEvent }
  | { event: "analysis"; data: AnalysisEvent }
  | { event: "sources"; data: SourcesEvent }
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
  domain?: string;
  is_sufficient?: boolean;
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

export interface ResourceDetail extends ResourceSummary {
  summary: string | null;
  key_topics: unknown[];
  important_articles: unknown[];
  source_metadata: Record<string, unknown>;
  versions: ResourceVersion[];
  relations: ResourceRelation[];
  recent_errors: Record<string, unknown>[];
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
  domain: string;
  analysis: Record<string, unknown>;
  results: SearchResultDocument[];
  total_candidates: number;
  took_ms: number;
}

/* -------------------------------------------------------------- ingestion */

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
  source_stages?: Record<string, string>;
  warnings?: string[];
  [key: string]: unknown;
}

export interface Job {
  id: string;
  job_type: string;
  status: string;
  stage: string;
  params: Record<string, unknown>;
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

/* ------------------------------------------------------------------ admin */

export interface VectorIndexStatus {
  initialized: boolean;
  embedding_model: string;
  embedding_dimension: number;
  embedded_chunks: number;
  total_chunks: number;
  missing_embeddings: number;
  reindex_required: boolean;
  index_type: string | null;
  other_models: Record<string, unknown>[];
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

export interface LogSummary {
  id: string;
  created_at: string;
  domain: string;
  query: string;
  status: string;
  is_sufficient: boolean | null;
  citation_count: number;
  latency_ms: number | null;
  model: string | null;
  estimated_cost: number | null;
  warnings: unknown[];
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
  query_analysis: Record<string, unknown>;
  candidates: unknown[];
  final_context: unknown[];
  context_tokens: number;
  embedding_model: string | null;
  reranker: string | null;
  stage_latency: Record<string, unknown>;
  input_tokens: number | null;
  output_tokens: number | null;
  cited_chunk_ids: unknown[];
  answer: string | null;
  error: string | null;
}

export interface DebugRetrieveRequest {
  query: string;
  domain?: string;
  sources?: string[];
  use_reranker?: boolean;
  include_prompt?: boolean;
}

export interface DebugRetrieveResponse {
  trace: Record<string, unknown>;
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
