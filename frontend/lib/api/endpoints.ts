import { apiFetch, apiRequest, apiUrl, ApiError } from "@/lib/api/client";
import { readSse } from "@/lib/api/sse";
import type {
  AdminStats,
  AppConfig,
  ChatRequest,
  ChatStreamEvent,
  ChunkPage,
  Conversation,
  ConversationSummary,
  ConversationUpdate,
  DebugRetrieveRequest,
  DebugRetrieveResponse,
  DiscoverRequest,
  DiscoverResult,
  FeedbackRequest,
  IngestionError,
  IngestionRequest,
  Job,
  JobDetail,
  LlmConnection,
  LlmConnectionCreate,
  LlmConnectionUpdate,
  LlmPreferences,
  LlmSettings,
  LogDetail,
  LogPage,
  LoginRequest,
  Message,
  ResourceDetail,
  ResourceFacets,
  ResourcePage,
  SearchResponse,
  SourceInfo,
  UploadResponse,
  UserInfo,
} from "@/types/api";

export const getConfig = () => apiRequest<AppConfig>("/config");
export const getMe = () => apiRequest<UserInfo>("/auth/me");
export const login = (body: LoginRequest) => apiRequest<UserInfo>("/auth/login", { method: "POST", json: body });
export const logout = () => apiRequest<void>("/auth/logout", { method: "POST" });

export const listConversations = () => apiRequest<ConversationSummary[]>("/conversations");
export const getConversation = (id: string, signal?: AbortSignal) =>
  apiRequest<Conversation>(`/conversations/${encodeURIComponent(id)}`, { signal });
export const updateConversation = (id: string, body: ConversationUpdate) =>
  apiRequest<ConversationSummary>(`/conversations/${encodeURIComponent(id)}`, { method: "PATCH", json: body });
export const deleteConversation = (id: string) =>
  apiRequest<void>(`/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });
export const sendFeedback = (messageId: string, body: FeedbackRequest) =>
  apiRequest<Message>(`/messages/${encodeURIComponent(messageId)}/feedback`, { method: "POST", json: body });

/** Backend limits: page_size ≤ 100, q ≤ 200 characters. */
export interface ResourceQuery {
  q?: string;
  domain?: string;
  source?: string[];
  document_type?: string[];
  status?: string[];
  crawl_status?: string[];
  year_from?: number;
  year_to?: number;
  page?: number;
  page_size?: number;
  sort?: string;
}

export const listResources = (query: ResourceQuery, signal?: AbortSignal) =>
  apiRequest<ResourcePage>("/resources", { params: { ...query }, signal });
export const getFacets = (domain?: string, signal?: AbortSignal) =>
  apiRequest<ResourceFacets>("/resources/facets", { params: { domain }, signal });
export const getResource = (id: string, signal?: AbortSignal) =>
  apiRequest<ResourceDetail>(`/resources/${encodeURIComponent(id)}`, { signal });

/** Backend limits: page_size ≤ 100, q ≤ 200 characters. */
export interface ChunkQuery {
  page: number;
  page_size: number;
  q?: string;
}
export const getResourceChunks = (id: string, params: ChunkQuery, signal?: AbortSignal) =>
  apiRequest<ChunkPage>(`/resources/${encodeURIComponent(id)}/chunks`, { params: { ...params }, signal });
/** Stored copy of an uploaded document (404 when not stored). */
export const resourceFileUrl = (id: string, index = 0) =>
  apiUrl(`/resources/${encodeURIComponent(id)}/file`, { index });
export const listSources = (signal?: AbortSignal) => apiRequest<SourceInfo[]>("/sources", { signal });

/**
 * Backend limits: q 1..500 characters, limit ≤ 50, domain finance|tax (omit it to let the query's words
 * choose; `SearchResponse.domain` names the one searched). Each call embeds the query (quota).
 */
export interface SearchQuery {
  q: string;
  domain?: string;
  source?: string[];
  document_type?: string[];
  status?: string[];
  limit?: number;
}
export const searchResources = (query: SearchQuery, signal?: AbortSignal) =>
  apiRequest<SearchResponse>("/search", { params: { ...query }, signal });

export const initializeIngestion = (body: IngestionRequest) =>
  apiRequest<Job>("/ingestion/initialize", { method: "POST", json: body });
export const updateIngestion = (body: IngestionRequest) =>
  apiRequest<Job>("/ingestion/update", { method: "POST", json: body });
export const retryFailed = () => apiRequest<Job>("/ingestion/retry-failed", { method: "POST" });
export const reindex = () => apiRequest<Job>("/ingestion/reindex", { method: "POST" });
/** Backend limits: limit ≤ 100. */
export const listJobs = (limit = 10, signal?: AbortSignal) =>
  apiRequest<Job[]>("/ingestion/jobs", { params: { limit }, signal });
export const getJob = (id: string, signal?: AbortSignal) =>
  apiRequest<JobDetail>(`/ingestion/status/${encodeURIComponent(id)}`, { signal });
export const cancelJob = (id: string) =>
  apiRequest<Job>(`/ingestion/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" });
/** Backend limits: limit ≤ 500. */
export interface IngestionErrorQuery {
  job_id?: string;
  limit?: number;
}
export const listIngestionErrors = (params: IngestionErrorQuery, signal?: AbortSignal) =>
  apiRequest<IngestionError[]>("/ingestion/errors", { params: { ...params }, signal });
export const uploadDocument = (form: FormData) =>
  apiRequest<UploadResponse>("/documents/upload", { method: "POST", form });

export const getAdminStats = () => apiRequest<AdminStats>("/admin/stats");
/** Backend limits: page_size ≤ 100, q ≤ 200 characters. */
export interface LogQuery {
  page: number;
  page_size: number;
  domain?: string;
  status?: string;
  q?: string;
}
export const listLogs = (params: LogQuery, signal?: AbortSignal) =>
  apiRequest<LogPage>("/admin/logs", { params: { ...params }, signal });
export const getLog = (id: string, signal?: AbortSignal) =>
  apiRequest<LogDetail>(`/admin/logs/${encodeURIComponent(id)}`, { signal });
/** Backend limits: query 1..4000 characters. Embeds the query (quota). */
export const debugRetrieve = (body: DebugRetrieveRequest) =>
  apiRequest<DebugRetrieveResponse>("/admin/debug/retrieve", { method: "POST", json: body });

/** LLM providers & API keys (admin). Keys are write-only: responses carry only `key_hint`. */
export const getLlmSettings = (signal?: AbortSignal) => apiRequest<LlmSettings>("/settings/llm", { signal });
export const createLlmConnection = (body: LlmConnectionCreate) =>
  apiRequest<LlmConnection>("/settings/llm/connections", { method: "POST", json: body });
/** Omit `api_key` to keep the stored key. */
export const updateLlmConnection = (id: string, body: LlmConnectionUpdate) =>
  apiRequest<LlmConnection>(`/settings/llm/connections/${encodeURIComponent(id)}`, { method: "PATCH", json: body });
export const deleteLlmConnection = (id: string) =>
  apiRequest<void>(`/settings/llm/connections/${encodeURIComponent(id)}`, { method: "DELETE" });
/** Tests a key and lists the provider's chat models; can take ~20 s. */
export const discoverLlmModels = (body: DiscoverRequest) =>
  apiRequest<DiscoverResult>("/settings/llm/discover", { method: "POST", json: body });
/** Qualified model ids; unknown ids → 422. */
export const updateLlmPreferences = (body: LlmPreferences) =>
  apiRequest<LlmSettings>("/settings/llm/preferences", { method: "PUT", json: body });

const STREAM_EVENTS = new Set<ChatStreamEvent["event"]>([
  "conversation",
  "status",
  "domain",
  "analysis",
  "sources",
  "answer_mode",
  "token",
  "done",
  "error",
]);

/** POST /api/chat/stream and yield typed events. Abort via `signal` ("Stop generating"). */
export async function* streamChat(body: ChatRequest, signal: AbortSignal): AsyncGenerator<ChatStreamEvent> {
  const response = await apiFetch("/chat/stream", {
    method: "POST",
    json: body,
    signal,
    headers: { Accept: "text/event-stream" },
  });
  if (!response.body) {
    throw new ApiError({
      code: "stream_unavailable",
      message: "This browser could not open the answer stream.",
      status: response.status,
    });
  }
  for await (const message of readSse(response.body)) {
    if (!STREAM_EVENTS.has(message.event as ChatStreamEvent["event"])) continue;
    let data: unknown;
    try {
      data = JSON.parse(message.data);
    } catch {
      continue;
    }
    yield { event: message.event, data } as ChatStreamEvent;
  }
}
