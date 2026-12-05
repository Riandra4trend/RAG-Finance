import Link from "next/link";

import { ExternalLink } from "@/components/ui/external-link";
import { ErrorDetails } from "@/components/ui/states";
import { formatDateTime, NOT_SET } from "@/lib/format";
import { humanize } from "@/lib/status";
import { safeExternalUrl } from "@/lib/url";
import type { IngestionError } from "@/types/api";

interface ErrorsTableProps {
  errors: IngestionError[];
  /** Source key → display name. */
  sourceNames: Record<string, string>;
  caption: string;
}

/** Ingestion errors: when, where, which document, stage, reason, suggested action, official URL. */
export function ErrorsTable({ errors, sourceNames, caption }: ErrorsTableProps) {
  return (
    <div className="overflow-x-auto rounded-lg border bg-card" role="region" aria-label={caption} tabIndex={0}>
      <table className="w-full min-w-[56rem] text-left text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className="border-b bg-muted/50 text-xs uppercase tracking-wide text-muted-foreground">
          <tr>
            <th scope="col" className="px-3 py-2 font-medium">Time</th>
            <th scope="col" className="px-3 py-2 font-medium">Source</th>
            <th scope="col" className="px-3 py-2 font-medium">Document</th>
            <th scope="col" className="px-3 py-2 font-medium">Stage</th>
            <th scope="col" className="px-3 py-2 font-medium">Error</th>
            <th scope="col" className="px-3 py-2 font-medium">Official URL</th>
          </tr>
        </thead>
        <tbody className="divide-y">
          {errors.map((error) => (
            <tr key={error.id} className="align-top">
              <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDateTime(error.created_at)}</td>
              <td className="px-3 py-2.5 text-xs">
                {error.source_key ? (sourceNames[error.source_key] ?? error.source_key) : NOT_SET}
              </td>
              <td className="max-w-xs px-3 py-2.5 text-xs">
                {error.document_id ? (
                  <Link
                    href={`/resources/${error.document_id}`}
                    className="focus-ring rounded-sm font-medium hover:text-primary hover:underline"
                  >
                    {error.document_title || error.document_id}
                  </Link>
                ) : (
                  NOT_SET
                )}
              </td>
              <td className="whitespace-nowrap px-3 py-2.5 text-xs">{humanize(error.stage)}</td>
              <td className="max-w-md break-words px-3 py-2.5">
                <p className="font-mono text-xs text-muted-foreground">{error.error_type}</p>
                <ErrorDetails message={error.message} suggestedAction={error.suggested_action} />
              </td>
              <td className="px-3 py-2.5 text-xs">
                {safeExternalUrl(error.url) ? <ExternalLink href={error.url}>Open</ExternalLink> : NOT_SET}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
