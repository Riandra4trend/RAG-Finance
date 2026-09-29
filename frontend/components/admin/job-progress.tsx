"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Ban, Check, Circle, Loader2, Minus, X, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/admin/confirm-dialog";
import { ErrorsTable } from "@/components/admin/errors-table";
import { Notice } from "@/components/admin/notice";
import { useCancelJob } from "@/components/admin/use-ingestion-actions";
import { Badge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { MetaList } from "@/components/ui/meta-list";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { ProcessingBadge } from "@/components/ui/status-badge";
import { ErrorState } from "@/components/ui/states";
import { invalidateCorpusQueries, useJob } from "@/hooks/use-api";
import { elapsedMs, formatDateTime, formatDuration, formatNumber } from "@/lib/format";
import {
  isJobActive,
  JOB_STALE_AFTER_MS,
  JOB_STEPS,
  jobStageLabel,
  jobStepStates,
  jobTypeLabel,
  sourceStageLabel,
  type JobStepState,
} from "@/lib/jobs";
import { cn } from "@/lib/utils";
import type { JobDetail, JobProgress as JobProgressCounters } from "@/types/api";

/** Errors rendered before "Show all" (the status endpoint returns up to 200). */
const ERROR_PREVIEW = 50;

const STEP_STYLES: Record<JobStepState, { icon: LucideIcon; className: string; label: string }> = {
  done: { icon: Check, className: "border-success/40 bg-success/10 text-success", label: "done" },
  current: { icon: Loader2, className: "border-primary/40 bg-primary/10 text-primary", label: "in progress" },
  pending: { icon: Circle, className: "border-border text-muted-foreground", label: "pending" },
  skipped: { icon: Minus, className: "border-border text-muted-foreground", label: "skipped" },
  failed: { icon: X, className: "border-destructive/40 bg-destructive/10 text-destructive", label: "failed" },
};

/** Current time, ticking while `enabled`. State is set in the interval callback, never in the effect body. */
function useNow(intervalMs: number, enabled: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!enabled) return;
    const timer = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs, enabled]);
  return now;
}

function count(progress: JobProgressCounters, key: string): number {
  const value = progress[key];
  return typeof value === "number" ? value : 0;
}

function sourceStageTone(stage: string): BadgeTone {
  if (stage === "done") return "success";
  if (stage === "failed") return "danger";
  return "warning";
}

function announceEnd(job: JobDetail) {
  const label = `${jobTypeLabel(job.job_type)} job`;
  const description = job.error_message ?? undefined;
  if (job.status === "completed") toast.success(`${label} completed`);
  else if (job.status === "completed_with_errors") toast.warning(`${label} completed with errors`, { description });
  else if (job.status === "cancelled") toast.info(`${label} cancelled`);
  else toast.error(`${label} ${job.status === "interrupted" ? "was interrupted" : "failed"}`, { description });
}

function describeParams(job: JobDetail, sourceNames: Record<string, string>): string | null {
  const parts: string[] = [];
  if (job.params.sources?.length) parts.push(job.params.sources.map((key) => sourceNames[key] ?? key).join(", "));
  if (job.params.max_documents_per_source) {
    parts.push(`at most ${formatNumber(job.params.max_documents_per_source)} documents per source`);
  }
  if (job.params.full_scan) parts.push("full scan");
  if (job.params.reprocess) parts.push("rebuild completed documents");
  return parts.length ? parts.join(" · ") : null;
}

function JobStepper({ job }: { job: JobDetail }) {
  const states = jobStepStates(job);
  return (
    <ol aria-label="Job steps" className="grid gap-2 sm:grid-cols-3 xl:grid-cols-6">
      {JOB_STEPS.map((step) => {
        const state = states[step.key];
        const style = STEP_STYLES[state];
        const Icon = style.icon;
        return (
          <li
            key={step.key}
            data-state={state}
            aria-current={state === "current" ? "step" : undefined}
            className={cn(
              "flex items-start gap-2 rounded-md border px-2.5 py-2",
              state === "current" && "border-primary/40 bg-primary/5",
            )}
          >
            <span
              className={cn(
                "mt-0.5 inline-flex size-5 shrink-0 items-center justify-center rounded-full border",
                style.className,
              )}
            >
              <Icon className={cn("size-3", state === "current" && "animate-spin")} aria-hidden="true" />
            </span>
            <span className="min-w-0">
              <span className={cn("block text-xs font-medium", state === "skipped" && "text-muted-foreground line-through")}>
                {step.label}
              </span>
              <span className="block text-[11px] leading-snug text-muted-foreground">{step.description}</span>
              <span className="sr-only"> ({style.label})</span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function Counter({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: string; tone?: "danger" | "warning" }) {
  return (
    <div className="rounded-md border bg-background/60 px-3 py-2">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd
        className={cn(
          "text-base font-semibold tabular-nums",
          tone === "danger" && "text-destructive",
          tone === "warning" && "text-warning",
        )}
      >
        {value}
      </dd>
      {hint ? <dd className="text-[11px] text-muted-foreground">{hint}</dd> : null}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{title}</h3>
      {children}
    </section>
  );
}

interface JobProgressProps {
  jobId: string;
  /** Source key → display name. */
  sourceNames: Record<string, string>;
}

/** Live view of one ingestion job; `useJob` polls every 2 s while the job is pending or running. */
export function JobProgress({ jobId, sourceNames }: JobProgressProps) {
  const queryClient = useQueryClient();
  const titleId = useId();
  const query = useJob(jobId);
  const job = query.data;
  const active = isJobActive(job);
  const now = useNow(1_000, active);
  const wasActive = useRef(active);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [showAllErrors, setShowAllErrors] = useState(false);
  const cancel = useCancelJob();

  // When the job ends, everything derived from the corpus (stats, resources, facets) is stale.
  useEffect(() => {
    if (!job) return;
    if (wasActive.current && !active) {
      void invalidateCorpusQueries(queryClient);
      announceEnd(job);
    }
    wasActive.current = active;
  }, [active, job, queryClient]);

  // A failed poll keeps the last data (TanStack Query): keep the card and its Cancel button.
  if (query.isError && !job) {
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} title="Could not load the ingestion job" />;
  }
  if (!job) {
    return (
      <div aria-label="Loading job progress">
        <Skeleton className="h-72" />
      </div>
    );
  }

  const progress: JobProgressCounters = job.progress ?? {};
  const toProcess = count(progress, "to_process");
  const processed = count(progress, "processed");
  const deferred = count(progress, "deferred");
  const sourcesTotal = count(progress, "sources_total");
  const failed = count(progress, "failed");
  const sourceStages = Object.entries(progress.source_stages ?? {});
  const warnings = Array.isArray(progress.warnings) ? progress.warnings : [];
  const quotaStopped = "quota_exhausted_until" in progress;
  const quotaUntil = typeof progress.quota_exhausted_until === "string" ? progress.quota_exhausted_until : null;
  const heartbeatAge = active && job.heartbeat_at ? now - Date.parse(job.heartbeat_at) : null;
  const errors = job.errors ?? [];
  const visibleErrors = showAllErrors ? errors : errors.slice(0, ERROR_PREVIEW);
  const elapsed = elapsedMs(job.started_at, job.finished_at ?? (active ? null : job.heartbeat_at), now);
  const options = describeParams(job, sourceNames);
  const uploadedDocument = job.params.document_id;

  return (
    <Card role="region" aria-labelledby={titleId}>
      <CardHeader className="gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1.5">
          <CardTitle id={titleId}>{jobTypeLabel(job.job_type)} job</CardTitle>
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <ProcessingBadge status={job.status} />
            <span role="status">Stage: {jobStageLabel(job.stage)}</span>
            {elapsed !== null ? <span>· {active ? "Elapsed" : "Duration"} {formatDuration(elapsed)}</span> : null}
          </div>
        </div>
        {active ? (
          <>
            <Button
              variant="outline"
              size="sm"
              className="text-destructive"
              disabled={job.cancel_requested || cancel.isPending}
              onClick={() => setConfirmCancel(true)}
            >
              <Ban aria-hidden="true" />
              {job.cancel_requested ? "Cancelling…" : "Cancel job"}
            </Button>
            <ConfirmDialog
              open={confirmCancel}
              onOpenChange={setConfirmCancel}
              title="Cancel this ingestion job?"
              description="The worker stops after the document it is processing. Documents already processed stay indexed."
              confirmLabel={cancel.isPending ? "Cancelling…" : "Cancel job"}
              cancelLabel="Keep running"
              destructive
              pending={cancel.isPending}
              onConfirm={() => cancel.mutate(job.id, { onSettled: () => setConfirmCancel(false) })}
            />
          </>
        ) : null}
      </CardHeader>

      <CardContent className="space-y-5">
        <MetaList
          items={[
            { label: "Created", value: formatDateTime(job.created_at) },
            { label: "Started", value: job.started_at ? formatDateTime(job.started_at) : null },
            { label: "Finished", value: job.finished_at ? formatDateTime(job.finished_at) : null },
            { label: "Options", value: options },
            {
              label: "Document",
              value: uploadedDocument ? (
                <Link href={`/resources/${uploadedDocument}`} className="focus-ring rounded-sm text-primary hover:underline">
                  Uploaded document
                </Link>
              ) : null,
            },
          ]}
        />

        {query.isError ? (
          <Notice tone="warning" title="Last update failed">
            The job status could not be refreshed; {active ? "retrying" : "showing the last known state"}.
          </Notice>
        ) : null}
        {heartbeatAge !== null && heartbeatAge > JOB_STALE_AFTER_MS ? (
          <Notice tone="warning" title="No heartbeat from the worker">
            The last progress update was {formatDuration(heartbeatAge)} ago. The worker may have stopped; the backend marks the
            job interrupted when it restarts.
          </Notice>
        ) : null}
        {job.error_message ? (
          <Notice tone={job.status === "completed_with_errors" ? "warning" : "danger"}>{job.error_message}</Notice>
        ) : quotaStopped ? (
          <Notice tone="warning" title="Embedding quota exhausted">
            Documents that could not be embedded stay pending. Run Update Vector DB{" "}
            {quotaUntil ? `after ${formatDateTime(quotaUntil)}` : "later"} to continue.
          </Notice>
        ) : null}
        {progress.low_disk ? (
          <Notice tone="warning" title="Low disk space">
            Free space on the storage volume is low, so downloads may fail. Free up space before the next run.
          </Notice>
        ) : null}

        <JobStepper job={job} />

        {toProcess > 0 || active ? (
          <div className="space-y-1.5">
            <div className="flex items-baseline justify-between gap-2 text-xs text-muted-foreground">
              <span>Documents processed</span>
              <span className="tabular-nums">
                {formatNumber(processed)} / {formatNumber(toProcess)}
              </span>
            </div>
            <Progress
              value={toProcess > 0 ? processed : null}
              max={toProcess || 1}
              label="Documents processed"
            />
          </div>
        ) : null}

        <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-6">
          <Counter label="Discovered" value={formatNumber(count(progress, "discovered"))} />
          <Counter label="New" value={formatNumber(count(progress, "new"))} />
          <Counter label="Changed" value={formatNumber(count(progress, "changed"))} />
          <Counter
            label="Unchanged"
            value={formatNumber(count(progress, "unchanged_listing") + count(progress, "unchanged"))}
            hint={`listing ${formatNumber(count(progress, "unchanged_listing"))} · content ${formatNumber(count(progress, "unchanged"))}`}
          />
          <Counter label="Processed" value={`${formatNumber(processed)} / ${formatNumber(toProcess)}`} />
          <Counter label="New versions" value={formatNumber(count(progress, "new_versions"))} />
          <Counter label="Skipped" value={formatNumber(count(progress, "skipped"))} />
          <Counter label="Failed" value={formatNumber(failed)} tone={failed > 0 ? "danger" : undefined} />
          {deferred > 0 ? (
            <Counter label="Deferred (quota)" value={formatNumber(deferred)} tone="warning" hint="left pending" />
          ) : null}
          <Counter label="Chunks created" value={formatNumber(count(progress, "chunks_created"))} />
          <Counter label="Embeddings generated" value={formatNumber(count(progress, "embeddings_generated"))} />
          <Counter label="Embeddings reused" value={formatNumber(count(progress, "embeddings_reused"))} />
          {sourcesTotal > 0 ? (
            <Counter
              label="Sources done"
              value={`${formatNumber(count(progress, "sources_done"))} / ${formatNumber(sourcesTotal)}`}
            />
          ) : null}
        </dl>

        <dl aria-label="Processing sub-stages" className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
          {(["downloaded", "parsed", "chunked", "embedded", "indexed"] as const).map((key) => (
            <div key={key} className="flex gap-1">
              <dt className="capitalize">{key}</dt>
              <dd className="font-medium tabular-nums text-foreground">{formatNumber(count(progress, key))}</dd>
            </div>
          ))}
        </dl>

        {sourceStages.length > 0 ? (
          <Section title="Sources">
            <ul className="flex flex-wrap gap-2">
              {sourceStages.map(([key, stage]) => (
                <li key={key} className="flex items-center gap-2 rounded-md border px-2.5 py-1.5 text-sm">
                  <span className="font-medium">{sourceNames[key] ?? key}</span>
                  <Badge tone={sourceStageTone(stage)}>{sourceStageLabel(stage)}</Badge>
                </li>
              ))}
            </ul>
          </Section>
        ) : null}

        {progress.reconcile ? (
          <p className="text-xs text-muted-foreground">
            Reconciled: {formatNumber(progress.reconcile.relations_linked)} relations linked,{" "}
            {formatNumber(progress.reconcile.status_propagated)} statuses propagated,{" "}
            {formatNumber(progress.reconcile.status_revoked)} documents marked revoked.
          </p>
        ) : null}

        {warnings.length > 0 ? (
          <Section title={`Warnings (${warnings.length})`}>
            <ul className="list-disc space-y-1 pl-5 text-sm text-warning">
              {warnings.map((warning, index) => (
                <li key={`${index}-${warning}`} className="break-words">
                  {warning}
                </li>
              ))}
            </ul>
          </Section>
        ) : null}

        {errors.length > 0 ? (
          <Section title={`Errors (${formatNumber(errors.length)})`}>
            <ErrorsTable errors={visibleErrors} sourceNames={sourceNames} caption="Errors of this job" />
            {errors.length > ERROR_PREVIEW ? (
              <Button variant="link" size="sm" onClick={() => setShowAllErrors((value) => !value)}>
                {showAllErrors ? `Show the first ${ERROR_PREVIEW}` : `Show all ${formatNumber(errors.length)} errors`}
              </Button>
            ) : null}
          </Section>
        ) : null}
      </CardContent>
    </Card>
  );
}
