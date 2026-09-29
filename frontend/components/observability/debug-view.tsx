"use client";

import { useMutation } from "@tanstack/react-query";
import { Activity, AlertTriangle, CheckCircle2, Loader2, Play, SearchCode } from "lucide-react";
import Link from "next/link";
import { useId, useState, type FormEvent, type KeyboardEvent } from "react";

import { AnalysisPanel } from "@/components/observability/analysis-panel";
import { CandidatesTable } from "@/components/observability/candidates-table";
import { JsonBlock } from "@/components/observability/json-block";
import { TimingsPanel } from "@/components/observability/timings-panel";
import { yesNo } from "@/components/observability/trace-format";
import { TraceSection } from "@/components/observability/trace-section";
import { CitationCard } from "@/components/sources/citation-card";
import { SourcePreview } from "@/components/sources/source-preview";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { CopyButton } from "@/components/ui/copy-button";
import { Label } from "@/components/ui/label";
import { MetaList } from "@/components/ui/meta-list";
import { PageHeader } from "@/components/ui/page-header";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { Textarea } from "@/components/ui/textarea";
import { useConfig, useSources } from "@/hooks/use-api";
import { debugRetrieve } from "@/lib/api/endpoints";
import { formatNumber } from "@/lib/format";
import type { Citation, DebugRetrieveResponse, DomainInfo, SourceInfo } from "@/types/api";

const MAX_QUERY_LENGTH = 4000;

function sourceDescription(source: SourceInfo): string {
  return source.chunk_count != null ? `${source.key} · ${formatNumber(source.chunk_count)} chunks` : source.key;
}

/** Why a candidate was dropped while selecting the evidence (backend/retrieval/context.py). */
const REMOVED_REASONS: Record<string, string> = {
  duplicate_text: "Duplicate text",
  same_article_other_source: "Same article from another source",
  document_cap: "Per-document limit reached",
  token_budget: "Context token budget reached",
  amendment_displaced: "Displaced by the amended wording of an article",
};

/** Runs retrieval only (no LLM) for a question and shows the full trace and prompt. */
export function DebugView() {
  const config = useConfig();
  const sources = useSources();
  const queryId = useId();
  const domainId = useId();

  const [query, setQuery] = useState("");
  const [domain, setDomain] = useState("finance");
  const [selectedSources, setSelectedSources] = useState<string[]>([]);
  const [useReranker, setUseReranker] = useState(true);
  const [includePrompt, setIncludePrompt] = useState(false);
  const [preview, setPreview] = useState<Citation | null>(null);

  // Explicit submit only, never retried: every run embeds the query and spends embedding quota.
  const run = useMutation({ mutationFn: debugRetrieve, retry: false });

  const domains = config.data?.domains ?? [];
  const reranker = config.data?.reranker;
  const rerankerAvailable = reranker !== "none";
  const domainSources = (sources.data ?? []).filter((source) => source.domain === domain);
  // Choices made under another domain stay in state but are not sent.
  const chosenSources = selectedSources.filter((key) => domainSources.some((source) => source.key === key));
  const trimmed = query.trim();

  const submit = () => {
    if (!trimmed || run.isPending) return;
    run.mutate({
      query: trimmed,
      domain,
      sources: chosenSources,
      use_reranker: rerankerAvailable && useReranker,
      include_prompt: includePrompt,
    });
  };

  const toggleSource = (key: string, checked: boolean) =>
    setSelectedSources((current) => (checked ? [...current, key] : current.filter((item) => item !== key)));

  return (
    <>
      <PageHeader
        title="Retrieval debug"
        description="Run the retrieval pipeline for a question without calling the LLM, then inspect each step: query analysis, vector and keyword candidates, ranking features, the selected evidence and the prompt."
        actions={
          <Link href="/admin/logs" className={buttonVariants({ variant: "outline", size: "sm" })}>
            <Activity aria-hidden="true" />
            Retrieval logs
          </Link>
        }
      />

      <form
        aria-label="Retrieval debug query"
        className="space-y-4 rounded-lg border bg-card p-4"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          submit();
        }}
      >
        <div className="space-y-1">
          <Label htmlFor={queryId}>Question</Label>
          <Textarea
            id={queryId}
            rows={3}
            required
            maxLength={MAX_QUERY_LENGTH}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event: KeyboardEvent<HTMLTextAreaElement>) => {
              if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
                event.preventDefault();
                submit();
              }
            }}
            placeholder="e.g. Berapa tarif PPh Pasal 21 untuk karyawan tetap?"
          />
          <p className="flex justify-between gap-3 text-xs text-muted-foreground">
            <span>Ctrl+Enter (⌘Enter on Mac) to run</span>
            <span className="tabular-nums">
              {formatNumber(query.length)} / {formatNumber(MAX_QUERY_LENGTH)}
            </span>
          </p>
        </div>

        <div className="grid gap-4 md:grid-cols-[14rem_1fr]">
          <div className="min-w-0 space-y-1">
            <Label htmlFor={domainId}>Domain</Label>
            <Select id={domainId} value={domain} onChange={(event) => setDomain(event.target.value)}>
              {domains.length === 0 ? <option value={domain}>{domain}</option> : null}
              {domains.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}
                </option>
              ))}
            </Select>
          </div>
          <fieldset className="min-w-0 space-y-2">
            <legend className="text-sm font-medium">Sources</legend>
            <p className="text-xs text-muted-foreground">Leave all unchecked to search every source in the domain.</p>
            {sources.isLoading ? (
              <Skeleton className="h-10" />
            ) : sources.isError ? (
              <ErrorState error={sources.error} onRetry={() => void sources.refetch()} title="Could not load sources" compact />
            ) : domainSources.length === 0 ? (
              <p className="text-sm text-muted-foreground">No sources in this domain.</p>
            ) : (
              <div className="grid gap-2 sm:grid-cols-2">
                {domainSources.map((source) => (
                  <Checkbox
                    key={source.key}
                    label={source.name}
                    description={sourceDescription(source)}
                    checked={chosenSources.includes(source.key)}
                    onChange={(event) => toggleSource(source.key, event.target.checked)}
                  />
                ))}
              </div>
            )}
          </fieldset>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <Checkbox
            label="Use reranker"
            description={rerankerAvailable ? `Provider: ${reranker ?? "…"}` : "No reranker configured"}
            checked={rerankerAvailable && useReranker}
            disabled={!rerankerAvailable}
            onChange={(event) => setUseReranker(event.target.checked)}
          />
          <Checkbox
            label="Include prompt"
            description="Also build the prompt the chat would send to the LLM (the LLM is not called)."
            checked={includePrompt}
            onChange={(event) => setIncludePrompt(event.target.checked)}
          />
        </div>

        <div className="flex flex-col gap-3 border-t pt-4 sm:flex-row sm:items-center">
          <Button type="submit" disabled={!trimmed || run.isPending}>
            {run.isPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Play aria-hidden="true" />}
            {run.isPending ? "Running…" : "Run retrieval"}
          </Button>
          <p className="text-xs text-muted-foreground">
            Runs retrieval only (no LLM). Each run embeds the query with the embedding provider
            {config.data?.embedding_model ? ` (${config.data.embedding_model})` : ""} and uses its quota.
          </p>
        </div>
      </form>

      <div className="space-y-6">
        {run.isPending ? (
          <p role="status" className="flex items-center gap-2 rounded-lg border bg-card p-4 text-sm text-muted-foreground">
            <Loader2 className="size-4 shrink-0 animate-spin" aria-hidden="true" />
            Embedding the query and searching. This can take up to a minute when the embedding provider is rate-limited.
          </p>
        ) : run.isError ? (
          <ErrorState
            error={run.error}
            title="Retrieval failed"
            onRetry={() => {
              if (run.variables) run.mutate(run.variables);
            }}
          />
        ) : run.data ? (
          <DebugResults
            result={run.data}
            promptRequested={run.variables?.include_prompt ?? false}
            // The chat uses the fallback only with a configured LLM (else: the deterministic no-answer).
            generalFallback={Boolean(config.data?.general_knowledge_fallback && config.data.llm_configured)}
            domains={domains}
            onPreview={setPreview}
          />
        ) : (
          <EmptyState
            icon={<SearchCode />}
            title="No retrieval run yet"
            description="Enter a question and run retrieval to inspect how the evidence for it is found and ranked."
          />
        )}
      </div>

      <SourcePreview
        citation={preview}
        onOpenChange={(open) => {
          if (!open) setPreview(null);
        }}
      />
    </>
  );
}

interface DebugResultsProps {
  result: DebugRetrieveResponse;
  promptRequested: boolean;
  generalFallback: boolean;
  domains: DomainInfo[];
  onPreview: (citation: Citation) => void;
}

function DebugResults({ result, promptRequested, generalFallback, domains, onPreview }: DebugResultsProps) {
  const trace = result.trace;
  const ranked = trace.ranked ?? [];
  const selected = trace.selected ?? [];
  const removed = trace.removed ?? [];
  const evidence = result.evidence ?? [];
  const missing = trace.missing_regulations ?? [];
  const otherDomain = trace.other_domain_matches ?? [];
  const keywordQueries = trace.keyword_queries ?? [];
  const amendments = trace.amendments ?? [];
  const displaced = trace.amendments_displaced ?? [];
  const skippedAmendments = trace.amendments_skipped ?? [];
  const filters = trace.filters;
  const selectedChunkIds = new Set(selected.map((item) => item.chunk_id));
  const rankedById = new Map(ranked.map((item) => [item.chunk_id, item]));
  const domainLabel = (key: string) => domains.find((item) => item.key === key)?.label ?? key;

  return (
    <>
      {result.is_sufficient ? (
        <div role="status" className="flex gap-2 rounded-lg border border-success/30 bg-success/10 p-4 text-sm text-success">
          <CheckCircle2 className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <p>
            <span className="font-medium">Sufficient evidence.</span> {formatNumber(evidence.length)} numbered sources would
            be sent to the model.
          </p>
        </div>
      ) : (
        <div role="status" className="flex gap-2 rounded-lg border border-warning/30 bg-warning/10 p-4 text-sm text-warning">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <div className="space-y-1">
            <p>
              <span className="font-medium">Insufficient evidence.</span>{" "}
              {generalFallback
                ? "The chat would give a labelled general-knowledge answer without citations (GENERAL_KNOWLEDGE_FALLBACK is on)."
                : "The chat would answer that no sufficient legal basis was found, without calling the LLM."}
            </p>
            {missing.length > 0 ? <p>Named but not indexed in this domain: {missing.join(", ")}</p> : null}
            {otherDomain.length > 0 ? (
              <p>
                Found in another domain:{" "}
                {otherDomain.map((match) => `${match.regulation_key} (${domainLabel(match.domain)})`).join(", ")}
              </p>
            ) : null}
          </div>
        </div>
      )}

      <TraceSection title="Query analysis">
        <AnalysisPanel analysis={trace.analysis ?? {}} />
      </TraceSection>

      <TraceSection title="Filters and keyword queries">
        <MetaList
          items={[
            { label: "Domain", value: filters?.domain ? domainLabel(filters.domain) : null },
            { label: "Sources", value: filters?.sources?.length ? filters.sources.join(", ") : "All sources" },
            { label: "Document types", value: filters?.document_types?.length ? filters.document_types.join(", ") : null },
            { label: "Statuses", value: filters?.statuses?.length ? filters.statuses.join(", ") : null },
            { label: "Embedding model", value: trace.embedding_model },
          ]}
        />
        {keywordQueries.length > 0 ? (
          <ul className="space-y-2" aria-label="Keyword queries">
            {keywordQueries.map((item, index) => (
              <li key={`${index}-${item.tier}`} className="flex flex-col gap-1 sm:flex-row sm:items-start sm:gap-3">
                <Badge tone="outline" className="w-fit shrink-0">
                  {item.tier}
                </Badge>
                <code className="min-w-0 break-all rounded bg-muted/60 px-2 py-1 font-mono text-xs">{item.tsquery}</code>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No keyword queries were built.</p>
        )}
      </TraceSection>

      <TraceSection title="Timings">
        <TimingsPanel timings={trace.timings ?? {}} />
      </TraceSection>

      <TraceSection
        title="Candidates"
        description="Vector and keyword hits are fused, scored with the ranking features, optionally reranked, then selected."
      >
        <MetaList
          items={[
            { label: "Reranker", value: trace.rerank?.provider },
            { label: "Rerank applied", value: yesNo(trace.rerank?.applied) },
          ]}
        />
        <CandidatesTable variant="brief" candidates={trace.vector_candidates ?? []} caption="Vector candidates" />
        <CandidatesTable variant="brief" candidates={trace.keyword_candidates ?? []} caption="Keyword candidates" />
        <CandidatesTable
          variant="full"
          candidates={ranked}
          selectedChunkIds={selectedChunkIds}
          caption="Fused and ranked"
        />
      </TraceSection>

      <TraceSection title="Removed during selection">
        {removed.length === 0 ? (
          <p className="text-sm text-muted-foreground">No candidates were removed.</p>
        ) : (
          <ul className="space-y-1.5 text-sm">
            {removed.map((item, index) => {
              const row = rankedById.get(item.chunk_id);
              return (
                <li key={`${index}-${item.chunk_id}`} className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <Badge tone="muted">{REMOVED_REASONS[item.reason] ?? item.reason}</Badge>
                  {row ? (
                    <span>
                      {row.document}
                      {row.location ? <span className="text-muted-foreground"> · {row.location}</span> : null}
                    </span>
                  ) : (
                    <span className="font-mono text-xs text-muted-foreground">{item.chunk_id}</span>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </TraceSection>

      <TraceSection
        title="Amended articles"
        description="Later regulations that restate an article held or cited by the evidence; the latest amended wording found joins the context."
      >
        {amendments.length === 0 ? (
          <p className="text-sm text-muted-foreground">No amended article was found in the evidence.</p>
        ) : (
          <ul className="space-y-3 text-sm">
            {amendments.map((entry) => (
              <li key={`${entry.regulation_key}-${entry.article}-${entry.amending_key}`} className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone="primary">{entry.trigger === "cited" ? "Cited" : "In evidence"}</Badge>
                  <span className="font-medium">
                    {entry.article} {entry.regulation_key} → {entry.amending_key}
                  </span>
                  <span className="text-muted-foreground">
                    {entry.relation} · overlap {formatNumber(entry.overlap)}
                  </span>
                </div>
                <ul className="space-y-0.5 pl-4 text-muted-foreground">
                  {entry.chunks.map((chunk) => (
                    <li key={chunk.chunk_id}>
                      {chunk.added ? "Added" : "Already in evidence"}: {chunk.document} ({chunk.source}) · {chunk.location} ·{" "}
                      {formatNumber(chunk.tokens)} tokens
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        )}
        {skippedAmendments.length > 0 ? (
          <p className="text-sm text-muted-foreground">
            Not linked, a later regulation may have rewritten the article:{" "}
            {skippedAmendments
              .map(
                (entry) =>
                  `${entry.article} ${entry.regulation_key} → ${entry.accepted_key}, later ${entry.later_key} (overlap ${formatNumber(entry.later_overlap)})`,
              )
              .join("; ")}
          </p>
        ) : null}
        {displaced.length > 0 ? (
          <p className="text-sm text-muted-foreground">
            Displaced to stay within the context limits:{" "}
            {displaced.map((item) => [item.document, item.location].filter(Boolean).join(" · ")).join("; ")}
          </p>
        ) : null}
      </TraceSection>

      <TraceSection title="Evidence" description="The numbered sources the chat would give the model.">
        {evidence.length === 0 ? (
          <p className="text-sm text-muted-foreground">No evidence passed the sufficiency gate.</p>
        ) : (
          <ul className="grid gap-3 md:grid-cols-2">
            {evidence.map((citation) => (
              <li key={citation.chunk_id}>
                <CitationCard citation={citation} onPreview={onPreview} />
              </li>
            ))}
          </ul>
        )}
      </TraceSection>

      {promptRequested ? (
        <TraceSection
          title="Prompt"
          actions={
            result.prompt ? (
              <CopyButton getText={() => result.prompt ?? ""} label="Copy prompt" successMessage="Prompt copied" />
            ) : null
          }
        >
          {result.prompt ? (
            <pre className="max-h-[32rem] overflow-auto whitespace-pre-wrap break-words rounded-md border bg-muted/40 p-3 text-xs leading-5">
              {result.prompt}
            </pre>
          ) : (
            <p className="text-sm text-muted-foreground">
              No prompt: without sufficient evidence the chat calls the LLM only for a general-knowledge answer, which is off
              or has no LLM configured.
            </p>
          )}
        </TraceSection>
      ) : null}

      <JsonBlock label="Raw trace" value={trace} />
    </>
  );
}
