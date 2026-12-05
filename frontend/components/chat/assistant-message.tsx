"use client";

import { AlertTriangle, BookOpen, Info, RefreshCw, RotateCcw, SearchX, ShieldAlert } from "lucide-react";

import { AnswerMarkdown } from "@/components/chat/answer-markdown";
import { Feedback } from "@/components/chat/feedback";
import { PipelineSteps } from "@/components/chat/pipeline-steps";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorDetails } from "@/components/ui/states";
import { formatAnswerForCopy } from "@/lib/chat-export";
import { resolveAnswerMode, type AssistantItem } from "@/lib/chat-thread";
import { cn } from "@/lib/utils";

/** Badge of a hybrid answer: part cited from the official sources, part general knowledge. */
export const HYBRID_LABEL = "Sebagian dari sumber resmi, sebagian pengetahuan umum";

interface AssistantMessageProps {
  item: AssistantItem;
  domainLabel: string | null;
  selected: boolean;
  canRegenerate: boolean;
  onSelectCitation: (itemKey: string, number: number) => void;
  onShowSources: (itemKey: string) => void;
  onRegenerate: () => void;
  onRetry: () => void;
}

export function AssistantMessage({
  item,
  domainLabel,
  selected,
  canRegenerate,
  onSelectCitation,
  onShowSources,
  onRegenerate,
  onRetry,
}: AssistantMessageProps) {
  const streaming = item.status === "streaming";
  const insufficient = item.isSufficient === false;
  const mode = resolveAnswerMode(item);
  const general = mode === "general";
  const hybrid = mode === "hybrid";
  const noAnswer = mode === "no_answer";
  const sourceCount = item.citations.length + (general || noAnswer ? item.nearMisses.length : 0);
  const historicalMode = item.live?.analysis?.temporal_mode === "historical";

  return (
    <article
      aria-label="Answer"
      aria-busy={streaming}
      className={cn("rounded-xl border bg-card p-4 shadow-soft sm:p-5", selected && "border-accent/40")}
    >
      {/* Labels, not answer text: kept out of manual copies. */}
      <header className="mb-3 flex select-none flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {domainLabel ? <Badge tone="primary">Searched {domainLabel}</Badge> : null}
        {historicalMode ? <Badge tone="warning">Historical question</Badge> : null}
        {general ? <Badge tone="warning">General answer · unverified</Badge> : null}
        {hybrid ? <Badge tone="warning">{HYBRID_LABEL}</Badge> : null}
        {item.model && item.status === "complete" ? <span className="truncate">Model: {item.model}</span> : null}
      </header>

      {item.live && (streaming || item.status === "error" || item.status === "stopped") ? (
        <div className="mb-3">
          <PipelineSteps
            stage={item.live.stage}
            stageMessage={item.live.stageMessage}
            outcome={streaming ? "streaming" : item.status === "error" ? "error" : "stopped"}
            skippedGeneration={insufficient && !general}
          />
        </div>
      ) : null}

      {general ? (
        <div
          role="note"
          className="mb-3 flex gap-2 rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm text-warning"
        >
          <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <div className="space-y-1">
            <p className="font-medium">General answer, not verified against the indexed official documents</p>
            <p className="text-xs leading-5">
              No indexed provision answered this question, so this answer comes from the model&apos;s general
              knowledge of Indonesian regulation. It has no citations and may be incomplete or out of date: check
              the regulations it names before relying on it.
            </p>
            {item.unverifiedReferences.length > 0 ? (
              <p className="text-xs leading-5">
                <span className="font-medium">Regulations to check:</span> {item.unverifiedReferences.join(", ")}
              </p>
            ) : null}
          </div>
        </div>
      ) : hybrid && !streaming ? (
        <div
          role="note"
          className="mb-3 flex gap-2 rounded-lg border border-warning/30 bg-warning/5 p-3 text-xs leading-5 text-muted-foreground"
        >
          <Info className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
          <div className="space-y-1">
            <p>
              Cited statements come from the indexed official sources. The section &ldquo;Pengetahuan umum (belum
              diverifikasi)&rdquo; answers the rest from general knowledge: check it before relying on it.
            </p>
            {item.unverifiedReferences.length > 0 ? (
              <p>
                <span className="font-medium">Regulations to check:</span> {item.unverifiedReferences.join(", ")}
              </p>
            ) : null}
          </div>
        </div>
      ) : noAnswer && item.content ? (
        <div className="mb-3 flex gap-2 rounded-lg border border-warning/30 bg-warning/10 p-3 text-sm text-warning">
          <SearchX className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <p>No sufficient legal basis was found in the indexed official sources for this question.</p>
        </div>
      ) : null}

      {item.content ? (
        <AnswerMarkdown
          content={item.content}
          citations={item.citations}
          itemKey={item.key}
          onSelectCitation={onSelectCitation}
        />
      ) : streaming ? (
        <div className="space-y-2" aria-hidden="true">
          <Skeleton className="h-4 w-11/12" />
          <Skeleton className="h-4 w-9/12" />
          <Skeleton className="h-4 w-10/12" />
        </div>
      ) : null}

      {item.status === "stopped" ? (
        <p className="mt-3 text-sm text-muted-foreground">Generation stopped. The partial answer above was kept.</p>
      ) : null}

      {item.status === "error" && item.error ? (
        <div role="alert" className="mt-3 rounded-lg border border-destructive/30 bg-destructive/10 p-3 text-destructive">
          <ErrorDetails
            message={item.error.message}
            stage={item.error.stage}
            suggestedAction={item.error.suggestedAction}
            requestId={item.error.requestId}
          />
        </div>
      ) : null}

      {item.warnings.length > 0 ? (
        <ul className="mt-3 space-y-1 rounded-md bg-muted/60 p-2.5 text-xs text-muted-foreground" aria-label="Answer warnings">
          {item.warnings.map((warning) => (
            <li key={warning} className="flex gap-1.5">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-warning" aria-hidden="true" />
              <span>{warning}</span>
            </li>
          ))}
        </ul>
      ) : null}

      {!streaming ? (
        <footer className="mt-4 flex flex-wrap items-center gap-2 border-t pt-3">
          {sourceCount > 0 ? (
            <Button variant="outline" size="sm" onClick={() => onShowSources(item.key)} aria-pressed={selected}>
              <BookOpen aria-hidden="true" />
              {sourceCount} {sourceCount === 1 ? "source" : "sources"}
            </Button>
          ) : null}
          {(item.status === "error" || item.status === "stopped") && item.isLast ? (
            <Button variant="outline" size="sm" onClick={onRetry}>
              <RotateCcw aria-hidden="true" />
              Retry
            </Button>
          ) : null}
          {/* The footer is hidden while streaming, so this also copies stopped or failed partial answers. */}
          {item.content ? (
            <CopyButton label="Copy" successMessage="Answer copied" getText={() => formatAnswerForCopy(item)} />
          ) : null}
          {item.status === "complete" && item.isLast && canRegenerate ? (
            <Button variant="ghost" size="sm" onClick={onRegenerate}>
              <RefreshCw aria-hidden="true" />
              Regenerate
            </Button>
          ) : null}
          {item.status === "complete" && item.messageId ? (
            <div className="ml-auto">
              <Feedback
                key={item.messageId}
                messageId={item.messageId}
                initialRating={item.feedbackRating}
                initialComment={item.feedbackComment}
              />
            </div>
          ) : null}
        </footer>
      ) : null}
    </article>
  );
}
