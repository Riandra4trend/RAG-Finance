"use client";

import { useMutation, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { invalidateLlmQueries, queryKeys } from "@/hooks/use-api";
import { toApiError } from "@/lib/api/client";
import {
  createLlmConnection,
  deleteLlmConnection,
  discoverLlmModels,
  updateLlmConnection,
  updateLlmPreferences,
} from "@/lib/api/endpoints";
import type {
  DiscoverRequest,
  LlmConnection,
  LlmConnectionCreate,
  LlmConnectionUpdate,
  LlmPreferences,
  LlmSettings,
} from "@/types/api";

/** `id: null` creates a connection; otherwise the connection is updated. */
export type SaveConnectionInput = { id: null; body: LlmConnectionCreate } | { id: string; body: LlmConnectionUpdate };

function showError(error: unknown) {
  const apiError = toApiError(error);
  toast.error(apiError.message, { description: apiError.suggestedAction ?? undefined });
}

/** A key that no longer exists (deleted elsewhere, or a page loaded before a server change): reload the list. */
function showConnectionError(client: QueryClient, error: unknown) {
  const apiError = toApiError(error);
  if (apiError.status === 404) {
    void invalidateLlmQueries(client);
    toast.error("This API key no longer exists on the server.", {
      description: "The list was reloaded: edit the key shown there, or add it again.",
    });
    return;
  }
  showError(error);
}

/** Put a saved connection into the cached settings at once; the refetch then brings the server's order. */
function upsertConnection(client: QueryClient, connection: LlmConnection) {
  client.setQueryData<LlmSettings>(queryKeys.llmSettings, (current) => {
    if (!current) return current;
    const exists = current.connections.some((item) => item.id === connection.id);
    return {
      ...current,
      connections: exists
        ? current.connections.map((item) => (item.id === connection.id ? connection : item))
        : [...current.connections, connection],
    };
  });
}

export function useSaveConnection() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: SaveConnectionInput) =>
      input.id === null ? createLlmConnection(input.body) : updateLlmConnection(input.id, input.body),
    onSuccess: (connection, input) => {
      upsertConnection(queryClient, connection);
      void invalidateLlmQueries(queryClient);
      toast.success(input.id === null ? "API key saved" : "Connection updated");
    },
    onError: (error) => showConnectionError(queryClient, error),
  });
}

export function useDeleteConnection() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteLlmConnection(id),
    onSuccess: (_, id) => {
      queryClient.setQueryData<LlmSettings>(queryKeys.llmSettings, (current) =>
        current ? { ...current, connections: current.connections.filter((item) => item.id !== id) } : current,
      );
      void invalidateLlmQueries(queryClient);
      toast.success("API key deleted");
    },
    onError: (error) => showConnectionError(queryClient, error),
  });
}

/** Tests a key and lists the provider's models. Testing a stored key updates that connection's status. */
export function useDiscoverModels() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: DiscoverRequest) => discoverLlmModels(body),
    onSuccess: (_, body) => {
      if (body.connection_id) void invalidateLlmQueries(queryClient);
    },
  });
}

export function useSavePreferences() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: LlmPreferences) => updateLlmPreferences(body),
    onSuccess: (settings) => {
      queryClient.setQueryData(queryKeys.llmSettings, settings);
      void invalidateLlmQueries(queryClient);
      toast.success("Model preferences saved");
    },
    onError: showError,
  });
}
