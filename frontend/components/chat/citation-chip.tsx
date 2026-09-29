"use client";

import { Tooltip } from "@/components/ui/tooltip";
import { citationSummary, documentLabel, pageLabel } from "@/lib/citations";
import { regulationStatus } from "@/lib/status";
import { cn } from "@/lib/utils";
import type { Citation } from "@/types/api";

interface CitationChipProps {
  citation: Citation;
  onSelect: (number: number) => void;
}

/** Inline `[n]` marker: focusable, shows document/location/page on hover or focus, selects the source card. */
export function CitationChip({ citation, onSelect }: CitationChipProps) {
  const status = regulationStatus(citation.status, citation.status_label);
  const historical = citation.is_historical || status.historical;
  const page = pageLabel(citation.page_start, citation.page_end);
  return (
    <Tooltip
      content={
        <span className="block space-y-0.5">
          <span className="block font-semibold">{documentLabel(citation)}</span>
          {citation.location ? <span className="block">{citation.location}</span> : null}
          {page ? <span className="block text-muted-foreground">{page}</span> : null}
          <span className={cn("block", historical ? "text-warning" : "text-muted-foreground")}>
            {status.label}
            {historical ? " · historical" : ""}
          </span>
        </span>
      }
    >
      <button
        type="button"
        onClick={() => onSelect(citation.number)}
        aria-label={`Source ${citation.number}: ${citationSummary(citation)}${historical ? " (historical)" : ""}`}
        className={cn(
          "focus-ring mx-0.5 inline-flex h-5 min-w-5 -translate-y-px items-center justify-center rounded border px-1 align-baseline text-[0.7rem] font-semibold leading-none no-underline transition-colors",
          historical
            ? "border-warning/40 bg-warning/10 text-warning hover:bg-warning/20"
            : "border-accent/30 bg-accent/10 text-accent hover:bg-accent/20",
        )}
      >
        {/* The hidden brackets make a copied "ayat (1)[1][2]" read as markers, not as "ayat (1)12". */}
        <span className="sr-only">[</span>
        {citation.number}
        <span className="sr-only">]</span>
      </button>
    </Tooltip>
  );
}
