"use client";

import { useQuery } from "@tanstack/react-query";

import { getConfig, getMe, listConversations } from "@/lib/api/endpoints";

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
  ingestionErrors: (jobId: string | undefined) => ["admin", "errors", jobId ?? "all"] as const,
  logs: (params: unknown) => ["admin", "logs", params] as const,
  log: (id: string) => ["admin", "log", id] as const,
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
