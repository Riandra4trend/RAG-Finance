import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api/client";
import { conflictJobId, isJobActive, jobStageLabel, jobStepStates, jobTypeLabel, sourceStageLabel } from "@/lib/jobs";

describe("isJobActive", () => {
  it("is true only for pending and running jobs", () => {
    expect(isJobActive({ status: "pending" })).toBe(true);
    expect(isJobActive({ status: "running" })).toBe(true);
    for (const status of ["completed", "completed_with_errors", "failed", "cancelled", "interrupted"]) {
      expect(isJobActive({ status })).toBe(false);
    }
    expect(isJobActive(null)).toBe(false);
    expect(isJobActive(undefined)).toBe(false);
  });
});

describe("jobStepStates", () => {
  it("walks every step for initialize", () => {
    expect(jobStepStates({ job_type: "initialize", status: "running", stage: "processing" })).toEqual({
      discovering: "done",
      checking_changes: "done",
      processing: "current",
      embedding: "pending",
      reconciling: "pending",
      completed: "pending",
    });
  });

  it("skips discovery and change checks for retry_failed", () => {
    expect(jobStepStates({ job_type: "retry_failed", status: "running", stage: "processing" })).toEqual({
      discovering: "skipped",
      checking_changes: "skipped",
      processing: "current",
      embedding: "pending",
      reconciling: "pending",
      completed: "pending",
    });
  });

  it("only embeds and reconciles for reindex", () => {
    expect(jobStepStates({ job_type: "reindex", status: "running", stage: "embedding" })).toEqual({
      discovering: "skipped",
      checking_changes: "skipped",
      processing: "skipped",
      embedding: "current",
      reconciling: "pending",
      completed: "pending",
    });
  });

  it("keeps every applicable step pending while queued or starting", () => {
    for (const stage of ["queued", "starting"]) {
      const states = jobStepStates({ job_type: "upload", status: "pending", stage });
      expect(states.discovering).toBe("skipped");
      expect(states.processing).toBe("pending");
      expect(states.completed).toBe("pending");
    }
  });

  it("marks all applicable steps done when completed with errors", () => {
    expect(jobStepStates({ job_type: "upload", status: "completed_with_errors", stage: "completed" })).toEqual({
      discovering: "skipped",
      checking_changes: "skipped",
      processing: "done",
      embedding: "done",
      reconciling: "done",
      completed: "done",
    });
  });

  it("marks only Completed as failed when the backend overwrote the stage", () => {
    expect(jobStepStates({ job_type: "update", status: "failed", stage: "failed" })).toEqual({
      discovering: "pending",
      checking_changes: "pending",
      processing: "pending",
      embedding: "pending",
      reconciling: "pending",
      completed: "failed",
    });
    expect(jobStepStates({ job_type: "update", status: "cancelled", stage: "cancelled" }).completed).toBe("failed");
  });

  it("marks the last stage failed for an interrupted job", () => {
    expect(jobStepStates({ job_type: "update", status: "interrupted", stage: "processing" })).toEqual({
      discovering: "done",
      checking_changes: "done",
      processing: "failed",
      embedding: "pending",
      reconciling: "pending",
      completed: "pending",
    });
  });
});

describe("labels", () => {
  it("names job types, stages and source stages", () => {
    expect(jobTypeLabel("retry_failed")).toBe("Retry failed");
    expect(jobTypeLabel("reindex")).toBe("Re-index");
    expect(jobTypeLabel("something_new")).toBe("Something new");
    expect(jobStageLabel("discovering")).toBe("Discovering resources");
    expect(jobStageLabel("queued")).toBe("Queued");
    expect(sourceStageLabel("checking_changes")).toBe("Checking changes");
    expect(sourceStageLabel("done")).toBe("Done");
  });
});

describe("conflictJobId", () => {
  it("returns the running job id from a 409 conflict", () => {
    const error = new ApiError({
      code: "conflict",
      message: "Another ingestion job is already running.",
      status: 409,
      details: { job_id: "x", job_type: "update" },
    });
    expect(conflictJobId(error)).toBe("x");
  });

  it("returns null for anything else", () => {
    expect(conflictJobId(new ApiError({ code: "conflict", message: "Busy", status: 409 }))).toBeNull();
    expect(
      conflictJobId(new ApiError({ code: "bad", message: "Bad", status: 400, details: { job_id: "x" } })),
    ).toBeNull();
    expect(conflictJobId(new Error("boom"))).toBeNull();
    expect(conflictJobId(null)).toBeNull();
  });
});
