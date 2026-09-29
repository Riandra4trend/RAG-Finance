"use client";

import { Info, SearchX } from "lucide-react";
import { useEffect, useRef } from "react";

import { CitationCard } from "@/components/sources/citation-card";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/states";
import { partitionCitations } from "@/lib/citations";
import { resolveAnswerMode, type AssistantItem } from "@/lib/chat-thread";
import type { Citation } from "@/types/api";

export interface CitationHighlight {
  number: number;
  nonce: number;
}

interface SourcesPanelProps {
  item: AssistantItem | null;
  domainLabel: string | null;
  highlight: CitationHighlight | null;
  onPreview: (citation: Citation) => void;
}

export function SourcesPanel({ item, domainLabel, highlight, onPreview }: SourcesPanelProps) {
  const cardRefs = useRef(new Map<number, HTMLElement>());

  useEffect(() => {
    if (!highlight) return;
    const node = cardRefs.current.get(highlight.number);
    if (!node) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    node.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "nearest" });
    node.focus({ preventScroll: true });
  }, [highlight]);

  if (!item) {
    return (
      <EmptyState
        icon={<Info />}
        title="Sources appear here"
        description="Each answer lists the official documents it was grounded in, with article, page and status."
      />
    );
  }

  const { cited, other } = partitionCitations(item.citations);
  const streamingWithoutSources = item.status === "streaming" && item.citations.length === 0 && item.nearMisses.length === 0;
  const mode = resolveAnswerMode(item);
  // Closest sources explain what was found when the answer is not grounded in cited evidence.
  const showNearMisses = (mode === "no_answer" || mode === "general") && item.nearMisses.length > 0;

  const renderCards = (list: Citation[]) => (
    <ul className="space-y-3">
      {list.map((citation) => (
        <li key={citation.chunk_id}>
          <CitationCard
            ref={(node) => {
              if (node) cardRefs.current.set(citation.number, node);
              else cardRefs.current.delete(citation.number);
            }}
            citation={citation}
            highlighted={highlight?.number === citation.number}
            onPreview={onPreview}
          />
        </li>
      ))}
    </ul>
  );

  return (
    <div className="space-y-5 p-4">
      {domainLabel ? (
        <p className="text-xs text-muted-foreground">
          Searched: <span className="font-medium text-foreground">{domainLabel}</span>
        </p>
      ) : null}

      {streamingWithoutSources ? (
        <div className="space-y-3" aria-hidden="true">
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
        </div>
      ) : null}

      {cited.length > 0 ? (
        <section aria-labelledby="sources-cited" className="space-y-2">
          <h3 id="sources-cited" className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Cited in the answer ({cited.length})
          </h3>
          {renderCards(cited)}
        </section>
      ) : null}

      {other.length > 0 ? (
        <section aria-labelledby="sources-other" className="space-y-2">
          <h3 id="sources-other" className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {cited.length > 0 || item.status !== "complete" ? "Other retrieved sources" : "Retrieved sources"} ({other.length})
          </h3>
          {renderCards(other)}
        </section>
      ) : null}

      {showNearMisses ? (
        <section aria-labelledby="sources-near" className="space-y-2">
          <h3 id="sources-near" className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {mode === "general"
              ? "Closest sources found (not used by the general answer)"
              : "Closest sources found (may not answer the question)"}
          </h3>
          <ul className="space-y-3">
            {item.nearMisses.map((citation) => (
              <li key={citation.chunk_id}>
                <CitationCard citation={citation} showNumber={false} onPreview={onPreview} />
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {!streamingWithoutSources && item.citations.length === 0 && !showNearMisses ? (
        <EmptyState
          icon={<SearchX />}
          title="No sources for this answer"
          description={
            mode === "general"
              ? "No indexed official document answered this question; the answer is general knowledge."
              : item.status === "streaming"
                ? "Still searching official sources…"
                : "No official document passed the evidence threshold for this question."
          }
        />
      ) : null}
    </div>
  );
}
