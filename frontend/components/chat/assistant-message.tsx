"use client";

import { AlertTriangle, BookOpen, Copy, RefreshCw, RotateCcw, SearchX } from "lucide-react";
import { toast } from "sonner";

import { AnswerMarkdown } from "@/components/chat/answer-markdown";
import { Feedback } from "@/components/chat/feedback";
import { PipelineSteps } from "@/components/chat/pipeline-steps";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorDetails } from "@/components/ui/states";
import type { AssistantItem } from "@/lib/chat-thread";
import { cn } from "@/lib/utils";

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
  const sourceCount = item.citations.length + (insufficient ? item.nearMisses.length : 0);
  const historicalMode = item.live?.analysis?.temporal_mode === "historical";

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(item.content);
      toast.success("Answer copied");
    } catch {
      toast.error("Copy failed. Your browser blocked clipboard access.");
    }
  };

  return (
    <article
      aria-label="Answer"
      aria-busy={streaming}
      className={cn("rounded-xl border bg-card p-4 shadow-soft sm:p-5", selected && "border-accent/40")}
    >
      <header className="mb-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {domainLabel ? <Badge tone="primary">Searched {domainLabel}</Badge> : null}
        {historicalMode ? <Badge tone="warning">Historical question</Badge> : null}
        {item.model && item.status === "complete" ? <span className="truncate">Model: {item.model}</span> : null}
      </header>

      {item.live && (streaming || item.status === "error" || item.status === "stopped") ? (
        <div className="mb-3">
          <PipelineSteps
            stage={item.live.stage}
            stageMessage={item.live.stageMessage}
            outcome={streaming ? "streaming" : item.status === "error" ? "error" : "stopped"}
            skippedGeneration={insufficient}
          />
        </div>
      ) : null}

      {insufficient && item.content ? (
        <div className="mb-3 flex gap-2 rounded-lg border border-warning/30 bg-warning/10 p-3 text-sm text-warning">
          <SearchX className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <p>No sufficient legal basis was found in the indexed official sources for this question.</p>
        </div>
      ) : null}

      {item.content ? (
        <AnswerMarkdown
          content={item.content}
          citations={item.citations}
          onSelectCitation={(number) => onSelectCitation(item.key, number)}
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
          <ErrorDetails message={item.error.message} stage={item.error.stage} suggestedAction={item.error.suggestedAction} />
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
          {item.status === "complete" && item.content ? (
            <Button variant="ghost" size="sm" onClick={copy}>
              <Copy aria-hidden="true" />
              Copy
            </Button>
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
