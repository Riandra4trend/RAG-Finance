import { FileText } from "lucide-react";
import Link from "next/link";
import { useId } from "react";

import { ExternalLink } from "@/components/ui/external-link";
import { MetaList } from "@/components/ui/meta-list";
import { HistoricalBadge, StatusBadge } from "@/components/ui/status-badge";
import { pageLabel } from "@/lib/citations";
import { formatDate, formatScore } from "@/lib/format";
import { regulationStatus } from "@/lib/status";
import { safeExternalUrl } from "@/lib/url";
import type { SearchResultDocument } from "@/types/api";

/** One document from GET /api/search with its best matching passages (at most 3). Links come from the API only. */
export function SearchResultCard({ result }: { result: SearchResultDocument }) {
  const titleId = useId();
  const historical = regulationStatus(result.status).historical;
  const hits = result.hits ?? [];
  const pageHref = safeExternalUrl(result.url);
  const fileHref = safeExternalUrl(result.document_url);

  return (
    <article aria-labelledby={titleId} className="rounded-lg border bg-card p-4 shadow-soft sm:p-5">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 gap-2">
          <FileText className="mt-1 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <div className="min-w-0 space-y-0.5">
            <h2 id={titleId} className="font-serif text-base font-semibold leading-snug">
              <Link
                href={`/resources/${result.document_id}`}
                className="focus-ring rounded-sm hover:text-primary hover:underline"
              >
                {result.title}
              </Link>
            </h2>
            {result.document_number ? <p className="text-xs text-muted-foreground">{result.document_number}</p> : null}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap gap-1.5 sm:justify-end">
          <StatusBadge status={result.status} label={result.status_label} />
          {historical ? <HistoricalBadge /> : null}
        </div>
      </div>

      <MetaList
        className="mt-3 text-xs"
        items={[
          { label: "Source", value: result.source_name },
          { label: "Issuer", value: result.issuer },
          { label: "Type", value: result.document_type },
          { label: "Issued", value: result.enactment_date ? formatDate(result.enactment_date) : null },
          { label: "Effective", value: result.effective_date ? formatDate(result.effective_date) : null },
        ]}
      />

      {hits.length > 0 ? (
        <ol className="mt-3 divide-y rounded-md border" aria-label="Matching passages">
          {hits.map((hit) => {
            const page = pageLabel(hit.page_start, hit.page_end);
            return (
              <li key={hit.chunk_id} className="space-y-1.5 px-3 py-2.5">
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-xs">
                  <span className="font-medium">{hit.location || "Passage"}</span>
                  {page ? <span className="text-muted-foreground">{page}</span> : null}
                  <span className="ml-auto tabular-nums text-muted-foreground">Score {formatScore(hit.score)}</span>
                </div>
                <p className="text-sm leading-6 text-muted-foreground">{hit.snippet}</p>
                {safeExternalUrl(hit.open_url) ? (
                  <ExternalLink href={hit.open_url} className="text-xs font-medium">
                    Open at passage
                  </ExternalLink>
                ) : null}
              </li>
            );
          })}
        </ol>
      ) : null}

      {pageHref || fileHref ? (
        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs font-medium">
          {pageHref ? <ExternalLink href={pageHref}>Official page</ExternalLink> : null}
          {fileHref ? <ExternalLink href={fileHref}>Official file</ExternalLink> : null}
        </div>
      ) : null}
    </article>
  );
}
