"use client";

import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { ApiError } from "@/lib/api/client";
import { redirectOnUnauthorized } from "@/lib/auth";
import type { AppConfig } from "@/types/api";

function shouldRetry(failureCount: number, error: unknown): boolean {
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failureCount < 1;
}

export function QueryProvider({ children }: { children: ReactNode }) {
  const [queryClient] = useState(() => {
    const client: QueryClient = new QueryClient({
      queryCache: new QueryCache({ onError: (error) => redirectOnUnauthorized(error, client.getQueryData<AppConfig>(["config"])) }),
      mutationCache: new MutationCache({ onError: (error) => redirectOnUnauthorized(error, client.getQueryData<AppConfig>(["config"])) }),
      defaultOptions: {
        queries: { staleTime: 30_000, retry: shouldRetry, refetchOnWindowFocus: false },
        mutations: { retry: 0 },
      },
    });
    return client;
  });

  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
