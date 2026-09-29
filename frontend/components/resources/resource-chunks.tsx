"use client";

import { FileSearch, Search } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { ResourceSection } from "@/components/resources/resource-section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ExternalLink } from "@/components/ui/external-link";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { useResourceChunks } from "@/hooks/use-api";
import { pageLabel } from "@/lib/citations";
import { formatNumber } from "@/lib/format";
import { humanize } from "@/lib/status";
import { safeExternalUrl } from "@/lib/url";
import { cn } from "@/lib/utils";
import type { Chunk } from "@/types/api";

const PAGE_SIZE = 20;
/** Longer texts start clamped behind a "Show more" toggle. */
const CLAMP_CHARS = 600;
const CLAMP_LINES = 6;

/** Split `text` around case-insensitive matches of `query`; odd indexes are matches. */
export function splitMatches(text: string, query: string): string[] {
  const needle = query.trim();
  if (!needle) return [text];
  const pattern = new RegExp(`(${needle.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi");
  return text.split(pattern);
}

function Highlighted({ text, query }: { text: string; query: string }) {
  return (
    <>
      {splitMatches(text, query).map((part, index) =>
        index % 2 === 1 ? (
          <mark key={index} className="rounded-sm bg-warning/25 text-foreground">
            {part}
          </mark>
        ) : (
          part
        ),
      )}
    </>
  );
}

function ChunkCard({ chunk, query }: { chunk: Chunk; query: string }) {
  const [expanded, setExpanded] = useState(false);
  const long = chunk.text.length > CLAMP_CHARS || chunk.text.split("\n").length > CLAMP_LINES;
  const location = [chunk.article, chunk.paragraph ? `ayat ${chunk.paragraph}` : null].filter(Boolean).join(" ");
  const meta = [location, pageLabel(chunk.page_start, chunk.page_end), `${formatNumber(chunk.token_count)} tokens`]
    .filter(Boolean)
    .join(" · ");
  const textId = `chunk-text-${chunk.id}`;

  return (
    <article className="space-y-2 rounded-md border p-3" aria-labelledby={`chunk-heading-${chunk.id}`}>
      <header className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-xs tabular-nums text-muted-foreground">#{chunk.chunk_index}</span>
          <h3 id={`chunk-heading-${chunk.id}`} className="min-w-0 break-words text-sm font-medium">
            {chunk.heading || "Untitled section"}
          </h3>
          {chunk.chunk_type ? <Badge tone="muted">{humanize(chunk.chunk_type)}</Badge> : null}
        </div>
        {chunk.hierarchy && chunk.hierarchy !== chunk.heading ? (
          <p className="break-words text-xs text-muted-foreground">{chunk.hierarchy}</p>
        ) : null}
        <p className="text-xs text-muted-foreground">
          {meta}
          {safeExternalUrl(chunk.file_url) ? (
            <>
              <span aria-hidden="true"> · </span>
              <ExternalLink href={chunk.file_url}>Source file</ExternalLink>
            </>
          ) : null}
        </p>
      </header>
      <div
        id={textId}
        className={cn(
          "whitespace-pre-wrap break-words rounded-md bg-muted/40 p-3 font-serif text-sm leading-6",
          long && !expanded && "line-clamp-6",
        )}
      >
        <Highlighted text={chunk.text} query={query} />
      </div>
      {long ? (
        <Button
          variant="link"
          size="sm"
          className="h-auto px-0"
          aria-expanded={expanded}
          aria-controls={textId}
          onClick={() => setExpanded((value) => !value)}
        >
          {expanded ? "Show less" : "Show more"}
        </Button>
      ) : null}
    </article>
  );
}

/** Paged chunk preview of one document with a text filter (case-insensitive substring match on the server). */
export function ResourceChunks({ documentId, total }: { documentId: string; total: number }) {
  const searchId = useId();
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const chunks = useResourceChunks(documentId, { page, page_size: PAGE_SIZE, q: q || undefined });

  const submit = (value: string) => {
    setQ(value.trim());
    setPage(1);
  };

  return (
    <ResourceSection
      id="resource-chunks"
      title="Chunks"
      description={`${formatNumber(total)} indexed chunks, in document order.`}
    >
      <div className="space-y-4">
        <form
          role="search"
          className="space-y-1"
          onSubmit={(event: FormEvent) => {
            event.preventDefault();
            submit(text);
          }}
        >
          <Label htmlFor={searchId} className="text-xs text-muted-foreground">
            Search chunk text (press Enter)
          </Label>
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
              aria-hidden="true"
            />
            <Input
              id={searchId}
              type="search"
              value={text}
              onChange={(event) => {
                setText(event.target.value);
                // Clearing the box (including the native clear button) shows every chunk again.
                if (!event.target.value && q) submit("");
              }}
              placeholder="e.g. Pasal 17, tarif, penghasilan"
              className="pl-9"
              enterKeyHint="search"
              maxLength={200}
            />
          </div>
        </form>

        {chunks.isError ? (
          <ErrorState error={chunks.error} onRetry={() => void chunks.refetch()} title="Could not load chunks" compact />
        ) : chunks.isLoading ? (
          <div className="space-y-2" aria-label="Loading chunks">
            {Array.from({ length: 3 }, (_, index) => (
              <Skeleton key={index} className="h-24" />
            ))}
          </div>
        ) : chunks.data && chunks.data.items.length === 0 ? (
          <EmptyState
            icon={<FileSearch />}
            title={q ? `No chunks contain “${q}”` : "No chunks indexed"}
            description={
              q
                ? "Try a shorter or different term."
                : "This document has no indexed text yet. It may still be pending, or its processing failed."
            }
            className="py-8"
          />
        ) : chunks.data ? (
          <div className="space-y-3">
            <div className="space-y-3" aria-busy={chunks.isFetching}>
              {chunks.data.items.map((chunk) => (
                <ChunkCard key={chunk.id} chunk={chunk} query={q} />
              ))}
            </div>
            <Pagination page={page} pageSize={PAGE_SIZE} total={chunks.data.total} onPageChange={setPage} label="chunks" />
          </div>
        ) : null}
      </div>
    </ResourceSection>
  );
}
