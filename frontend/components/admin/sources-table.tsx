import { Badge } from "@/components/ui/badge";
import { ProcessingBadge } from "@/components/ui/status-badge";
import { formatDateTime, formatNumber, NOT_SET } from "@/lib/format";
import { humanize } from "@/lib/status";
import type { SourceInfo } from "@/types/api";

/** Official sources and upload buckets with their last sync, counts and last error. */
export function SourcesTable({ sources }: { sources: SourceInfo[] }) {
  return (
    <div className="overflow-x-auto rounded-lg border bg-card" role="region" aria-label="Sources table" tabIndex={0}>
      <table className="w-full min-w-[72rem] text-left text-sm">
        <caption className="sr-only">Sources</caption>
        <thead className="border-b bg-muted/50 text-xs uppercase tracking-wide text-muted-foreground">
          <tr>
            <th scope="col" className="px-3 py-2 font-medium">Source</th>
            <th scope="col" className="px-3 py-2 font-medium">Domain</th>
            <th scope="col" className="px-3 py-2 font-medium">Type</th>
            <th scope="col" className="px-3 py-2 font-medium">Enabled</th>
            <th scope="col" className="px-3 py-2 font-medium">Crawl status</th>
            <th scope="col" className="px-3 py-2 font-medium">Last crawled</th>
            <th scope="col" className="px-3 py-2 font-medium">Last success</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Discovered</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Documents</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Indexed</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Failed</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Chunks</th>
            <th scope="col" className="px-3 py-2 font-medium">Last error</th>
          </tr>
        </thead>
        <tbody className="divide-y">
          {sources.map((source) => (
            <tr key={source.key} className="align-top">
              <td className="px-3 py-2.5">
                <p className="font-medium">{source.name}</p>
                <p className="font-mono text-xs text-muted-foreground">{source.key}</p>
              </td>
              <td className="px-3 py-2.5 text-xs capitalize">{source.domain}</td>
              <td className="px-3 py-2.5 text-xs">{humanize(source.source_type)}</td>
              <td className="px-3 py-2.5">
                <Badge tone={source.enabled ? "success" : "muted"}>{source.enabled ? "Yes" : "No"}</Badge>
              </td>
              <td className="px-3 py-2.5">
                {/* "completed" means the listing crawl finished, not that every document is indexed. */}
                {source.crawl_status === "completed" ? (
                  <Badge tone="success">Crawled</Badge>
                ) : (
                  <ProcessingBadge status={source.crawl_status} />
                )}
              </td>
              <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDateTime(source.last_crawled_at)}</td>
              <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDateTime(source.last_success_at)}</td>
              <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatNumber(source.last_discovered_count)}</td>
              <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatNumber(source.document_count ?? 0)}</td>
              <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatNumber(source.indexed_count ?? 0)}</td>
              <td className="px-3 py-2.5 text-right text-xs tabular-nums">
                <span className={source.failed_count ? "font-semibold text-destructive" : undefined}>
                  {formatNumber(source.failed_count ?? 0)}
                </span>
              </td>
              <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatNumber(source.chunk_count ?? 0)}</td>
              <td className="max-w-[16rem] px-3 py-2.5 text-xs">
                {source.last_error ? (
                  <p className="line-clamp-2 break-words text-destructive" title={source.last_error}>
                    {source.last_error}
                  </p>
                ) : (
                  NOT_SET
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
