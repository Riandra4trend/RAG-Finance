"use client";

import { keepPreviousData, skipToken, useQuery, type QueryClient } from "@tanstack/react-query";

import {
  getAdminStats,
  getConfig,
  getFacets,
  getJob,
  getLlmSettings,
  getLog,
  getMe,
  getResource,
  getResourceChunks,
  listConversations,
  listIngestionErrors,
  listJobs,
  listLogs,
  listSources,
  searchResources,
  type ChunkQuery,
  type IngestionErrorQuery,
  type LogQuery,
  type SearchQuery,
} from "@/lib/api/endpoints";
import { isJobActive, JOB_POLL_MS } from "@/lib/jobs";

export const queryKeys = {
  config: ["config"] as const,
  me: ["me"] as const,
  conversations: ["conversations"] as const,
  conversation: (id: string) => ["conversation", id] as const,
  resources: (params: unknown) => ["resources", params] as const,
  facets: (domain: string | undefined) => ["facets", domain ?? "all"] as const,
  resource: (id: string) => ["resource", id] as const,
  chunks: (id: string, params: unknown) => ["resource", id, "chunks", params] as const,
  sources: ["sources"] as const,
  search: (params: unknown) => ["search", params] as const,
  stats: ["admin", "stats"] as const,
  jobs: ["admin", "jobs"] as const,
  job: (id: string) => ["admin", "job", id] as const,
  ingestionErrors: (jobId: string | undefined, limit = 100) => ["admin", "errors", jobId ?? "all", limit] as const,
  logs: (params: unknown) => ["admin", "logs", params] as const,
  log: (id: string) => ["admin", "log", id] as const,
  llmSettings: ["settings", "llm"] as const,
};

export function useConfig() {
  return useQuery({ queryKey: queryKeys.config, queryFn: getConfig, staleTime: 5 * 60_000 });
}

export function useMe() {
  return useQuery({ queryKey: queryKeys.me, queryFn: getMe, staleTime: 5 * 60_000, retry: false });
}

export function useIsAdmin(): boolean {
  const me = useMe();
  return me.data?.role === "admin";
}

export function useConversations() {
  return useQuery({ queryKey: queryKeys.conversations, queryFn: listConversations });
}

export function useSources() {
  return useQuery({ queryKey: queryKeys.sources, queryFn: ({ signal }) => listSources(signal), staleTime: 60_000 });
}

export function useFacets(domain?: string) {
  return useQuery({
    queryKey: queryKeys.facets(domain),
    queryFn: ({ signal }) => getFacets(domain, signal),
    staleTime: 60_000,
  });
}

export function useResource(id: string) {
  return useQuery({
    queryKey: queryKeys.resource(id),
    queryFn: id ? ({ signal }) => getResource(id, signal) : skipToken,
  });
}

export function useResourceChunks(id: string, params: ChunkQuery) {
  return useQuery({
    queryKey: queryKeys.chunks(id, params),
    queryFn: id ? ({ signal }) => getResourceChunks(id, params, signal) : skipToken,
    placeholderData: keepPreviousData,
  });
}

/** Runs only for a non-empty query and never retries: every call embeds the query (Gemini quota). */
export function useSearch(query: SearchQuery | null) {
  return useQuery({
    queryKey: queryKeys.search(query),
    queryFn: query && query.q.trim() ? ({ signal }) => searchResources(query, signal) : skipToken,
    staleTime: 5 * 60_000,
    retry: false,
    // Cached results are never refetched on their own (remount, reconnect, after
    // invalidateCorpusQueries); SearchView re-runs a stale search when it is submitted again.
    refetchOnMount: false,
    refetchOnReconnect: false,
  });
}

/** Polls faster while a job is active. */
export function useAdminStats() {
  return useQuery({
    queryKey: queryKeys.stats,
    queryFn: getAdminStats,
    refetchInterval: (query) => (query.state.data?.active_job ? 5_000 : 30_000),
  });
}

export function useJobs(limit = 20) {
  return useQuery({
    queryKey: [...queryKeys.jobs, limit],
    queryFn: ({ signal }) => listJobs(limit, signal),
    refetchInterval: (query) => (query.state.data?.some(isJobActive) ? 5_000 : false),
  });
}

/** Job detail, polled every `JOB_POLL_MS` until the job reaches a terminal status. */
export function useJob(id: string | null) {
  return useQuery({
    queryKey: queryKeys.job(id ?? "none"),
    queryFn: id ? ({ signal }) => getJob(id, signal) : skipToken,
    staleTime: 0,
    refetchInterval: (query) => (isJobActive(query.state.data) ? JOB_POLL_MS : false),
  });
}

export function useIngestionErrors(params: IngestionErrorQuery) {
  return useQuery({
    queryKey: queryKeys.ingestionErrors(params.job_id, params.limit),
    queryFn: ({ signal }) => listIngestionErrors(params, signal),
  });
}

export function useLogs(params: LogQuery) {
  return useQuery({
    queryKey: queryKeys.logs(params),
    queryFn: ({ signal }) => listLogs(params, signal),
    placeholderData: keepPreviousData,
  });
}

export function useLog(id: string) {
  return useQuery({
    queryKey: queryKeys.log(id),
    queryFn: id ? ({ signal }) => getLog(id, signal) : skipToken,
  });
}

/** LLM providers, API keys and model preferences (admin only). */
export function useLlmSettings() {
  return useQuery({ queryKey: queryKeys.llmSettings, queryFn: ({ signal }) => getLlmSettings(signal) });
}

/** Refresh the LLM settings and the app config, whose `model_options` feed the chat model selector. */
export async function invalidateLlmQueries(client: QueryClient): Promise<void> {
  await Promise.all([
    client.invalidateQueries({ queryKey: queryKeys.llmSettings }),
    client.invalidateQueries({ queryKey: queryKeys.config }),
  ]);
}

/** Refresh everything that depends on the indexed corpus, e.g. after an ingestion job ends. */
export async function invalidateCorpusQueries(client: QueryClient): Promise<void> {
  const prefixes = [["admin"], ["resources"], ["resource"], ["facets"], ["sources"], ["search"]];
  await Promise.all(prefixes.map((queryKey) => client.invalidateQueries({ queryKey })));
}
