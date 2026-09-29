import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { JobProgress } from "@/components/admin/job-progress";
import { queryKeys } from "@/hooks/use-api";
import { cancelJob, getJob } from "@/lib/api/endpoints";
import { renderWithProviders } from "@/test/render";
import type { JobDetail } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  getJob: vi.fn(),
  cancelJob: vi.fn(),
}));

const SOURCE_NAMES = { bi_jdih: "JDIH Bank Indonesia", djp_peraturan: "Peraturan DJP" };

function runningJob(): JobDetail {
  return {
    id: "job-1",
    job_type: "initialize",
    status: "running",
    stage: "processing",
    params: {},
    progress: {
      discovered: 40,
      new: 20,
      to_process: 20,
      processed: 5,
      failed: 1,
      sources_total: 2,
      sources_done: 1,
      source_stages: { bi_jdih: "done", djp_peraturan: "processing" },
      warnings: ["PMK-168 has no text layer; OCR was used"],
    },
    error_message: null,
    cancel_requested: false,
    created_at: "2026-09-27T01:00:00Z",
    started_at: "2026-09-27T01:00:05Z",
    finished_at: null,
    heartbeat_at: null,
    errors: [
      {
        id: 7,
        job_id: "job-1",
        document_id: "doc-9",
        document_title: "UU 36 Tahun 2008 tentang Pajak Penghasilan",
        source_key: "djp_peraturan",
        stage: "embed",
        error_type: "embedding_failed",
        message: "Gemini returned HTTP 429.",
        suggested_action: "Retry after the quota resets.",
        url: "https://peraturan.pajak.go.id/uu-36-2008",
        created_at: "2026-09-27T01:03:00Z",
      },
    ],
  };
}

function step(name: string): HTMLElement | null {
  return within(screen.getByRole("list", { name: "Job steps" })).getByText(name).closest("li");
}

function stepState(name: string): string | null {
  return step(name)?.getAttribute("data-state") ?? null;
}

describe("JobProgress", () => {
  beforeEach(() => {
    vi.mocked(getJob).mockReset();
    vi.mocked(cancelJob).mockReset();
  });

  it("shows the live stepper, counters, source stages and errors of a running job", async () => {
    vi.mocked(getJob).mockResolvedValue(runningJob());
    renderWithProviders(<JobProgress jobId="job-1" sourceNames={SOURCE_NAMES} />);

    expect(await screen.findByRole("heading", { name: "Initialize job" })).toBeInTheDocument();
    expect(stepState("Discovering resources")).toBe("done");
    expect(stepState("Checking changes")).toBe("done");
    expect(stepState("Processing")).toBe("current");
    expect(step("Processing")).toHaveAttribute("aria-current", "step");
    expect(stepState("Embedding")).toBe("pending");

    expect(screen.getByText("JDIH Bank Indonesia")).toBeInTheDocument();
    expect(screen.getByText("Peraturan DJP", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Documents processed" })).toHaveAttribute("aria-valuenow", "5");
    expect(screen.getByText("PMK-168 has no text layer; OCR was used")).toBeInTheDocument();

    const link = screen.getByRole("link", { name: "UU 36 Tahun 2008 tentang Pajak Penghasilan" });
    expect(link).toHaveAttribute("href", "/resources/doc-9");
    expect(screen.getByText("Retry after the quota resets.", { exact: false })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel job" })).toBeEnabled();
  });

  it("keeps the live card and its Cancel button when a status poll fails", async () => {
    vi.mocked(getJob).mockResolvedValue(runningJob());
    const { client } = renderWithProviders(<JobProgress jobId="job-1" sourceNames={SOURCE_NAMES} />);
    expect(await screen.findByRole("heading", { name: "Initialize job" })).toBeInTheDocument();

    vi.mocked(getJob).mockRejectedValue(new TypeError("Failed to fetch"));
    await client.refetchQueries({ queryKey: queryKeys.job("job-1") });

    expect(await screen.findByText("Last update failed")).toBeInTheDocument();
    expect(screen.queryByText("Could not load the ingestion job")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Initialize job" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel job" })).toBeEnabled();
  });

  it("asks for confirmation before cancelling", async () => {
    vi.mocked(getJob).mockResolvedValue(runningJob());
    vi.mocked(cancelJob).mockResolvedValue({ ...runningJob(), cancel_requested: true });
    renderWithProviders(<JobProgress jobId="job-1" sourceNames={SOURCE_NAMES} />);

    await userEvent.click(await screen.findByRole("button", { name: "Cancel job" }));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this ingestion job?" });
    expect(cancelJob).not.toHaveBeenCalled();
    vi.mocked(getJob).mockResolvedValue({ ...runningJob(), cancel_requested: true });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel job" }));

    await waitFor(() => expect(cancelJob).toHaveBeenCalledWith("job-1"));
    expect(await screen.findByRole("button", { name: "Cancelling…" })).toBeDisabled();
  });

  it("shows a finished job without a Cancel button and with every applicable step done", async () => {
    vi.mocked(getJob).mockResolvedValue({
      ...runningJob(),
      job_type: "retry_failed",
      status: "completed",
      stage: "completed",
      progress: { to_process: 3, processed: 3, reconcile: { relations_linked: 2, status_propagated: 1, status_revoked: 0 } },
      finished_at: "2026-09-27T01:10:05Z",
      errors: [],
    });
    renderWithProviders(<JobProgress jobId="job-1" sourceNames={SOURCE_NAMES} />);

    expect(await screen.findByRole("heading", { name: "Retry failed job" })).toBeInTheDocument();
    expect(stepState("Discovering resources")).toBe("skipped");
    expect(stepState("Checking changes")).toBe("skipped");
    for (const step of ["Processing", "Embedding", "Reconciling", "Completed"]) expect(stepState(step)).toBe("done");
    expect(screen.queryByRole("button", { name: /cancel/i })).not.toBeInTheDocument();
    expect(screen.getByText(/2 relations linked/)).toBeInTheDocument();
    expect(screen.getByText("Duration 10 min 00 s", { exact: false })).toBeInTheDocument();
  });

  it("explains a quota stop and counts deferred documents", async () => {
    vi.mocked(getJob).mockResolvedValue({
      ...runningJob(),
      progress: { ...runningJob().progress, deferred: 12, quota_exhausted_until: "2026-09-28T07:00:00Z" },
    });
    renderWithProviders(<JobProgress jobId="job-1" sourceNames={SOURCE_NAMES} />);

    expect(await screen.findByText("Embedding quota exhausted")).toBeInTheDocument();
    expect(screen.getByText("Deferred (quota)").nextElementSibling).toHaveTextContent("12");
  });
});
