"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";
import Link from "next/link";

import { ExternalLink } from "@/components/ui/external-link";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { queryKeys } from "@/hooks/use-api";
import { listResources, type ResourceQuery } from "@/lib/api/endpoints";
import { formatDateTime, formatNumber, NOT_SET } from "@/lib/format";
import { safeExternalUrl } from "@/lib/url";

const QUERY: ResourceQuery = { crawl_status: ["failed"], page: 1, page_size: 10, sort: "updated" };

/** The most recently updated failed documents, with a link to the full filtered list. */
export function FailedDocuments({ total }: { total: number }) {
  const resources = useQuery({
    queryKey: queryKeys.resources(QUERY),
    queryFn: ({ signal }) => listResources(QUERY, signal),
  });

  if (resources.isError) {
    return (
      <ErrorState error={resources.error} onRetry={() => void resources.refetch()} title="Could not load failed documents" />
    );
  }
  if (!resources.data) {
    return (
      <div className="space-y-2" aria-label="Loading failed documents">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-10" />
        ))}
      </div>
    );
  }
  if (resources.data.items.length === 0) {
    return <EmptyState title="No failed documents" description="Every discovered document was processed or is still pending." />;
  }
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto rounded-lg border bg-card" role="region" aria-label="Failed documents table" tabIndex={0}>
        <table className="w-full min-w-[52rem] text-left text-sm">
          <caption className="sr-only">Failed documents, most recently updated first</caption>
          <thead className="border-b bg-muted/50 text-xs uppercase tracking-wide text-muted-foreground">
            <tr>
              <th scope="col" className="px-3 py-2 font-medium">Document</th>
              <th scope="col" className="px-3 py-2 font-medium">Source</th>
              <th scope="col" className="px-3 py-2 font-medium">Error</th>
              <th scope="col" className="px-3 py-2 font-medium">Last processed</th>
              <th scope="col" className="px-3 py-2 font-medium">Official URL</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {resources.data.items.map((item) => (
              <tr key={item.id} className="align-top hover:bg-muted/30">
                <td className="max-w-xs px-3 py-2.5">
                  <Link href={`/resources/${item.id}`} className="focus-ring rounded-sm font-medium hover:text-primary hover:underline">
                    {item.title}
                  </Link>
                  {item.document_number ? <p className="text-xs text-muted-foreground">{item.document_number}</p> : null}
                </td>
                <td className="px-3 py-2.5 text-xs">{item.source_name}</td>
                <td className="max-w-sm px-3 py-2.5 text-xs">
                  {item.processing_error ? (
                    <p className="line-clamp-3 break-words text-destructive" title={item.processing_error}>
                      {item.processing_error}
                    </p>
                  ) : (
                    NOT_SET
                  )}
                </td>
                <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDateTime(item.last_processed_at)}</td>
                <td className="px-3 py-2.5 text-xs">
                  {safeExternalUrl(item.url) ? <ExternalLink href={item.url}>Open</ExternalLink> : NOT_SET}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Link
        href="/resources?crawl_status=failed"
        className="focus-ring inline-flex items-center gap-1 rounded-sm text-sm font-medium text-primary hover:underline"
      >
        View all {formatNumber(total)} failed documents
        <ArrowRight className="size-4" aria-hidden="true" />
      </Link>
    </div>
  );
}
