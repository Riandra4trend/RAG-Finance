import type { AdminStats, AppConfig, Job, SourceInfo } from "@/types/api";

/** Test data for the admin dashboard components (imported by *.test.tsx only). */

function source(key: string, name: string, domain: string, overrides: Partial<SourceInfo> = {}): SourceInfo {
  return {
    key,
    name,
    issuer: null,
    domain,
    source_type: "official_regulator",
    authority_score: 1,
    base_url: null,
    description: null,
    enabled: true,
    crawl_status: "completed",
    last_crawled_at: "2026-09-26T10:00:00Z",
    last_success_at: "2026-09-26T10:00:00Z",
    last_error: null,
    last_discovered_count: 40,
    document_count: 40,
    indexed_count: 30,
    failed_count: 10,
    chunk_count: 900,
    ...overrides,
  };
}

export function makeJob(overrides: Partial<Job> = {}): Job {
  return {
    id: "job-1",
    job_type: "update",
    status: "completed",
    stage: "completed",
    params: {},
    progress: { processed: 3, to_process: 3 },
    error_message: null,
    cancel_requested: false,
    created_at: "2026-09-26T09:00:00Z",
    started_at: "2026-09-26T09:00:01Z",
    finished_at: "2026-09-26T09:05:01Z",
    heartbeat_at: "2026-09-26T09:05:00Z",
    ...overrides,
  };
}

export function makeStats(overrides: Partial<AdminStats> = {}): AdminStats {
  return {
    documents: 80,
    documents_by_status: { active: 70, unknown: 10 },
    documents_by_crawl_status: { completed: 17, failed: 62, pending: 1 },
    documents_by_domain: { finance: 40, tax: 40 },
    chunks: 1800,
    sources: [
      source("bi_jdih", "JDIH Bank Indonesia", "finance"),
      source("djp_peraturan", "Peraturan DJP", "tax"),
      source("sikepo", "SIKePO", "finance", { enabled: false }),
      source("upload_tax", "Uploaded tax documents", "tax", { source_type: "upload", crawl_status: "idle" }),
    ],
    vector_index: {
      initialized: true,
      embedding_model: "gemini:gemini-embedding-2",
      embedding_dimension: 768,
      embedded_chunks: 1700,
      total_chunks: 1800,
      missing_embeddings: 100,
      reindex_required: true,
      index_type: "hnsw",
      other_models: [],
    },
    last_sync_at: "2026-09-26T09:05:01Z",
    failed_documents: 62,
    active_job: null,
    recent_jobs: [makeJob()],
    llm_model: "gemini-2.5-flash",
    llm_configured: true,
    reranker: "none",
    storage_bytes: 52_428_800,
    database_bytes: 104_857_600,
    queries_total: 12,
    queries_last_7_days: 5,
    no_evidence_rate: 0.25,
    avg_latency_ms: 4200,
    tokens_input: 12_000,
    tokens_output: 3_000,
    estimated_cost: 0.0123,
    feedback_positive: 3,
    feedback_negative: 1,
    ...overrides,
  };
}

export function makeConfig(overrides: Partial<AppConfig> = {}): AppConfig {
  return {
    app_name: "Regulatory Research",
    version: "0.1.0",
    environment: "test",
    auth_enabled: false,
    domains: [
      { key: "finance", label: "Keuangan", short_label: "Finance", description: "", suggested_questions: [] },
      { key: "tax", label: "Perpajakan", short_label: "Tax", description: "", suggested_questions: [] },
    ],
    models: ["gemini:gemini-2.5-flash"],
    model_options: [
      { id: "gemini:gemini-2.5-flash", model: "gemini-2.5-flash", provider: "gemini", provider_label: "Google Gemini" },
    ],
    default_model: "gemini:gemini-2.5-flash",
    llm_configured: true,
    general_knowledge_fallback: false,
    embedding_model: "gemini-embedding-2",
    reranker: "none",
    ocr_available: false,
    max_upload_mb: 1,
    allowed_upload_extensions: ["pdf", "docx", "txt"],
    ...overrides,
  };
}
