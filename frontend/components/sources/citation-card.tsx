"use client";

import { ArrowUpRight, Eye, FileText, Link2 } from "lucide-react";
import { forwardRef } from "react";

import { Button } from "@/components/ui/button";
import { HistoricalBadge, StatusBadge } from "@/components/ui/status-badge";
import { documentLabel, pageLabel } from "@/lib/citations";
import { regulationStatus } from "@/lib/status";
import { officialHref } from "@/lib/url";
import { cn } from "@/lib/utils";
import type { Citation } from "@/types/api";

interface CitationCardProps {
  citation: Citation;
  showNumber?: boolean;
  highlighted?: boolean;
  onPreview: (citation: Citation) => void;
}

export function isHistorical(citation: Pick<Citation, "is_historical" | "status">): boolean {
  return citation.is_historical || regulationStatus(citation.status).historical;
}

export const CitationCard = forwardRef<HTMLElement, CitationCardProps>(function CitationCard(
  { citation, showNumber = true, highlighted = false, onPreview },
  ref,
) {
  const href = officialHref(citation);
  const page = pageLabel(citation.page_start, citation.page_end);
  const historical = isHistorical(citation);
  const label = documentLabel(citation);
  const relations = citation.relations ?? [];

  return (
    <article
      ref={ref}
      tabIndex={-1}
      aria-label={`${showNumber ? `Source ${citation.number}: ` : ""}${label}`}
      className={cn(
        "focus-ring scroll-mt-4 rounded-lg border bg-card p-3 transition-shadow",
        highlighted && "border-accent ring-2 ring-accent/40",
        historical && !highlighted && "border-warning/40",
      )}
    >
      <div className="flex items-start gap-2">
        {showNumber ? (
          <span
            aria-hidden="true"
            className="mt-0.5 inline-flex h-5 min-w-5 shrink-0 items-center justify-center rounded border border-accent/30 bg-accent/10 px-1 text-[0.7rem] font-semibold text-accent"
          >
            {citation.number}
          </span>
        ) : (
          <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        )}
        <div className="min-w-0 flex-1 space-y-1">
          <h3 className="font-serif text-sm font-semibold leading-snug">{label}</h3>
          {citation.document_number && citation.title ? (
            <p className="line-clamp-2 text-xs text-muted-foreground">{citation.title}</p>
          ) : null}
        </div>
      </div>

      <div className="mt-2 flex flex-wrap gap-1.5">
        <StatusBadge status={citation.status} label={citation.status_label} />
        {historical ? <HistoricalBadge /> : null}
      </div>

      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-xs">
        {citation.location ? (
          <>
            <dt className="text-muted-foreground">Location</dt>
            <dd className="min-w-0 font-medium">{citation.location}</dd>
          </>
        ) : null}
        {page ? (
          <>
            <dt className="text-muted-foreground">Page</dt>
            <dd>{page}</dd>
          </>
        ) : null}
        <dt className="text-muted-foreground">Source</dt>
        <dd className="min-w-0 truncate">{citation.source_name}</dd>
      </dl>

      {citation.parent_context ? <p className="mt-2 text-xs text-muted-foreground">{citation.parent_context}</p> : null}

      {relations.length > 0 ? (
        <ul className="mt-2 space-y-0.5 text-xs" aria-label="Relations">
          {relations.slice(0, 3).map((relation) => (
            <li key={`${relation.relation}-${relation.reference}`} className="flex gap-1.5">
              <Link2 className="mt-0.5 size-3 shrink-0 text-muted-foreground" aria-hidden="true" />
              <span className="min-w-0">
                <span className="text-muted-foreground">{relation.relation}</span> {relation.reference}
              </span>
            </li>
          ))}
          {relations.length > 3 ? (
            <li className="pl-4 text-muted-foreground">+{relations.length - 3} more in preview</li>
          ) : null}
        </ul>
      ) : null}

      {citation.excerpt ? <p className="mt-2 line-clamp-3 text-xs leading-5 text-muted-foreground">{citation.excerpt}</p> : null}

      <div className="mt-3 flex flex-wrap gap-2">
        <Button variant="outline" size="sm" onClick={() => onPreview(citation)}>
          <Eye aria-hidden="true" />
          Preview
        </Button>
        {href ? (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="focus-ring inline-flex h-8 items-center gap-1.5 rounded-md px-2 text-xs font-medium text-primary hover:bg-muted"
          >
            Official document
            <ArrowUpRight className="size-3.5" aria-hidden="true" />
            <span className="sr-only select-none">(opens in a new tab)</span>
          </a>
        ) : null}
      </div>
    </article>
  );
});
