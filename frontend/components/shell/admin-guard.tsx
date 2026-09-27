"use client";

import type { ReactNode } from "react";

import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState, ForbiddenState } from "@/components/ui/states";
import { useMe } from "@/hooks/use-api";

/** Renders children only for administrators; otherwise an "Administrator access required" state. */
export function AdminGuard({ children }: { children: ReactNode }) {
  const me = useMe();
  if (me.isLoading) {
    return (
      <div className="space-y-4" aria-label="Checking access">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-32" />
      </div>
    );
  }
  if (me.isError) return <ErrorState error={me.error} onRetry={() => void me.refetch()} />;
  if (me.data?.role !== "admin") return <ForbiddenState />;
  return <>{children}</>;
}
