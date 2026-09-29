"use client";

import { ErrorsTable } from "@/components/admin/errors-table";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { useIngestionErrors } from "@/hooks/use-api";

/** The latest ingestion errors across every job. */
export function RecentErrors({ sourceNames }: { sourceNames: Record<string, string> }) {
  const errors = useIngestionErrors({ limit: 50 });

  if (errors.isError) {
    return <ErrorState error={errors.error} onRetry={() => void errors.refetch()} title="Could not load ingestion errors" />;
  }
  if (!errors.data) {
    return (
      <div className="space-y-2" aria-label="Loading ingestion errors">
        {Array.from({ length: 3 }, (_, index) => (
          <Skeleton key={index} className="h-12" />
        ))}
      </div>
    );
  }
  if (errors.data.length === 0) {
    return <EmptyState title="No ingestion errors" description="Errors from crawling, parsing and embedding appear here." />;
  }
  return <ErrorsTable errors={errors.data} sourceNames={sourceNames} caption="Recent ingestion errors, newest first" />;
}
