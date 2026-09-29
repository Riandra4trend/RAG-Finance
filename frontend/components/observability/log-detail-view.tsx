"use client";

import { ArrowLeft, MessagesSquare, SearchX } from "lucide-react";
import Link from "next/link";

import { AnswerMarkdown } from "@/components/chat/answer-markdown";
import { AnalysisPanel } from "@/components/observability/analysis-panel";
import { CandidatesTable } from "@/components/observability/candidates-table";
import { ContextList } from "@/components/observability/context-list";
import { JsonBlock } from "@/components/observability/json-block";
import { TimingsPanel } from "@/components/observability/timings-panel";
import { yesNo } from "@/components/observability/trace-format";
import { TraceSection } from "@/components/observability/trace-section";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { MetaList } from "@/components/ui/meta-list";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { ProcessingBadge } from "@/components/ui/status-badge";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { useConfig, useLog, useMe } from "@/hooks/use-api";
import { toApiError } from "@/lib/api/client";
import { formatCost, formatDateTime, formatMs, formatNumber } from "@/lib/format";
import type { LogDetail } from "@/types/api";

// AnswerMarkdown needs a stable handler; logged answers render without citation chips.
const ignoreCitation = () => {};

function BackToLogs() {
  return (
    <Link href="/admin/logs" className={buttonVariants({ variant: "outline", size: "sm" })}>
      <ArrowLeft aria-hidden="true" />
      All logs
    </Link>
  );
}

/** Why a turn was not answered from cited evidence (see "Answer modes" in FRONTEND_SPEC.md). */
function outcomeNote(log: LogDetail): string | null {
  if (log.status === "general") {
    return log.is_sufficient
      ? "The model judged the retrieved evidence not relevant, so the answer is a labelled general-knowledge answer without citations."
      : "No evidence passed the sufficiency gate, so the answer is a labelled general-knowledge answer without citations.";
  }
  if (log.status === "no_evidence") {
    return log.is_sufficient
      ? "Evidence passed the sufficiency gate, but the model judged it did not answer the question."
      : "No evidence passed the sufficiency gate: the answer says that no sufficient legal basis was found.";
  }
  return null;
}

/** Retrieval trace of one chat answer: query → analysis → candidates → context → answer → citations. */
export function LogDetailView({ id }: { id: string }) {
  const log = useLog(id);
  const me = useMe();
  const config = useConfig();

  if (log.isLoading) {
    return (
      <div className="space-y-4" aria-label="Loading retrieval trace">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-40" />
        <Skeleton className="h-64" />
      </div>
    );
  }
  if (log.isError) {
    const status = toApiError(log.error).status;
    if (status === 404 || status === 422) {
      return (
        <EmptyState
          icon={<SearchX />}
          title="Log entry not found"
          description="The link may be incomplete, or the entry no longer exists."
          action={<BackToLogs />}
        />
      );
    }
    return <ErrorState error={log.error} onRetry={() => void log.refetch()} title="Could not load the retrieval trace" />;
  }
  if (!log.data) return null;

  const entry = log.data;
  const domainLabel = config.data?.domains.find((domain) => domain.key === entry.domain)?.label ?? entry.domain;
  // Conversations are private to their owner: the link would 404 for anyone else.
  const ownConversation = Boolean(entry.conversation_id) && entry.user_id === (me.data?.id ?? null);
  return <LogTrace log={entry} domainLabel={domainLabel} ownConversation={ownConversation} />;
}

interface LogTraceProps {
  log: LogDetail;
  domainLabel: string;
  ownConversation: boolean;
}

function LogTrace({ log, domainLabel, ownConversation }: LogTraceProps) {
  const finalContext = log.final_context ?? [];
  const citedIds = log.cited_chunk_ids ?? [];
  const warnings = log.warnings ?? [];
  const selectedChunkIds = new Set(finalContext.map((item) => item.chunk_id));
  const citedChunkIds = new Set(citedIds);
  const contextByChunk = new Map(finalContext.map((item) => [item.chunk_id, item]));
  const rewritten = Boolean(log.retrieval_query && log.retrieval_query.trim() !== log.query.trim());
  const note = outcomeNote(log);

  return (
    <>
      <PageHeader
        title="Retrieval trace"
        description={`${formatDateTime(log.created_at)} · ${domainLabel}`}
        actions={
          <>
            <BackToLogs />
            {ownConversation && log.conversation_id ? (
              <Link
                href={`/c/${encodeURIComponent(log.conversation_id)}`}
                className={buttonVariants({ variant: "outline", size: "sm" })}
              >
                <MessagesSquare aria-hidden="true" />
                Open conversation
              </Link>
            ) : null}
          </>
        }
      />

      <TraceSection title="Query">
        <p className="whitespace-pre-wrap break-words font-serif text-base leading-7">{log.query}</p>
        {rewritten ? (
          <div className="space-y-1">
            <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              Retrieval query
              <Badge tone="primary">Rewritten</Badge>
            </p>
            <p className="whitespace-pre-wrap break-words text-sm">{log.retrieval_query}</p>
          </div>
        ) : null}
        <MetaList
          items={[
            { label: "Status", value: <ProcessingBadge status={log.status} /> },
            { label: "Sufficient evidence", value: yesNo(log.is_sufficient) },
            { label: "Domain", value: domainLabel },
            { label: "Time", value: formatDateTime(log.created_at) },
            { label: "Model", value: log.model },
            { label: "Embedding model", value: log.embedding_model },
            { label: "Reranker", value: log.reranker },
          ]}
        />
        {note ? (
          <p role="note" className="rounded-md border border-warning/30 bg-warning/10 p-3 text-sm text-warning">
            {note}
          </p>
        ) : null}
        {log.error ? (
          <div role="alert" className="rounded-md border border-destructive/30 bg-destructive/10 p-3 text-sm text-destructive">
            <p className="font-medium">Error</p>
            <p className="whitespace-pre-wrap break-words">{log.error}</p>
          </div>
        ) : null}
      </TraceSection>

      <TraceSection title="Query analysis">
        <AnalysisPanel analysis={log.query_analysis} />
      </TraceSection>

      <TraceSection title="Timings" description="Pipeline stages and retrieval steps.">
        <TimingsPanel timings={log.stage_latency} />
      </TraceSection>

      <TraceSection
        title="Candidates"
        description="Logs keep the fused ranking; its vector and keyword columns show each candidate's rank and score in both searches."
      >
        <CandidatesTable
          variant="full"
          candidates={log.candidates ?? []}
          selectedChunkIds={selectedChunkIds}
          citedChunkIds={citedChunkIds}
          caption="Fused and ranked candidates (top 30)"
        />
      </TraceSection>

      <TraceSection
        title="Selected context"
        description={`${formatNumber(log.context_tokens)} tokens of evidence sent to the model.`}
      >
        <ContextList items={finalContext} citedChunkIds={citedChunkIds} />
      </TraceSection>

      <TraceSection
        title="Answer"
        actions={
          log.answer ? (
            <CopyButton getText={() => log.answer ?? ""} label="Copy answer" successMessage="Answer copied" />
          ) : null
        }
      >
        {log.answer ? (
          <AnswerMarkdown content={log.answer} citations={[]} itemKey={`log-${log.id}`} onSelectCitation={ignoreCitation} />
        ) : (
          <p className="text-sm text-muted-foreground">No answer was saved.</p>
        )}
      </TraceSection>

      <TraceSection title="Citations">
        {citedIds.length === 0 ? (
          <p className="text-sm text-muted-foreground">The answer cites no sources.</p>
        ) : (
          <ol className="space-y-1 text-sm">
            {citedIds.map((chunkId) => {
              const item = contextByChunk.get(chunkId);
              return (
                <li key={chunkId}>
                  {item ? (
                    <>
                      <span className="font-semibold tabular-nums text-accent">[{item.number}]</span> {item.document}
                      {item.location ? <span className="text-muted-foreground"> · {item.location}</span> : null}
                    </>
                  ) : (
                    <span className="font-mono text-xs text-muted-foreground">{chunkId}</span>
                  )}
                </li>
              );
            })}
          </ol>
        )}
      </TraceSection>

      <TraceSection title="Usage">
        <MetaList
          items={[
            { label: "Input tokens", value: formatNumber(log.input_tokens) },
            { label: "Output tokens", value: formatNumber(log.output_tokens) },
            { label: "Estimated cost", value: formatCost(log.estimated_cost) },
            { label: "Total latency", value: formatMs(log.latency_ms) },
            { label: "Citations", value: formatNumber(log.citation_count) },
          ]}
        />
        {warnings.length > 0 ? (
          <div className="space-y-1">
            <p className="text-sm text-muted-foreground">Warnings</p>
            <ul className="list-disc space-y-1 pl-5 text-sm">
              {warnings.map((warning, index) => (
                <li key={`${index}-${warning}`}>{warning}</li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">No warnings.</p>
        )}
      </TraceSection>

      <JsonBlock label="Raw log entry" value={log} />
    </>
  );
}
