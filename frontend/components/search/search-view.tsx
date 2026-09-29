"use client";

import { FileSearch, Loader2, Search, SearchX } from "lucide-react";
import Link from "next/link";
import { useId, useState, type FormEvent } from "react";

import { DomainSelector } from "@/components/chat/domain-selector";
import { FacetSelect } from "@/components/resources/facet-select";
import { SearchResultCard } from "@/components/search/search-result-card";
import { PageContainer } from "@/components/shell/page-container";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { useConfig, useFacets, useSearch } from "@/hooks/use-api";
import { useUrlState } from "@/hooks/use-url-state";
import type { SearchQuery } from "@/lib/api/endpoints";
import { formatMs, formatNumber } from "@/lib/format";
import { humanize } from "@/lib/status";
import type { DomainInfo, QueryAnalysisTrace } from "@/types/api";

const RESULT_LIMIT = 20;

/** The search as the URL holds it (`domain` is "" when the URL names none) or as the form is editing it. */
interface SearchFields {
  q: string;
  domain: string;
  source: string;
  documentType: string;
  status: string;
}

function sameFields(a: SearchFields, b: SearchFields): boolean {
  return (
    a.q === b.q &&
    a.domain === b.domain &&
    a.source === b.source &&
    a.documentType === b.documentType &&
    a.status === b.status
  );
}

function plural(count: number, word: string): string {
  return `${formatNumber(count)} ${word}${count === 1 ? "" : "s"}`;
}

export function SearchView() {
  const url = useUrlState();
  const config = useConfig();
  const { set } = url;

  const applied: SearchFields = {
    q: url.get("q"),
    domain: url.get("domain"),
    source: url.get("source"),
    documentType: url.get("document_type"),
    status: url.get("status"),
  };
  const defaultDomain = config.data?.domains[0]?.key || "finance";
  const domain = applied.domain || defaultDomain;
  // Without a domain in the URL, wait for the configured default so a shared link is not searched twice.
  const ready = Boolean(applied.domain) || !config.isPending;

  // Every search embeds the query (Gemini quota), so it runs only for a submitted `q` in the URL:
  // never per keystroke or filter change, never retried and never polled (see `useSearch`).
  const query: SearchQuery | null =
    applied.q && ready
      ? {
          q: applied.q,
          domain,
          source: applied.source ? [applied.source] : undefined,
          document_type: applied.documentType ? [applied.documentType] : undefined,
          status: applied.status ? [applied.status] : undefined,
          limit: RESULT_LIMIT,
        }
      : null;
  const search = useSearch(query);
  const domains = config.data?.domains ?? [];

  const submit = (next: SearchFields) => {
    if (sameFields(next, { ...applied, domain })) {
      // Same search again: reuse fresh results, re-run it only after a failure or once they are stale.
      if (query && !search.isFetching && (search.isError || search.isStale)) void search.refetch();
      return;
    }
    set({
      q: next.q,
      domain: next.domain,
      source: next.source || null,
      document_type: next.documentType || null,
      status: next.status || null,
    });
  };

  const switchDomain = (next: string) => set({ domain: next, source: null, document_type: null });

  return (
    <PageContainer>
      <PageHeader
        title="Search"
        description="Hybrid vector and keyword search over the passages of indexed official regulations, grouped by document."
      />

      <SearchForm
        applied={applied}
        defaultDomain={defaultDomain}
        domains={domains}
        busy={search.isFetching}
        onSubmit={submit}
      />

      {!applied.q ? (
        <EmptyState
          icon={<FileSearch />}
          title="Search official regulations"
          description="Hybrid vector and keyword search runs over the indexed passages of Bank Indonesia, OJK, SIKePO and DJP documents. Results are grouped by document, with the matching article, page and official link."
        />
      ) : search.isError ? (
        <ErrorState error={search.error} onRetry={() => void search.refetch()} title="Search failed" />
      ) : search.data ? (
        <section aria-label="Search results" aria-busy={search.isFetching} className="space-y-3">
          <p className="text-sm text-muted-foreground">
            {plural(search.data.results.length, "document")} · {plural(search.data.total_candidates, "passage")} ·{" "}
            {formatMs(search.data.took_ms)}
          </p>
          <AnalysisStrip analysis={search.data.analysis} domain={domain} domains={domains} onSwitchDomain={switchDomain} />
          {search.data.results.length === 0 ? (
            <EmptyState
              icon={<SearchX />}
              title="No matching passages"
              description={
                <>
                  Try fewer or more specific words, a regulation number such as &ldquo;PMK 168 Tahun 2023&rdquo;, the
                  other domain, or remove a filter. Only documents that are fully indexed can be found; check{" "}
                  <Link href="/resources" className="focus-ring rounded-sm text-primary hover:underline">
                    Resources
                  </Link>{" "}
                  for their processing status.
                </>
              }
            />
          ) : (
            search.data.results.map((result) => <SearchResultCard key={result.document_id} result={result} />)
          )}
        </section>
      ) : (
        <div className="space-y-3" aria-busy="true">
          <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            Searching… this can take up to a minute when the embedding service is rate limited.
          </p>
          {Array.from({ length: 3 }, (_, index) => (
            <Skeleton key={index} className="h-40" />
          ))}
        </div>
      )}
    </PageContainer>
  );
}

interface SearchFormProps {
  applied: SearchFields;
  defaultDomain: string;
  domains: DomainInfo[];
  busy: boolean;
  onSubmit: (fields: SearchFields) => void;
}

/** Query box, domain and filters. Changes stay a draft until submitted, since each search spends quota. */
function SearchForm({ applied, defaultDomain, domains, busy, onSubmit }: SearchFormProps) {
  const inputId = useId();
  const hintId = useId();
  const [draft, setDraft] = useState(applied);
  const [synced, setSynced] = useState(applied);
  if (!sameFields(synced, applied)) {
    // The URL changed (a submit, back/forward or the sidebar link): start again from what it holds.
    setSynced(applied);
    setDraft(applied);
  }

  const draftDomain = draft.domain || defaultDomain;
  const facets = useFacets(draftDomain);
  const filtersChanged =
    Boolean(applied.q) &&
    (draftDomain !== (applied.domain || defaultDomain) ||
      draft.source !== applied.source ||
      draft.documentType !== applied.documentType ||
      draft.status !== applied.status);
  const text = draft.q.trim();

  const update = (fields: Partial<SearchFields>) => setDraft((current) => ({ ...current, ...fields }));

  return (
    <form
      role="search"
      aria-label="Search regulations"
      className="space-y-3 rounded-lg border bg-card p-4"
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        if (text) onSubmit({ ...draft, q: text, domain: draftDomain });
      }}
    >
      <div className="space-y-1">
        <Label htmlFor={inputId} className="text-xs text-muted-foreground">
          Question, topic or regulation number
        </Label>
        <div className="flex flex-col gap-2 sm:flex-row">
          <div className="relative min-w-0 flex-1">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
              aria-hidden="true"
            />
            <Input
              id={inputId}
              type="search"
              value={draft.q}
              onChange={(event) => update({ q: event.target.value })}
              placeholder="e.g. PPh 21 tarif progresif, POJK 11 Tahun 2016 Pasal 5"
              className="pl-9"
              enterKeyHint="search"
              maxLength={500}
              aria-describedby={hintId}
            />
          </div>
          <Button type="submit" disabled={!text}>
            {busy ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Search aria-hidden="true" />}
            {busy ? "Searching…" : "Search"}
          </Button>
        </div>
      </div>

      <div className="flex flex-col gap-3 lg:flex-row lg:items-end">
        {domains.length > 0 ? (
          <div className="shrink-0 space-y-1">
            <p className="text-xs text-muted-foreground" aria-hidden="true">
              Domain
            </p>
            <DomainSelector
              domains={domains}
              value={draftDomain}
              onChange={(next) => update({ domain: next, source: "", documentType: "" })}
            />
          </div>
        ) : null}
        {facets.isError ? (
          <ErrorState
            error={facets.error}
            onRetry={() => void facets.refetch()}
            title="Could not load filters"
            compact
            className="flex-1"
          />
        ) : (
          <div className="grid min-w-0 flex-1 grid-cols-1 gap-3 sm:grid-cols-3">
            <FacetSelect
              label="Source"
              value={draft.source}
              onChange={(value) => update({ source: value })}
              options={facets.data?.sources ?? []}
            />
            <FacetSelect
              label="Document type"
              value={draft.documentType}
              onChange={(value) => update({ documentType: value })}
              options={facets.data?.document_types ?? []}
            />
            <FacetSelect
              label="Status"
              value={draft.status}
              onChange={(value) => update({ status: value })}
              options={facets.data?.statuses ?? []}
            />
          </div>
        )}
      </div>

      <p id={hintId} className="text-xs text-muted-foreground" aria-live="polite">
        {filtersChanged
          ? "Filters changed. Press Search to apply them."
          : "Each search uses the embedding quota, so results update only when you press Search."}
      </p>
    </form>
  );
}

interface AnalysisStripProps {
  analysis: QueryAnalysisTrace | undefined;
  domain: string;
  domains: DomainInfo[];
  onSwitchDomain: (domain: string) => void;
}

/** How the query was understood: intent, rewritten retrieval query, regulations and topics. */
function AnalysisStrip({ analysis, domain, domains, onSwitchDomain }: AnalysisStripProps) {
  if (!analysis) return null;
  const refs = analysis.regulation_refs ?? [];
  const topics = analysis.topics ?? [];
  const suggested = analysis.suggested_domain && analysis.suggested_domain !== domain ? analysis.suggested_domain : null;
  const suggestedLabel = suggested ? (domains.find((item) => item.key === suggested)?.label ?? humanize(suggested)) : null;

  return (
    <div className="space-y-2 rounded-lg border bg-muted/40 px-3 py-2 text-xs">
      <dl className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
        {analysis.intent ? (
          <div className="flex items-center gap-1.5">
            <dt className="text-muted-foreground">Intent</dt>
            <dd className="font-medium">{humanize(analysis.intent)}</dd>
          </div>
        ) : null}
        {analysis.rewritten && analysis.retrieval_query ? (
          <div className="flex min-w-0 items-center gap-1.5">
            <dt className="shrink-0 text-muted-foreground">Searched as</dt>
            <dd className="min-w-0 break-words font-medium">{analysis.retrieval_query}</dd>
          </div>
        ) : null}
        {refs.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <dt className="text-muted-foreground">Regulations</dt>
            {refs.map((ref) => (
              <dd key={ref.key}>
                <Badge tone="evidence">{ref.label}</Badge>
              </dd>
            ))}
          </div>
        ) : null}
        {topics.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <dt className="text-muted-foreground">Topics</dt>
            {topics.map((topic) => (
              <dd key={topic}>
                <Badge>{topic}</Badge>
              </dd>
            ))}
          </div>
        ) : null}
      </dl>
      {suggested && suggestedLabel ? (
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-muted-foreground">
          The query uses terms from {suggestedLabel}.
          <Button variant="link" size="sm" className="h-auto text-xs" onClick={() => onSwitchDomain(suggested)}>
            Search {suggestedLabel} instead
          </Button>
        </p>
      ) : null}
    </div>
  );
}
