"use client";

import { ArrowUpRight, Link2 } from "lucide-react";
import type { ReactNode } from "react";

import { isHistorical } from "@/components/sources/citation-card";
import { buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { HistoricalBadge, StatusBadge } from "@/components/ui/status-badge";
import { documentLabel, pageLabel } from "@/lib/citations";
import { formatDate } from "@/lib/format";
import { officialHref } from "@/lib/url";
import type { Citation } from "@/types/api";

function Row({ label, children }: { label: string; children: ReactNode }) {
  if (children === null || children === undefined || children === "") return null;
  return (
    <>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  );
}

interface SourcePreviewProps {
  citation: Citation | null;
  onOpenChange: (open: boolean) => void;
}

/** Full chunk text with location, page, status (and its basis), relations and the official link. */
export function SourcePreview({ citation, onOpenChange }: SourcePreviewProps) {
  return (
    <Dialog open={citation !== null} onOpenChange={onOpenChange}>
      {citation ? (
        <DialogContent
          className="max-w-2xl"
          title={documentLabel(citation)}
          description={citation.document_number ? citation.title : citation.source_name}
        >
          <SourcePreviewBody citation={citation} />
        </DialogContent>
      ) : null}
    </Dialog>
  );
}

function SourcePreviewBody({ citation }: { citation: Citation }) {
  const href = officialHref(citation);
  const page = pageLabel(citation.page_start, citation.page_end);
  const historical = isHistorical(citation);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge status={citation.status} label={citation.status_label} />
        {historical ? <HistoricalBadge /> : null}
        {citation.document_type ? <span className="text-xs text-muted-foreground">{citation.document_type}</span> : null}
      </div>
      {historical ? (
        <p className="rounded-md border border-warning/30 bg-warning/10 p-3 text-sm text-warning">
          This source is historical ({citation.status_label}). Check whether a newer regulation applies before relying on it.
        </p>
      ) : null}

      <dl className="grid grid-cols-[minmax(6rem,auto)_1fr] gap-x-3 gap-y-1 text-sm">
        <Row label="Location">{citation.location}</Row>
        <Row label="Page">{page}</Row>
        <Row label="Hierarchy">{citation.hierarchy}</Row>
        <Row label="Context">{citation.parent_context}</Row>
        <Row label="Issuer">{citation.issuer}</Row>
        <Row label="Source">{citation.source_name}</Row>
        <Row label="Status basis">{citation.status_basis}</Row>
        <Row label="Enacted">{citation.enactment_date ? formatDate(citation.enactment_date) : null}</Row>
        <Row label="Effective">{citation.effective_date ? formatDate(citation.effective_date) : null}</Row>
      </dl>

      {citation.relations?.length ? (
        <section aria-labelledby="preview-relations">
          <h3 id="preview-relations" className="mb-1 text-sm font-semibold">
            Relations
          </h3>
          <ul className="space-y-1 text-sm">
            {citation.relations.map((relation) => (
              <li key={`${relation.relation}-${relation.reference}`} className="flex gap-2">
                <Link2 className="mt-1 size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span>
                  <span className="text-muted-foreground">{relation.relation}</span> {relation.reference}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <section aria-labelledby="preview-text">
        <h3 id="preview-text" className="mb-1 text-sm font-semibold">
          Source text
        </h3>
        <div className="max-h-[40vh] overflow-y-auto whitespace-pre-wrap rounded-md border bg-muted/40 p-3 font-serif text-sm leading-6">
          {citation.text || citation.excerpt}
        </div>
      </section>

      {href ? (
        <a href={href} target="_blank" rel="noopener noreferrer" className={buttonVariants({ className: "w-full sm:w-auto" })}>
          Open official document
          <ArrowUpRight aria-hidden="true" />
          <span className="sr-only select-none">(opens in a new tab)</span>
        </a>
      ) : (
        <p className="text-sm text-muted-foreground">No official link is available for this source.</p>
      )}
    </div>
  );
}
