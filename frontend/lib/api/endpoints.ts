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
  FeedbackRequest,
  IngestionError,
  IngestionRequest,
  Job,
  JobDetail,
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
export const getFacets = (domain?: string) =>
  apiRequest<ResourceFacets>("/resources/facets", { params: { domain } });
export const getResource = (id: string) => apiRequest<ResourceDetail>(`/resources/${encodeURIComponent(id)}`);
export const getResourceChunks = (id: string, params: { page: number; page_size: number; q?: string }) =>
  apiRequest<ChunkPage>(`/resources/${encodeURIComponent(id)}/chunks`, { params });
/** Stored copy of an uploaded document (404 when not stored). */
export const resourceFileUrl = (id: string, index = 0) =>
  apiUrl(`/resources/${encodeURIComponent(id)}/file`, { index });
export const listSources = () => apiRequest<SourceInfo[]>("/sources");

export interface SearchQuery {
  q: string;
  domain: string;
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
export const listJobs = (limit = 10) => apiRequest<Job[]>("/ingestion/jobs", { params: { limit } });
export const getJob = (id: string) => apiRequest<JobDetail>(`/ingestion/status/${encodeURIComponent(id)}`);
export const cancelJob = (id: string) =>
  apiRequest<Job>(`/ingestion/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" });
export const listIngestionErrors = (params: { job_id?: string; limit?: number }) =>
  apiRequest<IngestionError[]>("/ingestion/errors", { params });
export const uploadDocument = (form: FormData) =>
  apiRequest<UploadResponse>("/documents/upload", { method: "POST", form });

export const getAdminStats = () => apiRequest<AdminStats>("/admin/stats");
export const listLogs = (params: { page: number; page_size: number; domain?: string; status?: string; q?: string }) =>
  apiRequest<LogPage>("/admin/logs", { params });
export const getLog = (id: string) => apiRequest<LogDetail>(`/admin/logs/${encodeURIComponent(id)}`);
export const debugRetrieve = (body: DebugRetrieveRequest) =>
  apiRequest<DebugRetrieveResponse>("/admin/debug/retrieve", { method: "POST", json: body });

const STREAM_EVENTS = new Set<ChatStreamEvent["event"]>([
  "conversation",
  "status",
  "analysis",
  "sources",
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
