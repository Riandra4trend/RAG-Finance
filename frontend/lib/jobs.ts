import { ApiError } from "@/lib/api/client";
import { humanize } from "@/lib/status";
import type { Job } from "@/types/api";

/** Polling interval for an active job (FRONTEND_SPEC.md: GET /api/ingestion/status/{id} every 2 s). */
export const JOB_POLL_MS = 2_000;
/** backend/ingestion/service.py ACTIVE_STATUSES. */
export const ACTIVE_JOB_STATUSES: ReadonlySet<string> = new Set(["pending", "running"]);
/** backend/ingestion/service.py STALE_AFTER: an active job without a heartbeat for this long is dead. */
export const JOB_STALE_AFTER_MS = 3 * 60_000;

export function isJobActive(job: Pick<Job, "status"> | null | undefined): boolean {
  return job != null && ACTIVE_JOB_STATUSES.has(job.status);
}

export type JobStepKey = "discovering" | "checking_changes" | "processing" | "embedding" | "reconciling" | "completed";
export type JobStepState = "done" | "current" | "pending" | "skipped" | "failed";

export const JOB_STEPS: ReadonlyArray<{ key: JobStepKey; label: string; description: string }> = [
  { key: "discovering", label: "Discovering resources", description: "Crawl each source's listing" },
  { key: "checking_changes", label: "Checking changes", description: "Compare the listing with the index" },
  { key: "processing", label: "Processing", description: "Download, parse, chunk, embed and index" },
  { key: "embedding", label: "Embedding", description: "Embed chunks that still lack a vector" },
  { key: "reconciling", label: "Reconciling", description: "Link relations and propagate statuses" },
  { key: "completed", label: "Completed", description: "Job finished" },
];

const STEP_INDEX = new Map<string, number>(JOB_STEPS.map((step, index) => [step.key, index]));

/** Steps a job type never runs (backend/ingestion/service.py run_job). */
const SKIPPED_STEPS: Record<string, readonly JobStepKey[]> = {
  retry_failed: ["discovering", "checking_changes"],
  upload: ["discovering", "checking_changes"],
  reindex: ["discovering", "checking_changes", "processing"],
};

/**
 * Stepper state for a job. The backend overwrites `stage` with "failed"/"cancelled" when a job
 * ends that way, so the failing step is unknown and only "Completed" is marked failed; interrupted
 * jobs keep their last stage, which is marked failed.
 */
export function jobStepStates(job: Pick<Job, "job_type" | "status" | "stage">): Record<JobStepKey, JobStepState> {
  const skipped = new Set<JobStepKey>(SKIPPED_STEPS[job.job_type] ?? []);
  const finished = job.status === "completed" || job.status === "completed_with_errors";
  const ended = job.status === "failed" || job.status === "cancelled" || job.status === "interrupted";
  const current = STEP_INDEX.get(job.stage);

  const states = {} as Record<JobStepKey, JobStepState>;
  JOB_STEPS.forEach((step, index) => {
    let state: JobStepState;
    if (skipped.has(step.key)) state = "skipped";
    else if (finished) state = "done";
    else if (current === undefined) state = ended && step.key === "completed" ? "failed" : "pending";
    else if (index < current) state = "done";
    else if (index === current) state = ended ? "failed" : "current";
    else state = "pending";
    states[step.key] = state;
  });
  return states;
}

const JOB_TYPE_LABELS: Record<string, string> = {
  initialize: "Initialize",
  update: "Update",
  retry_failed: "Retry failed",
  reindex: "Re-index",
  upload: "Upload",
};

export function jobTypeLabel(type: string): string {
  return JOB_TYPE_LABELS[type] ?? humanize(type);
}

const JOB_STAGE_LABELS: Record<string, string> = {
  queued: "Queued",
  starting: "Starting",
  ...Object.fromEntries(JOB_STEPS.map((step) => [step.key, step.label])),
  failed: "Failed",
  cancelled: "Cancelled",
};

export function jobStageLabel(stage: string): string {
  return JOB_STAGE_LABELS[stage] ?? humanize(stage);
}

const SOURCE_STAGE_LABELS: Record<string, string> = {
  discovering: "Discovering",
  checking_changes: "Checking changes",
  processing: "Processing",
  done: "Done",
  failed: "Failed",
};

export function sourceStageLabel(stage: string): string {
  return SOURCE_STAGE_LABELS[stage] ?? humanize(stage);
}

/** Id of the job already running when an ingestion request was rejected with 409, if known. */
export function conflictJobId(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const jobId = error.details?.job_id;
  return typeof jobId === "string" && jobId ? jobId : null;
}
